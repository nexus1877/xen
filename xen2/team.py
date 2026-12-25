from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .agent import Agent, Emit, _noop, is_conversational, quick_reply, verify_record
from .budget import Budget
from .config import Settings
from .providers.base import Message, Provider
from .providers.retry import classify
from .runrecord import RunRecord
from .skills import SkillRegistry
from .tools import ToolRegistry

log = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def looks_like_quota(message: str) -> bool:
    return classify(message) == "quota"


@dataclass
class CriticVerdict:
    verdict: str
    defects: list[dict] = field(default_factory=list)
    summary: str = ""
    raw: str = ""

    def as_feedback(self) -> str:
        if not self.defects:
            return self.summary or self.raw
        lines: list[str] = []
        for defect in self.defects:
            where = defect.get("where", "")
            required = defect.get("required_change", "")
            lines.append(
                f"- defect: {defect.get('what', 'defect')}\n"
                f"  where: {where or 'not specified'}\n"
                f"  required change: {required or 'not specified'}"
            )
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {"verdict": self.verdict, "summary": self.summary, "defects": self.defects}


def parse_verdict(text: str) -> CriticVerdict:
    raw = (text or "").strip()
    candidate = raw
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if fenced:
        candidate = fenced.group(1)
    else:
        brace = re.search(r"\{.*\}", raw, re.DOTALL)
        if brace:
            candidate = brace.group(0)
    try:
        data = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        lowered = raw.lower()
        if any(word in lowered for word in ("approve", "approved", "lgtm", "no defects")):
            return CriticVerdict(verdict="approve", summary=raw[:500], raw=raw)
        if any(word in lowered for word in ("change", "defect", "must fix", "incorrect")):
            return CriticVerdict(
                verdict="changes",
                defects=[{"what": raw[:400], "where": "", "required_change": raw[:400]}],
                summary=raw[:500],
                raw=raw,
            )
        return CriticVerdict(verdict="unparsed", summary=raw[:500], raw=raw)

    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in {"approve", "changes"}:
        verdict = "approve" if data.get("approved") is True else "changes"
    defects = []
    for item in data.get("defects") or []:
        if isinstance(item, str):
            defects.append({"what": item, "where": "", "required_change": item})
        elif isinstance(item, dict):
            defects.append(
                {
                    "what": str(item.get("what") or item.get("defect") or "")[:400],
                    "where": str(item.get("where") or item.get("location") or "")[:200],
                    "required_change": str(item.get("required_change") or item.get("fix") or "")[:400],
                }
            )
    if not defects:
        for item in data.get("claims") or []:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "").strip().lower()
            if status and status != "unverified":
                continue
            claim = str(item.get("claim") or item.get("what") or "").strip()
            if not claim:
                continue
            defects.append(
                {
                    "what": claim[:400],
                    "where": str(item.get("evidence") or "")[:300],
                    "required_change": str(data.get("required_change") or "")[:400],
                }
            )
    if verdict == "changes" and not defects:
        defects.append(
            {
                "what": data.get("summary") or "the critic requested changes without naming them",
                "where": "",
                "required_change": data.get("summary") or "review the executor's output against the task",
            }
        )
    return CriticVerdict(verdict=verdict, defects=defects, summary=str(data.get("summary") or "")[:800], raw=raw)


class TeamAgent:
    def __init__(
        self,
        settings: Settings,
        registry: ToolRegistry,
        skills: SkillRegistry,
        planner: Provider,
        executor: Provider,
        critic: Provider,
        verifier: Provider | None = None,
        kb=None,
        budget: Budget | None = None,
        should_stop: Callable[[], bool] | None = None,
        executor_prompt_fn: Callable[[str], str] | None = None,
    ):
        self.settings = settings
        self.registry = registry
        self.skills = skills
        self.planner = planner
        self.executor = executor
        self.critic = critic
        self.verifier = verifier
        self.kb = kb
        self.budget = budget or Budget(
            max_steps=settings.max_total_steps, max_tokens=settings.max_total_tokens
        )
        self.should_stop = should_stop
        self.executor_prompt_fn = executor_prompt_fn
        self.last_notes: dict = {}
        self._env = Environment(
            loader=FileSystemLoader(str(PROMPT_DIR)),
            autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def stopping(self) -> bool:
        return bool(self.should_stop and self.should_stop())

    async def _ask(self, provider: Provider, messages: list[Message], max_tokens: int, role: str) -> tuple[str, str]:
        parts: list[str] = []
        error = ""
        try:
            async for event in provider.stream(
                messages, None, temperature=self.settings.temperature, max_tokens=max_tokens
            ):
                if event.kind == "text":
                    parts.append(event.text)
                elif event.kind == "notice":
                    parts.append("")
                elif event.kind == "usage":
                    self.budget.spend_tokens(event.usage, role)
                elif event.kind == "error":
                    error = event.error
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        return "".join(part if isinstance(part, str) else str(part) for part in parts).strip(), error

    async def _plan(self, task: str) -> tuple[str, str]:
        prompt = self._env.get_template("planner.jinja").render(task=task, max_steps=self.settings.max_steps)
        return await self._ask(self.planner, [Message("user", prompt)], self.settings.max_tokens, "planner")

    def _brief(self, record: RunRecord) -> dict:
        return {
            "files": _file_brief(record),
            "commands": _command_brief(record),
            "issues": "\n".join(f"- {i}" for i in record.open_issues) or "- none recorded",
            "tests": "\n".join(f"- {t}" for t in record.tests_run) or "- none recorded",
            "plan_state": _todo_brief(record),
        }

    async def _review(self, task: str, plan: str, record: RunRecord) -> tuple[CriticVerdict | None, str]:
        brief = self._brief(record)
        prompt = self._env.get_template("critic.jinja").render(
            task=task,
            plan=plan or "(no plan was produced)",
            summary=record.summary or record.final_text or "(the executor wrote no summary)",
            **brief,
        )
        text, error = await self._ask(self.critic, [Message("user", prompt)], self.settings.critic_max_tokens, "critic")
        if error:
            return None, error
        return parse_verdict(text), ""

    async def _verify(self, task: str, plan: str, record: RunRecord) -> tuple[CriticVerdict | None, str]:
        if self.verifier is None:
            return None, "no verifier model is configured"
        brief = self._brief(record)
        prompt = self._env.get_template("verifier.jinja").render(
            task=task,
            plan=plan or "(no plan was produced)",
            summary=record.summary or record.final_text or "(the executor wrote no summary)",
            **brief,
        )
        text, error = await self._ask(
            self.verifier, [Message("user", prompt)], self.settings.critic_max_tokens, "verifier"
        )
        if error:
            return None, error
        return parse_verdict(text), ""

    async def run(
        self,
        task: str,
        *,
        emit: Emit | None = None,
        history: list[Message] | None = None,
        session_id: str = "",
        run_id: str = "",
    ) -> RunRecord:
        emit = emit or _noop
        if self.executor_prompt_fn is None and is_conversational(task):
            quick = await quick_reply(
                self.executor,
                self.settings,
                task,
                emit=emit,
                history=history,
                session_id=session_id,
                run_id=run_id,
            )
            if quick.final_text:
                return quick
        record = RunRecord(
            task=task,
            provider="multi",
            model=f"executor={self.settings.model_for('executor')} critic={self.settings.model_for('critic')}",
            mode="multi",
            session_id=session_id,
            **({"id": run_id} if run_id else {}),
        )
        record.models = {
            "planner": self.settings.model_for("planner"),
            "executor": self.settings.model_for("executor"),
            "critic": self.settings.model_for("critic"),
            "verifier": self.settings.model_for("verifier"),
        }

        plan, plan_error = await self._plan(task)
        if plan_error:
            log.warning("planning failed: %s", plan_error[:300])
            if looks_like_quota(plan_error):
                record.degraded = True
                record.notes.append("planner skipped: the model allowance is exhausted, running executor only")
            else:
                record.notes.append("planner failed; running without a plan")
        record.rounds.append({"index": 0, "plan": plan, "verdict": None, "defects": [], "summary": ""})
        await emit({"type": "plan", "text": plan, "error": "planning failed" if plan_error else ""})

        feedback = ""
        approved = False
        verifier_sent_back = 0
        previous_defects = ""
        rounds = max(1, int(self.settings.critic_rounds))
        carry: list[Message] | None = None

        for index in range(1, rounds + 1):
            if self.stopping():
                record.cancelled = True
                record.notes.append("stopped on request before round %d" % index)
                break
            exhausted = self.budget.exhausted()
            if exhausted and index > 1:
                record.open_issues.append(exhausted)
                break
            await emit({"type": "round", "index": index, "phase": "executor", "rounds": rounds})
            executor_task = self._first_task(task, plan) if index == 1 else self._repair_task(task, feedback, attempt)
            agent = Agent(
                self.executor,
                self.registry,
                self.skills,
                self.settings,
                kb=self.kb,
                role="executor",
                budget=self.budget,
                should_stop=self.should_stop,
                prompt_fn=self.executor_prompt_fn,
            )
            attempt = await agent.run(
                executor_task,
                emit=self._round_emit(emit, index),
                history=history if index == 1 else None,
                session_id=session_id,
                lifecycle=False,
                messages=carry if index > 1 else None,
                max_steps=self.budget.steps_left(self.settings.max_steps) or 1,
                seed_todos=record.todos or None,
            )
            carry = agent.last_messages
            self.last_notes.update(agent.last_notes)
            record.merge(attempt)
            record.add_step("note", name=f"round {index} executor", detail=attempt.summary or attempt.final_text[:300])

            round_entry = {
                "index": index,
                "executor_summary": attempt.summary or attempt.final_text[:500],
                "files": [f.path for f in attempt.changed_files()],
                "commands": len(attempt.commands),
                "verdict": None,
                "defects": [],
                "summary": "",
                "usage": attempt.usage,
            }
            record.rounds.append(round_entry)

            if attempt.cancelled:
                record.cancelled = True
                break
            if attempt.status == "error":
                error_text = next((s.detail for s in attempt.steps if s.kind == "error"), "")
                if looks_like_quota(error_text):
                    record.degraded = True
                    record.notes.append(
                        "executor stopped on the model allowance; the run ended with the work so far"
                    )
                else:
                    record.open_issues.append(f"round {index} executor failed: {error_text[:300]}")
                break

            await emit({"type": "round", "index": index, "phase": "critic", "rounds": rounds})
            verdict, critic_error = await self._review(task, plan, attempt)

            if critic_error:
                if looks_like_quota(critic_error):
                    record.degraded = True
                    record.notes.append("critic skipped: the model allowance is exhausted, so the run stopped reviewing")
                else:
                    record.notes.append(f"critic failed: {critic_error[:300]}")
                await emit({"type": "notice", "text": record.notes[-1]})
                break

            round_entry["verdict"] = verdict.verdict
            round_entry["defects"] = verdict.defects
            round_entry["summary"] = verdict.summary
            await emit(
                {
                    "type": "critic",
                    "index": index,
                    "verdict": verdict.verdict,
                    "defects": verdict.defects,
                    "summary": verdict.summary,
                }
            )

            if verdict.verdict == "approve":
                await emit({"type": "round", "index": index, "phase": "verifier", "rounds": rounds})
                v_verdict, v_error = await self._verify(task, plan, attempt)
                if v_verdict is None:
                    round_entry["verifier"] = {"verdict": "skipped", "error": v_error[:300]}
                    record.notes.append(f"verifier skipped: {v_error[:200]}")
                    await emit({"type": "notice", "text": record.notes[-1]})
                    approved = True
                    break
                round_entry["verifier"] = v_verdict.as_dict()
                await emit(
                    {
                        "type": "verifier",
                        "index": index,
                        "verdict": v_verdict.verdict,
                        "claims": v_verdict.defects,
                        "summary": v_verdict.summary,
                    }
                )
                if v_verdict.verdict == "approve":
                    approved = True
                    break
                if verifier_sent_back >= 1:
                    record.open_issues.append(
                        "the verifier still could not confirm the claims after one extra round: "
                        + v_verdict.as_feedback()[:400]
                    )
                    break
                verifier_sent_back += 1
                feedback = (
                    "The verifier could not confirm these claims against what the run record shows. "
                    "Make each one true, or remove the claim from your summary:\n" + v_verdict.as_feedback()
                )
                record.notes.append(
                    f"round {index}: verifier sent the run back with {len(v_verdict.defects)} unverified claim(s)"
                )
                await emit({"type": "notice", "text": record.notes[-1]})
                continue
            if verdict.verdict == "unparsed":
                record.open_issues.append(
                    f"round {index}: the critic's reply could not be parsed, so the review loop stopped"
                )
                break

            feedback = verdict.as_feedback()
            signature = json.dumps(verdict.defects, sort_keys=True, ensure_ascii=False, default=str)
            if signature == previous_defects:
                record.open_issues.append(
                    f"round {index}: the same defects came back after a repair round, so the loop stopped "
                    f"instead of repeating it: {verdict.summary or 'see round ' + str(index)}"
                )
                await emit(
                    {
                        "type": "notice",
                        "text": "the same defects survived a repair round; stopping the loop instead of repeating it",
                    }
                )
                break
            previous_defects = signature
            if index == rounds:
                record.open_issues.append(
                    f"after {rounds} round(s) the critic still requested changes: {verdict.summary or 'see round ' + str(index)}"
                )

        if not approved and not any(r.get("verdict") == "approve" for r in record.rounds):
            if not record.open_issues:
                record.open_issues.append("the critic never approved this run")

        record.summary = record.summary or (record.rounds[-1].get("executor_summary") if record.rounds else "")
        record.final_text = record.final_text or record.summary
        record.usage_by_role.update(self.budget.per_role)
        verify_record(record)
        record.finish("cancelled" if record.cancelled else "finished")
        await emit({"type": "meta", **record.meta()})
        await emit({"type": "report", "run_id": record.id, "status": record.status})
        await emit({"type": "done", "run_id": record.id, "status": record.status})
        return record

    def _round_emit(self, emit: Emit, index: int) -> Emit:
        async def wrapped(event: dict) -> None:
            if event.get("type") in {"meta", "report", "done", "status", "mode"}:
                return
            await emit({**event, "round": index})

        return wrapped

    @staticmethod
    def _first_task(task: str, plan: str) -> str:
        plan_block = f"\n\nPlan to follow:\n{plan}" if plan else ""
        return f"Task: {task}{plan_block}"

    @staticmethod
    def _repair_task(task: str, feedback: str, attempt: RunRecord | None = None) -> str:
        failures = _failure_brief(attempt) if attempt is not None else ""
        return (
            "Repair: a separate reviewer checked the previous attempt against the task and found these defects.\n\n"
            f"{feedback}\n\n"
            + (f"Commands that failed in the previous attempt:\n{failures}\n\n" if failures else "")
            + "Fix exactly these, keep everything that already works, and re-run the checks. "
            "Change something before you re-run a command that already failed twice. "
            "The workspace already holds the previous attempt.\n\n"
            f"Task: {task}"
        )


def _file_brief(record: RunRecord, limit: int = 6, diff_chars: int = 1200, full_chars: int = 2500) -> str:
    changed = record.changed_files()
    if not changed:
        return "(no files were changed)"
    blocks = []
    for file in changed[:limit]:
        body = file.after or ""
        if len(body) <= full_chars:
            blocks.append(f"### {file.path} ({file.change}), full content\n```\n{body}\n```")
        else:
            blocks.append(f"### {file.path} ({file.change}), diff\n```diff\n{file.diff()[:diff_chars]}\n```")
    if len(changed) > limit:
        blocks.append(f"... and {len(changed) - limit} more changed files")
    return "\n\n".join(blocks)


def _failure_brief(record: RunRecord, limit: int = 4) -> str:
    lines: list[str] = []
    for command in record.commands:
        if command.exit_code in (0, None):
            continue
        first = command.command.splitlines()[0][:120]
        lines.append(f"$ {first} -> exit {command.exit_code}")
        tail = command.output().strip().splitlines()[-4:]
        lines.extend(f"    {line[:200]}" for line in tail)
        if len(lines) >= limit * 5:
            break
    return "\n".join(lines)


def _command_brief(record: RunRecord) -> str:
    if not record.commands:
        return "(no commands were run)"
    lines = []
    for command in record.commands:
        first = command.command.splitlines()[0][:120]
        lines.append(f"- `{first}` -> exit {command.exit_code}")
        if command.exit_code not in (0, None):
            tail = command.output().splitlines()[-3:]
            lines.extend(f"    {line[:160]}" for line in tail)
    return "\n".join(lines)


def _todo_brief(record: RunRecord) -> str:
    if not record.todos:
        return "(the executor kept no plan)"
    marks = {"done": "x", "active": ">", "pending": " ", "blocked": "!"}
    return "\n".join(f"[{marks.get(todo.status, ' ')}] {todo.id} {todo.text}" for todo in record.todos)
