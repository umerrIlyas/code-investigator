"""The audit pipeline.

Two passes, run in order:

1. **Programmatic citation verification** (`citations.verify_all`). This is
   deterministic: file paths and line ranges either exist or they don't.

2. **Separate-context Haiku critic**. A fresh `messages.create` call. The
   critic sees the question, the answer, and the prior-answers ledger — NOT
   the investigator's reasoning or its tool transcript. It can call the same
   repo tools (read-only) to verify load-bearing claims itself. It emits a
   structured audit via the `emit_audit` tool.

The independence comes from two places: (a) a different model family (Haiku
vs Sonnet) and (b) a fresh context with none of the investigator's chain of
thought. Both matter — same model with shared context would mostly rubber-
stamp the answer.
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Awaitable, Callable, Optional

from anthropic import AsyncAnthropic

from .anthropic_calls import create_message
from .citations import verify_all
from .models import (
    Audit,
    Citation,
    CitationCheck,
    ClaimsLedgerEntry,
    CriticNote,
    Severity,
    worst,
)
from .prompts import CRITIC_SYSTEM, EMIT_AUDIT_TOOL, critic_user_message
from .repo import Repo
from . import tools as tools_mod

CRITIC_MODEL = os.environ.get("CRITIC_MODEL", "claude-haiku-4-5-20251001")
CRITIC_MAX_TOOL_CALLS = 12
CRITIC_MAX_TOKENS = 2048

_CITE_PARSE_RE = re.compile(
    r"^(?P<path>[\w./\-]+):(?P<start>\d+)(?:-(?P<end>\d+))?$"
)

# Caller-supplied event sink. Used to surface rate-limit retries to the UI.
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


async def run_audit(
    *,
    client: AsyncAnthropic,
    repo: Repo,
    user_question: str,
    answer_text: str,
    answer_citations: list[Citation],
    ledger: list[ClaimsLedgerEntry],
    on_event: Optional[EventCallback] = None,
) -> Audit:
    """Programmatic + LLM critic. Returns a single combined Audit.

    `on_event(kind, data)` is called for status/rate-limit events so the
    caller can stream them out to the UI alongside investigator events.
    """

    # 1) Deterministic citation checks.
    citation_checks = verify_all(repo, answer_citations)

    # 2) Independent LLM critic in a fresh context.
    critic_notes, summary_line = await _run_llm_critic(
        client=client,
        repo=repo,
        question=user_question,
        answer=answer_text,
        ledger=ledger,
        on_event=on_event,
    )

    severity = _aggregate_severity(citation_checks, critic_notes)
    # Auto-emit a programmatic note when citations failed — makes the UI
    # explanation match the badge without depending on the critic noticing.
    auto_notes = _auto_notes_from_checks(citation_checks)

    return Audit(
        citation_checks=citation_checks,
        critic_notes=auto_notes + critic_notes,
        severity=severity,
        critic_summary=summary_line,
    )


async def _run_llm_critic(
    *,
    client: AsyncAnthropic,
    repo: Repo,
    question: str,
    answer: str,
    ledger: list[ClaimsLedgerEntry],
    on_event: Optional[EventCallback],
) -> tuple[list[CriticNote], str | None]:
    """Run the Haiku critic loop. Returns (notes, summary)."""

    if not answer.strip():
        return [], None

    user_text = critic_user_message(question, answer, ledger)

    # System gets a cache breakpoint (CRITIC_SYSTEM is static, reuses across
    # turns). Tools get one too via tool_schemas(cached=True). emit_audit
    # comes last and stays uncached — it's small and adding it keeps the
    # tools-prefix breakpoint exactly where tool_schemas() put it.
    system_blocks = [
        {
            "type": "text",
            "text": CRITIC_SYSTEM,
            "cache_control": {"type": "ephemeral"},
        }
    ]
    tools = tools_mod.tool_schemas(cached=True) + [EMIT_AUDIT_TOOL]
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_text}]

    tool_calls_used = 0

    async def _emit_retry(delay: int, attempt: int, reason: str) -> None:
        if on_event is not None:
            await on_event(
                "rate_limit",
                {"delay": delay, "attempt": attempt, "reason": reason, "phase": "audit"},
            )

    for _ in range(CRITIC_MAX_TOOL_CALLS + 1):
        try:
            resp = await create_message(
                client,
                on_retry=_emit_retry,
                model=CRITIC_MODEL,
                max_tokens=CRITIC_MAX_TOKENS,
                system=system_blocks,
                tools=tools,
                tool_choice={"type": "auto"},
                messages=messages,
            )
        except Exception as e:  # noqa: BLE001
            return (
                [
                    CriticNote(
                        kind="reasoning_gap",
                        description=f"critic call failed: {e}; treating as no-op",
                        severity=Severity.WARN,
                    )
                ],
                None,
            )

        assistant_blocks: list[dict[str, Any]] = []
        tool_uses: list[tuple[str, str, dict[str, Any]]] = []
        emit_payload: dict[str, Any] | None = None

        for block in resp.content:
            if block.type == "text":
                assistant_blocks.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                if block.name == "emit_audit":
                    emit_payload = dict(block.input or {})
                else:
                    tool_uses.append((block.id, block.name, dict(block.input or {})))
                assistant_blocks.append(
                    {
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    }
                )

        messages.append({"role": "assistant", "content": assistant_blocks})

        if emit_payload is not None:
            return _parse_emit_payload(emit_payload)

        if resp.stop_reason == "tool_use" and tool_uses:
            # Tell the UI what the auditor is checking, in parallel.
            for _id, name, args in tool_uses:
                tool_calls_used += 1
                if on_event is not None:
                    await on_event(
                        "audit_tool_use",
                        {"name": name, "input": _trim(args)},
                    )

            results = await asyncio.gather(
                *(
                    asyncio.to_thread(tools_mod.dispatch, repo, name, args)
                    for _id, name, args in tool_uses
                )
            )
            tool_results = [
                {"type": "tool_result", "tool_use_id": tid, "content": r}
                for (tid, _n, _a), r in zip(tool_uses, results)
            ]
            messages.append({"role": "user", "content": tool_results})

            if tool_calls_used >= CRITIC_MAX_TOOL_CALLS:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Tool budget exhausted. Call emit_audit now with "
                            "your best assessment."
                        ),
                    }
                )
            continue

        # Critic stopped without emitting. Treat as a no-issue audit with note.
        return (
            [
                CriticNote(
                    kind="ok",
                    description="critic returned no structured audit",
                    severity=Severity.WARN,
                )
            ],
            None,
        )

    return (
        [
            CriticNote(
                kind="ok",
                description="critic exceeded loop budget without emitting",
                severity=Severity.WARN,
            )
        ],
        None,
    )


def _parse_emit_payload(payload: dict[str, Any]) -> tuple[list[CriticNote], str | None]:
    raw_notes = payload.get("notes") or []
    summary = payload.get("summary")
    notes: list[CriticNote] = []
    sev_map = {"info": Severity.OK, "warn": Severity.WARN, "fail": Severity.FAIL}
    for n in raw_notes:
        if not isinstance(n, dict):
            continue
        kind = n.get("kind", "ok")
        desc = n.get("description", "")
        sev = sev_map.get(n.get("severity", "info"), Severity.OK)
        related = []
        for c in n.get("related_citations") or []:
            cit = _parse_citation_label(c)
            if cit is not None:
                related.append(cit)
        notes.append(
            CriticNote(
                kind=kind,
                description=desc,
                severity=sev,
                related_citations=related,
            )
        )
    return notes, summary


def _parse_citation_label(label: str) -> Citation | None:
    if not isinstance(label, str):
        return None
    s = label.strip().strip("[]")
    m = _CITE_PARSE_RE.match(s)
    if not m:
        return None
    try:
        return Citation(
            path=m.group("path"),
            line_start=int(m.group("start")),
            line_end=int(m.group("end")) if m.group("end") else None,
        )
    except Exception:  # noqa: BLE001
        return None


def _aggregate_severity(
    checks: list[CitationCheck], notes: list[CriticNote]
) -> Severity:
    sev = Severity.OK
    for c in checks:
        sev = worst(sev, c.severity)
    for n in notes:
        sev = worst(sev, n.severity)
    return sev


def _auto_notes_from_checks(checks: list[CitationCheck]) -> list[CriticNote]:
    """If the programmatic check failed, surface that as a note too."""
    out: list[CriticNote] = []
    for c in checks:
        if not c.file_exists:
            out.append(
                CriticNote(
                    kind="hallucinated_citation",
                    description=(
                        f"Cited path does not exist in the repo: "
                        f"`{c.citation.label}`. {c.note or ''}".strip()
                    ),
                    severity=Severity.FAIL,
                    related_citations=[c.citation],
                )
            )
        elif not c.line_range_valid:
            out.append(
                CriticNote(
                    kind="hallucinated_citation",
                    description=(
                        f"Cited line range is out of bounds for the file: "
                        f"`{c.citation.label}`. {c.note or ''}".strip()
                    ),
                    severity=Severity.FAIL,
                    related_citations=[c.citation],
                )
            )
        elif c.snippet_matches is False:
            out.append(
                CriticNote(
                    kind="missing_evidence",
                    description=(
                        f"Quoted snippet not found in cited range "
                        f"`{c.citation.label}`."
                    ),
                    severity=Severity.WARN,
                    related_citations=[c.citation],
                )
            )
    return out


def _trim(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str) and len(v) > 120:
            out[k] = v[:117] + "…"
        else:
            out[k] = v
    return out
