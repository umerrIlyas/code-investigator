"""In-memory session store + claims ledger management.

A `Session` owns one cloned repo and its conversation. When the server
shuts down, sessions are gone (intentional — assessment scope).

The claims ledger is the mechanism that keeps multi-turn investigations
coherent. We append a one-line summary of each assistant turn (plus a few of
its citations) and feed it back to both the investigator (so it doesn't
contradict itself) and the critic (so contradictions are flagged). When the
ledger grows past LEDGER_SUMMARIZE_AFTER turns we compress the oldest half
with a Haiku call — bounded context without losing the spine of the
conversation.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Optional
from uuid import uuid4

from anthropic import AsyncAnthropic

from .models import (
    Citation,
    ClaimsLedgerEntry,
    Message,
    RepoSummary,
    SessionView,
)
from .repo import Repo

LEDGER_SUMMARIZE_AFTER = 30
LEDGER_KEEP_RECENT = 15
LEDGER_SUMMARY_MODEL = os.environ.get("LEDGER_SUMMARY_MODEL", "claude-haiku-4-5-20251001")


@dataclass
class Session:
    id: str
    repo_url: str
    repo: Repo
    summary: RepoSummary
    messages: list[Message] = field(default_factory=list)
    claims_ledger: list[ClaimsLedgerEntry] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def turn_count(self) -> int:
        return sum(1 for m in self.messages if m.role == "user")

    def append_user(self, content: str) -> Message:
        msg = Message(role="user", content=content)
        self.messages.append(msg)
        return msg

    def append_assistant(
        self,
        content: str,
        citations: list[Citation],
        audit=None,
    ) -> Message:
        msg = Message(role="assistant", content=content, citations=citations, audit=audit)
        self.messages.append(msg)
        # Append to ledger.
        self.claims_ledger.append(
            ClaimsLedgerEntry(
                turn=self.turn_count(),
                summary=_synthesize_summary(content),
                citations=citations[:5],
            )
        )
        return msg

    def view(self) -> SessionView:
        return SessionView(
            session_id=self.id,
            repo_url=self.repo_url,
            repo_summary=self.summary,
            messages=self.messages,
        )


class SessionStore:
    """Process-local session registry. One per FastAPI app."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = asyncio.Lock()

    async def create(self, repo: Repo, repo_url: str) -> Session:
        async with self._lock:
            sid = uuid4().hex[:12]
            session = Session(
                id=sid,
                repo_url=repo_url,
                repo=repo,
                summary=repo.summary,  # type: ignore[arg-type]
            )
            self._sessions[sid] = session
            return session

    async def get(self, session_id: str) -> Optional[Session]:
        return self._sessions.get(session_id)

    async def delete(self, session_id: str) -> None:
        async with self._lock:
            session = self._sessions.pop(session_id, None)
            if session:
                await asyncio.to_thread(session.repo.cleanup)

    def all_ids(self) -> list[str]:
        return list(self._sessions.keys())


# ---------- ledger helpers ----------

_SUMMARY_MAX_CHARS = 240


def _synthesize_summary(answer_text: str) -> str:
    """First-pass, no-LLM summary: first sentence of the answer, trimmed.

    We deliberately avoid an LLM call per turn — the ledger summary is a
    coherence aid, not a definitive record. The actual answer text is still
    in `Session.messages` if anything precise is needed.
    """
    # Strip code blocks and lead headings.
    text = re.sub(r"```.*?```", "", answer_text, flags=re.DOTALL)
    text = re.sub(r"^#+ .*?$", "", text, flags=re.MULTILINE)
    text = text.strip()
    if not text:
        return "(no answer)"
    # First sentence — naive, but works for declarative writing.
    parts = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)
    first = parts[0].strip()
    if len(first) > _SUMMARY_MAX_CHARS:
        first = first[: _SUMMARY_MAX_CHARS - 1] + "…"
    return first


async def maybe_compress_ledger(session: Session, client: AsyncAnthropic) -> None:
    """If the ledger is too long, compress the oldest half with one Haiku call."""
    if len(session.claims_ledger) <= LEDGER_SUMMARIZE_AFTER:
        return
    old = session.claims_ledger[:-LEDGER_KEEP_RECENT]
    recent = session.claims_ledger[-LEDGER_KEEP_RECENT:]
    bullets = "\n".join(f"- T{e.turn}: {e.summary}" for e in old)
    prompt = (
        "Compress the following claims ledger into 5 bullets. Preserve any "
        "claims that could matter for later contradiction-checking; drop "
        "filler. Use the format `- T<turns>: <claim>`.\n\n" + bullets
    )
    try:
        resp = await client.messages.create(
            model=LEDGER_SUMMARY_MODEL,
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception:  # noqa: BLE001
        return
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    compressed: list[ClaimsLedgerEntry] = []
    for line in text.splitlines():
        m = re.match(r"-\s*T(\d+(?:-\d+)?)\s*:\s*(.+)", line.strip())
        if m:
            turn_token = m.group(1).split("-")[0]
            try:
                t = int(turn_token)
            except ValueError:
                t = 0
            compressed.append(ClaimsLedgerEntry(turn=t, summary=m.group(2), citations=[]))
    if compressed:
        session.claims_ledger = compressed + recent
