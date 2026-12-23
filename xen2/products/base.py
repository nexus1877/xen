from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..prompt import IDENTITY, LEAD

from ..agent import Agent, Emit
from ..config import Settings
from ..report import render_markdown
from ..runrecord import RunRecord
from ..skills import SkillRegistry
from ..team import TeamAgent
from ..tools import ToolContext, ToolRegistry

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(PROMPT_DIR)),
        autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


Check = Callable[["ProductResult"], list[str]]


@dataclass
class Product:
    slug: str
    title: str
    tagline: str
    job: str
    tools: tuple[str, ...]
    prompt: str
    request_hint: str
    deliverable: str
    mode: str = "single"
    skills: tuple[str, ...] = ()
    artifact: str = ""
    check: Check | None = None
    extract: Callable[[RunRecord, Path], dict] = None

    def build_prompt(self, *, request: str, skills: SkillRegistry, tool_names: list[str],
                     workspace: str, ledger: str, max_steps: int, context_tokens: int) -> str:
        template = _environment().get_template(self.prompt)
        bodies = []
        for name in self.skills:
            skill = skills.get(name)
            if skill is not None:
                bodies.append(skill.render())
        return LEAD + "\n" + IDENTITY + "\n" + template.render(
            product=self,
            request=request,
            skill_index=skills.index(),
            skill_bodies="\n\n".join(bodies),
            tool_names=", ".join(tool_names),
            workspace=workspace,
            ledger=ledger,
            max_steps=max_steps,
            context_tokens=context_tokens,
        )


@dataclass
class ProductResult:
    product: str
    title: str
    status: str
    request: str
    deliverable: dict = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    record: RunRecord | None = None
    notes: dict = field(default_factory=dict)

    def markdown(self) -> str:
        lines = [f"# {self.title}", "", f"**Request.** {self.request}", "", f"**Status.** {self.status}"]
        if self.gaps:
            lines.append("")
            lines.append("**Gaps.**")
            for gap in self.gaps:
                lines.append(f"- {gap}")
        lines.append("")
        lines.append("## Deliverable")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(self.deliverable, indent=2, ensure_ascii=False))
        lines.append("```")
        lines.append("")
        if self.record is not None:
            lines.append(render_markdown(self.record))
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "product": self.product,
            "title": self.title,
            "status": self.status,
            "request": self.request,
            "deliverable": self.deliverable,
            "gaps": self.gaps,
            "run_id": self.record.id if self.record else "",
            "summary": self.record.summary if self.record else "",
        }


def _read_json(workspace: Path, name: str) -> tuple[dict | None, str]:
    path = workspace / name
    if not path.exists():
        return None, f"{name} was not written"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return None, f"{name} is not valid JSON: {exc}"
    if not isinstance(data, dict):
        return None, f"{name} must hold a JSON object"
    return data, ""


def _read_text(workspace: Path, name: str) -> tuple[str, str]:
    path = workspace / name
    if not path.exists():
        return "", f"{name} was not written"
    try:
        return path.read_text(encoding="utf-8"), ""
    except OSError as exc:
        return "", f"{name} could not be read: {exc}"


class ProductRunner:
    def __init__(self, settings: Settings, skills: SkillRegistry, registry: ToolRegistry, kb=None):
        self.settings = settings
        self.skills = skills
        self.registry = registry
        self.kb = kb

    def tools_for(self, product: Product) -> ToolRegistry:
        return self.registry.subset(product.tools)

    async def run(
        self,
        product: Product,
        request: str,
        *,
        emit: Emit | None = None,
        should_stop: Callable[[], bool] | None = None,
        run_id: str = "",
    ) -> ProductResult:
        registry = self.tools_for(product)
        workspace = self.settings.workspace
        prompt_fn = lambda ledger: product.build_prompt(
            request=request,
            skills=self.skills,
            tool_names=registry.names(),
            workspace=str(workspace),
            ledger=ledger,
            max_steps=self.settings.max_steps,
            context_tokens=self.settings.context_tokens,
        )
        task = f"{product.request_hint}\n\n{request}".strip()
        if product.mode == "multi" and self.settings.resolved_provider() in {"cloudflare", "stub"}:
            from ..providers import build_provider

            runner = TeamAgent(
                self.settings,
                registry,
                self.skills,
                planner=build_provider(self.settings, role="planner", should_stop=should_stop),
                executor=build_provider(self.settings, role="executor", should_stop=should_stop),
                critic=build_provider(self.settings, role="critic", should_stop=should_stop),
                verifier=build_provider(self.settings, role="verifier", should_stop=should_stop),
                kb=self.kb,
                should_stop=should_stop,
                executor_prompt_fn=prompt_fn,
            )
        else:
            from ..providers import build_provider

            runner = Agent(
                build_provider(self.settings, role="executor", should_stop=should_stop),
                registry,
                self.skills,
                self.settings,
                kb=self.kb,
                role=product.slug,
                should_stop=should_stop,
                prompt_fn=prompt_fn,
            )
        async def forward(event: dict) -> None:
            if event.get("type") == "done":
                return
            if emit is not None:
                await emit(event)

        record = await runner.run(task, emit=forward, run_id=run_id)
        notes = dict(getattr(runner, "last_notes", {}) or {})
        result = ProductResult(
            product=product.slug,
            title=product.title,
            status="delivered",
            request=request,
            deliverable=product.extract(record, workspace) if product.extract else common_deliverable(record, workspace),
            record=record,
            notes=notes,
        )
        result.gaps = product.check(result) if product.check else []
        if record.status != "finished":
            result.gaps.append(f"the run ended with status {record.status}")
        result.status = "failed" if record.status == "error" else ("delivered_with_gaps" if result.gaps else "delivered")
        return result


def common_deliverable(record: RunRecord, workspace: Path) -> dict:
    return {
        "files": [
            {"path": file.path, "change": file.change, "added": file.added_lines(), "removed": file.removed_lines()}
            for file in record.changed_files()
        ],
        "commands": [
            {"command": command.command.splitlines()[0][:200], "exit_code": command.exit_code}
            for command in record.commands
        ],
        "summary": record.summary,
        "open_issues": record.open_issues,
        "plan": [{"id": todo.id, "text": todo.text, "status": todo.status} for todo in record.todos],
    }
