from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

from .base import INT, STR, Tool, ToolContext, ToolResult, schema


class KnowledgeBase:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fts = True
        self._init()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _init(self) -> None:
        with self._connect() as db:
            try:
                db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(title, body, source UNINDEXED, added UNINDEXED)"
                )
            except sqlite3.OperationalError:
                self._fts = False
                db.execute("CREATE TABLE IF NOT EXISTS docs (title TEXT, body TEXT, source TEXT, added TEXT)")

    def add(self, title: str, body: str, source: str = "") -> None:
        with self._connect() as db:
            if source:
                existing = db.execute(
                    "SELECT count(*) FROM docs WHERE source = ? AND title = ?", (source, title)
                ).fetchone()[0]
                if existing:
                    return
            db.execute(
                "INSERT INTO docs (title, body, source, added) VALUES (?, ?, ?, ?)",
                (title, body, source, str(int(time.time()))),
            )

    def count(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT count(*) FROM docs").fetchone()[0])

    def reset(self) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM docs")

    def search(self, query: str, limit: int = 5) -> list[dict]:
        words = re.findall(r"[\w\u0600-\u06FF]+", query)[:8]
        terms = " ".join(words)
        if not terms:
            return []
        with self._connect() as db:
            if self._fts:
                try:
                    rows = db.execute(
                        "SELECT title, source, snippet(docs, 1, '[', ']', ' ... ', 24) AS snippet "
                        "FROM docs WHERE docs MATCH ? ORDER BY rank LIMIT ?",
                        (terms, int(limit)),
                    ).fetchall()
                    if rows:
                        return [dict(row) for row in rows]
                except sqlite3.OperationalError:
                    pass
            like = f"%{words[0]}%"
            rows = db.execute(
                "SELECT title, source, substr(body, 1, 400) AS snippet FROM docs WHERE body LIKE ? LIMIT ?",
                (like, int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def index_dir(self, directory: Path, pattern: str = "**/*.md") -> int:
        directory = Path(directory)
        if not directory.is_dir():
            return 0
        added = 0
        for file in sorted(directory.glob(pattern)):
            try:
                text = file.read_text(encoding="utf-8")
            except OSError:
                continue
            for index, chunk in enumerate(_chunks(text, 1800)):
                self.add(title=f"{file.stem} #{index + 1}", body=chunk, source=str(file))
                added += 1
        return added


def _chunks(text: str, size: int) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, current = [], ""
    for paragraph in paragraphs:
        if len(current) + len(paragraph) > size and current:
            chunks.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}".strip()
    if current:
        chunks.append(current)
    return chunks


async def kb_search(ctx: ToolContext, query: str, limit: int = 5) -> ToolResult:
    if ctx.kb is None:
        return ToolResult(ok=False, output="knowledge base is not configured")
    hits = ctx.kb.search(query, int(limit))
    if not hits:
        return ToolResult(ok=True, output=f"no passages matched '{query}' (index holds {ctx.kb.count()} chunks)")
    blocks = [f"[{hit['title']}]\n{hit['snippet']}\n(source: {hit['source']})" for hit in hits]
    return ToolResult(ok=True, output="\n\n---\n\n".join(blocks), meta={"count": len(hits)})


async def kb_add(ctx: ToolContext, title: str, text: str) -> ToolResult:
    if ctx.kb is None:
        return ToolResult(ok=False, output="knowledge base is not configured")
    ctx.kb.add(title=title, body=text, source="agent")
    return ToolResult(ok=True, output=f"added '{title}' to the knowledge base ({ctx.kb.count()} chunks now)")


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="kb_search",
            description=(
                "Search the local knowledge base (indexed markdown in knowledge/) and get back the matching "
                "passages. Use it before asking for information that might already be on disk."
            ),
            parameters=schema(
                {
                    "query": {**STR, "description": "Keywords to search for."},
                    "limit": {**INT, "description": "Passages to return, default 5."},
                },
                ["query"],
            ),
            handler=kb_search,
            tags=("knowledge", "read"),
            readonly=True,
        ),
        Tool(
            name="kb_add",
            description="Save a durable fact to the knowledge base so later runs can find it.",
            parameters=schema(
                {
                    "title": {**STR, "description": "Short title."},
                    "text": {**STR, "description": "The content to store."},
                },
                ["title", "text"],
            ),
            handler=kb_add,
            tags=("knowledge",),
        ),
    ]
