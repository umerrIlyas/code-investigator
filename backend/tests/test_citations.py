"""Citation parser + verifier — the deterministic core of the audit."""

from __future__ import annotations

from app.citations import parse_citations, verify_all
from app.models import Severity


def test_parse_simple_range():
    text = "The handler is here [src/auth.py:1-4]."
    cites = parse_citations(text)
    assert len(cites) == 1
    c = cites[0]
    assert c.path == "src/auth.py"
    assert c.line_start == 1
    assert c.line_end == 4


def test_parse_single_line():
    text = "See [src/auth.py:3]."
    cites = parse_citations(text)
    assert len(cites) == 1
    assert cites[0].line_start == 3
    assert cites[0].line_end is None


def test_parse_dedupes():
    text = "First [a/b.py:1]. Second [a/b.py:1]."
    assert len(parse_citations(text)) == 1


def test_parse_ignores_brackets_without_path():
    text = "Some [TODO: notes] and [really:42] should not match."
    cites = parse_citations(text)
    # 'really' alone has no slash or dot, so it shouldn't be treated as a path.
    assert all("/" in c.path or "." in c.path for c in cites)


def test_parse_picks_up_quoted_snippet():
    text = "The function returns `return None` [src/auth.py:3]."
    cites = parse_citations(text)
    assert cites[0].snippet == "return None"


def test_verify_existing_citation(synthetic_repo):
    cites = parse_citations("Login is at [src/auth.py:1-4].")
    checks = verify_all(synthetic_repo, cites)
    assert checks[0].file_exists is True
    assert checks[0].line_range_valid is True
    assert checks[0].severity == Severity.OK


def test_verify_hallucinated_path(synthetic_repo):
    cites = parse_citations("It's at [src/nonexistent.py:1-4].")
    checks = verify_all(synthetic_repo, cites)
    assert checks[0].file_exists is False
    assert checks[0].severity == Severity.FAIL


def test_verify_out_of_range(synthetic_repo):
    cites = parse_citations("Found at [src/auth.py:999].")
    checks = verify_all(synthetic_repo, cites)
    assert checks[0].file_exists is True
    assert checks[0].line_range_valid is False
    assert checks[0].severity == Severity.FAIL


def test_verify_snippet_match(synthetic_repo):
    text = "It does `return None` [src/auth.py:1-4]."
    cites = parse_citations(text)
    checks = verify_all(synthetic_repo, cites)
    assert checks[0].snippet_matches is True
    assert checks[0].severity == Severity.OK


def test_verify_snippet_mismatch(synthetic_repo):
    text = "It does `raise SystemExit` [src/auth.py:1-4]."
    cites = parse_citations(text)
    checks = verify_all(synthetic_repo, cites)
    assert checks[0].snippet_matches is False
    assert checks[0].severity == Severity.WARN
