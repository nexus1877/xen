from __future__ import annotations

import json
from dataclasses import dataclass, field

from .providers.base import Message


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def message_tokens(message: Message) -> int:
    total = estimate_tokens(message.content)
    for call in message.tool_calls:
        total += estimate_tokens(call.name) + estimate_tokens(json.dumps(call.arguments, ensure_ascii=False))
    return total + 4


def conversation_tokens(messages: list[Message]) -> int:
    return sum(message_tokens(message) for message in messages)


@dataclass
class CompactReport:
    dropped: int = 0
    compacted: int = 0
    before_tokens: int = 0
    after_tokens: int = 0
    ledger: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.dropped > 0 or self.compacted > 0

    def notice(self) -> str:
        parts = []
        if self.dropped:
            parts.append(f"{self.dropped} older message(s) dropped")
        if self.compacted:
            parts.append(f"{self.compacted} tool output(s) shortened")
        if not parts:
            return ""
        return (
            f"context window: {' and '.join(parts)} to stay inside "
            f"{self.before_tokens}->{self.after_tokens} estimated tokens"
        )


class ContextWindow:
    def __init__(
        self,
        max_tokens: int = 14000,
        keep_recent: int = 6,
        compact_tool_chars: int = 600,
        reserve_output_tokens: int = 1200,
    ):
        self.max_tokens = max(2000, int(max_tokens))
        self.keep_recent = max(2, int(keep_recent))
        self.compact_tool_chars = max(200, int(compact_tool_chars))
        self.reserve_output_tokens = max(0, int(reserve_output_tokens))

    def budget(self) -> int:
        return max(1000, self.max_tokens - self.reserve_output_tokens)

    def fit(self, messages: list[Message]) -> tuple[list[Message], CompactReport]:
        report = CompactReport(before_tokens=conversation_tokens(messages))
        if len(messages) <= 2:
            report.after_tokens = report.before_tokens
            return list(messages), report

        budget = self.budget()
        if report.before_tokens <= budget:
            report.after_tokens = report.before_tokens
            return list(messages), report

        head = messages[:2]
        body = messages[2:]
        units = _units(body)

        keep: list[list[Message]] = []
        used = conversation_tokens(head)
        recent_slots = 0
        for unit in reversed(units):
            cost = conversation_tokens(unit)
            if used + cost <= budget or recent_slots < self.keep_recent:
                keep.append(unit)
                used += cost
                recent_slots += len(unit)
                continue
            compacted = _compact_unit(unit, self.compact_tool_chars)
            compact_cost = conversation_tokens(compacted)
            if used + compact_cost <= budget:
                keep.append(compacted)
                report.compacted += sum(1 for m in unit if m.role == "tool")
                report.ledger.append(_ledger_line(unit))
                used += compact_cost
                continue
            report.dropped += len(unit)
            report.ledger.append(_ledger_line(unit))

        rebuilt = list(head)
        for unit in reversed(keep):
            rebuilt.extend(unit)
        report.after_tokens = conversation_tokens(rebuilt)
        return rebuilt, report


def _units(body: list[Message]) -> list[list[Message]]:
    units: list[list[Message]] = []
    current: list[Message] = []
    for message in body:
        if message.role == "assistant" and message.tool_calls:
            if current:
                units.append(current)
            current = [message]
            continue
        if message.role == "tool" and current and current[-1].role in {"assistant", "tool"}:
            current.append(message)
            continue
        if current:
            units.append(current)
        current = [message]
    if current:
        units.append(current)
    return units


def _compact_unit(unit: list[Message], limit: int) -> list[Message]:
    out: list[Message] = []
    for message in unit:
        if message.role == "tool" and len(message.content) > limit:
            head = message.content[: int(limit * 0.7)].rstrip()
            tail = message.content[-int(limit * 0.25):].strip()
            out.append(
                Message(
                    "tool",
                    f"{head}\n[... {len(message.content) - limit} chars cut ...]\n{tail}",
                    tool_call_id=message.tool_call_id,
                    name=message.name,
                )
            )
            continue
        out.append(message)
    return out


def _ledger_line(unit: list[Message]) -> str:
    names = [message.name for message in unit if message.role == "tool" and message.name]
    texts = [message.content for message in unit if message.role == "assistant" and message.content]
    label = ", ".join(dict.fromkeys(names)) if names else "a model turn"
    first = texts[0].strip().splitlines()[0][:120] if texts else ""
    return f"{label}: {first}" if first else label


def ledger_block(ledger: list[str], limit: int = 12) -> str:
    if not ledger:
        return ""
    lines = [f"- {line}" for line in ledger[-limit:]]
    return "## Earlier in this run (compacted to save context)\n\n" + "\n".join(lines)
