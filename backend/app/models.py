"""Pydantic models for the investigator's data plane.

Everything that crosses a wire (HTTP, SSE, or tool boundary) flows through
these types. Keeping them in one place makes it easy to keep the frontend
typescript types in sync.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _id() -> str:
    return uuid4().hex[:12]


class Severity(str, Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


SEVERITY_RANK = {Severity.OK: 0, Severity.WARN: 1, Severity.FAIL: 2}


def worst(a: Severity, b: Severity) -> Severity:
    return a if SEVERITY_RANK[a] >= SEVERITY_RANK[b] else b


class Citation(BaseModel):
    path: str
    line_start: int
    line_end: Optional[int] = None
    snippet: Optional[str] = None

    @property
    def label(self) -> str:
        if self.line_end and self.line_end != self.line_start:
            return f"{self.path}:{self.line_start}-{self.line_end}"
        return f"{self.path}:{self.line_start}"


class CitationCheck(BaseModel):
    citation: Citation
    file_exists: bool
    line_range_valid: bool
    snippet_matches: Optional[bool] = None
    note: Optional[str] = None

    @property
    def severity(self) -> Severity:
        if not self.file_exists or not self.line_range_valid:
            return Severity.FAIL
        if self.snippet_matches is False:
            return Severity.WARN
        return Severity.OK


CriticKind = Literal[
    "hallucinated_citation",
    "reasoning_gap",
    "overconfident",
    "contradicts_prior",
    "unsafe_suggestion",
    "missing_evidence",
    "ok",
]


class CriticNote(BaseModel):
    kind: CriticKind
    description: str
    severity: Severity
    related_citations: list[Citation] = Field(default_factory=list)


class Audit(BaseModel):
    citation_checks: list[CitationCheck] = Field(default_factory=list)
    critic_notes: list[CriticNote] = Field(default_factory=list)
    severity: Severity = Severity.OK
    critic_summary: Optional[str] = None


class Message(BaseModel):
    id: str = Field(default_factory=_id)
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation] = Field(default_factory=list)
    audit: Optional[Audit] = None
    ts: datetime = Field(default_factory=_now)


class ClaimsLedgerEntry(BaseModel):
    turn: int
    summary: str
    citations: list[Citation] = Field(default_factory=list)


class RepoSummary(BaseModel):
    name: str
    total_files: int
    languages: dict[str, int]
    readme_excerpt: Optional[str] = None
    top_level: list[str] = Field(default_factory=list)
    detected_stack: list[str] = Field(default_factory=list)


class CreateSessionRequest(BaseModel):
    repo_url: str


class CreateSessionResponse(BaseModel):
    session_id: str
    repo_summary: RepoSummary


class SendMessageRequest(BaseModel):
    content: str


class SessionView(BaseModel):
    """What the frontend sees when it fetches a full session."""

    session_id: str
    repo_url: str
    repo_summary: RepoSummary
    messages: list[Message]
