"""Offline fallback: a local GGUF file through llama-cpp-python.

This is the path that runs with no account, no key and no network. Small local
models are unreliable at native function calling, so by default this provider
declares ``supports_tools = False`` and the agent uses the text tool protocol
(one fenced ``tool`` block per turn). Set ``XEN_LOCAL_NATIVE_TOOLS=1`` to try
the model's own tool-calling template instead.

llama-cpp-python is an optional dependency: it is not in the Render image
because a 512 MB box cannot hold both the harness and a model.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any, AsyncIterator

from .base import Message, Provider, StreamEvent, ToolCall


class LocalGGUFProvider(Provider):
    name = "local"

    def __init__(
        self,
        model_path: str,
        n_ctx: int = 4096,
        n_threads: int = 2,
        native_tools: bool = False,
        n_gpu_layers: int = 0,
    ):
        self.model_path = model_path
        self.n_ctx = n_ctx
        self.n_threads = n_threads
        self.native_tools = native_tools
        self.supports_tools = native_tools
        self.n_gpu_layers = n_gpu_layers
        self.model = Path(model_path).name or "local-gguf"
        self._llm: Any = None
        self._lock = threading.Lock()

    # -- model loading -----------------------------------------------------
    def _ensure_model(self) -> Any:
        if self._llm is not None:
            return self._llm
        try:
            from llama_cpp import Llama  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "llama-cpp-python is not installed. Install it with "
                "`pip install llama-cpp-python` to use the local provider."
            ) from exc
        if not Path(self.model_path).exists():
            raise RuntimeError(f"local model file not found: {self.model_path}")
        with self._lock:
            if self._llm is None:
                self._llm = Llama(
                    model_path=self.model_path,
                    n_ctx=self.n_ctx,
                    n_threads=self.n_threads,
                    n_gpu_layers=self.n_gpu_layers,
                    verbose=False,
                )
        return self._llm

    # -- streaming ---------------------------------------------------------
    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamEvent]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def worker() -> None:
            try:
                llm = self._ensure_model()
                kwargs: dict[str, Any] = {
                    "messages": [_to_llama_message(m) for m in messages],
                    "stream": True,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                }
                if self.native_tools and tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                stream = llm.create_chat_completion(**kwargs)
                for chunk in stream:
                    loop.call_soon_threadsafe(queue.put_nowait, ("chunk", chunk))
                loop.call_soon_threadsafe(queue.put_nowait, ("end", None))
            except Exception as exc:  # noqa: BLE001 - surfaced to the agent
                loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))

        threading.Thread(target=worker, name="xen-llama", daemon=True).start()

        pending: dict[int, dict[str, str]] = {}
        while True:
            kind, payload = await queue.get()
            if kind == "end":
                break
            if kind == "error":
                yield StreamEvent.fail(f"local model error: {payload}")
                return
            for choice in payload.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    yield StreamEvent.say(delta["content"])
                for call in delta.get("tool_calls") or []:
                    index = int(call.get("index") or 0)
                    slot = pending.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    slot["id"] = call.get("id") or slot["id"]
                    function = call.get("function") or {}
                    slot["name"] = function.get("name") or slot["name"]
                    slot["arguments"] += function.get("arguments") or ""
                if choice.get("finish_reason") and pending:
                    for index in sorted(pending):
                        yield _emit(pending.pop(index))

        for index in sorted(pending):
            yield _emit(pending[index])
        if self._llm is not None:
            yield StreamEvent(kind="usage", usage={"prompt_tokens": 0, "completion_tokens": 0})


def _emit(slot: dict[str, str]) -> StreamEvent:
    raw = slot.get("arguments") or "{}"
    try:
        args = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        args = {"__raw__": raw}
    return StreamEvent.call(
        ToolCall(id=slot.get("id") or "call_0", name=slot.get("name") or "", arguments=args, raw_arguments=raw)
    )


def _to_llama_message(message: Message) -> dict[str, Any]:
    if message.role == "tool":
        return {"role": "tool", "content": message.content, "tool_call_id": message.tool_call_id or ""}
    if message.role == "assistant" and message.tool_calls:
        return {
            "role": "assistant",
            "content": message.content or "",
            "tool_calls": [call.as_openai() for call in message.tool_calls],
        }
    return {"role": message.role, "content": message.content}
