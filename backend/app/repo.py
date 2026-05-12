"""Clone a public GitHub repo and provide indexed, sandboxed file access.

The index is intentionally simple: it's just the list of paths plus a quick
language breakdown and a precomputed summary. Search uses Python's stdlib (re
+ os.walk) — fast enough for cloned repos at this scope and removes the
ripgrep dependency.

Every path-taking method runs through `_resolve` which refuses any path that
escapes the cloned repo root. This is the security boundary for the tool
layer: investigator and critic both go through it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from .models import RepoSummary

# Files larger than this are skipped by search and read tools refuse them past
# the limit. Avoids loading minified bundles or vendored blobs into the model.
MAX_FILE_BYTES = 512 * 1024  # 512 KB
READ_MAX_LINES = 400

EXT_LANGUAGE = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".cpp": "C++",
    ".c": "C",
    ".h": "C/C++ header",
    ".kt": "Kotlin",
    ".swift": "Swift",
    ".scala": "Scala",
    ".sh": "Shell",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".json": "JSON",
    ".md": "Markdown",
    ".sql": "SQL",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
}

STACK_HINTS = [
    ("package.json", "Node.js"),
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "Yarn"),
    ("pyproject.toml", "Python"),
    ("requirements.txt", "Python"),
    ("Pipfile", "Python"),
    ("go.mod", "Go"),
    ("Cargo.toml", "Rust"),
    ("Gemfile", "Ruby"),
    ("pom.xml", "Maven"),
    ("build.gradle", "Gradle"),
    ("Dockerfile", "Docker"),
    ("docker-compose.yml", "Docker Compose"),
    ("next.config.js", "Next.js"),
    ("vite.config.ts", "Vite"),
    ("tailwind.config.ts", "Tailwind"),
    ("svelte.config.js", "Svelte"),
    ("nuxt.config.ts", "Nuxt"),
]

SKIP_DIR_NAMES = {
    ".git", "node_modules", "dist", "build", "out", ".next",
    "venv", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache",
    "target", ".gradle", ".idea", ".vscode", "coverage", ".turbo",
}


class RepoError(Exception):
    pass


@dataclass
class Repo:
    """A cloned, indexed repository. Path-sandboxed."""

    root: Path
    paths: list[str] = field(default_factory=list)  # repo-relative, posix
    summary: Optional[RepoSummary] = None

    # ---------- factories ----------

    @classmethod
    def clone(cls, repo_url: str, dest: Path) -> "Repo":
        """Shallow-clone a public GitHub URL into dest and build the index."""
        url = _normalize_github_url(repo_url)
        dest.mkdir(parents=True, exist_ok=True)
        # Clone into a subdir so we can include the repo name in paths printed back.
        try:
            subprocess.run(
                ["git", "clone", "--depth", "1", "--quiet", url, str(dest)],
                check=True,
                capture_output=True,
                timeout=120,
            )
        except subprocess.CalledProcessError as e:
            stderr = e.stderr.decode("utf-8", "replace") if e.stderr else ""
            raise RepoError(f"git clone failed: {stderr.strip() or e}") from e
        except subprocess.TimeoutExpired as e:
            raise RepoError("git clone timed out after 120s") from e

        repo = cls(root=dest)
        repo._reindex()
        repo.summary = repo._build_summary(name=_repo_name_from_url(url))
        return repo

    def cleanup(self) -> None:
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)

    # ---------- safe path access ----------

    def _resolve(self, rel: str) -> Path:
        """Resolve a repo-relative path. Refuse anything that escapes root."""
        if rel in ("", ".", "./"):
            return self.root
        p = (self.root / rel).resolve()
        try:
            p.relative_to(self.root.resolve())
        except ValueError:
            raise RepoError(f"path escapes repo: {rel}")
        return p

    def exists(self, rel: str) -> bool:
        try:
            return self._resolve(rel).exists()
        except RepoError:
            return False

    # ---------- indexing ----------

    def _reindex(self) -> None:
        paths: list[str] = []
        root_resolved = self.root.resolve()
        for dirpath, dirnames, filenames in os.walk(self.root):
            # Prune skip dirs in-place so we don't descend.
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
            for name in filenames:
                full = Path(dirpath) / name
                try:
                    rel = full.resolve().relative_to(root_resolved)
                except ValueError:
                    continue
                paths.append(rel.as_posix())
        paths.sort()
        self.paths = paths

    def _build_summary(self, *, name: str) -> RepoSummary:
        # Languages
        lang_counts: Counter[str] = Counter()
        for p in self.paths:
            ext = Path(p).suffix.lower()
            lang = EXT_LANGUAGE.get(ext)
            if lang:
                lang_counts[lang] += 1

        # Stack
        stack_seen: set[str] = set()
        path_set = set(self.paths)
        for filename, label in STACK_HINTS:
            if any(p == filename or p.endswith("/" + filename) for p in path_set):
                stack_seen.add(label)

        # Top level
        top: set[str] = set()
        for p in self.paths:
            top.add(p.split("/", 1)[0])

        # README excerpt
        readme_excerpt = None
        for cand in ("README.md", "README.rst", "README", "readme.md"):
            if cand in path_set:
                try:
                    text = (self.root / cand).read_text(encoding="utf-8", errors="replace")
                    readme_excerpt = text[:2000]
                    break
                except OSError:
                    continue

        return RepoSummary(
            name=name,
            total_files=len(self.paths),
            languages=dict(lang_counts.most_common(8)),
            readme_excerpt=readme_excerpt,
            top_level=sorted(top)[:30],
            detected_stack=sorted(stack_seen),
        )

    # ---------- tool primitives ----------

    def list_dir(self, rel: str = ".") -> list[dict]:
        target = self._resolve(rel)
        if not target.exists():
            raise RepoError(f"not found: {rel}")
        if not target.is_dir():
            raise RepoError(f"not a directory: {rel}")
        entries = []
        for child in sorted(target.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
            if child.name in SKIP_DIR_NAMES:
                continue
            kind = "dir" if child.is_dir() else "file"
            size = None
            if child.is_file():
                try:
                    size = child.stat().st_size
                except OSError:
                    size = None
            entries.append({"name": child.name, "kind": kind, "size": size})
        return entries

    def read_file(
        self,
        rel: str,
        start: int = 1,
        end: Optional[int] = None,
    ) -> dict:
        """Read a file with line numbers. Caps at READ_MAX_LINES."""
        target = self._resolve(rel)
        if not target.exists():
            raise RepoError(f"not found: {rel}")
        if not target.is_file():
            raise RepoError(f"not a file: {rel}")
        try:
            size = target.stat().st_size
        except OSError as e:
            raise RepoError(f"stat failed: {e}") from e
        if size > MAX_FILE_BYTES:
            raise RepoError(
                f"file too large ({size} bytes > {MAX_FILE_BYTES}); refusing to read"
            )

        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise RepoError(f"read failed: {e}") from e

        lines = text.splitlines()
        total = len(lines)
        if start < 1:
            start = 1
        if end is None or end > total:
            end = total
        if end < start:
            end = start

        # Cap range
        if end - start + 1 > READ_MAX_LINES:
            end = start + READ_MAX_LINES - 1

        chunk = lines[start - 1 : end]
        numbered = "\n".join(f"{i + start:>5}  {line}" for i, line in enumerate(chunk))
        return {
            "path": rel,
            "start": start,
            "end": end,
            "total_lines": total,
            "content": numbered,
            "truncated": end < total,
        }

    def grep(
        self,
        pattern: str,
        path: str = ".",
        glob: Optional[str] = None,
        max_results: int = 80,
    ) -> list[dict]:
        try:
            regex = re.compile(pattern)
        except re.error as e:
            raise RepoError(f"invalid regex: {e}") from e

        base = self._resolve(path)
        if base.is_file():
            files = [base]
        else:
            files = []
            for p in self.paths:
                full = self.root / p
                # within base?
                try:
                    full.resolve().relative_to(base.resolve())
                except ValueError:
                    continue
                if glob and not fnmatch(p, glob):
                    continue
                files.append(full)

        results: list[dict] = []
        for full in files:
            try:
                if full.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            try:
                with full.open("r", encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, start=1):
                        if regex.search(line):
                            rel = full.resolve().relative_to(self.root.resolve()).as_posix()
                            results.append(
                                {
                                    "path": rel,
                                    "line": i,
                                    "text": line.rstrip("\n")[:400],
                                }
                            )
                            if len(results) >= max_results:
                                return results
            except OSError:
                continue
        return results

    def find_files(self, pattern: str, max_results: int = 100) -> list[str]:
        out = [p for p in self.paths if fnmatch(p, pattern) or pattern in p]
        return out[:max_results]


# ---------- helpers ----------

def _normalize_github_url(url: str) -> str:
    """Accept https://github.com/owner/repo[.git][/...]. Reject anything else.

    We intentionally limit to public github.com — keeps the attack surface
    small and avoids accidentally cloning private/SSH targets.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise RepoError(f"only http(s) URLs allowed, got: {url}")
    host = (parsed.hostname or "").lower()
    if host != "github.com":
        raise RepoError(f"only github.com URLs supported, got host: {host!r}")
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise RepoError(f"URL doesn't look like owner/repo: {url}")
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not re.match(r"^[\w.-]+$", owner) or not re.match(r"^[\w.-]+$", repo):
        raise RepoError("invalid owner/repo characters")
    return f"https://github.com/{owner}/{repo}.git"


def _repo_name_from_url(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1].removesuffix('.git')}"
    return url


def make_session_workdir() -> Path:
    """Create a unique temp dir for a session's clone."""
    base = Path(tempfile.gettempdir()) / "cbi"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="repo_", dir=base))
