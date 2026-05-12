"""Session store + claims ledger behavior (no LLM calls)."""

from __future__ import annotations

import pytest

from app.models import Citation
from app.sessions import Session, SessionStore, _synthesize_summary


@pytest.mark.asyncio
async def test_store_create_and_get(synthetic_repo):
    store = SessionStore()
    session = await store.create(synthetic_repo, "https://github.com/dev/tinyrepo")
    fetched = await store.get(session.id)
    assert fetched is session


def test_session_appends_messages_and_ledger(synthetic_repo):
    session = Session(
        id="t1",
        repo_url="https://github.com/dev/tinyrepo",
        repo=synthetic_repo,
        summary=synthetic_repo.summary,  # type: ignore[arg-type]
    )
    session.append_user("How does auth work?")
    session.append_assistant(
        "Login is here. Returns None when args are missing.",
        citations=[Citation(path="src/auth.py", line_start=1, line_end=4)],
    )
    assert len(session.messages) == 2
    assert len(session.claims_ledger) == 1
    assert session.claims_ledger[0].turn == 1
    assert session.claims_ledger[0].citations[0].path == "src/auth.py"


def test_synthesize_summary_takes_first_sentence():
    answer = "The auth is handled in src/auth.py. There are other details."
    assert _synthesize_summary(answer) == "The auth is handled in src/auth.py."


def test_synthesize_summary_strips_code_blocks():
    answer = "```python\nimport x\n```\nActually the answer is here."
    assert "import x" not in _synthesize_summary(answer)
