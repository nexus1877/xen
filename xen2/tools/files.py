"""File tools: read, write, edit, patch, glob, grep.

Every path is resolved inside the workspace. Writes record the before-image so
the run report can show a real diff, not a claim.
"""

from __future__ import annotations

import re
from pathlib import Path

from .base import BOOL, INT, STR, Tool, ToolContext, ToolError, ToolResult, schema

SKIP_DIRS = {".git", ".xen", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache"}
MAX_READ_BYTES = 400_000


def _read_text(path: Path) -> str:
    if not path.exists():
        raise ToolError(f"no such file: {path}")
    if path.is_dir():
        raise ToolError(f"is a directory: {path}")
    data = path.read_bytes()
    if b"\x00" in data[:4096]:
        raise ToolError(f"binary file, not shown: {path}")
    return data.decode("utf-8", "replace")


async def read_file(ctx: ToolContext, path: str, offset: int = 1, limit: int = 400) -> ToolResult:
    target = ctx.resolve(path)
    text = _read_text(target)
    lines = text.splitlines()
    start = max(0, int(offset) - 1)
    chunk = lines[start : start + max(1, int(limit))]
    numbered = "\n".join(f"{start + i + 1:>5}  {line}" for i, line in enumerate(chunk))
    footer = f"\n... {len(lines)} lines total" if start + len(chunk) < len(lines) else ""
    return ToolResult(ok=True, output=numbered + footer, meta={"path": ctx.rel(target), "lines": len(lines)})


async def write_file(ctx: ToolContext, path: str, content: str) -> ToolResult:
    target = ctx.resolve(path)
    before = None
    if target.exists() and target.is_file():
        try:
            before = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            before = None
    ctx.run.snapshot(ctx.rel(target), before)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    ctx.run.record_file(ctx.rel(target), content)
    return ToolResult(
        ok=True,
        output=f"wrote {len(content)} bytes to {ctx.rel(target)}",
        meta={"path": ctx.rel(target), "bytes": len(content)},
    )


async def edit_file(ctx: ToolContext, path: str, old_text: str, new_text: str, replace_all: bool = False) -> ToolResult:
    target = ctx.resolve(path)
    text = _read_text(target)
    if old_text not in text:
        raise ToolError(
            "old_text not found in file. Read the file again and copy the exact text, including indentation."
        )
    occurrences = text.count(old_text)
    if occurrences > 1 and not replace_all:
        raise ToolError(f"old_text appears {occurrences} times; pass replace_all=true or include more context")
    ctx.run.snapshot(ctx.rel(target), text)
    updated = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    ctx.run.record_file(ctx.rel(target), updated)
    return ToolResult(ok=True, output=f"edited {ctx.rel(target)} ({occurrences} match(es) found)")


def _apply_hunks(original: list[str], patch: str) -> list[str]:
    lines = patch.splitlines()
    result = list(original)
    index = 0
    hunks = 0
    while index < len(lines):
        line = lines[index]
        if not line.startswith("@@"):
            index += 1
            continue
        header = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if not header:
            raise ToolError(f"bad hunk header: {line}")
        start = max(0, int(header.group(1)) - 1)
        index += 1
        old_block: list[str] = []
        new_block: list[str] = []
        while index < len(lines) and not lines[index].startswith("@@"):
            entry = lines[index]
            if entry.startswith("---") or entry.startswith("+++"):
                index += 1
                continue
            marker, body = (entry[:1], entry[1:]) if entry else (" ", "")
            if marker == " ":
                old_block.append(body)
                new_block.append(body)
            elif marker == "-":
                old_block.append(body)
            elif marker == "+":
                new_block.append(body)
            elif marker == "\\":
                pass
            else:
                break
            index += 1
        hunks += 1
        if not old_block:
            result[start:start] = new_block
            continue
        found = None
        for candidate in range(max(0, start - 20), min(len(result), start + 20) + 1):
            if result[candidate : candidate + len(old_block)] == old_block:
                found = candidate
                break
        if found is None:
            found = _find_block(result, old_block)
        if found is None:
            raise ToolError(f"hunk could not be located (old block starts: {old_block[0][:60]!r})")
        result[found : found + len(old_block)] = new_block
    if hunks == 0:
        raise ToolError("patch contains no @@ hunks")
    return result


def _find_block(lines: list[str], block: list[str]) -> int | None:
    for index in range(len(lines) - len(block) + 1):
        if lines[index : index + len(block)] == block:
            return index
    return None


async def apply_patch(ctx: ToolContext, path: str, patch: str) -> ToolResult:
    target = ctx.resolve(path)
    text = _read_text(target)
    ctx.run.snapshot(ctx.rel(target), text)
    updated = "\n".join(_apply_hunks(text.splitlines(), patch))
    if text.endswith("\n"):
        updated += "\n"
    target.write_text(updated, encoding="utf-8")
    ctx.run.record_file(ctx.rel(target), updated)
    return ToolResult(ok=True, output=f"patched {ctx.rel(target)}")


async def glob_files(ctx: ToolContext, pattern: str) -> ToolResult:
    matches = []
    for path in sorted(ctx.workspace.glob(pattern)):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            matches.append(ctx.rel(path))
        if len(matches) >= 400:
            break
    return ToolResult(ok=True, output="\n".join(matches) or "(no matches)", meta={"count": len(matches)})


async def grep_files(ctx: ToolContext, pattern: str, include: str = "**/*", max_results: int = 60) -> ToolResult:
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        raise ToolError(f"bad regex: {exc}") from exc
    hits: list[str] = []
    for path in sorted(ctx.workspace.glob(include)):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.stat().st_size > MAX_READ_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                hits.append(f"{ctx.rel(path)}:{number}: {line.strip()[:200]}")
                if len(hits) >= max_results:
                    return ToolResult(ok=True, output="\n".join(hits), meta={"count": len(hits), "truncated": True})
    return ToolResult(ok=True, output="\n".join(hits) or "(no matches)", meta={"count": len(hits)})


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="read_file",
            description="Read a text file with line numbers. Use offset/limit for long files.",
            parameters=schema(
                {
                    "path": {**STR, "description": "Path relative to the workspace root."},
                    "offset": {**INT, "description": "First line to read (1-based)."},
                    "limit": {**INT, "description": "How many lines to return (default 400)."},
                },
                ["path"],
            ),
            handler=read_file,
            tags=("fs",),
        ),
        Tool(
            name="write_file",
            description="Create or overwrite a text file. Parent directories are created. The run report diffs every write.",
            parameters=schema(
                {"path": {**STR, "description": "Path relative to the workspace root."}, "content": {**STR, "description": "Full file content."}},
                ["path", "content"],
            ),
            handler=write_file,
            tags=("fs",),
        ),
        Tool(
            name="edit_file",
            description=(
                "Replace an exact block of text in a file. old_text must match the file byte for byte, including "
                "indentation. Read the file first. If old_text appears more than once, pass replace_all or add context."
            ),
            parameters=schema(
                {
                    "path": {**STR, "description": "Path relative to the workspace root."},
                    "old_text": {**STR, "description": "Exact existing text to replace."},
                    "new_text": {**STR, "description": "Replacement text."},
                    "replace_all": {**BOOL, "description": "Replace every occurrence instead of exactly one."},
                },
                ["path", "old_text", "new_text"],
            ),
            handler=edit_file,
            tags=("fs",),
        ),
        Tool(
            name="apply_patch",
            description="Apply a unified diff to one file. Hunk headers must look like `@@ -1,3 +1,3 @@`.",
            parameters=schema(
                {"path": {**STR, "description": "File the patch applies to."}, "patch": {**STR, "description": "Unified diff text."}},
                ["path", "patch"],
            ),
            handler=apply_patch,
            tags=("fs",),
        ),
        Tool(
            name="glob_files",
            description="List files matching a glob pattern, e.g. `**/*.py` or `src/*.md`.",
            parameters=schema({"pattern": {**STR, "description": "Glob pattern relative to the workspace root."}}, ["pattern"]),
            handler=glob_files,
            tags=("fs",),
        ),
        Tool(
            name="grep_files",
            description="Search file contents with a Python regular expression. Returns path:line: text.",
            parameters=schema(
                {
                    "pattern": {**STR, "description": "Regular expression."},
                    "include": {**STR, "description": "Glob limiting the search, default `**/*`."},
                    "max_results": {**INT, "description": "Stop after this many hits (default 60)."},
                },
                ["pattern"],
            ),
            handler=grep_files,
            tags=("fs",),
        ),
    ]
