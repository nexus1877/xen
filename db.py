import os
import threading
import time

import psycopg
from psycopg.rows import dict_row

DSN_ENV = ("DATABASE_URL", "SUPABASE_DB_URL", "POSTGRES_URL")
TEXT_PREF = ("content", "text", "chunk", "body", "passage", "chunk_text", "document")
URL_PREF = ("url", "source_url", "link", "source")
TITLE_PREF = ("title", "name", "heading", "h1")

_lock = threading.Lock()
_schema_cache = None
_last_error = None


def dsn():
    for name in DSN_ENV:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def configured():
    return bool(dsn())


def _pick(columns, preferred, kinds):
    names = [c["column_name"] for c in columns if c["data_type"] in kinds]
    for want in preferred:
        if want in names:
            return want
    return names[0] if names else None


def _read_schema(conn):
    rows = conn.execute(
        "select table_name, column_name, data_type from information_schema.columns "
        "where table_schema = 'public' and table_name in ('chunks', 'documents')"
    ).fetchall()
    by_table = {}
    for row in rows:
        by_table.setdefault(row["table_name"], []).append(row)
    if "chunks" not in by_table:
        raise RuntimeError("the database has no public.chunks table")
    chunk_cols = by_table["chunks"]
    doc_cols = by_table.get("documents", [])
    text_types = ("text", "character varying", "character")
    info = {
        "text": _pick(chunk_cols, TEXT_PREF, text_types),
        "tsv": next((c["column_name"] for c in chunk_cols if c["data_type"] == "tsvector"), None),
        "chunk_id": next((c["column_name"] for c in chunk_cols if c["column_name"] in ("id", "chunk_id")), None),
        "fk": next((c["column_name"] for c in chunk_cols if "document" in c["column_name"] or c["column_name"] in ("doc_id", "source_id")), None),
        "url": _pick(doc_cols, URL_PREF, text_types) if doc_cols else None,
        "title": _pick(doc_cols, TITLE_PREF, text_types) if doc_cols else None,
        "doc_id": next((c["column_name"] for c in doc_cols if c["column_name"] == "id"), None) if doc_cols else None,
        "has_docs": bool(doc_cols),
    }
    if not info["text"]:
        raise RuntimeError("public.chunks has no text column I can search")
    if info["has_docs"] and not (info["fk"] and info["doc_id"]):
        info["has_docs"] = False
    return info


def schema():
    global _schema_cache
    with _lock:
        if _schema_cache is not None:
            return _schema_cache
        with psycopg.connect(dsn(), connect_timeout=10, row_factory=dict_row) as conn:
            _schema_cache = _read_schema(conn)
            return _schema_cache


def _select(info):
    url = "d." + info["url"] if info["has_docs"] and info["url"] else "null"
    title = "d." + info["title"] if info["has_docs"] and info["title"] else "null"
    join = ""
    if info["has_docs"]:
        join = " left join documents d on d." + info["doc_id"] + " = c." + info["fk"]
    return url, title, join


def _run(conn, info, where, params, limit, order):
    url, title, join = _select(info)
    sql = (
        "select " + url + " as url, " + title + " as title, "
        "left(c." + info["text"] + ", 900) as content, " + order + " as rank "
        "from chunks c" + join + " where " + where + " order by rank desc limit %(limit)s"
    )
    params = dict(params, limit=int(limit))
    return conn.execute(sql, params).fetchall()


def _clean(rows):
    out = []
    for row in rows:
        out.append({
            "url": row.get("url") or "",
            "title": (row.get("title") or "").strip() or (row.get("url") or "untitled"),
            "content": (row.get("content") or "").strip(),
            "rank": float(row.get("rank") or 0.0),
        })
    return out


def search(query, limit=4):
    global _last_error
    if not configured():
        return {"ok": False, "error": "The knowledge base is not connected on this server. Set DATABASE_URL to the Supabase pooler connection string.", "results": []}
    started = time.time()
    try:
        info = schema()
        with psycopg.connect(dsn(), connect_timeout=10, row_factory=dict_row) as conn:
            conn.execute("set statement_timeout = '8s'")
            mode = "full text"
            rows = []
            if info["tsv"]:
                rows = _run(conn, info, "c." + info["tsv"] + " @@ websearch_to_tsquery('english', %(q)s)",
                            {"q": query}, limit, "ts_rank_cd(c." + info["tsv"] + ", websearch_to_tsquery('english', %(q)s))")
            if not rows:
                expr = "to_tsvector('english', coalesce(c." + info["text"] + ", ''))"
                rows = _run(conn, info, expr + " @@ websearch_to_tsquery('english', %(q)s)",
                            {"q": query}, limit, "ts_rank_cd(" + expr + ", websearch_to_tsquery('english', %(q)s))")
            if not rows:
                mode = "substring"
                words = [w for w in "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in query).split() if len(w) > 2]
                needle = "%" + (max(words, key=len) if words else query.strip()) + "%"
                rows = _run(conn, info, "c." + info["text"] + " ilike %(q)s", {"q": needle}, limit, "length(c." + info["text"] + ")")
            results = _clean(rows)
        _last_error = None
        return {"ok": True, "mode": mode, "took_ms": int((time.time() - started) * 1000), "results": results, "schema": info}
    except Exception as exc:
        _last_error = str(exc).splitlines()[0][:300]
        return {"ok": False, "error": _last_error, "results": []}


def status():
    if not configured():
        return {"configured": False, "error": "DATABASE_URL is not set"}
    try:
        info = schema()
        with psycopg.connect(dsn(), connect_timeout=8, row_factory=dict_row) as conn:
            chunks = conn.execute("select count(*) as n from chunks").fetchone()["n"]
            docs = conn.execute("select count(*) as n from documents").fetchone()["n"] if info["has_docs"] else None
        return {"configured": True, "chunks": chunks, "documents": docs, "schema": info}
    except Exception as exc:
        return {"configured": True, "error": str(exc).splitlines()[0][:300]}
