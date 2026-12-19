"""Xen 2.0 configuration.

Everything is read from the environment so the same image runs locally, on
Render, and inside the tests. No config file is required.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return default if value is None else value.strip()


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    raw = _env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # model
    provider: str = "auto"
    model: str = ""
    temperature: float = 0.2
    max_tokens: int = 1600

    # multi-model thinking: planner + executor on one model, critic on another
    mode: str = "multi"  # multi | single
    planner_model: str = "@cf/zai-org/glm-5.3"
    executor_model: str = "@cf/zai-org/glm-5.3"
    critic_model: str = "@cf/openai/gpt-oss-120b"
    verifier_model: str = "@cf/mistralai/mistral-small-3.1-24b-instruct"
    critic_rounds: int = 3
    critic_max_tokens: int = 900

    # loop
    max_steps: int = 24
    max_nudges: int = 3
    tool_timeout: int = 90
    memory_limit_mb: int = 320
    max_output_chars: int = 8000

    # paths
    workspace: Path = field(default_factory=lambda: Path(_env("XEN_WORKSPACE", "/tmp/xen-workspace")))
    data_dir: Path = field(default_factory=lambda: Path(_env("XEN_DATA_DIR", "/tmp/xen-data")))
    skills_dir: Path = field(default_factory=lambda: Path(_env("XEN_SKILLS_DIR", str(PACKAGE_ROOT / "skills"))))
    extra_skill_dirs: list[Path] = field(default_factory=list)

    # Cloudflare Workers AI
    cf_account_id: str = field(default_factory=lambda: _env("CLOUDFLARE_ACCOUNT_ID"))
    cf_api_token: str = field(default_factory=lambda: _env("CLOUDFLARE_API_TOKEN"))
    cf_model: str = field(default_factory=lambda: _env("XEN_CF_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"))
    cf_base_url: str = field(default_factory=lambda: _env("XEN_CF_BASE_URL", "https://api.cloudflare.com/client/v4"))

    # any OpenAI-compatible endpoint
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    openai_model: str = field(default_factory=lambda: _env("XEN_OPENAI_MODEL", "gpt-4o-mini"))

    # local GGUF through llama-cpp-python
    local_model_path: str = field(default_factory=lambda: _env("XEN_LOCAL_MODEL"))
    local_n_ctx: int = field(default_factory=lambda: _int("XEN_LOCAL_CTX", 4096))
    local_n_threads: int = field(default_factory=lambda: _int("XEN_LOCAL_THREADS", 2))
    local_native_tools: bool = field(default_factory=lambda: _bool("XEN_LOCAL_NATIVE_TOOLS", False))

    # browser
    browser_backend: str = field(default_factory=lambda: _env("XEN_BROWSER_BACKEND", "http").lower())
    chrome_path: str = field(default_factory=lambda: _env("XEN_CHROME_PATH", "google-chrome"))

    # app
    auth_token: str = field(default_factory=lambda: _env("XEN_APP_TOKEN"))
    cors_origin: str = field(default_factory=lambda: _env("XEN_CORS_ORIGIN", "*"))

    def resolved_provider(self) -> str:
        """Which provider actually gets built.

        ``auto`` prefers the user's own Cloudflare account (free tier, no
        local memory), then a local GGUF, then any OpenAI-compatible key,
        and only then the stub.
        """
        name = (self.provider or "auto").lower()
        if name != "auto":
            return name
        if self.cf_account_id and self.cf_api_token:
            return "cloudflare"
        if self.local_model_path and Path(self.local_model_path).exists():
            return "local"
        if self.openai_api_key:
            return "openai"
        return "stub"

    def ensure_dirs(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "runs").mkdir(parents=True, exist_ok=True)

    def public(self) -> dict:
        """What is safe to show in the UI."""
        return {
            "provider": self.resolved_provider(),
            "model": self.model_name(),
            "mode": "multi" if self.multi_model() else "single",
            "planner_model": self.model_for("planner"),
            "executor_model": self.model_for("executor"),
            "critic_model": self.model_for("critic"),
            "verifier_model": self.model_for("verifier"),
            "critic_rounds": self.critic_rounds,
            "workspace": str(self.workspace),
            "max_steps": self.max_steps,
            "browser_backend": self.browser_backend,
            "skills_dir": str(self.skills_dir),
        }

    def model_for(self, role: str) -> str:
        """Which model plays a role. IDs are config so they can be swapped."""
        name = self.resolved_provider()
        if name == "cloudflare":
            return {
                "planner": self.planner_model,
                "executor": self.executor_model,
                "critic": self.critic_model,
                "verifier": self.verifier_model,
            }.get(role, self.executor_model)
        if name == "openai":
            return self.openai_model
        if name == "local":
            return Path(self.local_model_path).name or "local-gguf"
        return "stub-policy-v1"

    def multi_model(self) -> bool:
        """Multi-model needs a provider that can address several models."""
        return self.mode == "multi" and self.resolved_provider() in {"cloudflare", "stub"}

    def model_name(self) -> str:
        name = self.resolved_provider()
        if name == "cloudflare":
            return self.cf_model
        if name == "openai":
            return self.openai_model
        if name == "local":
            return Path(self.local_model_path).name or "local-gguf"
        return "stub"


def load_settings(**overrides) -> Settings:
    settings = Settings(
        provider=_env("XEN_PROVIDER", "auto"),
        temperature=_float("XEN_TEMPERATURE", 0.2),
        max_tokens=_int("XEN_MAX_TOKENS", 1600),
        max_steps=_int("XEN_MAX_STEPS", 24),
        tool_timeout=_int("XEN_TOOL_TIMEOUT", 90),
        mode=_env("XEN_MODE", "multi").lower(),
        planner_model=_env("XEN_PLANNER_MODEL", "@cf/zai-org/glm-5.3"),
        executor_model=_env("XEN_EXECUTOR_MODEL", "@cf/zai-org/glm-5.3"),
        critic_model=_env("XEN_CRITIC_MODEL", "@cf/openai/gpt-oss-120b"),
        verifier_model=_env("XEN_VERIFIER_MODEL", "@cf/mistralai/mistral-small-3.1-24b-instruct"),
        critic_rounds=_int("XEN_CRITIC_ROUNDS", 3),
        memory_limit_mb=_int("XEN_MEMORY_LIMIT_MB", 320),
        max_output_chars=_int("XEN_MAX_OUTPUT_CHARS", 8000),
    )
    extra = _env("XEN_EXTRA_SKILLS_DIR")
    if extra:
        settings.extra_skill_dirs = [Path(p) for p in extra.split(os.pathsep) if p.strip()]
    for key, value in overrides.items():
        if value is not None:
            setattr(settings, key, value)
    settings.workspace = Path(settings.workspace)
    settings.data_dir = Path(settings.data_dir)
    settings.skills_dir = Path(settings.skills_dir)
    settings.ensure_dirs()
    return settings
