"""Test fixtures: a tiny synthetic repo so we don't hit the network."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.repo import Repo


@pytest.fixture
def synthetic_repo(tmp_path: Path) -> Repo:
    root = tmp_path / "tinyrepo"
    root.mkdir()
    (root / "README.md").write_text("# tinyrepo\n\nA fixture repo for tests.\n")
    (root / "src").mkdir()
    (root / "src" / "auth.py").write_text(
        "def login(user, pw):\n"
        "    if not user or not pw:\n"
        "        return None\n"
        "    return {'user': user, 'token': 'abc'}\n"
        "\n"
        "def logout(token):\n"
        "    return True\n"
    )
    (root / "src" / "server.py").write_text(
        "from .auth import login, logout\n"
        "\n"
        "def handle(req):\n"
        "    if req.method == 'POST':\n"
        "        return login(req.user, req.pw)\n"
        "    return None\n"
    )
    (root / "pyproject.toml").write_text("[project]\nname='tinyrepo'\n")
    # Use git init so it's a real repo-shape (not strictly needed but cleaner).
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)

    repo = Repo(root=root)
    repo._reindex()
    repo.summary = repo._build_summary(name="dev/tinyrepo")
    yield repo
    shutil.rmtree(root, ignore_errors=True)
