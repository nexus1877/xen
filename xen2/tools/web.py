"""Web tools: an HTTP client, a headless browser, and a request inspector.

Every outbound request is recorded in the run, so the agent (and the report) can
look back at exactly what was sent and what came back. ``proxy_log`` /
``proxy_view`` / ``proxy_replay`` are the inspector over that record.
"""

from __future__ import annotations

import asyncio
import ipaddress
import shutil
import subprocess
import uuid
from urllib.parse import urlparse

import httpx

from ..runrecord import HttpRecord
from .base import INT, STR, Tool, ToolContext, ToolError, ToolResult, schema

BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "metadata"}
MAX_BODY = 20000
USER_AGENT = "Xen/2.0 (+https://github.com/nexus1877)"


def _guard_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ToolError(f"only http and https are allowed, got {parsed.scheme or 'no scheme'}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ToolError("url has no host")
    if host in BLOCKED_HOSTS:
        raise ToolError(f"refusing to fetch internal host: {host}")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
        raise ToolError(f"refusing to fetch private address: {host}")


async def _fetch(method: str, url: str, headers: dict | None, body: str | None, timeout: float) -> tuple[httpx.Response, float]:
    _guard_url(url)
    started = asyncio.get_running_loop().time()
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.request(method, url, headers={"User-Agent": USER_AGENT, **(headers or {})}, content=body)
    return response, round(asyncio.get_running_loop().time() - started, 3)


def _record(ctx: ToolContext, method: str, url: str, response: httpx.Response | None, duration: float,
            request_headers: dict | None = None, snippet: str = "") -> HttpRecord:
    record = HttpRecord(
        id=f"http-{uuid.uuid4().hex[:8]}",
        method=method,
        url=url,
        status=response.status_code if response is not None else None,
        duration=duration,
        request_headers=request_headers or {},
        response_snippet=snippet[:2000],
    )
    ctx.run.record_http(record)
    return record


async def http_request(
    ctx: ToolContext,
    url: str,
    method: str = "GET",
    headers: dict | None = None,
    body: str | None = None,
    timeout: int = 30,
) -> ToolResult:
    try:
        response, duration = await _fetch(method.upper(), url, headers, body, float(timeout))
    except httpx.HTTPError as exc:
        _record(ctx, method.upper(), url, None, 0.0, headers, str(exc))
        return ToolResult(ok=False, output=f"request failed: {exc}")
    text = response.text[:MAX_BODY]
    record = _record(ctx, method.upper(), url, response, duration, headers, text)
    head = f"{response.status_code} {response.reason_phrase} ({duration}s, {len(response.content)} bytes) [{record.id}]"
    ctype = response.headers.get("content-type", "")
    pretty_headers = "\n".join(f"{k}: {v}" for k, v in response.headers.items() if k.lower() in {
        "content-type", "content-length", "location", "server", "set-cookie"})
    return ToolResult(
        ok=response.status_code < 400,
        output=f"{head}\ncontent-type: {ctype}\n{pretty_headers}\n\n{text}",
        meta={"status": response.status_code, "request_id": record.id},
    )


def _extract_html(html: str, base_url: str) -> tuple[str, list[tuple[str, str]], str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    title = (soup.title.get_text(strip=True) if soup.title else "") or ""
    links: list[tuple[str, str]] = []
    for anchor in soup.find_all("a", href=True)[:200]:
        href = anchor["href"].strip()
        if href.startswith(("javascript:", "#", "mailto:")):
            continue
        if href.startswith("/"):
            parsed = urlparse(base_url)
            href = f"{parsed.scheme}://{parsed.netloc}{href}"
        links.append((anchor.get_text(" ", strip=True)[:80], href))
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    return title, links, text


async def browse(ctx: ToolContext, url: str, max_chars: int = 6000, backend: str = "") -> ToolResult:
    """Fetch a page and return readable text plus links."""
    chosen = (backend or ctx.settings.browser_backend or "http").lower()
    html = ""
    used = chosen
    if chosen == "chrome":
        chrome = shutil.which(ctx.settings.chrome_path) or shutil.which("chromium") or shutil.which("chromium-browser")
        if not chrome:
            used = "http"
        else:
            try:
                process = await asyncio.create_subprocess_exec(
                    chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
                    "--virtual-time-budget=8000", "--dump-dom", url,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                out, err = await asyncio.wait_for(process.communicate(), timeout=45)
                html = out.decode("utf-8", "replace")
                if not html.strip():
                    used = "http"
            except (asyncio.TimeoutError, OSError):
                used = "http"
    if used == "http":
        try:
            response, duration = await _fetch("GET", url, None, None, 30.0)
        except httpx.HTTPError as exc:
            _record(ctx, "GET", url, None, 0.0, None, str(exc))
            return ToolResult(ok=False, output=f"browse failed: {exc}")
        html = response.text
        _record(ctx, "GET", url, response, duration, None, html[:2000])

    title, links, text = _extract_html(html, url)
    trimmed = text[: max(500, int(max_chars))]
    link_block = "\n".join(f"- {label or '(no text)'}: {href}" for label, href in links[:40])
    return ToolResult(
        ok=True,
        output=f"title: {title}\nbackend: {used}\n\n{trimmed}\n\nlinks:\n{link_block or '(none)'}",
        meta={"url": url, "backend": used, "title": title, "links": len(links)},
    )


async def proxy_log(ctx: ToolContext, limit: int = 20) -> ToolResult:
    entries = ctx.run.http[-max(1, int(limit)):]
    if not entries:
        return ToolResult(ok=True, output="no requests recorded in this run")
    lines = [
        f"{e.id}  {e.method} {e.url}  -> {e.status}  {e.duration}s" for e in entries
    ]
    return ToolResult(ok=True, output="\n".join(lines), meta={"count": len(entries)})


async def proxy_view(ctx: ToolContext, request_id: str) -> ToolResult:
    for entry in ctx.run.http:
        if entry.id == request_id:
            headers = "\n".join(f"{k}: {v}" for k, v in entry.request_headers.items())
            return ToolResult(
                ok=True,
                output=(
                    f"{entry.method} {entry.url}\nstatus: {entry.status}\nduration: {entry.duration}s\n"
                    f"request headers:\n{headers or '(none)'}\n\nresponse:\n{entry.response_snippet}"
                ),
            )
    return ToolResult(ok=False, output=f"no recorded request with id {request_id}")


async def proxy_replay(ctx: ToolContext, request_id: str) -> ToolResult:
    for entry in ctx.run.http:
        if entry.id == request_id:
            return await http_request(ctx, url=entry.url, method=entry.method, headers=entry.request_headers)
    return ToolResult(ok=False, output=f"no recorded request with id {request_id}")


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="http_request",
            description=(
                "Send an HTTP request and return status, headers and body. Every request is recorded and can be "
                "inspected later with proxy_log/proxy_view and replayed with proxy_replay."
            ),
            parameters=schema(
                {
                    "url": {**STR, "description": "Absolute http(s) URL."},
                    "method": {**STR, "description": "HTTP method, default GET."},
                    "headers": {"type": "object", "description": "Optional request headers."},
                    "body": {**STR, "description": "Optional request body."},
                    "timeout": {**INT, "description": "Seconds, default 30."},
                },
                ["url"],
            ),
            handler=http_request,
            tags=("web",),
        ),
        Tool(
            name="browse",
            description=(
                "Open a web page and return its title, readable text and links. Uses the HTTP backend by default, or "
                "headless Chrome when XEN_BROWSER_BACKEND=chrome so JavaScript-rendered pages work."
            ),
            parameters=schema(
                {
                    "url": {**STR, "description": "Absolute http(s) URL."},
                    "max_chars": {**INT, "description": "How much page text to return, default 6000."},
                    "backend": {**STR, "description": "`http` or `chrome`; defaults to the server setting."},
                },
                ["url"],
            ),
            handler=browse,
            tags=("web",),
        ),
        Tool(
            name="proxy_log",
            description="List the HTTP requests this run has made, newest last, with their ids and status codes.",
            parameters=schema({"limit": {**INT, "description": "How many recent requests to list."}}, []),
            handler=proxy_log,
            tags=("web",),
        ),
        Tool(
            name="proxy_view",
            description="Show one recorded request and its response by id.",
            parameters=schema({"request_id": {**STR, "description": "Id from proxy_log, e.g. http-1a2b3c4d."}}, ["request_id"]),
            handler=proxy_view,
            tags=("web",),
        ),
        Tool(
            name="proxy_replay",
            description="Re-send a recorded request exactly as it was sent and record the new exchange.",
            parameters=schema({"request_id": {**STR, "description": "Id from proxy_log."}}, ["request_id"]),
            handler=proxy_replay,
            tags=("web",),
        ),
    ]
