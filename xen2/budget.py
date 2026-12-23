from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Budget:
    max_steps: int = 0
    max_tokens: int = 0
    steps: int = 0
    tokens: int = 0
    per_role: dict = field(default_factory=dict)

    def spend_step(self, count: int = 1) -> None:
        self.steps += max(0, int(count))

    def spend_tokens(self, usage: dict, role: str = "") -> None:
        if not usage:
            return
        used = int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)
        self.tokens += used
        if role:
            slot = self.per_role.setdefault(role, {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0})
            slot["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
            slot["completion_tokens"] += int(usage.get("completion_tokens") or 0)
            slot["calls"] += 1

    def steps_left(self, fallback: int) -> int:
        if self.max_steps <= 0:
            return fallback
        return max(0, self.max_steps - self.steps)

    def tokens_left(self) -> int | None:
        if self.max_tokens <= 0:
            return None
        return max(0, self.max_tokens - self.tokens)

    def exhausted(self) -> str:
        if self.max_steps > 0 and self.steps >= self.max_steps:
            return f"step budget of {self.max_steps} model turns across the whole run ran out"
        if self.max_tokens > 0 and self.tokens >= self.max_tokens:
            return f"token budget of {self.max_tokens} ran out"
        return ""

    def as_dict(self) -> dict:
        return {
            "steps": self.steps,
            "max_steps": self.max_steps,
            "tokens": self.tokens,
            "max_tokens": self.max_tokens,
            "per_role": self.per_role,
        }
