from __future__ import annotations

import asyncio
import ipaddress
import socket
import uuid
from urllib.parse import quote_plus, unquote, urlparse

import httpx

from ..runrecord import HttpRecord
from .base import INT, STR, Tool, ToolContext, ToolError, ToolResult, schema

BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "metadata", "instance-data"}
MAX_REDIRECTS = 5
USER_AGENT = "Mozilla/5.0 (compatible; Xen/2.1; +https://github.com/nexus1877/xen)"


async def _resolve(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ToolError(f"cannot resolve host {host}: {exc}") from exc
    addresses = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    return addresses


def _address_allowed(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


async def _guard_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ToolError(f"only http and https are allowed, got {parsed.scheme or 'no scheme'}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ToolError("url has no host")
    if host in BLOCKED_HOSTS:
        raise ToolError(f"refusing to fetch internal host: {host}")
    if parsed.port and parsed.port not in {80, 443, 8000, 8080, 8443}:
        raise ToolError(f"refusing to fetch port {parsed.port}")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _address_allowed(str(literal)):
            raise ToolError(f"refusing to fetch private address: {host}")
        return
    for address in await _resolve(host):
        if not _address_allowed(address):
            raise ToolError(f"refusing to fetch {host}: it resolves to the private address {address}")


async def _fetch(
    method: str,
    url: str,
    headers: dict | None,
    body: str | None,
    timeout: float,
    max_bytes: int = 2_000_000,
) -> tuple[httpx.Response, str, float]:
    started = asyncio.get_running_loop().time()
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await _guard_url(current)
            response = await client.request(
                method,
                current,
                headers={"User-Agent": USER_AGENT, **(headers or {})},
                content=body,
            )
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    break
                current = str(httpx.URL(current).join(location))
                method, body = ("GET", None) if response.status_code in {301, 302, 303} else (method, body)
                continue
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                chunks.extend(chunk)
                if len(chunks) >= max_bytes:
                    break
            text = bytes(chunks).decode("utf-8", "replace")
            duration = round(asyncio.get_running_loop().time() - started, 3)
            return response, text, duration
    duration = round(asyncio.get_running_loop().time() - started, 3)
    raise ToolError(f"too many redirects starting at {url} ({duration}s)")


def _record(
    ctx: ToolContext,
    method: str,
    url: str,
    response: httpx.Response | None,
    duration: float,
    request_headers: dict | None = None,
    snippet: str = "",
) -> HttpRecord:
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
    timeout: int = 0,
) -> ToolResult:
    clean_headers = headers if isinstance(headers, dict) else {}
    limit = float(timeout or ctx.settings.web_timeout)
    try:
        response, text, duration = await _fetch(
            method.upper(), url, clean_headers, body, limit, int(ctx.settings.web_max_bytes)
        )
    except ToolError as exc:
        _record(ctx, method.upper(), url, None, 0.0, clean_headers, str(exc))
        return ToolResult(ok=False, output=str(exc))
    except httpx.HTTPError as exc:
        _record(ctx, method.upper(), url, None, 0.0, clean_headers, str(exc))
        return ToolResult(ok=False, output=f"request failed: {exc}")
    record = _record(ctx, method.upper(), url, response, duration, clean_headers, text)
    shown = text[:20000]
    head = f"{response.status_code} {response.reason_phrase} ({duration}s, {len(text)} bytes) [{record.id}]"
    pretty_headers = "\n".join(
        f"{k}: {v}" for k, v in response.headers.items() if k.lower() in {
            "content-type", "content-length", "location", "server", "set-cookie"
        }
    )
    return ToolResult(
        ok=response.status_code < 400,
        output=f"{head}\n{pretty_headers}\n\n{shown}",
        meta={"status": response.status_code, "request_id": record.id},
    )


def _extract_html(html: str, base_url: str) -> tuple[str, list[tuple[str, str]], str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    title = (soup.title.get_text(strip=True) if soup.title else "") or ""
    links: list[tuple[str, str]] = []
    for anchor in soup.find_all("a", href=True)[:200]:
        href = anchor["href"].strip()
        if href.startswith(("javascript:", "#", "mailto:", "tel:")):
            continue
        if href.startswith("/"):
            parsed = urlparse(base_url)
            href = f"{parsed.scheme}://{parsed.netloc}{href}"
        links.append((anchor.get_text(" ", strip=True)[:80], href))
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = "\n".join(line.strip() for line in main.get_text("\n").splitlines() if line.strip())
    return title, links, text


async def browse(ctx: ToolContext, url: str, max_chars: int = 6000, backend: str = "") -> ToolResult:
    chosen = (backend or ctx.settings.browser_backend or "http").lower()
    html = ""
    used = chosen
    if chosen == "chrome":
        import shutil
        import subprocess

        chrome = shutil.which(ctx.settings.chrome_path) or shutil.which("chromium") or shutil.which("chromium-browser")
        if not chrome:
            used = "http"
        else:
            try:
                await _guard_url(url)
                process = await asyncio.create_subprocess_exec(
                    chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
                    "--virtual-time-budget=8000", "--dump-dom", url,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                out, _ = await asyncio.wait_for(process.communicate(), timeout=45)
                html = out.decode("utf-8", "replace")
                if not html.strip():
                    used = "http"
            except (asyncio.TimeoutError, OSError, ToolError):
                used = "http"
    if used == "http":
        try:
            response, html, duration = await _fetch(
                "GET", url, None, None, float(ctx.settings.web_timeout), int(ctx.settings.web_max_bytes)
            )
        except ToolError as exc:
            _record(ctx, "GET", url, None, 0.0, None, str(exc))
            return ToolResult(ok=False, output=f"browse failed: {exc}")
        except httpx.HTTPError as exc:
            _record(ctx, "GET", url, None, 0.0, None, str(exc))
            return ToolResult(ok=False, output=f"browse failed: {exc}")
        _record(ctx, "GET", url, response, duration, None, html[:2000])

    title, links, text = _extract_html(html, url)
    trimmed = text[: max(500, int(max_chars))]
    link_block = "\n".join(f"- {label or '(no text)'}: {href}" for label, href in links[:40])
    return ToolResult(
        ok=True,
        output=f"title: {title}\nbackend: {used}\n\n{trimmed}\n\nlinks:\n{link_block or '(none)'}",
        meta={"url": url, "backend": used, "title": title, "links": len(links)},
    )


async def web_search(ctx: ToolContext, query: str, limit: int = 0) -> ToolResult:
    backend = (ctx.settings.search_backend or "duckduckgo").lower()
    if backend in {"none", "off", "disabled"}:
        raise ToolError("web search is disabled on this server; use browse or http_request with a known URL")
    count = int(limit or ctx.settings.search_results)
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    try:
        response, html, duration = await _fetch("GET", url, None, None, float(ctx.settings.web_timeout), 1_000_000)
    except ToolError as exc:
        return ToolResult(ok=False, output=f"search failed: {exc}")
    except httpx.HTTPError as exc:
        return ToolResult(ok=False, output=f"search failed: {exc}")
    _record(ctx, "GET", url, response, duration, None, html[:1500])
    if response.status_code >= 400:
        return ToolResult(ok=False, output=f"search failed: HTTP {response.status_code} from the search backend")
    results = _parse_search(html, count)
    if not results:
        return ToolResult(ok=True, output=f"no results for '{query}'")
    blocks = [f"{index}. {title}\n   {link}\n   {snippet}" for index, (title, link, snippet) in enumerate(results, 1)]
    return ToolResult(
        ok=True,
        output=f"results for '{query}':\n\n" + "\n\n".join(blocks),
        meta={"count": len(results)},
    )


def _parse_search(html: str, limit: int) -> list[tuple[str, str, str]]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    results: list[tuple[str, str, str]] = []
    for block in soup.select(".result"):
        anchor = block.select_one("a.result__a")
        if anchor is None or not anchor.get("href"):
            continue
        link = anchor["href"]
        if "uddg=" in link:
            link = unquote(link.split("uddg=")[1].split("&")[0])
        snippet_node = block.select_one(".result__snippet")
        snippet = snippet_node.get_text(" ", strip=True)[:280] if snippet_node else ""
        results.append((anchor.get_text(" ", strip=True)[:140], link, snippet))
        if len(results) >= limit:
            break
    return results


async def proxy_log(ctx: ToolContext, limit: int = 20) -> ToolResult:
    entries = ctx.run.http[-max(1, int(limit)):]
    if not entries:
        return ToolResult(ok=True, output="no requests recorded in this run")
    lines = [f"{e.id}  {e.method} {e.url}  -> {e.status}  {e.duration}s" for e in entries]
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
            name="web_search",
            description=(
                "Search the public web and get back titles, links and snippets. Use it to find the page you need, "
                "then open it with browse."
            ),
            parameters=schema(
                {
                    "query": {**STR, "description": "What to search for."},
                    "limit": {**INT, "description": "How many results, default from config."},
                },
                ["query"],
            ),
            handler=web_search,
            tags=("web", "read"),
            readonly=True,
        ),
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
                    "timeout": {**INT, "description": "Seconds, default from config."},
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
            tags=("web", "read"),
            readonly=True,
        ),
        Tool(
            name="proxy_log",
            description="List the HTTP requests this run has made, newest last, with their ids and status codes.",
            parameters=schema({"limit": {**INT, "description": "How many recent requests to list."}}, []),
            handler=proxy_log,
            tags=("web", "read"),
            readonly=True,
        ),
        Tool(
            name="proxy_view",
            description="Show one recorded request and its response by id.",
            parameters=schema({"request_id": {**STR, "description": "Id from proxy_log, e.g. http-1a2b3c4d."}}, ["request_id"]),
            handler=proxy_view,
            tags=("web", "read"),
            readonly=True,
        ),
        Tool(
            name="proxy_replay",
            description="Re-send a recorded request exactly as it was sent and record the new exchange.",
            parameters=schema({"request_id": {**STR, "description": "Id from proxy_log."}}, ["request_id"]),
            handler=proxy_replay,
            tags=("web",),
        ),
    ]
