from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Callable

from .base import Message, Provider, StreamEvent

log = logging.getLogger(__name__)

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

FAILED = {
    "ar": "حصلت مشكلة مؤقتة عندي ومش قادر أرد دلوقتي. جرّب تاني بعد شوية.",
    "en": "Something went wrong on my side and I can't answer right now. Try again in a moment.",
}

STILL_WORKING = {
    "ar": "لسه بشتغل على ده، محتاج شوية وقت كمان. اسألني تاني بعد لحظة.",
    "en": "Still working on this and it needs a bit more time. Ask me again in a moment.",
}


def user_prefers_arabic(messages: list[Message]) -> bool:
    for message in reversed(messages or []):
        if getattr(message, "role", "") == "user":
            text = getattr(message, "content", "") or ""
            return any("\u0600" <= ch <= "\u06ff" for ch in text)
    return False


def still_working_message(messages: list[Message]) -> str:
    return STILL_WORKING["ar" if user_prefers_arabic(messages) else "en"]


def failure_message(messages: list[Message]) -> str:
    """A line the user can read; provider detail never goes past this."""
    return FAILED["ar" if user_prefers_arabic(messages) else "en"]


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


async def _first_event(stream: AsyncIterator[StreamEvent], timeout: float, label: str):
    iterator = stream.__aiter__()
    if timeout <= 0:
        async for event in iterator:
            yield event
        return
    try:
        first = await asyncio.wait_for(iterator.__anext__(), timeout=timeout)
    except StopAsyncIteration:
        return
    except asyncio.TimeoutError:
        yield StreamEvent.fail(f"timed out after {timeout:.0f}s waiting for the first token from {label}")
        return
    yield first
    async for event in iterator:
        yield event


class RetryingProvider(Provider):
    def __init__(
        self,
        inner: Provider,
        attempts: int = 3,
        base_delay: float = 0.8,
        should_stop: Callable[[], bool] | None = None,
        sleep: Callable[[float], Any] | None = None,
        first_token_timeout: float = 0.0,
    ):
        self.inner = inner
        self.first_token_timeout = max(0.0, float(first_token_timeout))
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
            guard = 0.0 if isinstance(self.inner, FallbackProvider) else self.first_token_timeout
            async for event in _first_event(
                self.inner.stream(messages, tools, temperature=temperature, max_tokens=max_tokens),
                guard,
                self.name,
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
            log.warning("route error (%s), retrying in %.1fs", failed[:200], delay)
            yield StreamEvent(kind="notice", text="that route did not answer; trying again")
            await self._sleep(delay)
        yield StreamEvent.fail(last_error or "provider failed")


class FallbackProvider(Provider):
    def __init__(
        self,
        primary: Provider,
        secondary: Provider,
        first_token_timeout: float = 0.0,
        fallback_first_token_timeout: float = 0.0,
    ):
        self.primary = primary
        self.first_token_timeout = max(0.0, float(first_token_timeout))
        self.fallback_first_token_timeout = max(0.0, float(fallback_first_token_timeout))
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
        async for event in _first_event(
            self.primary.stream(messages, tools, temperature=temperature, max_tokens=max_tokens),
            self.first_token_timeout,
            self.primary.name,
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
        log.warning("primary route failed (%s); continuing on the backup route", reason[:200])
        if not self.secondary.supports_tools and tools:
            yield StreamEvent(
                kind="notice",
                text="the backup route has no native tool calls, so this turn continues in text mode",
            )
        else:
            yield StreamEvent(kind="notice", text="continuing on the backup route")
        self.used_fallback = True
        self.model = self.secondary.model
        self.supports_tools = self.secondary.supports_tools
        # When the primary is out of allowance there is no route behind the
        # backup, so it gets the full budget instead of the short one.
        budget = self.fallback_first_token_timeout
        if classify(reason) == "quota" and self.first_token_timeout > budget:
            budget = self.first_token_timeout
        async for event in self._secondary_events(
            messages, tools, temperature=temperature, max_tokens=max_tokens, timeout=budget
        ):
            yield event

    async def _secondary_events(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None,
        *,
        temperature: float,
        max_tokens: int,
        timeout: float | None = None,
    ) -> AsyncIterator[StreamEvent]:
        stream = self.secondary.stream(
            messages, tools, temperature=temperature, max_tokens=max_tokens
        )
        iterator = stream.__aiter__()
        if timeout is None:
            timeout = self.fallback_first_token_timeout
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if timeout > 0 and remaining <= 0:
                yield StreamEvent.say(still_working_message(messages))
                return
            try:
                event = await asyncio.wait_for(
                    iterator.__anext__(), timeout=remaining if timeout > 0 else None
                )
            except StopAsyncIteration:
                return
            except asyncio.TimeoutError:
                yield StreamEvent.say(still_working_message(messages))
                return
            if event.kind == "error":
                yield event
                return
            yield event
            if event.kind in {"text", "tool_call"}:
                break
        async for event in iterator:
            yield event
