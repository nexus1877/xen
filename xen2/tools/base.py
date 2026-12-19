"""Tool plumbing: one schema shape, one result shape, one registry."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..config import Settings
from ..runrecord import RunRecord
from ..skills import SkillRegistry


class ToolError(Exception):
    """Raised by a tool when the request itself is wrong (bad path, bad args)."""


@dataclass
class ToolResult:
    ok: bool
    output: str
    meta: dict = field(default_factory=dict)

    def render(self, max_chars: int = 8000) -> str:
        head = "ok" if self.ok else "failed"
        extra = ""
        if "exit_code" in self.meta:
            extra += f" exit_code: {self.meta['exit_code']}"
        if "duration" in self.meta:
            extra += f" duration: {self.meta['duration']}s"
        body = self.output or "(no output)"
        if len(body) > max_chars:
            head_len = int(max_chars * 0.6)
            tail_len = max_chars - head_len
            body = f"{body[:head_len]}\n\n... [{len(self.output) - max_chars} chars cut] ...\n\n{body[-tail_len:]}"
        return f"{head}{extra}\n{body}"


@dataclass
class ToolContext:
    workspace: Path
    settings: Settings
    run: RunRecord
    skills: SkillRegistry
    kb: Any = None
    notes: dict[str, str] = field(default_factory=dict)
    scratch: dict[str, Any] = field(default_factory=dict)

    def resolve(self, raw_path: str) -> Path:
        """Resolve a user-supplied path, refusing anything outside the workspace."""
        if not raw_path:
            raise ToolError("path is required")
        candidate = Path(raw_path)
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            resolved = (self.workspace / candidate).resolve()
        root = self.workspace.resolve()
        if resolved != root and root not in resolved.parents:
            raise ToolError(f"path escapes the workspace: {raw_path}")
        return resolved

    def rel(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.workspace.resolve()))
        except ValueError:
            return str(path)


Handler = Callable[..., Awaitable[ToolResult] | ToolResult]


class Tool:
    def __init__(
        self,
        name: str,
        description: str,
        parameters: dict,
        handler: Handler,
        *,
        tags: tuple[str, ...] = (),
        timeout: float = 120.0,
    ):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.handler = handler
        self.tags = tags
        self.timeout = timeout

    def spec(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    async def run(self, ctx: ToolContext, arguments: dict) -> ToolResult:
        kwargs = dict(arguments or {})
        kwargs.pop("__raw__", None)
        try:
            signature = inspect.signature(self.handler)
            accepted = {
                k: v
                for k, v in kwargs.items()
                if k in signature.parameters and k != "ctx"
            }
            missing = [
                name
                for name, param in signature.parameters.items()
                if param.default is inspect.Parameter.empty
                and name not in accepted
                and name != "ctx"
                and param.kind is not inspect.Parameter.VAR_KEYWORD
            ]
            if missing:
                return ToolResult(ok=False, output=f"missing required argument(s): {', '.join(missing)}")
            result = self.handler(ctx, **accepted)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=self.timeout)
            return result
        except asyncio.TimeoutError:
            return ToolResult(ok=False, output=f"{self.name} timed out after {self.timeout:.0f}s")
        except ToolError as exc:
            return ToolResult(ok=False, output=str(exc))
        except Exception as exc:  # noqa: BLE001 - a tool bug must not kill the run
            return ToolResult(ok=False, output=f"{type(exc).__name__}: {exc}")


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools = {tool.name: tool for tool in tools}

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[dict]:
        return [tool.spec() for tool in self._tools.values()]

    async def run(self, name: str, arguments: dict, ctx: ToolContext) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            close = [n for n in self._tools if n.startswith(name[:4])][:5]
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            return ToolResult(ok=False, output=f"unknown tool '{name}'.{hint} Available: {', '.join(self._tools)}")
        return await tool.run(ctx, arguments)


def schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
