from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Callable

from .base import Message, Provider, StreamEvent

QUOTA_MARKERS = (
    "neuron",
    "quota",
    "daily free allocation",
    "insufficient",
    "billing",
    "credit",
    "exceeded your",
    "resource_exhausted",
    "resource exhausted",
)
AUTH_MARKERS = (
    "401",
    "403",
    "unauthorized",
    "invalid api key",
    "api key not valid",
    "invalid token",
    "authentication",
    "missing cloudflare",
    "missing gemini",
    "no api key",
    "permission",
)
MODEL_MARKERS = (
    "model not found",
    "no such model",
    "unknown model",
    "does not exist",
    "not supported for",
    "not found for",
)
TRANSIENT_MARKERS = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "timeout",
    "timed out",
    "connection",
    "connect",
    "reset by peer",
    "temporarily",
    "overloaded",
    "capacity",
    "too many requests",
    "rate limit",
    "server error",
    "network",
    "incomplete chunk",
    "stream closed",
    "stream ended",
    "incomplete",
)

FALLBACK_CLASSES = {"quota", "transient", "auth", "model", "other"}


def classify(error: str) -> str:
    text = (error or "").lower()
    if any(marker in text for marker in QUOTA_MARKERS):
        return "quota"
    if any(marker in text for marker in AUTH_MARKERS):
        return "auth"
    if any(marker in text for marker in MODEL_MARKERS):
        return "model"
    if any(marker in text for marker in TRANSIENT_MARKERS):
        return "transient"
    return "other"


def retryable(error: str) -> bool:
    return classify(error) in {"transient", "quota"}


def used_fallback(provider: Provider) -> bool:
    seen = 0
    current: Any = provider
    while current is not None and seen < 8:
        if isinstance(current, FallbackProvider) and current.used_fallback:
            return True
        current = getattr(current, "inner", None) or getattr(current, "primary", None)
        seen += 1
    return False


class RetryingProvider(Provider):
    def __init__(
        self,
        inner: Provider,
        attempts: int = 3,
        base_delay: float = 0.8,
        should_stop: Callable[[], bool] | None = None,
        sleep: Callable[[float], Any] | None = None,
    ):
        self.inner = inner
        self.attempts = max(1, int(attempts))
        self.base_delay = max(0.0, float(base_delay))
        self.should_stop = should_stop
        self._sleep = sleep or asyncio.sleep
        self.name = inner.name
        self.model = inner.model
        self.supports_tools = inner.supports_tools
        self.offline = getattr(inner, "offline", False)
        self.last_attempts = 0

    async def aclose(self) -> None:
        await self.inner.aclose()

    async def probe(self) -> dict:
        probe = getattr(self.inner, "probe", None)
        if probe is None:
            return {"ok": False, "error": "no live probe for this provider"}
        return await probe()

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamEvent]:
        last_error = ""
        for attempt in range(1, self.attempts + 1):
            self.last_attempts = attempt
            emitted = False
            failed: str | None = None
            async for event in self.inner.stream(
                messages, tools, temperature=temperature, max_tokens=max_tokens
            ):
                if event.kind == "error":
                    failed = event.error
                    break
                if event.kind in {"text", "tool_call"}:
                    emitted = True
                yield event
            if failed is None:
                return
            last_error = failed
            if emitted or not retryable(failed) or attempt >= self.attempts:
                yield StreamEvent.fail(failed)
                return
            if self.should_stop and self.should_stop():
                yield StreamEvent.fail(failed)
                return
            delay = self.base_delay * (2 ** (attempt - 1))
            yield StreamEvent(kind="notice", text=f"provider error ({failed[:120]}), retrying in {delay:.1f}s")
            await self._sleep(delay)
        yield StreamEvent.fail(last_error or "provider failed")


class FallbackProvider(Provider):
    def __init__(self, primary: Provider, secondary: Provider):
        self.primary = primary
        self.secondary = secondary
        self.name = primary.name
        self.model = primary.model
        self.supports_tools = primary.supports_tools
        self.offline = getattr(primary, "offline", False)
        self.used_fallback = False

    async def aclose(self) -> None:
        await self.primary.aclose()
        await self.secondary.aclose()

    async def probe(self) -> dict:
        probe = getattr(self.primary, "probe", None)
        if probe is None:
            return {"ok": False, "error": "no live probe for this provider"}
        return await probe()

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamEvent]:
        emitted = False
        failed = ""
        async for event in self.primary.stream(
            messages, tools, temperature=temperature, max_tokens=max_tokens
        ):
            if event.kind == "error":
                failed = event.error
                break
            if event.kind in {"text", "tool_call"}:
                emitted = True
            yield event
        if not failed and emitted:
            return
        reason = failed or f"{self.primary.model} returned nothing"
        if emitted or classify(reason) not in FALLBACK_CLASSES:
            if failed:
                yield StreamEvent.fail(failed)
            return
        if not self.secondary.supports_tools and tools:
            yield StreamEvent(
                kind="notice",
                text=(
                    f"{self.primary.model} failed ({reason[:120]}); "
                    f"{self.secondary.model} has no native tool calls, so this turn continues in text mode"
                ),
            )
        else:
            yield StreamEvent(
                kind="notice",
                text=f"{self.primary.model} failed ({reason[:120]}); continuing on {self.secondary.model}",
            )
        self.used_fallback = True
        self.model = self.secondary.model
        self.supports_tools = self.secondary.supports_tools
        async for event in self.secondary.stream(
            messages, tools, temperature=temperature, max_tokens=max_tokens
        ):
            yield event
