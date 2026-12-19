"""Agent-state tools: load a skill, keep a scratchpad, finish the run."""

from __future__ import annotations

from .base import STR, Tool, ToolContext, ToolResult, schema


async def load_skill(ctx: ToolContext, names: list[str] | str) -> ToolResult:
    if isinstance(names, str):
        names = [names]
    names = [n.strip() for n in names if n and n.strip()]
    if not names:
        return ToolResult(ok=False, output="names is required")
    loaded = ctx.skills.load(names)
    if not loaded:
        return ToolResult(
            ok=False,
            output=f"no skill matched {names}. Installed: {', '.join(ctx.skills.names())}",
        )
    missing = [n for n in names if ctx.skills.get(n) is None]
    ctx.run.record_skill([skill.name for skill in loaded])
    body = "\n\n---\n\n".join(skill.render() for skill in loaded)
    if missing:
        body += f"\n\n(not found: {', '.join(missing)})"
    return ToolResult(ok=True, output=body, meta={"loaded": [skill.name for skill in loaded]})


async def note(ctx: ToolContext, key: str, text: str = "") -> ToolResult:
    if text:
        ctx.notes[key] = text
        return ToolResult(ok=True, output=f"saved note '{key}'")
    value = ctx.notes.get(key)
    return ToolResult(ok=value is not None, output=value or f"no note named '{key}'")


async def list_notes(ctx: ToolContext) -> ToolResult:
    if not ctx.notes:
        return ToolResult(ok=True, output="(no notes yet)")
    return ToolResult(ok=True, output="\n".join(f"- {k}: {v[:200]}" for k, v in ctx.notes.items()))


async def finish(
    ctx: ToolContext,
    summary: str,
    tests_run: list[str] | None = None,
    open_issues: list[str] | None = None,
) -> ToolResult:
    ctx.run.summary = summary.strip()
    ctx.run.tests_run = [t for t in (tests_run or []) if str(t).strip()]
    ctx.run.open_issues = [i for i in (open_issues or []) if str(i).strip()]
    ctx.scratch["finished"] = True
    return ToolResult(ok=True, output="run marked finished; writing the report")


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="load_skill",
            description=(
                "Load one or more skill packs into context. Skills are plain-language playbooks; load the matching "
                "one before doing unfamiliar work instead of guessing. Max 3 per call."
            ),
            parameters=schema(
                {"names": {"type": "array", "items": {"type": "string"}, "description": "Skill names, e.g. [\"luau-roblox\"]."}},
                ["names"],
            ),
            handler=load_skill,
            tags=("meta",),
        ),
        Tool(
            name="note",
            description="Save a short working note, or read one back by key with an empty text.",
            parameters=schema(
                {"key": {**STR, "description": "Note name."}, "text": {**STR, "description": "Content to store; empty to read."}},
                ["key"],
            ),
            handler=note,
            tags=("meta",),
        ),
        Tool(
            name="list_notes",
            description="List the working notes saved so far in this run.",
            parameters=schema({}),
            handler=list_notes,
            tags=("meta",),
        ),
        Tool(
            name="finish",
            description=(
                "End the run. Call this only when the task is actually done: summary says what changed, tests_run "
                "lists the commands that verified it, open_issues lists anything still broken or unverified."
            ),
            parameters=schema(
                {
                    "summary": {**STR, "description": "What was done, in two or three sentences."},
                    "tests_run": {"type": "array", "items": {"type": "string"}, "description": "Verification commands that passed."},
                    "open_issues": {"type": "array", "items": {"type": "string"}, "description": "Anything unresolved."},
                },
                ["summary"],
            ),
            handler=finish,
            tags=("meta",),
        ),
    ]
