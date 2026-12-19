"""The agent loop.

One model turn in, one tool result back, until the task is done or the budget
runs out. Two things here are deliberate:

* the loop never trusts the model about what happened, only the run record;
* a failed command produces a repair instruction, not a shrug, so the common
  "it broke, explain it away" path is closed.
"""

from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

from .config import Settings
from .prompt import render_system_prompt
from .providers.base import Message, Provider, StreamEvent, ToolCall
from .runrecord import RunRecord
from .skills import SkillRegistry
from .tools import ToolContext, ToolRegistry

Emit = Callable[[dict], Awaitable[None]]

TOOL_BLOCK_RE = re.compile(r"```tool\s*(\{.*?\})\s*```", re.DOTALL)

CONTINUE_NUDGE = (
    "You stopped without finishing. Take the next concrete action with a tool, or call `finish` "
    "if the task is genuinely complete and verified."
)

REPAIR_NUDGE = (
    "The last `{tool}` call failed:\n\n{output}\n\n"
    "Diagnose the cause from this output, make the smallest fix, and re-run the same check. "
    "Do not call `finish` while a command you ran is still failing."
)


def parse_text_tool_calls(text: str) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for index, match in enumerate(TOOL_BLOCK_RE.finditer(text)):
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        name = str(payload.get("name") or "").strip()
        if not name:
            continue
        arguments = payload.get("arguments") or payload.get("args") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {"__raw__": arguments}
        calls.append(
            ToolCall(
                id=f"text_{index}",
                name=name,
                arguments=arguments if isinstance(arguments, dict) else {"value": arguments},
                raw_arguments=json.dumps(arguments, ensure_ascii=False),
            )
        )
    if calls:
        return calls
    for index, payload in enumerate(_bare_json_objects(text)):
        name = str(payload.get("name") or "").strip()
        if not name:
            continue
        arguments = payload.get("arguments") or payload.get("args") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {"__raw__": arguments}
        calls.append(
            ToolCall(
                id=f"text_bare_{index}",
                name=name,
                arguments=arguments if isinstance(arguments, dict) else {"value": arguments},
                raw_arguments=json.dumps(arguments, ensure_ascii=False),
            )
        )
    return calls


def _bare_json_objects(text: str) -> list[dict]:
    found: list[dict] = []
    decoder = json.JSONDecoder()
    i = 0
    while True:
        i = text.find("{", i)
        if i < 0:
            break
        try:
            obj, end = decoder.raw_decode(text[i:])
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict) and obj.get("name") and ("arguments" in obj or "args" in obj):
            found.append(obj)
            i += end
        else:
            i += 1
    return found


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
    ):
        self.provider = provider
        self.registry = registry
        self.skills = skills
        self.settings = settings
        self.kb = kb

    # -- prompt ------------------------------------------------------------
    def system_prompt(self) -> str:
        return render_system_prompt(
            self.skills,
            self.registry.names(),
            provider_name=self.provider.name,
            model_name=self.provider.model,
            supports_tools=self.provider.supports_tools,
            workspace=str(self.settings.workspace),
            max_steps=self.settings.max_steps,
            browser_backend=self.settings.browser_backend,
        )

    # -- loop --------------------------------------------------------------
    async def run(
        self,
        task: str,
        *,
        emit: Emit | None = None,
        history: list[Message] | None = None,
        session_id: str = "",
        lifecycle: bool = True,
    ) -> RunRecord:
        emit = emit or _noop
        record = RunRecord(
            task=task,
            provider=self.provider.name,
            model=self.provider.model,
            session_id=session_id,
        )
        ctx = ToolContext(
            workspace=self.settings.workspace,
            settings=self.settings,
            run=record,
            skills=self.skills,
            kb=self.kb,
        )
        messages: list[Message] = [Message("system", self.system_prompt())]
        messages.extend(history or [])
        messages.append(Message("user", task))

        await emit({"type": "status", "text": f"{self.provider.name}/{self.provider.model}"})
        error = ""
        last_text = ""

        for step in range(1, self.settings.max_steps + 1):
            text_parts: list[str] = []
            calls: list[ToolCall] = []
            usage: dict = {}
            try:
                async for event in self.provider.stream(
                    messages,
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
                    elif event.kind == "error":
                        error = event.error
            except Exception as exc:  # noqa: BLE001 - provider crash must not kill the server
                error = f"{type(exc).__name__}: {exc}"

            if usage:
                record.add_usage(usage)

            text = "".join(p if isinstance(p, str) else str(p) for p in text_parts)
            if not self.provider.supports_tools:
                calls.extend(parse_text_tool_calls(text))
                text = TOOL_BLOCK_RE.sub("", text).strip()
                if text:
                    await emit({"type": "text", "delta": text})

            if error:
                record.add_step("error", detail=error, ok=False)
                await emit({"type": "error", "message": error})
                break

            messages.append(Message("assistant", text, calls))
            if text:
                last_text = text
                record.add_step("text", detail=text)

            if not calls:
                if ctx.scratch.get("finished"):
                    break
                if record.nudges >= self.settings.max_nudges:
                    break
                record.nudges += 1
                messages.append(Message("user", CONTINUE_NUDGE))
                continue

            for call in calls:
                await emit({"type": "tool_start", "name": call.name, "args": call.arguments})
                record.add_step("tool", name=call.name, detail=json.dumps(call.arguments, ensure_ascii=False)[:600])
                result = await self.registry.run(call.name, call.arguments, ctx)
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
                messages.append(Message("tool", rendered, tool_call_id=call.id, name=call.name))

                exit_code = result.meta.get("exit_code")
                failed_command = exit_code not in (None, 0)
                if failed_command and call.name != "finish" and record.nudges < self.settings.max_nudges:
                    record.nudges += 1
                    messages.append(
                        Message(
                            "user",
                            REPAIR_NUDGE.format(tool=call.name, output=rendered[:1500]),
                        )
                    )

            if ctx.scratch.get("finished"):
                break
        else:
            record.open_issues.append(
                f"step budget of {self.settings.max_steps} model turns ran out before the task was finished"
            )

        record.final_text = last_text
        self.verify(record)
        record.finish("error" if error else "finished")
        if lifecycle:
            # A team round is not a run: only the team emits meta/report/done.
            await emit({"type": "meta", **record.meta()})
            await emit({"type": "report", "run_id": record.id, "status": record.status})
            await emit({"type": "done", "run_id": record.id, "status": record.status})
        return record

    # -- verification ------------------------------------------------------
    def verify(self, record: RunRecord) -> None:
        verify_record(record)


def verify_record(record: RunRecord) -> None:
    """Check the record against itself, not against the model's summary."""
    commands = record.commands
    for index, command in enumerate(commands):
        if command.exit_code in (0, None):
            continue
        later_ok = any(
            other.command == command.command and other.exit_code == 0 for other in commands[index + 1:]
        )
        if not later_ok:
            label = command.command.splitlines()[0][:120]
            record.open_issues.append(
                f"command failed and was never re-run successfully: `{label}` (exit {command.exit_code})"
            )

    for claimed in record.tests_run:
        matched = any(
            claimed.strip() in command.command and command.exit_code == 0 for command in commands
        )
        if not matched:
            record.open_issues.append(f"summary claims `{claimed}` passed, but no such successful command is in the record")

    if not record.changed_files() and not commands:
        record.open_issues.append("no files changed and no commands run: nothing was verified")

    if not record.summary and not record.final_text:
        record.open_issues.append("the run ended without a summary")
