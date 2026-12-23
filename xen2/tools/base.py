from __future__ import annotations

import asyncio
import difflib
import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..budget import Budget
from ..config import Settings
from ..runrecord import RunRecord
from ..skills import SkillRegistry


class ToolError(Exception):
    pass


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
        if max_chars > 0 and len(body) > max_chars:
            head_len = int(max_chars * 0.6)
            tail_len = max_chars - head_len
            cut = len(body) - max_chars
            body = f"{body[:head_len]}\n\n... [{cut} chars cut] ...\n\n{body[-tail_len:]}"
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
    budget: Budget | None = None
    should_stop: Callable[[], bool] | None = None

    def resolve(self, raw_path: str) -> Path:
        if not raw_path or not str(raw_path).strip():
            raise ToolError("path is required")
        candidate = Path(str(raw_path).strip())
        resolved = candidate.resolve() if candidate.is_absolute() else (self.workspace / candidate).resolve()
        root = self.workspace.resolve()
        if resolved != root and root not in resolved.parents:
            raise ToolError(f"path escapes the workspace: {raw_path}")
        return resolved

    def rel(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.workspace.resolve()))
        except ValueError:
            return str(path)

    def stopping(self) -> bool:
        return bool(self.should_stop and self.should_stop())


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
        readonly: bool = False,
    ):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.handler = handler
        self.tags = tags
        self.timeout = timeout
        self.readonly = readonly

    def spec(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def coerce(self, arguments: dict) -> dict:
        properties = (self.parameters or {}).get("properties") or {}
        out: dict[str, Any] = {}
        for key, value in (arguments or {}).items():
            if key == "__raw__":
                continue
            schema = properties.get(key) or {}
            kind = schema.get("type")
            if kind == "integer" and isinstance(value, str) and value.strip().lstrip("-").isdigit():
                value = int(value.strip())
            elif kind == "number" and isinstance(value, str):
                try:
                    value = float(value)
                except ValueError:
                    pass
            elif kind == "boolean" and isinstance(value, str):
                value = value.strip().lower() in {"1", "true", "yes", "on"}
            elif kind == "array" and isinstance(value, str):
                value = [item.strip() for item in value.split(",") if item.strip()]
            out[key] = value
        return out

    async def run(self, ctx: ToolContext, arguments: dict) -> ToolResult:
        kwargs = self.coerce(dict(arguments or {}))
        try:
            signature = inspect.signature(self.handler)
            accepted = {k: v for k, v in kwargs.items() if k in signature.parameters and k != "ctx"}
            unknown = [k for k in kwargs if k not in signature.parameters and k != "ctx"]
            missing = [
                name
                for name, param in signature.parameters.items()
                if param.default is inspect.Parameter.empty
                and name not in accepted
                and name != "ctx"
                and param.kind is not inspect.Parameter.VAR_KEYWORD
            ]
            if missing:
                hint = f" (ignored unknown: {', '.join(unknown)})" if unknown else ""
                return ToolResult(ok=False, output=f"missing required argument(s): {', '.join(missing)}{hint}")
            result = self.handler(ctx, **accepted)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=self.timeout)
            return result
        except asyncio.TimeoutError:
            return ToolResult(ok=False, output=f"{self.name} timed out after {self.timeout:.0f}s")
        except asyncio.CancelledError:
            raise
        except ToolError as exc:
            return ToolResult(ok=False, output=str(exc))
        except Exception as exc:
            return ToolResult(ok=False, output=f"{type(exc).__name__}: {exc}")


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools = {tool.name: tool for tool in tools}

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def subset(self, names) -> "ToolRegistry":
        wanted = set(names)
        return ToolRegistry([tool for name, tool in self._tools.items() if name in wanted])

    def specs(self) -> list[dict]:
        return [tool.spec() for tool in self._tools.values()]

    def readonly(self, name: str) -> bool:
        tool = self._tools.get(name)
        return bool(tool and tool.readonly)

    def tags(self, name: str) -> tuple[str, ...]:
        tool = self._tools.get(name)
        return tool.tags if tool else ()

    async def run(self, name: str, arguments: dict, ctx: ToolContext) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            close = difflib.get_close_matches(name, list(self._tools), n=3, cutoff=0.4)
            if not close:
                close = [n for n in self._tools if n.startswith(name[:4])][:3]
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            return ToolResult(
                ok=False,
                output=f"unknown tool '{name}'.{hint} Available: {', '.join(self._tools)}",
            )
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
