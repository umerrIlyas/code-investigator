"""Parse and verify citations from investigator output.

This is the deterministic half of the audit. The investigator is instructed
to cite as `[path/to/file.ext:42-58]` or `[path/to/file.ext:42]`. We parse
those, optionally pair them with an immediately-preceding quoted snippet,
and verify each against the actual repo.

Citation verification is the strongest signal in the whole audit: a model
will sometimes invent a plausible filename or a line number that doesn't
exist. Catching that doesn't require another LLM call.
"""

from __future__ import annotations

import re
from typing import Optional

from .models import Citation, CitationCheck
from .repo import Repo

# Matches [path:start] or [path:start-end].
# Path: alphanum, underscore, dash, dot, slash. At least one slash or dot to
# avoid matching plain English in brackets like [TODO: ...].
_CITATION_RE = re.compile(
    r"\["
    r"(?P<path>[\w./\-]+?)"
    r":"
    r"(?P<start>\d+)"
    r"(?:-(?P<end>\d+))?"
    r"\]"
)

# A "snippet" is a backtick-quoted span appearing within ~80 chars before
# the citation. We use this for substring matching when verifying.
_SNIPPET_NEAR_RE = re.compile(r"`([^`\n]{1,200})`[^`\n]{0,80}$")


def parse_citations(text: str) -> list[Citation]:
    """Extract every citation in `text`, in order. Best-effort snippet pairing."""
    out: list[Citation] = []
    seen: set[tuple[str, int, Optional[int]]] = set()
    for m in _CITATION_RE.finditer(text):
        path = m.group("path")
        start = int(m.group("start"))
        end_raw = m.group("end")
        end = int(end_raw) if end_raw else None

        # Reject obvious non-paths.
        if "/" not in path and "." not in path:
            continue
        # Cap to sane ranges to defend against garbage like file:99999999.
        if start < 1 or start > 1_000_000:
            continue
        if end is not None and (end < start or end > 1_000_000):
            end = None

        # Dedupe identical citations so the audit isn't noisy.
        key = (path, start, end)
        if key in seen:
            continue
        seen.add(key)

        # Look back for a nearby snippet.
        snippet = None
        prefix = text[max(0, m.start() - 280) : m.start()]
        snip_m = _SNIPPET_NEAR_RE.search(prefix)
        if snip_m:
            snippet = snip_m.group(1).strip()

        out.append(Citation(path=path, line_start=start, line_end=end, snippet=snippet))
    return out


def _normalize(s: str) -> str:
    """Whitespace-collapsing comparison so quoted snippets match real source
    even if the model dropped indentation."""
    return re.sub(r"\s+", " ", s).strip().lower()


def verify_citation(repo: Repo, citation: Citation) -> CitationCheck:
    """Run the deterministic checks for one citation against the cloned repo."""
    if not repo.exists(citation.path):
        return CitationCheck(
            citation=citation,
            file_exists=False,
            line_range_valid=False,
            note=f"path not in repo: {citation.path}",
        )

    try:
        target = repo._resolve(citation.path)
    except Exception as e:  # noqa: BLE001 — repo.RepoError isn't relevant here
        return CitationCheck(
            citation=citation,
            file_exists=False,
            line_range_valid=False,
            note=f"path rejected: {e}",
        )

    if not target.is_file():
        return CitationCheck(
            citation=citation,
            file_exists=True,
            line_range_valid=False,
            note="path is not a file (directory citation)",
        )

    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return CitationCheck(
            citation=citation,
            file_exists=True,
            line_range_valid=False,
            note=f"read failed: {e}",
        )

    lines = text.splitlines()
    total = len(lines)
    start = citation.line_start
    end = citation.line_end or start
    range_valid = 1 <= start <= total and start <= end <= total

    if not range_valid:
        return CitationCheck(
            citation=citation,
            file_exists=True,
            line_range_valid=False,
            note=f"line range out of bounds (file has {total} lines, citation = {start}-{end})",
        )

    snippet_matches: Optional[bool] = None
    note: Optional[str] = None
    if citation.snippet:
        chunk = "\n".join(lines[start - 1 : end])
        snippet_matches = _normalize(citation.snippet) in _normalize(chunk)
        if not snippet_matches:
            note = "quoted snippet not found in cited range"

    return CitationCheck(
        citation=citation,
        file_exists=True,
        line_range_valid=True,
        snippet_matches=snippet_matches,
        note=note,
    )


def verify_all(repo: Repo, citations: list[Citation]) -> list[CitationCheck]:
    return [verify_citation(repo, c) for c in citations]
