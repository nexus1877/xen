from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""
    truncated: bool = False

    def as_openai(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": self.raw_arguments or json.dumps(self.arguments, ensure_ascii=False),
            },
        }


@dataclass
class Message:
    role: str
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None

    def as_openai(self) -> dict[str, Any]:
        if self.role == "tool":
            return {"role": "tool", "tool_call_id": self.tool_call_id or "", "content": self.content}
        if self.role == "assistant" and self.tool_calls:
            return {
                "role": "assistant",
                "content": self.content or None,
                "tool_calls": [call.as_openai() for call in self.tool_calls],
            }
        return {"role": self.role, "content": self.content}

    def copy(self) -> "Message":
        return Message(
            role=self.role,
            content=self.content,
            tool_calls=list(self.tool_calls),
            tool_call_id=self.tool_call_id,
            name=self.name,
        )


@dataclass
class StreamEvent:
    kind: str
    text: str = ""
    tool_call: ToolCall | None = None
    usage: dict[str, int] = field(default_factory=dict)
    error: str = ""

    @classmethod
    def say(cls, text: str) -> "StreamEvent":
        return cls(kind="text", text=text)

    @classmethod
    def call(cls, tool_call: ToolCall) -> "StreamEvent":
        return cls(kind="tool_call", tool_call=tool_call)

    @classmethod
    def fail(cls, error: str) -> "StreamEvent":
        return cls(kind="error", error=error)

    @classmethod
    def note(cls, text: str) -> "StreamEvent":
        return cls(kind="notice", text=text)


class Provider:
    name: str = "provider"
    model: str = ""
    supports_tools: bool = True
    offline: bool = False

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamEvent]:
        raise NotImplementedError
        yield StreamEvent.fail("provider did not implement stream()")

    async def aclose(self) -> None:
        return None

    def describe(self) -> dict[str, Any]:
        return {"provider": self.name, "model": self.model, "supports_tools": self.supports_tools}


class ProviderError(RuntimeError):
    pass
