from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Awaitable, Callable

from .budget import Budget
from .clean import answer_from_finish_call, answers_in_the_same_language, clean_reply
from .config import Settings
from .context import ContextWindow, ledger_block
from .prompt import QUICK_PROMPT, render_system_prompt
from .protocol import (
    arguments_problem,
    call_signature,
    clean_arguments,
    looks_like_refusal,
    parse_arguments,
    strip_control_tokens,
)
from .providers.base import Message, Provider, ToolCall
from .providers.retry import STILL_WORKING, failure_message, used_fallback
from .runrecord import RunRecord
from .skills import SkillRegistry
from .tools import ToolContext, ToolRegistry, ToolResult

Emit = Callable[[dict], Awaitable[None]]

log = logging.getLogger(__name__)

TOOL_FENCE_RE = re.compile(r"```(?:tool)\s*.*?```", re.DOTALL)

QUICK_TOOL_NAMES = {
    "finish", "todo", "todo_update", "load_skill", "find_skill", "note", "list_notes",
    "run_shell", "run_python", "read_file", "write_file", "edit_file", "apply_patch",
    "glob_files", "list_dir", "grep_files", "web_search", "http_request", "browse",
    "tool_call", "function_call",
}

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

CUT_CALL_NUDGE = (
    "Your last call was cut off before its JSON closed, so it did not run. Nothing was half-written. "
    "Send it again smaller: fewer arguments, shorter content, and split a large file into a first write "
    "plus follow-up edits."
)

REFUSAL_NUDGE = (
    "You have the tools to do this yourself. Do not hand the task back: take the next concrete action "
    "with a tool, and only call `finish` when the work is done or genuinely impossible."
)

REPEAT_NOTE = (
    "note: this exact call with these exact arguments has now run {count} times in this run. "
    "If the result has not changed, the approach is wrong: change something before running it again."
)


WORK_WORDS_EN = {
    "add", "analyse", "analyze", "api", "app", "bot", "bug", "build", "calculate", "change",
    "check", "code", "commit", "config", "convert", "copy", "crash", "create", "css", "csv",
    "database", "debug", "delete", "deploy", "deobfuscate", "docker", "document", "download",
    "edit", "email", "error", "explain", "file", "files", "find", "fix", "function", "generate",
    "git", "html", "improve", "install", "javascript", "json", "list", "log", "logs", "luau",
    "make", "move", "obfuscate", "open", "optimize", "page", "plan", "project", "python", "read",
    "refactor", "remove", "rename", "repo", "repository", "research", "review", "roblox", "run",
    "schedule", "scrape", "script", "search", "send", "server", "setup", "site", "sql", "stack",
    "test", "tests", "translate", "typescript", "update", "upload", "website", "write",
}

WORK_WORDS_AR = (
    "اعمل", "أعمل", "اعملي", "صلح", "أصلح", "اصلح", "عدل", "عدّل", "اكتب", "أكتب", "برمج",
    "شغل", "شغّل", "شغال", "شغللي", "اضف", "أضف", "احذف", "امسح", "راجع", "اختبر", "اشرح",
    "ابحث", "حلل", "حول", "ركب", "ديبوج", "ارفع", "انشر", "نزل", "ثبت", "ظبط", "اضبط", "سوي",
    "سوّي", "كود", "ملف", "مشروع", "سيرفر", "خطأ", "ايرور", "صفحة", "موقع", "تست", "ابلكيشن",
    "داتا", "داتابيز", "ديبلوي", "ريبو", "لوج", "لوجز", "بوت", "كمّل", "كمل",
)

IDENTITY_QUESTIONS = (
    "مين انت", "انت مين", "مين حضرتك", "اسمك ايه", "اسمك إيه", "مين عملك", "مين اللي عاملك",
    "ايه الموديل", "إيه الموديل", "الموديل اللي", "انت شغال على", "انت شغال علي",
    "who are you", "who made you", "what model", "which model", "what are you",
)

WORK_MARKS = ("`", "{", "}", "<", ">", "/", "\\", "|", "http")


CONVERSATION_OPENERS_AR = (
    "اهلا", "أهلا", "هلا", "مرحبا", "السلام عليكم", "سلام عليكم", "صباح الخير", "مساء الخير",
    "صباح النور", "مساء النور", "ازيك", "إزيك", "ازايك", "عامل ايه", "عامل إيه", "اخبارك",
    "أخبارك", "ايه الاخبار", "إيه الأخبار", "شكرا", "شكراً", "تسلم", "تسلمي", "تمام", "ماشي",
    "اوكي", "أوكي", "يا قلبي", "حبيبي", "ايه ياض",
    "بتعمل ايه", "بتعمل إيه", "بتشتغل ايه", "بتعرف تعمل ايه", "تقدر تعمل ايه",
    "بتساعد في ايه", "انت بتعمل", "إنت بتعمل", "هو انت", "هو إنت",
)

CONVERSATION_OPENERS_EN = (
    "hi", "hello", "hey", "ok", "okay", "thanks", "thank you", "good morning", "good evening",
    "good night", "how are you", "how is it going", "what can you do", "who are you",
)


def _arabic_words(text: str) -> set[str]:
    return {word for word in re.split(r"[^\u0600-\u06ff]+", text or "") if word}


def _asks_for_work_in_arabic(text: str) -> bool:
    """An Arabic work word as a word, not as a fragment of a longer one."""
    words = _arabic_words(text)
    if not words:
        return False
    for work in WORK_WORDS_AR:
        for prefix in ("", "ال", "و", "ف", "ب", "ل"):
            if prefix + work in words:
                return True
    return False


CODE_EXPRESSION_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*\s*\(.*\)\s*[;?]?$")


def _looks_like_a_short_code_question(text: str) -> bool:
    """`print("")` is a question about code, not a job to run."""
    body = (text or "").strip()
    if len(body) > 60 or "\n" in body:
        return False
    return bool(CODE_EXPRESSION_RE.match(body))


def _has_opener(text: str) -> bool:
    if any(opener in text for opener in CONVERSATION_OPENERS_AR):
        return True
    return any(
        re.search(r"(?<![a-z])" + re.escape(opener) + r"(?![a-z])", text)
        for opener in CONVERSATION_OPENERS_EN
    )


def is_conversational(task: str) -> bool:
    text = " ".join((task or "").split()).lower()
    if not text or len(text) > 160:
        return False
    if any(question in text for question in IDENTITY_QUESTIONS):
        return True
    if any(mark in text for mark in WORK_MARKS):
        return False
    if _asks_for_work_in_arabic(text):
        return False
    if not re.search("[\u0600-\u06ff]", text) and set(re.findall(r"[a-z0-9_]+", text)) & WORK_WORDS_EN:
        return False
    if _has_opener(text):
        return True
    if _looks_like_a_short_code_question(text):
        return True
    return len(text) <= 90 and text.rstrip().endswith(("?", "\u061f"))


async def quick_reply(
    provider: Provider,
    settings: Settings,
    task: str,
    *,
    emit: Emit | None = None,
    history: list[Message] | None = None,
    session_id: str = "",
    run_id: str = "",
) -> RunRecord:
    emit = emit or _noop
    record = RunRecord(
        task=task,
        provider=provider.name,
        model=provider.model,
        mode="single",
        session_id=session_id,
        **({"id": run_id} if run_id else {}),
    )
    messages = [Message("system", QUICK_PROMPT)]
    messages.extend(history or [])
    messages.append(Message("user", task))
    await emit({"type": "status", "text": "quick reply"})
    parts: list[str] = []
    usage: dict = {}
    error = ""
    budget = max(256, min(600, int(settings.max_tokens)))
    try:
        async for event in provider.stream(
            messages, None, temperature=settings.temperature, max_tokens=budget
        ):
            if event.kind == "text":
                parts.append(event.text)
            elif event.kind == "usage":
                usage = event.usage
            elif event.kind == "error":
                error = event.error
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    raw = strip_control_tokens("".join(parts))
    if error:
        log.warning("quick reply failed: %s", error)
    if usage:
        record.add_usage(usage, role="executor")
    if used_fallback(provider):
        record.degraded = True
        record.notes.append("the run continued on the backup route")

    # Nothing reaches the page until it is known to be an answer: no tool
    # syntax, no scratchpad, no repeat, and written in the user's script.
    text = clean_reply(raw, user_text=task, known_names=QUICK_TOOL_NAMES)
    if not text:
        text = clean_reply(answer_from_finish_call(raw), user_text=task, known_names=QUICK_TOOL_NAMES)
    if text.strip().upper() in {"PASS", "SKIP"}:
        text = ""
    if text.strip() in {line for line in STILL_WORKING.values()}:
        # The route gave up waiting: that is not an answer to show here.
        text = ""
    if not text or not answers_in_the_same_language(text, task):
        record.final_text = ""
        record.notes.append("the quick reply was not usable; the full run took it")
        return record

    record.add_step("text", detail=text)
    record.final_text = text
    record.summary = text
    await emit({"type": "text", "delta": text})
    record.finish("finished")
    await emit({"type": "meta", **record.meta()})
    await emit({"type": "report", "run_id": record.id, "status": record.status})
    await emit({"type": "done", "run_id": record.id, "status": record.status})
    return record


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
    name = strip_control_tokens(
        str(payload.get("name") or payload.get("tool") or payload.get("function") or "")
    ).strip()
    if not name:
        return None
    arguments = payload.get("arguments")
    if arguments is None:
        arguments = payload.get("args")
    if arguments is None:
        arguments = payload.get("parameters")
    if isinstance(arguments, str):
        arguments, problem = parse_arguments(arguments)
        if problem:
            return ToolCall(
                id=f"{prefix}_{index}",
                name=name,
                arguments={"__raw__": strip_control_tokens(arguments.get("__raw__") or "")},
                raw_arguments=strip_control_tokens(str(arguments)),
                truncated=True,
            )
    if not isinstance(arguments, dict):
        arguments = {"value": arguments} if arguments is not None else {}
    arguments = clean_arguments(arguments)
    return ToolCall(
        id=f"{prefix}_{index}",
        name=name,
        arguments=arguments,
        raw_arguments=json.dumps(arguments, ensure_ascii=False),
    )


def _cut_call(raw: str, index: int, prefix: str) -> ToolCall:
    match = re.search(r'"name"\s*:\s*"([^"]{1,60})"', raw)
    name = strip_control_tokens(match.group(1)) if match else "unknown"
    return ToolCall(
        id=f"{prefix}_{index}",
        name=name,
        arguments={"__raw__": strip_control_tokens(raw)},
        raw_arguments=strip_control_tokens(raw),
        truncated=True,
    )


def parse_inline_tool_calls(text: str, known_names) -> list[ToolCall]:
    """A tool name on its own line, its JSON arguments on the next one."""
    known = {name.lower() for name in (known_names or ())}
    calls: list[ToolCall] = []
    body = strip_control_tokens(text or "")
    for match in re.finditer(r"^[ \t]*([a-z][a-z0-9_]{1,40})[ \t]*$", body, re.MULTILINE):
        name = match.group(1)
        if name not in known:
            continue
        rest = body[match.end():]
        start = rest.find("{")
        if start < 0 or rest[:start].strip():
            continue
        payload, _ = _json_object(rest, start)
        if not payload:
            continue
        calls.append(
            ToolCall(
                id=f"inline_{len(calls)}",
                name=name,
                arguments=clean_arguments(payload),
                raw_arguments=json.dumps(payload, ensure_ascii=False),
            )
        )
    return dedupe_calls(calls)


def parse_fenced_tool_calls(text: str) -> list[ToolCall]:
    return parse_text_tool_calls(text, bare=False)


def parse_text_tool_calls(text: str, bare: bool = True) -> list[ToolCall]:
    calls: list[ToolCall] = []
    body = strip_control_tokens(text or "")
    for block in TOOL_FENCE_RE.finditer(body):
        chunk = block.group(0)
        start = chunk.find("{")
        if start < 0:
            continue
        payload, _ = _json_object(chunk, start)
        if not payload:
            if "name" in chunk:
                calls.append(_cut_call(chunk, len(calls), "text"))
            continue
        call = _call_from_payload(payload, len(calls), "text")
        if call:
            calls.append(call)
    if calls or not bare:
        return dedupe_calls(calls)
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
    return dedupe_calls(calls)


def dedupe_calls(calls: list[ToolCall]) -> list[ToolCall]:
    seen: set[str] = set()
    unique: list[ToolCall] = []
    for call in calls:
        signature = call_signature(call.name, call.arguments)
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(call)
    return unique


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
        self._repeats: dict[str, int] = {}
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
        if lifecycle and messages is None and self.prompt_fn is None and is_conversational(task):
            quick = await quick_reply(
                self.provider,
                self.settings,
                task,
                emit=emit,
                history=history,
                session_id=session_id,
                run_id=run_id,
            )
            if quick.final_text:
                return quick
            # The fast path could not answer cleanly: do the real thing
            # instead of handing the user an apology.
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

        await emit({"type": "status", "text": "working"})
        error = ""
        last_text = ""
        ledger: list[str] = []
        steps = max_steps if max_steps is not None else self.settings.max_steps
        limit = max(1, int(steps))
        token_cap = max(256, int(self.settings.max_tokens))
        self._repeats = {}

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
                    max_tokens=token_cap,
                ):
                    if event.kind == "text":
                        text_parts.append(event.text)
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

            raw = strip_control_tokens(
                "".join(part if isinstance(part, str) else str(part) for part in text_parts)
            )
            known = set(self.registry.names())
            calls.extend(parse_inline_tool_calls(raw, known))
            if not self.provider.supports_tools:
                calls.extend(parse_text_tool_calls(raw))
            elif not calls:
                calls.extend(parse_fenced_tool_calls(raw))
            text = clean_reply(raw, user_text=task, known_names=known)
            if text and not answers_in_the_same_language(text, task) and not calls:
                text = ""
            if text:
                await emit({"type": "text", "delta": text})
            calls = dedupe_calls(calls)
            cut_calls = [call for call in calls if call.truncated]
            if cut_calls:
                token_cap = min(4096, int(token_cap * 1.5) + 200)
                notice = f"a tool call was cut off; the next turn allows {token_cap} output tokens"
                record.notes.append(notice)
                await emit({"type": "notice", "text": notice})

            if error:
                log.warning("run %s failed: %s", record.id, error)
                line = failure_message(conversation)
                if not last_text:
                    last_text = line
                    record.add_step("text", detail=line)
                    await emit({"type": "text", "delta": line})
                record.add_step("error", detail=line, ok=False)
                await emit({"type": "error", "message": line})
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
                nudge = REFUSAL_NUDGE if looks_like_refusal(text) else CONTINUE_NUDGE
                if looks_like_refusal(text):
                    record.notes.append("the model tried to hand the task back instead of working")
                conversation.append(Message("user", nudge))
                continue

            await self._run_calls(calls, ctx, conversation, emit, record)

            if cut_calls and all(call.truncated for call in calls):
                conversation.append(Message("user", CUT_CALL_NUDGE))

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

        if used_fallback(self.provider):
            record.degraded = True
            if "the run continued on the backup route" not in record.notes:
                record.notes.append("the run continued on the backup route")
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

    def _call_problem(self, call: ToolCall) -> str:
        if call.truncated:
            return (
                f"the `{call.name}` call arrived cut off, so it was not run. Nothing was half-applied. "
                "Send it again with shorter content, or split it into several smaller calls."
            )
        tool = self.registry.get(call.name)
        if tool is None:
            return ""
        required = list((tool.parameters or {}).get("required") or [])
        return arguments_problem(call.name, call.arguments, required)

    async def _reject(self, call: ToolCall, problem: str, conversation: list[Message], emit: Emit, record: RunRecord) -> None:
        await emit({"type": "tool_start", "name": call.name, "args": call.arguments})
        await emit(
            {"type": "tool_result", "name": call.name, "ok": False, "output": problem, "meta": {"invalid": True}}
        )
        record.add_step("error", name=call.name, detail=problem, ok=False)
        conversation.append(Message("tool", f"failed\n{problem}", tool_call_id=call.id, name=call.name))

    async def _run_calls(
        self,
        calls: list[ToolCall],
        ctx: ToolContext,
        conversation: list[Message],
        emit: Emit,
        record: RunRecord,
    ) -> None:
        repeats = self._repeats
        blocked: dict[str, str] = {}
        for call in calls:
            problem = self._call_problem(call)
            if problem:
                blocked[call.id] = problem
                continue
            call.arguments = clean_arguments(call.arguments)
            signature = call_signature(call.name, call.arguments)
            repeats[signature] = repeats.get(signature, 0) + 1
        index = 0
        while index < len(calls):
            call = calls[index]
            if call.id in blocked:
                await self._reject(call, blocked[call.id], conversation, emit, record)
                index += 1
                continue
            if self.registry.readonly(call.name):
                batch: list[ToolCall] = []
                while (
                    index < len(calls)
                    and calls[index].id not in blocked
                    and self.registry.readonly(calls[index].name)
                ):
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
            count = self._repeats.get(call_signature(call.name, call.arguments), 0)
            if count >= 3:
                rendered = rendered + "\n" + REPEAT_NOTE.format(count=count)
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
