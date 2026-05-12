"""FastAPI entrypoint. Routes:

- POST /api/session                — clone + index a repo, return session_id
- GET  /api/session/{id}           — full transcript view (for page reload)
- POST /api/session/{id}/message   — SSE stream of one investigator turn
- GET  /api/session/{id}/file      — file content for the citation viewer
- DELETE /api/session/{id}         — drop a session, clean up its clone
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .critic import run_audit
from .investigator import run_investigator
from .models import (
    Citation,
    CreateSessionRequest,
    CreateSessionResponse,
    SendMessageRequest,
    SessionView,
)
from .repo import Repo, RepoError, make_session_workdir
from .sessions import SessionStore, maybe_compress_ledger

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")
# Quiet noisy upstream loggers; their info reappears in our own logs via
# anthropic_calls when relevant.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("anthropic").setLevel(logging.WARNING)
logging.getLogger("anthropic._base_client").setLevel(logging.WARNING)
log = logging.getLogger("cbi")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        log.warning("ANTHROPIC_API_KEY not set; the API will fail until you set it.")
    # max_retries=0 — we run our own retry policy in anthropic_calls so we can
    # surface 429s to the UI as `rate_limit` events instead of silent sleeps.
    app.state.client = AsyncAnthropic(max_retries=0)
    app.state.store = SessionStore()
    try:
        yield
    finally:
        for sid in app.state.store.all_ids():
            await app.state.store.delete(sid)


app = FastAPI(title="Codebase Investigator", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _store(app: FastAPI) -> SessionStore:
    return app.state.store


def _client(app: FastAPI) -> AsyncAnthropic:
    return app.state.client


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


@app.post("/api/session", response_model=CreateSessionResponse)
async def create_session(req: CreateSessionRequest) -> CreateSessionResponse:
    workdir = make_session_workdir()
    try:
        repo = await asyncio.to_thread(Repo.clone, req.repo_url, workdir)
    except RepoError as e:
        raise HTTPException(status_code=400, detail=str(e))
    assert repo.summary is not None
    session = await _store(app).create(repo, req.repo_url)
    log.info("session %s: cloned %s (%d files)", session.id, req.repo_url, repo.summary.total_files)
    return CreateSessionResponse(session_id=session.id, repo_summary=repo.summary)


@app.get("/api/session/{session_id}", response_model=SessionView)
async def get_session(session_id: str) -> SessionView:
    session = await _store(app).get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    return session.view()


@app.delete("/api/session/{session_id}")
async def delete_session(session_id: str) -> dict:
    await _store(app).delete(session_id)
    return {"ok": True}


@app.get("/api/session/{session_id}/file")
async def get_file(session_id: str, path: str, start: int = 1, end: int | None = None) -> dict:
    session = await _store(app).get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    try:
        data = session.repo.read_file(path, start=start, end=end)
    except RepoError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return data


@app.post("/api/session/{session_id}/message")
async def post_message(session_id: str, req: SendMessageRequest, request: Request):
    session = await _store(app).get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")

    if session.lock.locked():
        raise HTTPException(
            status_code=409, detail="a turn is already in flight for this session"
        )

    async def stream() -> AsyncIterator[bytes]:
        async with session.lock:
            user_msg = session.append_user(req.content)
            yield _sse("user_message", {"id": user_msg.id, "content": user_msg.content})

            prior = session.messages[:-1]
            answer_text = ""
            citations = []
            tool_calls = 0
            investigator_errored = False

            # ---- Phase: investigating ----
            yield _sse("phase", {"phase": "investigating"})

            try:
                async for event in run_investigator(
                    client=_client(app),
                    repo=session.repo,
                    summary=session.summary,
                    prior_messages=prior,
                    ledger=session.claims_ledger,
                    new_user_text=req.content,
                ):
                    if await request.is_disconnected():
                        log.info("session %s: client disconnected mid-turn", session.id)
                        return
                    if event.kind == "answer":
                        answer_text = event.data["text"]
                        citations = [Citation(**c) for c in event.data["citations"]]
                        tool_calls = event.data.get("tool_calls_used", 0)
                    elif event.kind == "error":
                        investigator_errored = True
                    yield _sse(event.kind, event.data)
            except Exception as e:  # noqa: BLE001
                log.exception("investigator failed")
                yield _sse("error", {"message": f"investigator: {e}"})
                if session.messages and session.messages[-1].id == user_msg.id:
                    session.messages.pop()
                yield _sse("done", {"message_id": None})
                return

            if investigator_errored or not answer_text.strip():
                if session.messages and session.messages[-1].id == user_msg.id:
                    session.messages.pop()
                yield _sse("done", {"message_id": None})
                return

            # ---- Phase: auditing ----
            yield _sse("phase", {"phase": "auditing"})

            # The audit calls into the LLM and we want its rate_limit / tool
            # events to stream too. Bridge via an asyncio.Queue.
            queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

            async def on_event(kind: str, data: dict[str, Any]) -> None:
                await queue.put((kind, data))

            async def run_and_signal():
                try:
                    return await run_audit(
                        client=_client(app),
                        repo=session.repo,
                        user_question=req.content,
                        answer_text=answer_text,
                        answer_citations=citations,
                        ledger=session.claims_ledger,
                        on_event=on_event,
                    )
                finally:
                    await queue.put(None)  # sentinel: audit done

            audit_task = asyncio.create_task(run_and_signal())

            # Drain the queue alongside the audit task. We stop draining when
            # we see the sentinel.
            while True:
                item = await queue.get()
                if item is None:
                    break
                kind, data = item
                yield _sse(kind, data)

            try:
                audit = await audit_task
            except Exception as e:  # noqa: BLE001
                log.exception("audit failed")
                yield _sse("error", {"message": f"audit: {e}"})
                return

            assistant_msg = session.append_assistant(
                answer_text, citations, audit=audit
            )
            yield _sse(
                "audit",
                {
                    "message_id": assistant_msg.id,
                    "audit": audit.model_dump(mode="json"),
                    "tool_calls": tool_calls,
                },
            )

            try:
                await maybe_compress_ledger(session, _client(app))
            except Exception:  # noqa: BLE001
                pass

            yield _sse("done", {"message_id": assistant_msg.id})

    return StreamingResponse(stream(), media_type="text/event-stream")


# ---------- static frontend ----------
#
# When deployed as a single image, the built frontend lives at /app/static.
# We mount its `assets/` directly (versioned, hashed filenames — cacheable),
# and add a catch-all that returns index.html for any other path so client-
# side state survives a hard refresh. The catch-all comes AFTER /api/* routes
# so it only matches what those don't.
#
# In dev (no static dir present), all this is skipped and you keep using
# Vite's dev server with the /api proxy.

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

if _STATIC_DIR.is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=_STATIC_DIR / "assets"),
        name="frontend-assets",
    )

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        # Real file (favicon, robots, …)? Serve it.
        candidate = _STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        # Otherwise the SPA shell.
        return FileResponse(_STATIC_DIR / "index.html")


# ---------- helpers ----------

def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n".encode("utf-8")
