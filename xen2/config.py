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
    provider: str = "auto"
    model: str = ""
    temperature: float = 0.2
    max_tokens: int = 1600

    mode: str = "multi"
    planner_model: str = "@cf/zai-org/glm-5.3"
    executor_model: str = "@cf/zai-org/glm-5.3"
    critic_model: str = "@cf/openai/gpt-oss-120b"
    verifier_model: str = "@cf/mistralai/mistral-small-3.1-24b-instruct"
    critic_rounds: int = 3
    critic_max_tokens: int = 900

    max_steps: int = 24
    max_nudges: int = 3
    tool_timeout: int = 90
    memory_limit_mb: int = 320
    max_output_chars: int = 8000
    max_total_steps: int = 0
    max_total_tokens: int = 0
    run_timeout: int = 1800
    max_concurrent_runs: int = 1
    heartbeat_seconds: int = 15

    context_tokens: int = 14000
    context_keep_recent: int = 6
    compact_tool_chars: int = 600

    provider_retries: int = 2
    first_token_timeout: float = 45.0
    fallback_first_token_timeout: float = 25.0
    retry_base_delay: float = 0.8
    fallback_model: str = ""
    fallback_provider: str = ""

    max_write_bytes: int = 2_000_000
    web_max_bytes: int = 2_000_000
    web_timeout: int = 30
    search_backend: str = "duckduckgo"
    search_results: int = 6

    workspace: Path = field(default_factory=lambda: Path(_env("XEN_WORKSPACE", "/tmp/xen-workspace")))
    data_dir: Path = field(default_factory=lambda: Path(_env("XEN_DATA_DIR", "/tmp/xen-data")))
    skills_dir: Path = field(default_factory=lambda: Path(_env("XEN_SKILLS_DIR", str(PACKAGE_ROOT / "skills"))))
    extra_skill_dirs: list[Path] = field(default_factory=list)

    cf_account_id: str = field(default_factory=lambda: _env("CLOUDFLARE_ACCOUNT_ID"))
    cf_api_token: str = field(default_factory=lambda: _env("CLOUDFLARE_API_TOKEN"))
    cf_model: str = field(default_factory=lambda: _env("XEN_CF_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"))
    cf_lora: str = field(default_factory=lambda: _env("XEN_CF_LORA"))
    cf_base_url: str = field(default_factory=lambda: _env("XEN_CF_BASE_URL", "https://api.cloudflare.com/client/v4"))

    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY"))
    gemini_base_url: str = field(
        default_factory=lambda: _env("XEN_GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
    )
    gemini_model: str = field(default_factory=lambda: _env("XEN_GEMINI_MODEL", "gemini-helium"))
    gemini_planner_model: str = field(default_factory=lambda: _env("XEN_GEMINI_PLANNER_MODEL"))
    gemini_executor_model: str = field(default_factory=lambda: _env("XEN_GEMINI_EXECUTOR_MODEL"))
    gemini_critic_model: str = field(default_factory=lambda: _env("XEN_GEMINI_CRITIC_MODEL"))
    gemini_verifier_model: str = field(default_factory=lambda: _env("XEN_GEMINI_VERIFIER_MODEL"))

    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    openai_model: str = field(default_factory=lambda: _env("XEN_OPENAI_MODEL", "gpt-4o-mini"))

    local_model_path: str = field(default_factory=lambda: _env("XEN_LOCAL_MODEL"))
    local_n_ctx: int = field(default_factory=lambda: _int("XEN_LOCAL_CTX", 4096))
    local_n_threads: int = field(default_factory=lambda: _int("XEN_LOCAL_THREADS", 2))
    local_native_tools: bool = field(default_factory=lambda: _bool("XEN_LOCAL_NATIVE_TOOLS", False))

    browser_backend: str = field(default_factory=lambda: _env("XEN_BROWSER_BACKEND", "http").lower())
    chrome_path: str = field(default_factory=lambda: _env("XEN_CHROME_PATH", "google-chrome"))

    auth_token: str = field(default_factory=lambda: _env("XEN_APP_TOKEN"))
    cors_origin: str = field(default_factory=lambda: _env("XEN_CORS_ORIGIN", "*"))

    def provider_ready(self, name: str) -> bool:
        name = (name or "").lower()
        if name == "cloudflare":
            return bool(self.cf_account_id and self.cf_api_token)
        if name == "gemini":
            return bool(self.gemini_api_key)
        if name == "openai":
            return bool(self.openai_api_key)
        if name == "local":
            return bool(self.local_model_path and Path(self.local_model_path).exists())
        if name == "stub":
            return True
        return False

    def resolved_provider(self) -> str:
        name = (self.provider or "auto").lower()
        if name != "auto":
            return name
        if self.cf_account_id and self.cf_api_token:
            return "cloudflare"
        if self.gemini_api_key:
            return "gemini"
        if self.local_model_path and Path(self.local_model_path).exists():
            return "local"
        if self.openai_api_key:
            return "openai"
        return "stub"

    def resolved_fallback(self) -> str:
        primary = self.resolved_provider()
        wanted = (self.fallback_provider or "").strip().lower()
        if wanted and wanted != primary and self.provider_ready(wanted):
            return wanted
        if not wanted:
            for candidate in ("gemini", "openai", "cloudflare"):
                if candidate != primary and self.provider_ready(candidate):
                    return candidate
        return ""

    def ensure_dirs(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "runs").mkdir(parents=True, exist_ok=True)

    def public(self) -> dict:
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
            "max_total_steps": self.max_total_steps,
            "context_tokens": self.context_tokens,
            "max_concurrent_runs": self.max_concurrent_runs,
            "browser_backend": self.browser_backend,
            "search_backend": self.search_backend,
            "skills_dir": str(self.skills_dir),
            "fallback_provider": self.resolved_fallback(),
            "fallback_model": self.fallback_model,
            "providers": {
                "cloudflare": self.provider_ready("cloudflare"),
                "gemini": self.provider_ready("gemini"),
                "openai": self.provider_ready("openai"),
                "local": self.provider_ready("local"),
            },
        }

    def model_for(self, role: str) -> str:
        return self.model_for_provider(self.resolved_provider(), role)

    def model_for_provider(self, name: str, role: str) -> str:
        name = (name or "").lower()
        if name == "cloudflare":
            return {
                "planner": self.planner_model,
                "executor": self.executor_model,
                "critic": self.critic_model,
                "verifier": self.verifier_model,
            }.get(role, self.executor_model)
        if name == "gemini":
            per_role = {
                "planner": self.gemini_planner_model,
                "executor": self.gemini_executor_model,
                "critic": self.gemini_critic_model,
                "verifier": self.gemini_verifier_model,
            }
            return per_role.get(role) or self.gemini_model
        if name == "openai":
            return self.openai_model
        if name == "local":
            return Path(self.local_model_path).name or "local-gguf"
        return "stub-policy-v1"

    def multi_model(self) -> bool:
        return self.mode == "multi" and self.resolved_provider() in {"cloudflare", "gemini", "stub"}

    def model_name(self) -> str:
        name = self.resolved_provider()
        if name == "cloudflare":
            return self.cf_model
        if name == "gemini":
            return self.gemini_model
        if name == "openai":
            return self.openai_model
        if name == "local":
            return Path(self.local_model_path).name or "local-gguf"
        return "stub"

    def step_budget(self) -> int:
        return self.max_total_steps if self.max_total_steps > 0 else 0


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
        max_total_steps=_int("XEN_MAX_TOTAL_STEPS", 0),
        max_total_tokens=_int("XEN_MAX_TOTAL_TOKENS", 0),
        run_timeout=_int("XEN_RUN_TIMEOUT", 1800),
        max_concurrent_runs=_int("XEN_MAX_CONCURRENT_RUNS", 1),
        heartbeat_seconds=_int("XEN_HEARTBEAT_SECONDS", 15),
        context_tokens=_int("XEN_CONTEXT_TOKENS", 14000),
        context_keep_recent=_int("XEN_CONTEXT_KEEP_RECENT", 6),
        compact_tool_chars=_int("XEN_COMPACT_TOOL_CHARS", 600),
        provider_retries=_int("XEN_PROVIDER_RETRIES", 2),
        first_token_timeout=_float("XEN_FIRST_TOKEN_TIMEOUT", 45.0),
        fallback_first_token_timeout=_float("XEN_FALLBACK_FIRST_TOKEN_TIMEOUT", 25.0),
        retry_base_delay=_float("XEN_RETRY_BASE_DELAY", 0.8),
        fallback_model=_env("XEN_FALLBACK_MODEL"),
        fallback_provider=_env("XEN_FALLBACK_PROVIDER"),
        max_write_bytes=_int("XEN_MAX_WRITE_BYTES", 2_000_000),
        web_max_bytes=_int("XEN_WEB_MAX_BYTES", 2_000_000),
        web_timeout=_int("XEN_WEB_TIMEOUT", 30),
        search_backend=_env("XEN_SEARCH_BACKEND", "duckduckgo").lower(),
        search_results=_int("XEN_SEARCH_RESULTS", 6),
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
