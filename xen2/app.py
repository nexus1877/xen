from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

from . import __version__
from . import persist
from .agent import Agent
from .budget import Budget
from .config import PROJECT_ROOT, Settings, load_settings
from .products import ProductRunner
from .products import catalog as product_catalog
from .products import get as get_product
from .providers import build_provider
from .providers.base import Message
from .providers.retry import failure_message
from .report import render_html, render_markdown
from .skills import SkillRegistry
from .team import TeamAgent
from .tools import build_registry
from .tools.kb import KnowledgeBase

log = logging.getLogger(__name__)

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
product_runner = ProductRunner(settings, skills, registry, kb)

app = FastAPI(title="Xen", version=__version__)
STATIC = PROJECT_ROOT / "static"
RUNS_DIR = settings.data_dir / "runs"
RUNS_DIR.mkdir(parents=True, exist_ok=True)

_sessions: dict[str, list[Message]] = {}
_runs: dict[str, "RunState"] = {}
_locks: dict[str, asyncio.Lock] = {}
_slots = asyncio.Semaphore(max(1, settings.max_concurrent_runs))

MULTI_CAPABLE = {"cloudflare", "gemini", "stub"}
SESSION_MESSAGES = 12


class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"
    mode: str = ""


class ProductRequest(BaseModel):
    request: str
    session_id: str = "default"


class ResetRequest(BaseModel):
    session_id: str = "default"


class RunState:
    def __init__(self, run_id: str, task: str, session_id: str, mode: str, product: str = ""):
        self.id = run_id
        self.task = task
        self.session_id = session_id
        self.mode = mode
        self.product = product
        self.deliverable: dict | None = None
        self.status = "running"
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.started_monotonic = time.monotonic()
        self.events: list[dict] = []
        self.seq = 0
        self.cancel = asyncio.Event()
        self.subscribers: list[asyncio.Queue] = []
        self.last_event_at = time.monotonic()
        self.last_save_at = 0.0
        self.record = None
        self.error = ""

    def stopping(self) -> bool:
        return self.cancel.is_set()

    def duration(self) -> float:
        return round(time.monotonic() - self.started_monotonic, 2)

    def publish(self, event: dict) -> None:
        self.seq += 1
        event = {**event, "seq": self.seq}
        self.events.append(event)
        self.last_event_at = time.monotonic()
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def summary(self) -> dict:
        return {
            "id": self.id,
            "task": self.task.splitlines()[0][:160] if self.task else "",
            "status": self.status,
            "started_at": self.started_at,
            "mode": self.mode,
            "model": provider.model,
            "duration": self.duration(),
            "files": len(self.record.changed_files()) if self.record else 0,
            "commands": len(self.record.commands) if self.record else 0,
            "rounds": len([r for r in (self.record.rounds or []) if r.get("index", 0) > 0]) if self.record else 0,
            "degraded": bool(self.record and self.record.degraded),
            "cancelled": bool(self.record and self.record.cancelled),
            "product": self.product,
            "live": True,
        }


def _check_token(request: Request) -> None:
    if not settings.auth_token:
        return
    supplied = request.headers.get("x-xen-token") or request.query_params.get("token")
    if supplied != settings.auth_token:
        raise HTTPException(status_code=401, detail="invalid or missing token")


def _sse(event: dict) -> str:
    seq = event.get("seq")
    head = f"id: {seq}\n" if isinstance(seq, int) else ""
    return f"{head}data: {json.dumps(event, ensure_ascii=False)}\n\n"


def resolve_mode(requested: str) -> tuple[str, str]:
    want = (requested or settings.mode or "multi").lower()
    if want == "multi":
        if settings.resolved_provider() in MULTI_CAPABLE:
            return "multi", ""
        return "single", "Multi-model needs a provider with native tool calls; this run used a single model."
    return "single", ""


def make_runner(mode: str, should_stop, budget: Budget):
    if mode == "multi":
        return TeamAgent(
            settings,
            registry,
            skills,
            planner=build_provider(settings, role="planner", should_stop=should_stop),
            executor=build_provider(settings, role="executor", should_stop=should_stop),
            critic=build_provider(settings, role="critic", should_stop=should_stop),
            verifier=build_provider(settings, role="verifier", should_stop=should_stop),
            kb=kb,
            budget=budget,
            should_stop=should_stop,
        )
    return Agent(
        build_provider(settings, role="executor", should_stop=should_stop),
        registry,
        skills,
        settings,
        kb=kb,
        role="executor",
        budget=budget,
        should_stop=should_stop,
    )


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    page = STATIC / "index.html"
    if not page.exists():
        return HTMLResponse("<h1>Xen</h1><p>static/index.html is missing.</p>", status_code=500)
    return HTMLResponse(
        page.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"},
    )


@app.get("/manifest.webmanifest")
async def manifest() -> FileResponse:
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker() -> Response:
    source = (STATIC / "sw.js").read_text(encoding="utf-8").replace("__XEN_VERSION__", __version__)
    return Response(
        source,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Service-Worker-Allowed": "/",
        },
    )


@app.get("/icon-{size}.png")
async def icon(size: str) -> FileResponse:
    path = STATIC / f"icon-{size}.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="icon not found")
    return FileResponse(path, media_type="image/png")


@app.get("/apple-touch-icon.png")
async def apple_icon() -> FileResponse:
    return FileResponse(STATIC / "icon-192.png", media_type="image/png")


@app.get("/api/health")
async def health() -> JSONResponse:
    live = [state.summary() for state in _runs.values() if state.status == "running"]
    return JSONResponse(
        {
            "ok": True,
            "version": __version__,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": provider.name,
            "model": provider.model,
            "fallback": settings.resolved_fallback(),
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
            "running": live,
            "config": settings.public(),
        }
    )


@app.get("/api/config")
async def config() -> JSONResponse:
    multi_ok = settings.resolved_provider() in MULTI_CAPABLE
    return JSONResponse(
        {
            "provider": settings.resolved_provider(),
            "fallback_provider": settings.resolved_fallback(),
            "version": __version__,
            "default_mode": "multi" if settings.multi_model() else "single",
            "multi_available": multi_ok,
            "critic_rounds": settings.critic_rounds,
            "context_tokens": settings.context_tokens,
            "models": {
                "single": {"executor": settings.model_for("executor")},
                "multi": {
                    "planner": settings.model_for("planner"),
                    "executor": settings.model_for("executor"),
                    "critic": settings.model_for("critic"),
                    "verifier": settings.model_for("verifier"),
                },
            },
            "skills": [{"name": s.name, "description": s.description, "category": s.category} for s in skills.all()],
            "tools": registry.names(),
            "search": settings.search_backend not in {"none", "off", "disabled"},
            "auth_required": bool(settings.auth_token),
        }
    )


@app.get("/api/provider/check")
async def provider_check(request: Request, role: str = "executor", provider: str = "") -> JSONResponse:
    _check_token(request)
    wanted = (provider or settings.resolved_provider()).lower()
    if wanted == "stub":
        return JSONResponse({"ok": True, "provider": "stub", "note": "stub provider: no live model to probe"})
    if not settings.provider_ready(wanted):
        return JSONResponse(
            {"ok": False, "provider": wanted, "note": f"{wanted} is not configured: its key or account id is missing"}
        )
    probe_provider = build_provider(settings, provider_name=wanted, role=role, retries=False, fallback=False)
    probe = getattr(probe_provider, "probe", None)
    if probe is None:
        return JSONResponse({"ok": False, "provider": probe_provider.name, "note": "no live probe for this provider"})
    return JSONResponse({"provider": probe_provider.name, "model": probe_provider.model, "role": role, **(await probe())})


@app.get("/api/skills")
async def list_skills() -> JSONResponse:
    return JSONResponse(
        {
            "count": len(skills.names()),
            "index_chars": len(skills.index()),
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


_persist_ready = False
_persist_tasks: set = set()


async def _persist_run(payload: dict) -> None:
    global _persist_ready
    if not persist.enabled():
        return
    if not _persist_ready:
        result = await persist.ensure_schema()
        _persist_ready = bool(result.get("ok"))
    await persist.push(payload)


def _persist(payload: dict) -> None:
    if not persist.enabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_persist_run(payload))
    _persist_tasks.add(task)
    task.add_done_callback(_persist_tasks.discard)


def _save_run(record, events: list[dict], markdown_text: str = "", extra: dict | None = None) -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / f"{record.id}.md").write_text(markdown_text or render_markdown(record), encoding="utf-8")
    payload = record.to_dict()
    if extra:
        payload.update(extra)
    (RUNS_DIR / f"{record.id}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (RUNS_DIR / f"{record.id}.events.json").write_text(
        json.dumps(events[-6000:], ensure_ascii=False), encoding="utf-8"
    )
    _persist(payload)


def _save_events(state: RunState) -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / f"{state.id}.events.json").write_text(
        json.dumps(state.events[-6000:], ensure_ascii=False), encoding="utf-8"
    )
    stub = RUNS_DIR / f"{state.id}.json"
    if not stub.exists():
        stub.write_text(
            json.dumps(
                {
                    "id": state.id,
                    "task": state.task,
                    "status": "running",
                    "started_at": state.started_at,
                    "mode": state.mode,
                    "model": provider.model,
                    "duration": state.duration(),
                    "files": [],
                    "commands": [],
                    "rounds": [],
                    "degraded": False,
                    "interrupted": False,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    state.last_save_at = time.monotonic()


async def _run_session(state: RunState, history: list[Message], budget: Budget, notice: str) -> None:
    async def emit(event: dict) -> None:
        state.publish(event)
        now = time.monotonic()
        if now - state.last_save_at > 3.0:
            _save_events(state)

    async with _slots:
        lock = _locks.setdefault(state.session_id, asyncio.Lock())
        async with lock:
            try:
                if notice:
                    await emit({"type": "notice", "text": notice})
                await emit({"type": "mode", "mode": state.mode})
                if state.product:
                    product = get_product(state.product)
                    if product is None:
                        raise ValueError(f"unknown product: {state.product}")
                    await emit({"type": "product", "slug": product.slug, "title": product.title,
                                "deliverable": product.deliverable})
                    result = await product_runner.run(
                        product, state.task, emit=emit, should_stop=state.stopping, run_id=state.id
                    )
                    record = result.record
                    state.record = record
                    state.status = result.status
                    state.deliverable = result.as_dict()
                    await emit({"type": "deliverable", **result.as_dict()})
                    await emit({"type": "report", "run_id": record.id, "status": state.status})
                    await emit({"type": "done", "run_id": record.id, "status": state.status})
                    _save_run(record, state.events, result.markdown(), {"product": result.as_dict()})
                    conversation = _sessions.setdefault(state.session_id, [])
                    conversation.append(Message("user", state.task))
                    conversation.append(Message("assistant", record.summary or record.final_text))
                    del conversation[:-SESSION_MESSAGES]
                    return
                runner = make_runner(state.mode, state.stopping, budget)
                record = await runner.run(
                    state.task, emit=emit, history=history, session_id=state.session_id, run_id=state.id
                )
                state.record = record
                state.status = record.status
                _save_run(record, state.events)
                conversation = _sessions.setdefault(state.session_id, [])
                conversation.append(Message("user", state.task))
                conversation.append(Message("assistant", record.summary or record.final_text))
                del conversation[:-SESSION_MESSAGES]
            except asyncio.CancelledError:
                state.status = "cancelled"
                raise
            except Exception as exc:
                log.warning("run %s crashed: %s: %s", state.id, type(exc).__name__, exc)
                state.status = "error"
                state.error = failure_message([Message("user", state.task)])
                if not any(event.get("type") == "text" for event in state.events):
                    state.publish({"type": "text", "delta": state.error})
                state.publish({"type": "error", "message": state.error})
                state.publish({"type": "done", "status": "error"})
            finally:
                _runs.pop(state.id, None)
                for queue in list(state.subscribers):
                    try:
                        queue.put_nowait(None)
                    except asyncio.QueueFull:
                        pass


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    _check_token(request)
    task_text = (payload.message or "").strip()
    if not task_text:
        raise HTTPException(status_code=400, detail="message is empty")
    mode, notice = resolve_mode(payload.mode)
    return _stream_run(task_text, payload.session_id, mode, "", notice)


def _stream_run(task_text: str, session_id: str, mode: str, product: str, notice: str = "") -> StreamingResponse:
    history = list(_sessions.get(session_id or "default", []))
    run_id = f"run-{uuid.uuid4().hex[:10]}"
    state = RunState(run_id, task_text, session_id or "default", mode, product)
    _runs[run_id] = state
    budget = Budget(max_steps=settings.max_total_steps, max_tokens=settings.max_total_tokens)
    _save_events(state)

    worker = asyncio.create_task(_run_session(state, history, budget, notice))

    async def watchdog() -> None:
        deadline = time.monotonic() + max(60, settings.run_timeout)
        while not worker.done():
            if time.monotonic() > deadline:
                state.publish({"type": "notice", "text": f"run timeout of {settings.run_timeout}s reached, stopping"})
                state.cancel.set()
                return
            await asyncio.sleep(1.0)

    guard = asyncio.create_task(watchdog())
    worker.add_done_callback(lambda _: guard.cancel())

    async def stream():
        queue: asyncio.Queue = asyncio.Queue(maxsize=10000)
        state.subscribers.append(queue)
        for event in list(state.events):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                break
        yield "retry: 2000\n\n"
        yield _sse({"type": "start", "run_id": run_id, "mode": mode, "product": product, "seq": 0})
        try:
            async for chunk in _drain(state, queue):
                yield chunk
        finally:
            if queue in state.subscribers:
                state.subscribers.remove(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers=_sse_headers(),
    )


def _sse_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }


async def _drain(state: "RunState", queue: asyncio.Queue):
    interval = max(5, int(settings.heartbeat_seconds))
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), timeout=interval)
        except asyncio.TimeoutError:
            if state.status == "running":
                yield f": keep-alive {int(state.duration())}\n\n"
                continue
            break
        if event is None:
            break
        yield _sse(event)
        if event.get("type") == "done":
            break


@app.get("/api/runs/{run_id}/stream")
async def resume_stream(run_id: str, request: Request, after: int = 0) -> StreamingResponse:
    _check_token(request)
    state = _runs.get(run_id)
    if state is None:
        path = RUNS_DIR / f"{run_id}.events.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="no live run or saved transcript with that id")
        saved = json.loads(path.read_text(encoding="utf-8"))
        tail = [event for event in saved if int(event.get("seq") or 0) > int(after)]

        async def replay():
            yield "retry: 2000\n\n"
            for event in tail:
                yield _sse(event)
                if event.get("type") == "done":
                    return

        return StreamingResponse(replay(), media_type="text/event-stream", headers=_sse_headers())

    async def live():
        queue: asyncio.Queue = asyncio.Queue(maxsize=10000)
        state.subscribers.append(queue)
        try:
            yield "retry: 2000\n\n"
            for event in list(state.events):
                if int(event.get("seq") or 0) > int(after):
                    yield _sse(event)
                    if event.get("type") == "done":
                        return
            async for chunk in _drain(state, queue):
                yield chunk
        finally:
            if queue in state.subscribers:
                state.subscribers.remove(queue)

    return StreamingResponse(live(), media_type="text/event-stream", headers=_sse_headers())


@app.get("/api/products")
async def list_products() -> JSONResponse:
    return JSONResponse({"products": product_catalog()})


@app.post("/api/products/{slug}")
async def run_product(slug: str, payload: ProductRequest, request: Request) -> StreamingResponse:
    _check_token(request)
    product = get_product(slug)
    if product is None:
        raise HTTPException(status_code=404, detail=f"unknown product: {slug}")
    text = (payload.request or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="request is empty")
    return _stream_run(text, payload.session_id, product.mode, product.slug)


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request) -> JSONResponse:
    _check_token(request)
    state = _runs.get(run_id)
    if state is None:
        return JSONResponse({"ok": False, "detail": "no live run with that id"}, status_code=404)
    state.cancel.set()
    return JSONResponse({"ok": True, "run_id": run_id, "status": "cancelling"})


@app.post("/api/reset")
async def reset(payload: ResetRequest, request: Request) -> JSONResponse:
    _check_token(request)
    _sessions.pop(payload.session_id, None)
    return JSONResponse({"ok": True, "session_id": payload.session_id})


def _preview(steps) -> str:
    for step in reversed(list(steps or [])):
        if isinstance(step, dict):
            kind, detail = step.get("kind"), step.get("detail")
        else:
            kind, detail = getattr(step, "kind", ""), getattr(step, "detail", "")
        if kind != "text":
            continue
        text = " ".join(str(detail or "").split())
        if text:
            return text[:160]
    return ""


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
            run_id = data.get("id")
            live = _runs.get(run_id)
            status = data.get("status")
            if live is not None:
                item = live.summary()
                item["preview"] = _preview(live.record.steps if live.record else [])
                items.append(item)
                continue
            if status == "running":
                status = "interrupted"
            items.append(
                {
                    "id": run_id,
                    "task": (data.get("task") or "").strip().splitlines()[0][:160],
                    "status": status,
                    "started_at": data.get("started_at"),
                    "mode": data.get("mode", "single"),
                    "model": data.get("model", ""),
                    "duration": data.get("duration", 0),
                    "files": len(data.get("files") or []),
                    "commands": len(data.get("commands") or []),
                    "rounds": len([r for r in (data.get("rounds") or []) if r.get("index", 0) > 0]),
                    "degraded": data.get("degraded", False),
                    "cancelled": data.get("cancelled", False),
                    "preview": _preview(data.get("steps")),
                    "live": False,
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
    live = _runs.get(run_id)
    if live is not None:
        return JSONResponse({"events": live.events, "live": True})
    path = RUNS_DIR / f"{run_id}.events.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="no transcript for this run")
    return JSONResponse({"events": json.loads(path.read_text(encoding="utf-8")), "live": False})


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
