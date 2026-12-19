"""FastAPI app: the shell, the streaming run, the run library and the report pages."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from . import __version__
from .agent import Agent
from .config import PROJECT_ROOT, Settings, load_settings
from .providers import build_provider
from .providers.base import Message
from .report import render_html, render_markdown
from .skills import SkillRegistry
from .team import TeamAgent
from .tools import build_registry
from .tools.kb import KnowledgeBase

settings: Settings = load_settings()
skills = SkillRegistry([*settings.extra_skill_dirs, settings.skills_dir])
registry = build_registry()
provider = build_provider(settings)
knowledge_dir = Path(settings.data_dir) / "knowledge"
if not knowledge_dir.exists():
    knowledge_dir = PROJECT_ROOT / "knowledge"
kb = KnowledgeBase(settings.data_dir / "kb.sqlite")
if kb.count() == 0:
    kb.index_dir(knowledge_dir)

app = FastAPI(title="Xen 2.0", version=__version__)
STATIC = PROJECT_ROOT / "static"
RUNS_DIR = settings.data_dir / "runs"

_sessions: dict[str, list[Message]] = {}
_run_lock = asyncio.Lock()

MULTI_CAPABLE = {"cloudflare", "stub"}


class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"
    mode: str = ""


class ResetRequest(BaseModel):
    session_id: str = "default"


def _check_token(request: Request) -> None:
    if not settings.auth_token:
        return
    supplied = request.headers.get("x-xen-token") or request.query_params.get("token")
    if supplied != settings.auth_token:
        raise HTTPException(status_code=401, detail="invalid or missing token")


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def resolve_mode(requested: str) -> tuple[str, str]:
    """Decide the mode for one request, and say so when it is downgraded."""
    want = (requested or settings.mode or "multi").lower()
    if want == "multi":
        if settings.resolved_provider() in MULTI_CAPABLE:
            return "multi", ""
        return "single", "Multi-model needs Workers AI; this run used a single model."
    return "single", ""


def make_runner(mode: str):
    """One runner per request: a team holds per-run model state."""
    if mode == "multi":
        return TeamAgent(
            settings,
            registry,
            skills,
            planner=build_provider(settings, role="planner"),
            executor=build_provider(settings, role="executor"),
            critic=build_provider(settings, role="critic"),
            verifier=build_provider(settings, role="verifier"),
            kb=kb,
        )
    return Agent(build_provider(settings, role="executor"), registry, skills, settings, kb=kb)


# -- shell -----------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    page = STATIC / "index.html"
    if not page.exists():
        return HTMLResponse("<h1>Xen</h1><p>static/index.html is missing.</p>", status_code=500)
    return HTMLResponse(page.read_text(encoding="utf-8"))


@app.get("/manifest.webmanifest")
async def manifest() -> FileResponse:
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


@app.get("/icon-{size}.png")
async def icon(size: str) -> FileResponse:
    path = STATIC / f"icon-{size}.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="icon not found")
    return FileResponse(path, media_type="image/png")


@app.get("/apple-touch-icon.png")
async def apple_icon() -> FileResponse:
    return FileResponse(STATIC / "icon-192.png", media_type="image/png")


# -- api -------------------------------------------------------------------
@app.get("/api/health")
async def health() -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "version": __version__,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": provider.name,
            "model": provider.model,
            "mode": "multi" if settings.multi_model() else "single",
            "models": {
                "planner": settings.model_for("planner"),
                "executor": settings.model_for("executor"),
                "critic": settings.model_for("critic"),
                "verifier": settings.model_for("verifier"),
            },
            "skills": len(skills.names()),
            "tools": registry.names(),
            "kb_chunks": kb.count(),
            "config": settings.public(),
        }
    )


@app.get("/api/config")
async def config() -> JSONResponse:
    multi_ok = settings.resolved_provider() in MULTI_CAPABLE
    return JSONResponse(
        {
            "provider": settings.resolved_provider(),
            "default_mode": "multi" if settings.multi_model() else "single",
            "multi_available": multi_ok,
            "critic_rounds": settings.critic_rounds,
            "models": {
                "single": {"executor": settings.model_for("executor")},
                "multi": {
                    "planner": settings.model_for("planner"),
                    "executor": settings.model_for("executor"),
                    "critic": settings.model_for("critic"),
                },
            },
            "skills": [{"name": s.name, "description": s.description} for s in skills.all()],
            "tools": registry.names(),
            "auth_required": bool(settings.auth_token),
        }
    )


@app.get("/api/provider/check")
async def provider_check(request: Request) -> JSONResponse:
    """One tiny real call to the configured model. Costs a few tokens."""
    _check_token(request)
    probe = getattr(provider, "probe", None)
    if probe is None:
        return JSONResponse({"ok": provider.name == "stub", "provider": provider.name,
                             "note": "no live probe for this provider"})
    return JSONResponse({"provider": provider.name, **(await probe())})


@app.get("/api/skills")
async def list_skills() -> JSONResponse:
    return JSONResponse(
        {
            "count": len(skills.names()),
            "skills": [
                {
                    "name": skill.name,
                    "category": skill.category,
                    "description": skill.description,
                    "when_to_use": skill.when_to_use,
                    "chars": len(skill.body),
                }
                for skill in skills.all()
            ],
        }
    )


# -- runs ------------------------------------------------------------------
def _save_run(record, events: list[dict]) -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    markdown_text = render_markdown(record)
    (RUNS_DIR / f"{record.id}.md").write_text(markdown_text, encoding="utf-8")
    (RUNS_DIR / f"{record.id}.json").write_text(
        json.dumps(record.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (RUNS_DIR / f"{record.id}.events.json").write_text(
        json.dumps(events[-4000:], ensure_ascii=False), encoding="utf-8"
    )


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    _check_token(request)
    task_text = (payload.message or "").strip()
    if not task_text:
        raise HTTPException(status_code=400, detail="message is empty")

    mode, notice = resolve_mode(payload.mode)
    history = list(_sessions.get(payload.session_id, []))

    async def stream():
        queue: asyncio.Queue = asyncio.Queue()
        events: list[dict] = []

        async def emit(event: dict) -> None:
            events.append(event)
            await queue.put(event)

        async def run() -> None:
            async with _run_lock:
                try:
                    if notice:
                        await emit({"type": "notice", "text": notice})
                    await emit({"type": "mode", "mode": mode})
                    record = await make_runner(mode).run(
                        task_text, emit=emit, history=history, session_id=payload.session_id
                    )
                    _save_run(record, events)
                    conversation = _sessions.setdefault(payload.session_id, [])
                    conversation.append(Message("user", task_text))
                    conversation.append(Message("assistant", record.summary or record.final_text))
                    del conversation[:-12]
                except Exception as exc:  # noqa: BLE001 - surface it in the stream
                    await emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
                    await emit({"type": "done", "status": "error"})
                finally:
                    await queue.put(None)

        worker = asyncio.create_task(run())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield _sse(event)
                if event.get("type") == "done":
                    break
        finally:
            if not worker.done():
                worker.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.post("/api/reset")
async def reset(payload: ResetRequest, request: Request) -> JSONResponse:
    _check_token(request)
    _sessions.pop(payload.session_id, None)
    return JSONResponse({"ok": True, "session_id": payload.session_id})


def _run_index() -> list[dict]:
    items = []
    if RUNS_DIR.is_dir():
        for path in sorted(RUNS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.name.endswith(".events.json"):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            items.append(
                {
                    "id": data.get("id"),
                    "task": (data.get("task") or "").strip().splitlines()[0][:160],
                    "status": data.get("status"),
                    "started_at": data.get("started_at"),
                    "mode": data.get("mode", "single"),
                    "model": data.get("model", ""),
                    "duration": data.get("duration", 0),
                    "files": len(data.get("files") or []),
                    "commands": len(data.get("commands") or []),
                    "rounds": len([r for r in (data.get("rounds") or []) if r.get("index", 0) > 0]),
                    "degraded": data.get("degraded", False),
                }
            )
    return items


@app.get("/api/runs")
async def list_runs() -> JSONResponse:
    return JSONResponse({"runs": _run_index()})


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str) -> JSONResponse:
    path = RUNS_DIR / f"{run_id}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="run not found")
    data = json.loads(path.read_text(encoding="utf-8"))
    markdown_path = RUNS_DIR / f"{run_id}.md"
    markdown_text = markdown_path.read_text(encoding="utf-8") if markdown_path.exists() else ""
    return JSONResponse({"run": data, "markdown": markdown_text, "html": render_html(markdown_text)})


@app.get("/api/runs/{run_id}/events")
async def get_run_events(run_id: str) -> JSONResponse:
    path = RUNS_DIR / f"{run_id}.events.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="no transcript for this run")
    return JSONResponse({"events": json.loads(path.read_text(encoding="utf-8"))})


@app.get("/api/runs/{run_id}/markdown", response_class=PlainTextResponse)
async def get_run_markdown(run_id: str) -> PlainTextResponse:
    path = RUNS_DIR / f"{run_id}.md"
    if not path.exists():
        raise HTTPException(status_code=404, detail="run not found")
    return PlainTextResponse(path.read_text(encoding="utf-8"))


@app.get("/report/{run_id}", response_class=HTMLResponse)
async def report_page(run_id: str) -> HTMLResponse:
    path = RUNS_DIR / f"{run_id}.md"
    if not path.exists():
        return HTMLResponse("<h1>Report not found</h1>", status_code=404)
    body = render_html(path.read_text(encoding="utf-8"))
    return HTMLResponse(_report_shell(run_id, body))


def _report_shell(run_id: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#08090c">
<title>Xen report · {run_id}</title>
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<style>
  :root {{ color-scheme: dark; --line:#1b2130; --dim:#8b96a8; --text:#e8ecf3; }}
  * {{ box-sizing: border-box; }}
  html, body {{ max-width:100%; overflow-x:hidden; }}
  body {{ margin:0; background:#08090c; color:var(--text);
         font:16px/1.65 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
         -webkit-text-size-adjust:100%; }}
  .wrap {{ max-width:740px; margin:0 auto; padding:18px 18px 90px; }}
  .top {{ display:flex; justify-content:space-between; align-items:center; gap:10px;
          margin-bottom:22px; font-size:13px; color:var(--dim); }}
  .top a {{ color:#8ab4ff; text-decoration:none; }}
  h1 {{ font-size:24px; line-height:1.25; letter-spacing:-.4px; margin:0 0 6px; }}
  h1 + p {{ margin-top:6px; }}
  h2 {{ font-size:17px; letter-spacing:-.2px; margin:34px 0 12px; padding-bottom:8px;
        border-bottom:1px solid var(--line); }}
  h3 {{ font-size:14.5px; margin:22px 0 8px; color:#cfd8e6; }}
  p {{ margin:10px 0; }}
  strong {{ color:#fff; font-weight:650; }}
  a {{ color:#8ab4ff; }}
  code {{ background:#12161e; border:1px solid #1b2130; padding:1px 5px; border-radius:5px;
          font-size:12.8px; overflow-wrap:anywhere; }}
  pre {{ background:#0c1016; border:1px solid var(--line); border-radius:12px; padding:12px 14px;
         font-size:12.4px; line-height:1.55; white-space:pre-wrap; overflow-wrap:anywhere;
         max-width:100%; overflow-x:auto; }}
  pre code {{ background:none; border:none; padding:0; }}
  pre code .add {{ color:#7ee787; background:rgba(46,160,67,.10); display:block; }}
  pre code .del {{ color:#ff9d9d; background:rgba(248,81,73,.10); display:block; }}
  pre code .ctx {{ color:#94a3b8; display:block; }}
  pre code .hunk {{ color:#7aa2f7; display:block; }}
  blockquote {{ margin:14px 0; padding:10px 14px; border-left:3px solid #f0b429;
                background:#171206; color:#e8d9b0; border-radius:0 10px 10px 0; }}
  table {{ width:100%; border-collapse:collapse; font-size:13.5px; display:block;
           overflow-x:auto; max-width:100%; }}
  th, td {{ text-align:left; border-bottom:1px solid var(--line); padding:8px 10px; white-space:nowrap; }}
  th {{ color:var(--dim); font-weight:600; font-size:12px; text-transform:uppercase; letter-spacing:.5px; }}
  td:first-child {{ color:var(--dim); }}
  ul, ol {{ padding-left:20px; }}
  li {{ margin:5px 0; }}
  hr {{ border:none; border-top:1px solid var(--line); margin:26px 0; }}
  @media (max-width:520px) {{ .wrap {{ padding:14px 14px 80px; }} h1 {{ font-size:21px; }} }}
</style></head>
<body><div class="wrap">
<div class="top"><a href="/">← back to Xen</a><span>{run_id}</span></div>
{body}
</div></body></html>"""
