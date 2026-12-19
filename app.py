import asyncio
import json
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import db
from xen_model import ModelError, Xen

ROOT = Path(__file__).resolve().parent
MODEL_PATH = os.environ.get("XEN_MODEL_PATH") or str(ROOT / "models" / "xen-mix-5281595e.npz")
MAX_TOKENS = int(os.environ.get("XEN_MAX_TOKENS") or 160)
TEMPERATURE = float(os.environ.get("XEN_TEMPERATURE") or 0.7)
TOP_P = float(os.environ.get("XEN_TOP_P") or 0.95)
GEN_TIMEOUT = float(os.environ.get("XEN_GEN_TIMEOUT") or 180)
MAX_MESSAGE = int(os.environ.get("XEN_MAX_MESSAGE_CHARS") or 600)
SHORT_CONTEXT = 600

MODEL = None
MODEL_ERROR = None
LOAD_MS = 0

app = FastAPI(title="Xen", docs_url=None, redoc_url=None)
busy = threading.Lock()


def load_model():
    global MODEL, MODEL_ERROR, LOAD_MS
    started = time.time()
    try:
        MODEL = Xen(MODEL_PATH)
        MODEL_ERROR = None
    except Exception as exc:
        MODEL = None
        MODEL_ERROR = str(exc)
    LOAD_MS = int((time.time() - started) * 1000)


def plain_transcript(messages):
    blocks = []
    for message in messages:
        role = message.get("role") or "user"
        tag = {"system": "### SYSTEM", "assistant": "### ASSISTANT"}.get(role, "### USER")
        blocks.append(tag + "\n" + (message.get("content") or "").strip())
    blocks.append("### ASSISTANT")
    return "\n\n".join(blocks) + "\n"


def build_prompt(message, history):
    messages = []
    short = MODEL is not None and MODEL.T < SHORT_CONTEXT
    if short:
        messages.append({"role": "system", "content": "You are Xen, a coding agent on your machine.\n"})
    for turn in ([] if short else (history or [])[-6:]):
        role = turn.get("role")
        text = (turn.get("text") or "").strip()
        if role in ("user", "assistant") and text:
            messages.append({"role": role, "content": text[-400:]})
    messages.append({"role": "user", "content": message})
    return plain_transcript(messages)


def tidy(text):
    text = text or ""
    for marker in ("\n### ", "\n--- sample"):
        cut = text.find(marker)
        if cut > 0:
            text = text[:cut]
    text = text.rstrip()
    while text.endswith("#"):
        text = text[:-1].rstrip()
    return text.strip()


def sse(event, data):
    return "event: " + event + "\ndata: " + json.dumps(data, ensure_ascii=False) + "\n\n"


@app.on_event("startup")
def startup():
    load_model()


@app.get("/api/health")
def health():
    body = {"ok": MODEL is not None, "model": MODEL.info() if MODEL is not None else None,
            "model_error": MODEL_ERROR, "load_ms": LOAD_MS, "kb_configured": db.configured(),
            "max_tokens": MAX_TOKENS, "temperature": TEMPERATURE, "top_p": TOP_P}
    return JSONResponse(body, status_code=200)


@app.get("/api/kb/status")
def kb_status():
    return JSONResponse(db.status())


@app.post("/api/kb")
async def kb_search(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "expected a json body", "results": []}, status_code=400)
    query = (body.get("q") or "").strip()
    if not query:
        return JSONResponse({"ok": False, "error": "empty query", "results": []}, status_code=400)
    limit = max(1, min(8, int(body.get("limit") or 4)))
    return JSONResponse(await asyncio.to_thread(db.search, query[:300], limit))


@app.post("/api/chat")
async def chat(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "expected a json body"}, status_code=400)
    message = (body.get("message") or "").strip()
    if not message:
        return JSONResponse({"error": "empty message"}, status_code=400)
    if len(message) > MAX_MESSAGE:
        message = message[:MAX_MESSAGE]
    if MODEL is None:
        return JSONResponse({"error": MODEL_ERROR or "the model did not load"}, status_code=503)
    if not busy.acquire(blocking=False):
        return JSONResponse({"error": "Xen is still answering the last message. One generation at a time on this server."}, status_code=429)

    prompt = build_prompt(message, body.get("history") or [])
    queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    deadline = time.monotonic() + GEN_TIMEOUT
    box = {"text": "", "tokens": 0, "started": time.monotonic()}

    def emit(kind, payload):
        loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))

    def worker():
        try:
            for ch in MODEL.generate(prompt, max_tokens=MAX_TOKENS, temperature=TEMPERATURE, top_p=TOP_P,
                                     should_stop=lambda: time.monotonic() > deadline):
                box["text"] += ch
                box["tokens"] += 1
                emit("token", ch)
        except Exception as exc:
            emit("error", str(exc))
        finally:
            box["seconds"] = round(time.monotonic() - box["started"], 2)
            emit("done", {"text": tidy(box["text"]), "tokens": box["tokens"], "seconds": box["seconds"]})
            busy.release()

    threading.Thread(target=worker, daemon=True).start()

    async def events():
        yield sse("meta", {"model": MODEL.info(), "prompt_chars": len(prompt)})
        while True:
            kind, payload = await queue.get()
            if kind == "token":
                yield sse("token", {"t": payload})
            elif kind == "error":
                yield sse("error", {"message": payload})
            else:
                yield sse("done", payload)
                break

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})


@app.get("/")
def index():
    return FileResponse(str(ROOT / "static" / "index.html"))


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(str(ROOT / "static" / "manifest.webmanifest"), media_type="application/manifest+json")


app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT") or 8000), log_level="info")
