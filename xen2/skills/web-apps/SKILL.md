---
name: web-apps
description: Ship a small web app that works on a phone and fits in 512 MB: FastAPI, SSE, static UI, Render deploy.
when_to_use: Building or deploying any web service, chat UI, API, or Render app.
tags: [fastapi, html, css, sse, render, deploy]
---

# Small web apps

## The shape that works

```
app.py            routes only, thin
core/             logic
static/index.html one page, inline CSS and JS, no build step
requirements.txt  pinned
Dockerfile        optional; Render can use it or detect Python
render.yaml       optional but removes guesswork
```

No build step means no node, no bundler, no `dist/`. One HTML file with inline
CSS and JS deploys anywhere and loads in under 200 ms.

## FastAPI minimum that is correct

```python
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

app = FastAPI()


class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return open("static/index.html", encoding="utf-8").read()


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.post("/api/chat")
async def chat(payload: ChatRequest):
    if not payload.message.strip():
        raise HTTPException(status_code=400, detail="message is empty")

    async def stream():
        yield "data: {\"type\": \"text\", \"delta\": \"hello\"}\n\n"
        yield "data: {\"type\": \"done\"}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
```

Run locally: `uvicorn app:app --reload --port 8000`. Check `/api/health` before
checking the UI: if health fails, the problem is the server, not the browser.

## Streaming to a phone

Server-Sent Events are the cheapest way to stream. One response, no WebSocket
library, works through most proxies.

Server side: `text/event-stream`, `data: <json>\n\n` per event, and
`X-Accel-Buffering: no` so a proxy does not hold the chunks.

Client side, read the body manually:

```js
const res = await fetch('/api/chat', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ message, session_id }),
});
const reader = res.body.getReader();
const decoder = new TextDecoder();
let buffer = '';
while (true) {
  const { value, done } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });
  const parts = buffer.split('\n\n');
  buffer = parts.pop();           // keep the incomplete tail
  for (const part of parts) {
    const line = part.split('\n').find(l => l.startsWith('data: '));
    if (line) handle(JSON.parse(line.slice(6)));
  }
}
```

The two bugs everyone hits: forgetting to keep the trailing partial chunk, and
parsing `\n` instead of `\n\n`.

## Mobile-first CSS, no framework

```css
:root { color-scheme: dark; --bg:#0b0d10; --panel:#12161c; --line:#1f2530; --text:#e7eaf0; }
body { margin:0; background:var(--bg); color:var(--text);
       font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif; }
.wrap { max-width:780px; margin:0 auto; padding:16px; }
```

- `font-size: 16px` on inputs, or iOS zooms the page when you focus.
- `env(safe-area-inset-bottom)` for the composer on a notched phone.
- `max-width` plus `margin: 0 auto` beats media queries for one-column layouts.
- Test at 390×844 and at 1280 wide; if both look right, most devices are fine.

## Deploying to Render (free, 512 MB)

`render.yaml`:

```yaml
services:
  - type: web
    name: my-app
    runtime: python
    plan: free
    buildCommand: pip install -r requirements.txt
    startCommand: uvicorn app:app --host 0.0.0.0 --port $PORT
    healthCheckPath: /api/health
    envVars:
      - key: PYTHON_VERSION
        value: 3.12.5
      - key: MY_KEY
        sync: false        # set in the dashboard, never in the file
```

Rules that prevent a failed deploy:

- Bind `0.0.0.0` and the `$PORT` Render gives you, never a hardcoded port.
- Add a health check path that does no work.
- Never commit secrets; use `sync: false` and the dashboard.
- Free instances sleep after idle and cold-start in ~30 s. Say so in the README.
- 512 MB is the whole process: no local model, no headless Chrome, no PyTorch.
  Call a hosted API instead.

## Security basics that are not optional

- Validate every request body with a model (`pydantic`), not `dict`.
- If the app is public, put a token in front: check a header or query param in a
  dependency, compare with `secrets.compare_digest`.
- Never let a request parameter become a file path. Resolve and check the prefix.
- Never log request bodies that can contain keys.
- Set `Cache-Control: no-cache` on streams.

## Checklist before deploy

- [ ] `/api/health` returns 200 locally.
- [ ] Runs with the exact `startCommand` and `$PORT` locally.
- [ ] No secret in the repo; `.env` is gitignored.
- [ ] Works at 390 px wide.
- [ ] `requirements.txt` pins versions.
