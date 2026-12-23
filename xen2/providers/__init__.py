from __future__ import annotations

from ..config import Settings
from .base import Message, Provider, StreamEvent, ToolCall
from .cloudflare import CloudflareProvider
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
    if name == "cloudflare":
        return CloudflareProvider(
            account_id=settings.cf_account_id,
            api_token=settings.cf_api_token,
            model=model or settings.model_for(role),
            base_url=settings.cf_base_url,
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
    if fallback and settings.fallback_model and name in {"cloudflare", "openai"}:
        secondary = _raw_provider(settings, name, role, model=settings.fallback_model)
        provider = FallbackProvider(provider, secondary)
    if retries and settings.provider_retries > 0:
        provider = RetryingProvider(
            provider,
            attempts=settings.provider_retries + 1,
            base_delay=settings.retry_base_delay,
            should_stop=should_stop,
        )
    return provider
