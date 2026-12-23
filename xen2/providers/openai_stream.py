from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from ..protocol import clean_arguments, parse_arguments, strip_control_tokens
from .base import StreamEvent, ToolCall


async def stream_chat(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float = 180.0,
) -> AsyncIterator[StreamEvent]:
    payload = {**payload, "stream": True}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=20.0)) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")
                    yield StreamEvent.fail(f"HTTP {response.status_code} from {url}: {body[:1200]}")
                    return

                content_type = response.headers.get("content-type", "")
                if "text/event-stream" not in content_type:
                    body = (await response.aread()).decode("utf-8", "replace")
                    async for event in _consume_json_response(body):
                        yield event
                    return

                pending: dict[int, dict[str, Any]] = {}
                usage: dict[str, int] = {}
                finish_reason = ""
                saw_done = False
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        saw_done = True
                        continue
                    if not data:
                        continue
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if chunk.get("error"):
                        err = chunk["error"]
                        message = err.get("message") if isinstance(err, dict) else str(err)
                        yield StreamEvent.fail(str(message))
                        return
                    if chunk.get("usage"):
                        usage = {
                            "prompt_tokens": int(chunk["usage"].get("prompt_tokens") or 0),
                            "completion_tokens": int(chunk["usage"].get("completion_tokens") or 0),
                        }

                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            yield StreamEvent.say(strip_control_tokens(delta["content"]))
                        for call in delta.get("tool_calls") or []:
                            index = int(call.get("index") or 0)
                            slot = pending.setdefault(
                                index, {"id": "", "name": "", "arguments": "", "finished": False}
                            )
                            if call.get("id"):
                                slot["id"] = call["id"]
                            function = call.get("function") or {}
                            if function.get("name"):
                                slot["name"] = function["name"]
                            if function.get("arguments"):
                                slot["arguments"] += function["arguments"]
                        reason = choice.get("finish_reason")
                        if reason:
                            finish_reason = str(reason)
                            if pending:
                                for index in sorted(pending):
                                    yield _tool_event(pending.pop(index), finish_reason)
                            if reason == "length":
                                yield StreamEvent.note(
                                    "the model hit the output token cap; its reply was cut off"
                                )
                            elif reason == "error":
                                yield StreamEvent.fail("provider reported finish_reason=error")

                for index in sorted(pending):
                    yield _tool_event(pending[index], finish_reason)
                if usage:
                    yield StreamEvent(kind="usage", usage=usage)
                if not saw_done and not finish_reason:
                    yield StreamEvent.note("the stream ended without a finish reason")
    except httpx.HTTPError as exc:
        yield StreamEvent.fail(f"network error calling {url}: {exc}")


def _tool_event(slot: dict[str, Any], finish_reason: str = "") -> StreamEvent:
    raw = slot.get("arguments") or ""
    arguments, problem = parse_arguments(raw)
    cut = bool(problem) or finish_reason == "length"
    if problem and finish_reason != "length":
        cut = True
    return StreamEvent.call(
        ToolCall(
            id=slot.get("id") or f"call_{abs(hash(raw)) % 10**8}",
            name=strip_control_tokens(slot.get("name") or ""),
            arguments=clean_arguments(arguments),
            raw_arguments=strip_control_tokens(raw),
            truncated=cut,
        )
    )


async def _consume_json_response(body: str) -> AsyncIterator[StreamEvent]:
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        yield StreamEvent.fail(f"non-JSON response: {body[:600]}")
        return
    if data.get("errors") or data.get("success") is False:
        yield StreamEvent.fail(json.dumps(data.get("errors") or data)[:1200])
        return
    choices = data.get("choices") or []
    if not choices:
        yield StreamEvent.fail(f"no choices in response: {body[:600]}")
        return
    message = choices[0].get("message") or {}
    if message.get("content"):
        yield StreamEvent.say(strip_control_tokens(str(message["content"])))
    finish_reason = str(choices[0].get("finish_reason") or "")
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        raw = function.get("arguments") or ""
        arguments, problem = parse_arguments(raw)
        yield StreamEvent.call(
            ToolCall(
                id=call.get("id") or "call_0",
                name=strip_control_tokens(function.get("name") or ""),
                arguments=clean_arguments(arguments),
                raw_arguments=strip_control_tokens(raw),
                truncated=bool(problem) or finish_reason == "length",
            )
        )
    if data.get("usage"):
        yield StreamEvent(
            kind="usage",
            usage={
                "prompt_tokens": int(data["usage"].get("prompt_tokens") or 0),
                "completion_tokens": int(data["usage"].get("completion_tokens") or 0),
            },
        )
