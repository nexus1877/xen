"""Provider factory. One call, one interface, whatever is configured."""

from __future__ import annotations

from ..config import Settings
from .base import Message, Provider, StreamEvent, ToolCall
from .cloudflare import CloudflareProvider
from .local_gguf import LocalGGUFProvider
from .openai_compat import OpenAICompatProvider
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
    "build_provider",
]


def build_provider(settings: Settings, provider_name: str | None = None, role: str = "executor") -> Provider:
    """Build the provider for a role.

    ``role`` picks the model on providers that can address several models
    (Workers AI) and the script on the stub. Model ids live in config.
    """
    name = (provider_name or settings.resolved_provider()).lower()
    if name == "cloudflare":
        return CloudflareProvider(
            account_id=settings.cf_account_id,
            api_token=settings.cf_api_token,
            model=settings.model_for(role),
            base_url=settings.cf_base_url,
        )
    if name == "openai":
        return OpenAICompatProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.openai_model,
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
