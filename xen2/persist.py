from __future__ import annotations

import json
import logging
import os
from typing import Any

import httpx

log = logging.getLogger(__name__)

API_BASE = "https://api.cloudflare.com/client/v4"

SCHEMA = """CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    task TEXT,
    mode TEXT,
    models TEXT,
    status TEXT,
    duration REAL,
    turns INTEGER,
    tokens_in INTEGER,
    tokens_out INTEGER,
    degraded INTEGER,
    open_issues INTEGER,
    record TEXT NOT NULL
)"""

INSERT_SQL = (
    "INSERT INTO {table} (id, created_at, task, mode, models, status, duration, turns,"
    " tokens_in, tokens_out, degraded, open_issues, record)"
    " VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)"
    " ON CONFLICT(id) DO UPDATE SET"
    " status = excluded.status,"
    " duration = excluded.duration,"
    " turns = excluded.turns,"
    " tokens_in = excluded.tokens_in,"
    " tokens_out = excluded.tokens_out,"
    " degraded = excluded.degraded,"
    " open_issues = excluded.open_issues,"
    " record = excluded.record"
)


def settings_from_env() -> dict[str, str]:
    table = (os.environ.get("XEN_D1_TABLE") or "runs").strip() or "runs"
    if not table.replace("_", "").isalnum():
        table = "runs"
    return {
        "account_id": (os.environ.get("XEN_D1_ACCOUNT_ID") or "").strip(),
        "database_id": (os.environ.get("XEN_D1_DATABASE_ID") or "").strip(),
        "token": (os.environ.get("XEN_D1_TOKEN") or "").strip(),
        "table": table,
    }


def enabled() -> bool:
    config = settings_from_env()
    return bool(config["account_id"] and config["database_id"] and config["token"])


def row_for(record: dict[str, Any]) -> list[Any]:
    usage = record.get("usage") or {}
    return [
        str(record.get("id") or ""),
        str(record.get("started_at") or record.get("created_at") or ""),
        str(record.get("task") or "")[:8000],
        str(record.get("mode") or ""),
        json.dumps(record.get("models") or {}, ensure_ascii=False),
        str(record.get("status") or ""),
        float(record.get("duration") or 0.0),
        int(len(record.get("steps") or [])),
        int(usage.get("prompt_tokens") or 0),
        int(usage.get("completion_tokens") or 0),
        1 if record.get("degraded") else 0,
        int(len(record.get("open_issues") or [])),
        json.dumps(record, ensure_ascii=False),
    ]


def _endpoint(config: dict[str, str]) -> str:
    return f"{API_BASE}/accounts/{config['account_id']}/d1/database/{config['database_id']}/query"


def _headers(config: dict[str, str]) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {config['token']}",
        "Content-Type": "application/json",
    }


async def _query(sql: str, params: list[Any], *, timeout: float = 20.0) -> dict[str, Any]:
    config = settings_from_env()
    if not enabled():
        return {"ok": False, "skipped": "XEN_D1_ACCOUNT_ID, XEN_D1_DATABASE_ID or XEN_D1_TOKEN is not set"}
    body: dict[str, Any] = {"sql": sql}
    if params:
        body["params"] = params
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(_endpoint(config), headers=_headers(config), json=body)
    except httpx.HTTPError as exc:
        log.warning("D1 unreachable: %s", exc)
        return {"ok": False, "error": f"network: {exc}"}
    if response.status_code >= 400:
        log.warning("D1 rejected the query (%s): %s", response.status_code, response.text[:400])
        return {"ok": False, "status": response.status_code, "error": response.text[:400]}
    try:
        payload = response.json()
    except ValueError:
        return {"ok": True, "status": response.status_code}
    if payload.get("success") is False:
        log.warning("D1 reported a failure: %s", json.dumps(payload.get("errors") or [])[:400])
        return {"ok": False, "status": response.status_code, "error": payload.get("errors")}
    return {"ok": True, "status": response.status_code}


async def ensure_schema() -> dict[str, Any]:
    config = settings_from_env()
    sql = SCHEMA.replace("TABLE IF NOT EXISTS runs", f"TABLE IF NOT EXISTS {config['table']}")
    return await _query(sql, [])


async def push(record: dict[str, Any]) -> dict[str, Any]:
    config = settings_from_env()
    sql = INSERT_SQL.format(table=config["table"])
    result = await _query(sql, row_for(record))
    if result.get("ok"):
        log.info("run %s saved to D1", record.get("id"))
    return result
