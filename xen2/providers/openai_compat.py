"""Any OpenAI-compatible endpoint: OpenAI, OpenRouter, Groq, Together, vLLM,
LM Studio, or a llama.cpp server. Same wire format, different base URL.
"""

from __future__ import annotations

from typing import Any, AsyncIterator

import httpx

from .base import Message, Provider, StreamEvent
from .openai_stream import stream_chat


class OpenAICompatProvider(Provider):
    name = "openai"
    supports_tools = True

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout: float = 180.0,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    @property
    def url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamEvent]:
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            yield StreamEvent.fail("OPENAI_API_KEY is missing for the openai provider.")
            return
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.as_openai() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        async for event in stream_chat(self.url, self._headers(), payload, timeout=self.timeout):
            yield event

    async def probe(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(f"{self.base_url}/models", headers=self._headers())
            return {"ok": response.status_code < 400, "status": response.status_code}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": str(exc)}
