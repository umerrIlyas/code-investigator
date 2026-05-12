"""The investigator tool-use loop.

Drives Sonnet 4.6 against the repo tools to answer the user's question. Yields
status events as it works (tool calls, tool results) so the UI can show what's
happening — these are decorative; the final `answer` event is the load-bearing
one.

Performance:
- Prompt caching: system + tools are marked with cache_control breakpoints so
  every loop iteration after the first reads from cache (~5-10× ITPM saving).
- Parallel tool dispatch: when the model emits multiple tool_use blocks in one
  response, we dispatch them concurrently via asyncio.gather.
- Rate-limit-aware retries (via anthropic_calls.create_message) surface 429s
  to the UI as `rate_limit` events instead of silent multi-second pauses.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator

from anthropic import AsyncAnthropic

from .anthropic_calls import create_message
from .citations import parse_citations
from .models import ClaimsLedgerEntry, Message, RepoSummary
from .prompts import INVESTIGATOR_SYSTEM, render_session_context
from .repo import Repo
from . import tools as tools_mod

INVESTIGATOR_MODEL = os.environ.get("INVESTIGATOR_MODEL", "claude-sonnet-4-6")
MAX_TOOL_CALLS = 20
MAX_TOKENS = 4096


@dataclass
class InvestigatorEvent:
    kind: str  # "status" | "tool_use" | "tool_result" | "answer" | "rate_limit" | "error"
    data: dict[str, Any]


async def run_investigator(
    *,
    client: AsyncAnthropic,
    repo: Repo,
    summary: RepoSummary,
    prior_messages: list[Message],  # full transcript so far (excluding the new user msg)
    ledger: list[ClaimsLedgerEntry],
    new_user_text: str,
) -> AsyncIterator[InvestigatorEvent]:
    """Stream investigator events for one user turn."""
    system_blocks = [
        # Cache breakpoint 1: static rules. Survives across user turns within
        # the 5-minute cache window — great for follow-up questions.
        {
            "type": "text",
            "text": INVESTIGATOR_SYSTEM,
            "cache_control": {"type": "ephemeral"},
        },
        # Per-turn context (repo summary + ledger). Stable within a single
        # user turn's loop iterations, so it caches between rounds 1, 2, 3...
        {
            "type": "text",
            "text": render_session_context(summary, ledger),
            "cache_control": {"type": "ephemeral"},
        },
    ]
    # Tools schemas with cache_control on the last entry → breakpoint after
    # tools, covering [system + tools].
    tools = tools_mod.tool_schemas(cached=True)

    api_messages: list[dict[str, Any]] = _transcript_to_api(prior_messages)
    api_messages.append({"role": "user", "content": new_user_text})

    tool_calls_used = 0
    final_text = ""
    # Buffer retry events from inside the SDK retry helper, then flush them
    # alongside the round's other events. We reuse the same list each round.
    pending_retries: list[dict[str, Any]] = []

    async def _emit_retry(delay: int, attempt: int, reason: str) -> None:
        pending_retries.append({"delay": delay, "attempt": attempt, "reason": reason})

    # Allow MAX_TOOL_CALLS rounds, plus one final round to write the answer.
    for _round in range(MAX_TOOL_CALLS + 1):
        pending_retries.clear()
        try:
            resp = await create_message(
                client,
                on_retry=_emit_retry,
                model=INVESTIGATOR_MODEL,
                max_tokens=MAX_TOKENS,
                system=system_blocks,
                tools=tools,
                messages=api_messages,
            )
        except Exception as e:  # noqa: BLE001
            for r in pending_retries:
                yield InvestigatorEvent("rate_limit", r)
            yield InvestigatorEvent("error", {"message": f"investigator call failed: {e}"})
            return

        for r in pending_retries:
            yield InvestigatorEvent("rate_limit", r)

        # Assemble assistant content.
        assistant_blocks: list[dict[str, Any]] = []
        tool_uses: list[tuple[str, str, dict[str, Any]]] = []  # (id, name, input)
        text_chunks: list[str] = []
        for block in resp.content:
            if block.type == "text":
                text_chunks.append(block.text)
                assistant_blocks.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                tool_uses.append((block.id, block.name, dict(block.input or {})))
                assistant_blocks.append(
                    {
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    }
                )

        api_messages.append({"role": "assistant", "content": assistant_blocks})

        if resp.stop_reason == "tool_use" and tool_uses:
            # Emit all tool_use events up-front so the UI can show "doing N
            # things in parallel" rather than ticking through them serially.
            for _id, name, args in tool_uses:
                tool_calls_used += 1
                yield InvestigatorEvent(
                    "tool_use",
                    {
                        "name": name,
                        "input": _trim_for_event(args),
                        "tool_calls_used": tool_calls_used,
                        "tool_calls_budget": MAX_TOOL_CALLS,
                    },
                )
                if tool_calls_used >= MAX_TOOL_CALLS:
                    break

            # Dispatch in parallel. Pure file I/O — gather is safe and fast.
            results = await asyncio.gather(
                *(
                    asyncio.to_thread(tools_mod.dispatch, repo, name, args)
                    for _id, name, args in tool_uses
                )
            )

            tool_results: list[dict[str, Any]] = []
            for (tool_id, name, _args), result in zip(tool_uses, results):
                yield InvestigatorEvent(
                    "tool_result",
                    {"name": name, "tool_use_id": tool_id, "preview": _preview(result)},
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_id,
                        "content": result,
                    }
                )

            api_messages.append({"role": "user", "content": tool_results})

            if tool_calls_used >= MAX_TOOL_CALLS:
                yield InvestigatorEvent(
                    "status",
                    {"message": "tool call budget exhausted; finalizing"},
                )
                api_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Tool budget exhausted. Write your final answer "
                            "now using only what you have learned so far."
                        ),
                    }
                )
            continue

        # No tool use → done.
        final_text = "".join(text_chunks).strip()
        break

    citations = parse_citations(final_text)
    yield InvestigatorEvent(
        "answer",
        {
            "text": final_text,
            "citations": [c.model_dump() for c in citations],
            "tool_calls_used": tool_calls_used,
        },
    )


# ---------- helpers ----------

def _transcript_to_api(messages: list[Message]) -> list[dict[str, Any]]:
    """Turn the persisted transcript into the API messages array.

    We pass only the final user/assistant text per turn — tool round-trips
    from prior turns are not re-included (they'd blow up context for no win;
    the investigator can re-tool if it needs that evidence again).
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        out.append({"role": m.role, "content": m.content})
    return out


def _trim_for_event(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str) and len(v) > 120:
            out[k] = v[:117] + "…"
        else:
            out[k] = v
    return out


def _preview(s: str, n: int = 240) -> str:
    s = s.strip()
    if len(s) <= n:
        return s
    return s[:n] + f"\n… [+{len(s) - n} chars]"
