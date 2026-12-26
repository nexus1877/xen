from __future__ import annotations

from ..config import Settings
from .base import Message, Provider, StreamEvent, ToolCall
from .cloudflare import CloudflareProvider
from .gemini import GeminiProvider
from .local_gguf import LocalGGUFProvider
from .openai_compat import OpenAICompatProvider
from .retry import FallbackProvider, RetryingProvider, classify, retryable
from .stub import StubProvider

__all__ = [
    "Message",
    "Provider",
    "StreamEvent",
    "ToolCall",
    "CloudflareProvider",
    "GeminiProvider",
    "LocalGGUFProvider",
    "OpenAICompatProvider",
    "StubProvider",
    "RetryingProvider",
    "FallbackProvider",
    "classify",
    "retryable",
    "build_provider",
]


def _raw_provider(settings: Settings, name: str, role: str, model: str = "") -> Provider:
    chosen = model or settings.model_for_provider(name, role)
    if name == "cloudflare":
        return CloudflareProvider(
            account_id=settings.cf_account_id,
            api_token=settings.cf_api_token,
            model=chosen,
            base_url=settings.cf_base_url,
            lora=settings.cf_lora,
        )
    if name == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            base_url=settings.gemini_base_url,
            model=chosen,
        )
    if name == "openai":
        return OpenAICompatProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=model or settings.openai_model,
        )
    if name == "local":
        return LocalGGUFProvider(
            model_path=settings.local_model_path,
            n_ctx=settings.local_n_ctx,
            n_threads=settings.local_n_threads,
            native_tools=settings.local_native_tools,
        )
    if name == "stub":
        return StubProvider(role=role)
    raise ValueError(f"unknown provider: {name}")


def build_provider(
    settings: Settings,
    provider_name: str | None = None,
    role: str = "executor",
    *,
    retries: bool = True,
    fallback: bool = True,
    should_stop=None,
) -> Provider:
    name = (provider_name or settings.resolved_provider()).lower()
    provider = _raw_provider(settings, name, role)
    if fallback:
        provider = _with_fallback(settings, provider, name, role)
    if retries and settings.provider_retries > 0:
        provider = RetryingProvider(
            provider,
            attempts=settings.provider_retries + 1,
            base_delay=settings.retry_base_delay,
            should_stop=should_stop,
        )
    return provider


def _with_fallback(settings: Settings, provider: Provider, name: str, role: str) -> Provider:
    secondary: Provider | None = None
    other = (settings.fallback_provider or "").strip().lower()
    if other and other != name and settings.provider_ready(other):
        secondary = _raw_provider(settings, other, role)
    if secondary is None and settings.fallback_model and name in {"cloudflare", "openai", "gemini"}:
        secondary = _raw_provider(settings, name, role, model=settings.fallback_model)
    if secondary is None:
        return provider
    return FallbackProvider(
        provider,
        secondary,
        first_token_timeout=settings.first_token_timeout,
        fallback_first_token_timeout=settings.fallback_first_token_timeout,
    )
