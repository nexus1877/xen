"""Multi-model thinking: planner, executor, critic.

The planner and the executor share one strong model; the critic is a different
model that never writes code and never calls a tool. It reads what the executor
actually did - the diffs, the commands, the exit codes - and either approves or
names the defects that must change.

Why a separate reviewer: the executor is inside the work and grades itself
generously. A model that cannot edit anything has nothing to defend, and the
"it runs, so it must be right" failure is exactly what it catches.

Cost: three models burn the Workers AI daily neuron allowance faster, so the
mode is a switch, and a quota error downgrades the run to single-model with a
notice instead of killing it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .agent import Agent, Emit, _noop, verify_record
from .config import Settings
from .providers.base import Message, Provider
from .runrecord import RunRecord
from .skills import SkillRegistry
from .tools import ToolRegistry

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

QUOTA_HINTS = (
    "neuron",
    "quota",
    "daily free allocation",
    "rate limit",
    "429",
    "too many requests",
    "capacity",
    "exceeded",
)


def looks_like_quota(message: str) -> bool:
    text = (message or "").lower()
    return any(hint in text for hint in QUOTA_HINTS)


@dataclass
class CriticVerdict:
    verdict: str  # approve | changes | unparsed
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
        return {
            "verdict": self.verdict,
            "summary": self.summary,
            "defects": self.defects,
        }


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
    """Plan with one model, execute with it, review with another."""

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
    ):
        self.settings = settings
        self.registry = registry
        self.skills = skills
        self.planner = planner
        self.executor = executor
        self.critic = critic
        self.verifier = verifier
        self.kb = kb
        self._env = Environment(
            loader=FileSystemLoader(str(PROMPT_DIR)),
            autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
            trim_blocks=True,
            lstrip_blocks=True,
        )

    # -- model calls -------------------------------------------------------
    async def _ask(self, provider: Provider, messages: list[Message], max_tokens: int) -> tuple[str, str]:
        parts: list[str] = []
        error = ""
        try:
            async for event in provider.stream(
                messages, None, temperature=self.settings.temperature, max_tokens=max_tokens
            ):
                if event.kind == "text":
                    parts.append(event.text)
                elif event.kind == "error":
                    error = event.error
        except Exception as exc:  # noqa: BLE001 - a provider crash is a fact to report
            error = f"{type(exc).__name__}: {exc}"
        return "".join(p if isinstance(p, str) else str(p) for p in parts).strip(), error

    async def _plan(self, task: str) -> tuple[str, str]:
        prompt = self._env.get_template("planner.jinja").render(task=task, max_steps=self.settings.max_steps)
        return await self._ask(self.planner, [Message("user", prompt)], self.settings.max_tokens)

    async def _review(self, task: str, plan: str, record: RunRecord) -> tuple[CriticVerdict | None, str]:
        prompt = self._env.get_template("critic.jinja").render(
            task=task,
            plan=plan or "(no plan was produced)",
            summary=record.summary or record.final_text or "(the executor wrote no summary)",
            files=_file_brief(record),
            commands=_command_brief(record),
            issues="\n".join(f"- {i}" for i in record.open_issues) or "- none recorded",
            tests="\n".join(f"- {t}" for t in record.tests_run) or "- none recorded",
        )
        text, error = await self._ask(
            self.critic, [Message("user", prompt)], self.settings.critic_max_tokens
        )
        if error:
            return None, error
        return parse_verdict(text), ""

    async def _verify(self, task: str, plan: str, record: RunRecord) -> tuple[CriticVerdict | None, str]:
        """Check the executor's claims against what the record shows actually happened."""
        if self.verifier is None:
            return None, "no verifier model is configured"
        prompt = self._env.get_template("verifier.jinja").render(
            task=task,
            plan=plan or "(no plan was produced)",
            summary=record.summary or record.final_text or "(the executor wrote no summary)",
            files=_file_brief(record),
            commands=_command_brief(record),
            issues="\n".join(f"- {i}" for i in record.open_issues) or "- none recorded",
            tests="\n".join(f"- {t}" for t in record.tests_run) or "- none recorded",
        )
        text, error = await self._ask(
            self.verifier, [Message("user", prompt)], self.settings.critic_max_tokens
        )
        if error:
            return None, error
        return parse_verdict(text), ""

    # -- the loop ----------------------------------------------------------
    async def run(
        self,
        task: str,
        *,
        emit: Emit | None = None,
        history: list[Message] | None = None,
        session_id: str = "",
    ) -> RunRecord:
        emit = emit or _noop
        record = RunRecord(
            task=task,
            provider="multi",
            model=f"executor={self.settings.model_for('executor')} critic={self.settings.model_for('critic')}",
            mode="multi",
            session_id=session_id,
        )
        record.models = {
            "planner": self.settings.model_for("planner"),
            "executor": self.settings.model_for("executor"),
            "critic": self.settings.model_for("critic"),
            "verifier": self.settings.model_for("verifier"),
        }

        plan, plan_error = await self._plan(task)
        if plan_error:
            if looks_like_quota(plan_error):
                record.degraded = True
                record.notes.append("planner skipped: Workers AI allowance exhausted, running executor only")
            else:
                record.notes.append(f"planner failed: {plan_error[:300]}")
        record.rounds.append({"index": 0, "plan": plan, "verdict": None, "defects": [], "summary": ""})
        await emit({"type": "plan", "text": plan, "error": plan_error})

        feedback = ""
        approved = False
        verifier_sent_back = 0
        rounds = max(1, int(self.settings.critic_rounds))

        for index in range(1, rounds + 1):
            await emit({"type": "round", "index": index, "phase": "executor", "rounds": rounds})
            executor_task = self._first_task(task, plan) if index == 1 else self._repair_task(task, feedback)
            agent = Agent(self.executor, self.registry, self.skills, self.settings, kb=self.kb)
            attempt = await agent.run(
                executor_task,
                emit=self._round_emit(emit, index),
                history=history,
                session_id=session_id,
                lifecycle=False,
            )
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
            }
            record.rounds.append(round_entry)

            if attempt.status == "error":
                error_text = next((s.detail for s in attempt.steps if s.kind == "error"), "")
                if looks_like_quota(error_text):
                    record.degraded = True
                    record.notes.append(
                        "executor stopped on the Workers AI allowance; the run ended single-model with the work so far"
                    )
                else:
                    record.open_issues.append(f"round {index} executor failed: {error_text[:300]}")
                break

            await emit({"type": "round", "index": index, "phase": "critic", "rounds": rounds})
            verdict, critic_error = await self._review(task, plan, attempt)

            if critic_error:
                if looks_like_quota(critic_error):
                    record.degraded = True
                    record.notes.append(
                        "critic skipped: Workers AI allowance exhausted, so the run continued single-model"
                    )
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
            if index == rounds:
                record.open_issues.append(
                    f"after {rounds} round(s) the critic still requested changes: {verdict.summary or 'see round ' + str(index)}"
                )

        if not approved and not any(r.get("verdict") == "approve" for r in record.rounds):
            if not record.open_issues:
                record.open_issues.append("the critic never approved this run")

        record.summary = record.summary or (record.rounds[-1].get("executor_summary") if record.rounds else "")
        record.final_text = record.final_text or record.summary
        verify_record(record)
        record.finish("finished")
        await emit({"type": "meta", **record.meta()})
        await emit({"type": "report", "run_id": record.id, "status": record.status})
        await emit({"type": "done", "run_id": record.id, "status": record.status})
        return record

    # -- helpers -----------------------------------------------------------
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
    def _repair_task(task: str, feedback: str) -> str:
        return (
            "Repair: a separate reviewer checked the previous attempt against the task and found these defects.\n\n"
            f"{feedback}\n\n"
            "Fix exactly these, keep everything that already works, and re-run the checks. "
            "The workspace already holds the previous attempt.\n\n"
            f"Task: {task}"
        )


def _file_brief(record: RunRecord, limit: int = 6, diff_chars: int = 1200) -> str:
    changed = record.changed_files()
    if not changed:
        return "(no files were changed)"
    blocks = []
    for file in changed[:limit]:
        blocks.append(f"### {file.path} ({file.change})\n```diff\n{file.diff()[:diff_chars]}\n```")
    if len(changed) > limit:
        blocks.append(f"... and {len(changed) - limit} more changed files")
    return "\n\n".join(blocks)


def _command_brief(record: RunRecord) -> str:
    if not record.commands:
        return "(no commands were run)"
    lines = []
    for command in record.commands:
        first = command.command.splitlines()[0][:120]
        lines.append(f"- `{first}` -> exit {command.exit_code}")
        if command.exit_code not in (0, None):
            tail = (command.stderr or command.stdout or "").strip().splitlines()[-3:]
            lines.extend(f"    {line[:160]}" for line in tail)
    return "\n".join(lines)
