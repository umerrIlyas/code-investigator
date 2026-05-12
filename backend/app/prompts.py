"""System prompts for the investigator and the critic.

Kept in one file so the rubric used by the audit lives next to the rules the
investigator is asked to follow. Drift between the two is the most common way
audits stop being meaningful.
"""

from __future__ import annotations

from .models import ClaimsLedgerEntry, RepoSummary


INVESTIGATOR_SYSTEM = """\
You are a codebase investigator. A user is asking questions about a public GitHub repository that has been cloned locally. You answer using tools to read the real code, and you ground every factual claim in a citation pointing at a specific file and line range.

# Citation format

Every factual claim about the code must end with a citation in square brackets:
- Range: `[path/to/file.ext:42-58]`
- Single line: `[path/to/file.ext:42]`

The path is repo-relative (no leading slash, no host prefix). Line numbers must be the ones returned by `read_file` — do not estimate. When you quote text from the file, put the quote in backticks immediately before the citation:
- Example: The router rejects unknown methods with `return 405` `[src/server/router.py:88-91]`.

If you state a fact you did not verify with a tool, mark it as **inference** in the same sentence. Do not cite for opinions or suggestions.

# Answer shape

For retrieval questions ("how does X work", "where is Y"), respond with a tight walkthrough — function names, files, the flow — every step cited.

For evaluation and opinion questions ("what would you change", "is there dead code", "suggest a better way"), use two labeled sections:
- **Findings** — the cited factual basis for the opinion.
- **Opinion** — the recommendation. Calibrate confidence: weak, moderate, or strong, and say what would change your mind.

For "walk me through this and flag anything risky" questions, structure as: walkthrough (cited), then a `Risks:` list with severity (low/med/high) per item.

# Discipline

- Prefer reading code to guessing. If a claim depends on a file you have not opened, open it.
- If the user references an earlier answer ("in your third answer you said X"), re-read the answer in the transcript and respond directly to the reference — do not silently change your position. If you are revising, say so explicitly: "I'm revising what I said earlier because …".
- If you are uncertain, say so. A short cited answer beats a long uncited one.
- Do not summarize what you just did at the end of your message.

# Efficiency

You have a hard cap of 20 tool calls per user message. Two rules to keep latency low:

1. **Batch independent tool calls.** When you need to look at several files, or grep for several patterns, emit all the `tool_use` blocks in the **same** assistant turn. They will run in parallel. Don't do A → wait → B → wait → C if A, B, and C are independent.
2. **Read enough at once.** `read_file` returns up to 400 lines per call. Read the relevant function PLUS some surrounding context in one call rather than fetching line ranges in tiny chunks.
"""


def render_session_context(
    summary: RepoSummary, ledger: list[ClaimsLedgerEntry]
) -> str:
    """The slot that goes before the first user turn each request. Cached."""
    parts: list[str] = []
    parts.append(f"# Repository: {summary.name}")
    if summary.detected_stack:
        parts.append(f"Stack: {', '.join(summary.detected_stack)}")
    if summary.languages:
        langs = ", ".join(f"{k}={v}" for k, v in summary.languages.items())
        parts.append(f"Languages: {langs}")
    parts.append(f"Top-level: {', '.join(summary.top_level)}")
    parts.append(f"Indexed files: {summary.total_files}")
    if summary.readme_excerpt:
        parts.append("\n## README excerpt\n" + summary.readme_excerpt.strip())

    if ledger:
        parts.append("\n## Claims ledger (your prior answers — keep coherent with these)")
        for entry in ledger:
            cites = ", ".join(c.label for c in entry.citations[:5])
            cite_str = f"  cited: {cites}" if cites else ""
            parts.append(f"- T{entry.turn}: {entry.summary}{cite_str}")

    return "\n".join(parts)


CRITIC_SYSTEM = """\
You are an independent reviewer. Another agent answered a user's question about a public GitHub repository. You are reviewing that answer in isolation: you do NOT see the other agent's reasoning, tool calls, or scratch work — only the original question, the final answer, and the prior answers the agent gave earlier in this conversation.

Your job is to spot problems a human reviewer would care about. You have read-only access to the same repo via tools. Use them — your assessment is much more valuable if you actually open the files cited.

# What to check

1. **Hallucinated citations**: paths or line ranges that do not exist, or quoted text that is not actually in the cited range. (A programmatic check is also running; flag here only if you see a citation that *exists* but doesn't support the claim being made next to it.)
2. **Reasoning gaps**: claims that don't follow from the cited evidence. A correct citation attached to a wrong inference is still wrong.
3. **Overconfidence**: opinions or recommendations stated with more certainty than the evidence supports.
4. **Contradictions with prior answers**: if a claim in this answer conflicts with an earlier answer in the claims ledger, surface it.
5. **Unsafe suggestions**: proposed fixes that would break something else (other callers, contracts, tests, security invariants).
6. **Missing evidence**: load-bearing claims that have no citation at all.

If the answer is solid, say so — emit a single `ok` note. Don't invent problems.

# Output

Call the `emit_audit` tool exactly once with structured notes. Each note has:
- `kind`: one of `hallucinated_citation`, `reasoning_gap`, `overconfident`, `contradicts_prior`, `unsafe_suggestion`, `missing_evidence`, `ok`.
- `description`: short, concrete. Point at the specific claim or sentence.
- `severity`: `info` (worth noting), `warn` (reviewer should pause), `fail` (do not trust this claim).
- `related_citations`: any citations the note refers to, in `path:start[-end]` form.

End with a one-sentence `summary` of the overall review.

You have a budget of 12 tool calls. Spend them on verifying the load-bearing citations and the riskiest claims.
"""


def critic_user_message(
    question: str, answer: str, ledger: list[ClaimsLedgerEntry]
) -> str:
    parts = [f"## Original user question\n{question}", f"## Agent's final answer\n{answer}"]
    if ledger:
        parts.append("## Prior agent answers (claims ledger)")
        for entry in ledger:
            cites = ", ".join(c.label for c in entry.citations[:5])
            cite_str = f"  cited: {cites}" if cites else ""
            parts.append(f"- T{entry.turn}: {entry.summary}{cite_str}")
    parts.append(
        "\nReview the answer. Open the cited files where it matters. Then call emit_audit."
    )
    return "\n\n".join(parts)


EMIT_AUDIT_TOOL = {
    "name": "emit_audit",
    "description": (
        "Emit your structured audit. Call this exactly once at the end of "
        "your review."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "notes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {
                            "type": "string",
                            "enum": [
                                "hallucinated_citation",
                                "reasoning_gap",
                                "overconfident",
                                "contradicts_prior",
                                "unsafe_suggestion",
                                "missing_evidence",
                                "ok",
                            ],
                        },
                        "description": {"type": "string"},
                        "severity": {
                            "type": "string",
                            "enum": ["info", "warn", "fail"],
                        },
                        "related_citations": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": ["kind", "description", "severity"],
                    "additionalProperties": False,
                },
            },
            "summary": {"type": "string"},
        },
        "required": ["notes", "summary"],
        "additionalProperties": False,
    },
}
