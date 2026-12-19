"""Cloudflare Workers AI as the default brain.

Workers AI exposes an OpenAI-compatible chat-completions endpoint at
``/client/v4/accounts/{account_id}/ai/v1/chat/completions``, so the whole
provider is a URL plus the model name. Function calling is supported by the
larger text models (llama-3.3-70b-instruct-fp8-fast, qwen, gpt-oss), which is
what the agent loop needs.
"""

from __future__ import annotations

from typing import Any, AsyncIterator

import httpx

from .base import Message, Provider, StreamEvent
from .openai_stream import stream_chat

DEFAULT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"


class CloudflareProvider(Provider):
    name = "cloudflare"
    # Workers AI's OpenAI-compatible endpoint does not return native tool_calls
    # for the chat models on the free plan: the model writes the call as JSON in
    # its text instead. The harness therefore uses its text tool protocol.
    supports_tools = False

    def __init__(
        self,
        account_id: str,
        api_token: str,
        model: str = DEFAULT_MODEL,
        base_url: str = "https://api.cloudflare.com/client/v4",
        timeout: float = 180.0,
    ):
        self.account_id = account_id
        self.api_token = api_token
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    @property
    def url(self) -> str:
        return f"{self.base_url}/accounts/{self.account_id}/ai/v1/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
        }

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamEvent]:
        if not self.account_id or not self.api_token:
            yield StreamEvent.fail(
                "Cloudflare is selected but CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN is missing."
            )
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
        """One tiny real completion, to prove the token and model work.

        Costs a handful of neurons. Never called on the chat path.
        """
        if not self.account_id or not self.api_token:
            return {"ok": False, "error": "missing CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN"}
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
            "max_tokens": 8,
            "temperature": 0,
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(self.url, headers=self._headers(), json=payload)
            body = response.text[:800]
            if response.status_code >= 400:
                return {"ok": False, "status": response.status_code, "error": body}
            data = response.json()
            reply = ""
            choices = data.get("choices") or []
            if choices:
                reply = ((choices[0].get("message") or {}).get("content") or "").strip()
            return {"ok": True, "status": response.status_code, "reply": reply, "model": self.model}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": f"network: {exc}"}
