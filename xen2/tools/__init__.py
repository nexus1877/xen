from __future__ import annotations

from . import core, files, kb, sandbox, web
from .base import Tool, ToolContext, ToolError, ToolRegistry, ToolResult

__all__ = ["Tool", "ToolContext", "ToolError", "ToolRegistry", "ToolResult", "build_registry"]


def build_registry() -> ToolRegistry:
    tools: list[Tool] = []
    tools.extend(core.build_tools())
    tools.extend(sandbox.build_tools())
    tools.extend(files.build_tools())
    tools.extend(web.build_tools())
    tools.extend(kb.build_tools())
    return ToolRegistry(tools)
