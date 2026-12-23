from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Awaitable, Callable

from .budget import Budget
from .config import Settings
from .context import ContextWindow, ledger_block
from .prompt import render_system_prompt
from .providers.base import Message, Provider, ToolCall
from .runrecord import RunRecord
from .skills import SkillRegistry
from .tools import ToolContext, ToolRegistry, ToolResult

Emit = Callable[[dict], Awaitable[None]]

TOOL_FENCE_RE = re.compile(r"```(?:tool)\s*.*?```", re.DOTALL)

CONTINUE_NUDGE = (
    "You stopped without finishing. Take the next concrete action with a tool, or call `finish` "
    "if the task is genuinely complete and verified."
)

REPAIR_NUDGE = (
    "The last `{tool}` call failed:\n\n{output}\n\n"
    "Diagnose the cause from this output, make the smallest fix, and re-run the same check. "
    "Do not call `finish` while a command you ran is still failing."
)

STEP_BUDGET_NUDGE = (
    "You have used {used} of {total} turns for this run. Stop exploring: finish the work you have, "
    "verify it, and call `finish` with an honest summary."
)


def _json_object(text: str, start: int) -> tuple[dict | None, int]:
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                chunk = text[start : index + 1]
                try:
                    parsed = json.loads(chunk)
                except json.JSONDecodeError:
                    return None, index + 1
                return (parsed if isinstance(parsed, dict) else None), index + 1
    return None, len(text)


def _call_from_payload(payload: dict, index: int, prefix: str) -> ToolCall | None:
    name = str(payload.get("name") or payload.get("tool") or payload.get("function") or "").strip()
    if not name:
        return None
    arguments = payload.get("arguments")
    if arguments is None:
        arguments = payload.get("args")
    if arguments is None:
        arguments = payload.get("parameters")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            arguments = {"__raw__": arguments}
    if not isinstance(arguments, dict):
        arguments = {"value": arguments} if arguments is not None else {}
    return ToolCall(
        id=f"{prefix}_{index}",
        name=name,
        arguments=arguments,
        raw_arguments=json.dumps(arguments, ensure_ascii=False),
    )


def parse_text_tool_calls(text: str) -> list[ToolCall]:
    calls: list[ToolCall] = []
    body = text or ""
    for block in TOOL_FENCE_RE.finditer(body):
        start = block.group(0).find("{")
        if start < 0:
            continue
        payload, _ = _json_object(block.group(0), start)
        if not payload:
            continue
        call = _call_from_payload(payload, len(calls), "text")
        if call:
            calls.append(call)
    if calls:
        return calls
    index = 0
    cursor = 0
    while True:
        cursor = body.find("{", cursor)
        if cursor < 0:
            break
        payload, end = _json_object(body, cursor)
        cursor = max(end, cursor + 1)
        if not payload:
            continue
        if not (payload.get("name") or payload.get("tool")):
            continue
        if not any(key in payload for key in ("arguments", "args", "parameters")):
            continue
        call = _call_from_payload(payload, index, "text_bare")
        if call:
            calls.append(call)
            index += 1
    return calls


async def _noop(_: dict) -> None:
    return None


class Agent:
    def __init__(
        self,
        provider: Provider,
        registry: ToolRegistry,
        skills: SkillRegistry,
        settings: Settings,
        kb: Any = None,
        role: str = "executor",
        budget: Budget | None = None,
        should_stop: Callable[[], bool] | None = None,
        prompt_fn: Callable[[str], str] | None = None,
    ):
        self.provider = provider
        self.registry = registry
        self.skills = skills
        self.settings = settings
        self.kb = kb
        self.role = role
        self.budget = budget or Budget()
        self.should_stop = should_stop
        self.prompt_fn = prompt_fn
        self.last_notes: dict = {}
        self.context = ContextWindow(
            max_tokens=settings.context_tokens,
            keep_recent=settings.context_keep_recent,
            compact_tool_chars=settings.compact_tool_chars,
        )
        self.last_messages: list[Message] = []

    def stopping(self) -> bool:
        return bool(self.should_stop and self.should_stop())

    def system_prompt(self, ledger: str = "") -> str:
        if self.prompt_fn is not None:
            return self.prompt_fn(ledger)
        return render_system_prompt(
            self.skills,
            self.registry.names(),
            provider_name=self.provider.name,
            model_name=self.provider.model,
            supports_tools=self.provider.supports_tools,
            workspace=str(self.settings.workspace),
            max_steps=self.steps_left(),
            browser_backend=self.settings.browser_backend,
            search_enabled=self.settings.search_backend not in {"none", "off", "disabled"},
            context_tokens=self.settings.context_tokens,
            role=self.role,
            ledger=ledger,
        )

    def steps_left(self) -> int:
        return self.budget.steps_left(self.settings.max_steps)

    async def run(
        self,
        task: str,
        *,
        emit: Emit | None = None,
        history: list[Message] | None = None,
        session_id: str = "",
        lifecycle: bool = True,
        messages: list[Message] | None = None,
        max_steps: int | None = None,
        seed_todos: list | None = None,
        run_id: str = "",
    ) -> RunRecord:
        emit = emit or _noop
        record = RunRecord(
            task=task,
            provider=self.provider.name,
            model=self.provider.model,
            session_id=session_id,
            **({"id": run_id} if run_id else {}),
        )
        if seed_todos:
            record.seed_todos(seed_todos)
        ctx = ToolContext(
            workspace=self.settings.workspace,
            settings=self.settings,
            run=record,
            skills=self.skills,
            kb=self.kb,
            budget=self.budget,
            should_stop=self.should_stop,
        )
        if messages is not None:
            conversation = [message.copy() for message in messages]
            conversation.append(Message("user", task))
        else:
            conversation = [Message("system", self.system_prompt())]
            conversation.extend(history or [])
            conversation.append(Message("user", task))

        await emit({"type": "status", "text": f"{self.provider.name}/{self.provider.model}"})
        error = ""
        last_text = ""
        ledger: list[str] = []
        steps = max_steps if max_steps is not None else self.settings.max_steps
        limit = max(1, int(steps))

        for step in range(1, limit + 1):
            if self.stopping():
                record.cancelled = True
                record.notes.append("stopped on request")
                break
            exhausted = self.budget.exhausted()
            if exhausted and step > 1:
                record.open_issues.append(exhausted)
                break

            conversation, report = self.context.fit(conversation)
            if report.changed:
                record.compactions += 1
                ledger.extend(report.ledger)
                notice = report.notice()
                if notice:
                    record.notes.append(notice)
                    await emit({"type": "compact", "text": notice})
                conversation[0] = Message("system", self.system_prompt(ledger_block(ledger)))

            text_parts: list[str] = []
            calls: list[ToolCall] = []
            usage: dict = {}
            self.budget.spend_step()
            try:
                async for event in self.provider.stream(
                    conversation,
                    self.registry.specs(),
                    temperature=self.settings.temperature,
                    max_tokens=self.settings.max_tokens,
                ):
                    if event.kind == "text":
                        text_parts.append(event.text)
                        if self.provider.supports_tools:
                            await emit({"type": "text", "delta": event.text})
                    elif event.kind == "tool_call" and event.tool_call is not None:
                        calls.append(event.tool_call)
                    elif event.kind == "usage":
                        usage = event.usage
                    elif event.kind == "notice":
                        await emit({"type": "notice", "text": event.text})
                    elif event.kind == "error":
                        error = event.error
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"

            if usage:
                record.add_usage(usage, role=self.role)
                self.budget.spend_tokens(usage, self.role)

            text = "".join(part if isinstance(part, str) else str(part) for part in text_parts)
            if not self.provider.supports_tools:
                calls.extend(parse_text_tool_calls(text))
                text = TOOL_FENCE_RE.sub("", text).strip()
                if text:
                    await emit({"type": "text", "delta": text})

            if error:
                record.add_step("error", detail=error, ok=False)
                await emit({"type": "error", "message": error})
                break

            conversation.append(Message("assistant", text, calls))
            if text:
                last_text = text
                record.add_step("text", detail=text)

            if not calls:
                if ctx.scratch.get("finished"):
                    break
                if record.nudges >= self.settings.max_nudges:
                    record.open_issues.append("the model stopped calling tools before the task was finished")
                    break
                record.nudges += 1
                conversation.append(Message("user", CONTINUE_NUDGE))
                continue

            await self._run_calls(calls, ctx, conversation, emit, record)

            if ctx.scratch.get("finished"):
                break
            if self.stopping():
                record.cancelled = True
                break
            remaining = self.budget.steps_left(limit)
            if self.budget.max_steps > 0 and remaining == 1:
                conversation.append(
                    Message("user", STEP_BUDGET_NUDGE.format(used=self.budget.steps, total=self.budget.max_steps))
                )
        else:
            record.open_issues.append(f"step budget of {limit} model turns ran out before the task was finished")

        self.last_messages = conversation
        self.last_notes = dict(ctx.notes)
        record.final_text = last_text
        self.verify(record)
        if record.cancelled:
            record.finish("cancelled")
        else:
            record.finish("error" if error else "finished")
        if lifecycle:
            await emit({"type": "meta", **record.meta()})
            await emit({"type": "report", "run_id": record.id, "status": record.status})
            await emit({"type": "done", "run_id": record.id, "status": record.status})
        return record

    async def _run_calls(
        self,
        calls: list[ToolCall],
        ctx: ToolContext,
        conversation: list[Message],
        emit: Emit,
        record: RunRecord,
    ) -> None:
        index = 0
        while index < len(calls):
            call = calls[index]
            if self.registry.readonly(call.name):
                batch: list[ToolCall] = []
                while index < len(calls) and self.registry.readonly(calls[index].name):
                    batch.append(calls[index])
                    index += 1
                await self._run_batch(batch, ctx, conversation, emit, record)
                continue
            await self._run_batch([call], ctx, conversation, emit, record)
            index += 1

    async def _run_batch(
        self,
        batch: list[ToolCall],
        ctx: ToolContext,
        conversation: list[Message],
        emit: Emit,
        record: RunRecord,
    ) -> None:
        for call in batch:
            await emit({"type": "tool_start", "name": call.name, "args": call.arguments})
            record.add_step("tool", name=call.name, detail=json.dumps(call.arguments, ensure_ascii=False)[:600])
        if self.stopping():
            results = [
                ToolResult(ok=False, output="stopped before this tool ran", meta={"cancelled": True})
                for _ in batch
            ]
        elif len(batch) == 1:
            results = [await self.registry.run(batch[0].name, batch[0].arguments, ctx)]
        else:
            results = list(
                await asyncio.gather(
                    *(self.registry.run(call.name, call.arguments, ctx) for call in batch),
                    return_exceptions=False,
                )
            )
        for call, result in zip(batch, results):
            rendered = result.render(self.settings.max_output_chars)
            await emit(
                {
                    "type": "tool_result",
                    "name": call.name,
                    "ok": result.ok,
                    "output": rendered[:3000],
                    "meta": result.meta,
                }
            )
            if result.meta.get("todos"):
                await emit({"type": "todos", "items": result.meta["todos"]})
            conversation.append(Message("tool", rendered, tool_call_id=call.id, name=call.name))
            exit_code = result.meta.get("exit_code")
            failed_command = exit_code not in (None, 0)
            if failed_command and call.name != "finish" and record.nudges < self.settings.max_nudges:
                record.nudges += 1
                conversation.append(
                    Message("user", REPAIR_NUDGE.format(tool=call.name, output=rendered[:1500]))
                )

    def verify(self, record: RunRecord) -> None:
        verify_record(record)


def verify_record(record: RunRecord) -> None:
    commands = record.commands
    for index, command in enumerate(commands):
        if command.exit_code in (0, None):
            continue
        later_ok = any(
            other.command == command.command and other.exit_code == 0 for other in commands[index + 1:]
        )
        if not later_ok:
            label = command.command.splitlines()[0][:120]
            issue = f"command failed and was never re-run successfully: `{label}` (exit {command.exit_code})"
            if issue not in record.open_issues:
                record.open_issues.append(issue)

    for claimed in record.tests_run:
        matched = any(claimed.strip() in command.command and command.exit_code == 0 for command in commands)
        if not matched:
            issue = f"summary claims `{claimed}` passed, but no such successful command is in the record"
            if issue not in record.open_issues:
                record.open_issues.append(issue)

    if not record.changed_files() and not commands:
        record.open_issues.append("no files changed and no commands run: nothing was verified")

    if not record.summary and not record.final_text:
        record.open_issues.append("the run ended without a summary")

    if record.cancelled:
        record.open_issues.append("the run was stopped before it finished")

    prefix = "the plan was not finished:"
    record.open_issues = [issue for issue in record.open_issues if not issue.startswith(prefix)]
    open_todos = record.todos_open()
    if open_todos:
        listed = ", ".join(f"{todo.id} ({todo.text[:40]})" for todo in open_todos)
        record.open_issues.append(f"{prefix} {listed}")
