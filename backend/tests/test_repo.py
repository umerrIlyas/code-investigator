"""Repo index, tool primitives, and path sandboxing."""

from __future__ import annotations

import pytest

from app.repo import Repo, RepoError, _normalize_github_url


def test_index_lists_real_files(synthetic_repo: Repo):
    assert "src/auth.py" in synthetic_repo.paths
    assert "src/server.py" in synthetic_repo.paths
    assert "README.md" in synthetic_repo.paths


def test_summary_detects_stack(synthetic_repo: Repo):
    s = synthetic_repo.summary
    assert s is not None
    assert "Python" in s.detected_stack


def test_list_dir(synthetic_repo: Repo):
    entries = synthetic_repo.list_dir("src")
    names = {e["name"] for e in entries}
    assert {"auth.py", "server.py"} <= names


def test_read_file_returns_numbered_lines(synthetic_repo: Repo):
    data = synthetic_repo.read_file("src/auth.py")
    assert "1  def login(user, pw):" in data["content"]
    assert data["total_lines"] >= 4


def test_read_file_range(synthetic_repo: Repo):
    data = synthetic_repo.read_file("src/auth.py", start=1, end=2)
    assert data["start"] == 1
    assert data["end"] == 2
    lines = data["content"].splitlines()
    assert len(lines) == 2


def test_grep_finds_definition(synthetic_repo: Repo):
    hits = synthetic_repo.grep(r"def login")
    assert any(h["path"] == "src/auth.py" for h in hits)


def test_grep_with_glob(synthetic_repo: Repo):
    hits = synthetic_repo.grep(r"def ", glob="*.py")
    assert hits  # at least one


def test_find_files(synthetic_repo: Repo):
    out = synthetic_repo.find_files("*.py")
    assert "src/auth.py" in out


def test_path_sandbox_blocks_escape(synthetic_repo: Repo):
    with pytest.raises(RepoError):
        synthetic_repo.read_file("../../etc/passwd")


def test_path_sandbox_blocks_absolute(synthetic_repo: Repo):
    with pytest.raises(RepoError):
        synthetic_repo.read_file("/etc/passwd")


def test_url_normalize_accepts_github():
    assert _normalize_github_url("https://github.com/owner/repo") == (
        "https://github.com/owner/repo.git"
    )
    assert _normalize_github_url("https://github.com/owner/repo.git") == (
        "https://github.com/owner/repo.git"
    )
    assert _normalize_github_url("https://github.com/o/r/tree/main/x") == (
        "https://github.com/o/r.git"
    )


def test_url_normalize_rejects_non_github():
    with pytest.raises(RepoError):
        _normalize_github_url("https://gitlab.com/owner/repo")


def test_url_normalize_rejects_ssh():
    with pytest.raises(RepoError):
        _normalize_github_url("git@github.com:owner/repo.git")
