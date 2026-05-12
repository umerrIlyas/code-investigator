"""Claude tool schemas + handlers. Shared by the investigator and the critic.

Both agents see the same read-only repo surface. The schemas here are exactly
what we pass in the `tools=[...]` argument; the dispatcher turns a tool_use
block from the API into a tool_result block.
"""

from __future__ import annotations

import json
from typing import Any

from .models import RepoSummary
from .repo import Repo, RepoError


def tool_schemas(cached: bool = True) -> list[dict[str, Any]]:
    """The static tool list. Stable across calls so it caches well.

    When `cached=True` (default), a `cache_control: ephemeral` marker is
    attached to the LAST tool. That creates a cache breakpoint covering
    [system + tools], so every loop iteration after the first within a
    5-minute window reads the prefix from cache instead of re-tokenizing
    several KB of tool schemas. This is the single biggest ITPM saver.
    """
    schemas = _SCHEMAS()
    if cached and schemas:
        schemas[-1] = {**schemas[-1], "cache_control": {"type": "ephemeral"}}
    return schemas


def _SCHEMAS() -> list[dict[str, Any]]:
    return [
        {
            "name": "repo_overview",
            "description": (
                "Return a high-level summary of the repository: detected stack, "
                "top-level directories, language breakdown, and a short README "
                "excerpt. Call this first on any new investigation."
            ),
            "input_schema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "list_dir",
            "description": (
                "List the contents of a directory inside the repo. Use this to "
                "explore the file tree."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Repo-relative directory (default '.').",
                        "default": ".",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "read_file",
            "description": (
                "Read a file (or a line range of it) with 1-indexed line "
                "numbers. Returns at most 400 lines per call. Use exact line "
                "numbers from this output when citing."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repo-relative file path."},
                    "start": {
                        "type": "integer",
                        "description": "First line to return (1-indexed). Default 1.",
                        "minimum": 1,
                    },
                    "end": {
                        "type": "integer",
                        "description": "Last line to return (inclusive). Default = end of file.",
                        "minimum": 1,
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
        {
            "name": "grep",
            "description": (
                "Regex search across the repo. Returns up to 80 hits as "
                "{path, line, text} rows. Use this to locate definitions, "
                "references, configuration keys, or call sites."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Python regex."},
                    "path": {
                        "type": "string",
                        "description": "Limit to this subdirectory (default '.').",
                        "default": ".",
                    },
                    "glob": {
                        "type": "string",
                        "description": "Optional glob filter, e.g. '*.py' or 'src/**/*.ts'.",
                    },
                },
                "required": ["pattern"],
                "additionalProperties": False,
            },
        },
        {
            "name": "find_files",
            "description": (
                "Find files whose path matches a glob or contains a substring. "
                "Returns up to 100 paths."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Glob (e.g. '**/*.py') or substring.",
                    },
                },
                "required": ["pattern"],
                "additionalProperties": False,
            },
        },
    ]


def dispatch(repo: Repo, name: str, args: dict[str, Any]) -> str:
    """Run a tool and return its result as a JSON string (or plain text).

    Returning a string keeps tool_result content uniform regardless of tool.
    """
    try:
        if name == "repo_overview":
            return _overview(repo.summary)
        if name == "list_dir":
            entries = repo.list_dir(args.get("path", "."))
            return json.dumps(entries, indent=2)
        if name == "read_file":
            data = repo.read_file(
                args["path"],
                start=int(args.get("start", 1) or 1),
                end=(int(args["end"]) if args.get("end") is not None else None),
            )
            return (
                f"path: {data['path']}  (lines {data['start']}-{data['end']} "
                f"of {data['total_lines']}{'; truncated' if data['truncated'] else ''})\n"
                f"{data['content']}"
            )
        if name == "grep":
            hits = repo.grep(
                args["pattern"],
                path=args.get("path", "."),
                glob=args.get("glob"),
            )
            if not hits:
                return "no matches"
            return "\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits)
        if name == "find_files":
            files = repo.find_files(args["pattern"])
            return "\n".join(files) if files else "no matches"
    except RepoError as e:
        return f"ERROR: {e}"
    except KeyError as e:
        return f"ERROR: missing argument {e}"
    except Exception as e:  # noqa: BLE001 — last-resort tool guard
        return f"ERROR: {type(e).__name__}: {e}"

    return f"ERROR: unknown tool {name!r}"


def _overview(summary: RepoSummary | None) -> str:
    if summary is None:
        return "ERROR: no summary built"
    parts = [
        f"repo: {summary.name}",
        f"total files (indexed): {summary.total_files}",
        f"top-level: {', '.join(summary.top_level)}",
    ]
    if summary.detected_stack:
        parts.append(f"detected stack: {', '.join(summary.detected_stack)}")
    if summary.languages:
        langs = ", ".join(f"{k}={v}" for k, v in summary.languages.items())
        parts.append(f"languages: {langs}")
    if summary.readme_excerpt:
        parts.append("README (first 2KB):\n" + summary.readme_excerpt)
    return "\n".join(parts)
