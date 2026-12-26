from __future__ import annotations

from typing import Any

import httpx

from .openai_compat import OpenAICompatProvider

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-helium"


class GeminiProvider(OpenAICompatProvider):
    name = "gemini"
    supports_tools = True

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout: float = 180.0,
    ):
        super().__init__(api_key=api_key, base_url=base_url, model=model, timeout=timeout)

    async def stream(
        self,
        messages,
        tools=None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ):
        if not self.api_key:
            from .base import StreamEvent

            yield StreamEvent.fail(
                "Gemini is selected but GEMINI_API_KEY is missing. Create a free key at https://aistudio.google.com/apikey"
            )
            return
        async for event in super().stream(
            messages, tools, temperature=temperature, max_tokens=max_tokens
        ):
            yield event

    async def probe(self) -> dict[str, Any]:
        if not self.api_key:
            return {"ok": False, "model": self.model, "error": "missing GEMINI_API_KEY"}
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
            "max_tokens": 8,
            "temperature": 0,
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(f"{self.url}", headers=self._headers(), json=payload)
            body = response.text[:800]
            if response.status_code >= 400:
                return {
                    "ok": False,
                    "status": response.status_code,
                    "model": self.model,
                    "error": body,
                }
            reply = ""
            try:
                choices = response.json().get("choices") or []
                if choices:
                    reply = str(((choices[0].get("message") or {}).get("content")) or "").strip()
            except ValueError:
                reply = ""
            return {"ok": True, "status": response.status_code, "model": self.model, "reply": reply[:40]}
        except httpx.HTTPError as exc:
            return {"ok": False, "model": self.model, "error": f"network: {exc}"}
