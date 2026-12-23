from __future__ import annotations

from .base import STR, Tool, ToolContext, ToolResult, schema


async def load_skill(ctx: ToolContext, names: list[str] | str) -> ToolResult:
    if isinstance(names, str):
        names = [names]
    names = [n.strip() for n in names if n and str(n).strip()]
    if not names:
        return ToolResult(ok=False, output="names is required")
    loaded = ctx.skills.load(names)
    if not loaded:
        near = [skill.name for skill in ctx.skills.search(" ".join(names), 5)]
        hint = f" Closest matches: {', '.join(near)}." if near else ""
        return ToolResult(
            ok=False,
            output=f"no skill matched {names}.{hint} Installed: {', '.join(ctx.skills.names())}",
        )
    missing = [n for n in names if ctx.skills.get(n) is None]
    ctx.run.record_skill([skill.name for skill in loaded])
    body = "\n\n---\n\n".join(skill.render() for skill in loaded)
    if missing:
        body += f"\n\n(not found: {', '.join(missing)})"
    return ToolResult(ok=True, output=body, meta={"loaded": [skill.name for skill in loaded]})


async def find_skill(ctx: ToolContext, query: str, limit: int = 5) -> ToolResult:
    matches = ctx.skills.search(query, int(limit or 5))
    if not matches:
        return ToolResult(ok=True, output=f"no skill matched '{query}'. Installed: {', '.join(ctx.skills.names())}")
    lines = [f"- {skill.name} [{skill.category}]: {skill.description}" for skill in matches]
    return ToolResult(ok=True, output="candidates:\n" + "\n".join(lines), meta={"count": len(matches)})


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


async def todo_set(ctx: ToolContext, items: list) -> ToolResult:
    if isinstance(items, str):
        items = [line for line in items.splitlines() if line.strip()]
    if not items:
        return ToolResult(ok=False, output="items is required: a list of short steps")
    todos = ctx.run.set_todos(items)
    rendered = "\n".join(f"{todo.id} [{todo.status}] {todo.text}" for todo in todos)
    return ToolResult(
        ok=True,
        output=f"plan saved ({len(todos)} steps)\n{rendered}",
        meta={"todos": [todo.as_dict() for todo in todos]},
    )


async def todo_update(ctx: ToolContext, id: str, status: str = "", note: str = "") -> ToolResult:
    if not ctx.run.todos:
        return ToolResult(ok=False, output="no plan yet: call `todo` with the steps first")
    todo = ctx.run.update_todo(id, status, note)
    if todo is None:
        known = ", ".join(item.id for item in ctx.run.todos)
        return ToolResult(ok=False, output=f"no step with id '{id}'. Steps: {known}")
    open_items = ctx.run.todos_open()
    return ToolResult(
        ok=True,
        output=f"{todo.id} [{todo.status}] {todo.text}" + (f" — {todo.note}" if todo.note else ""),
        meta={"todos": [item.as_dict() for item in ctx.run.todos], "open": len(open_items)},
    )


async def finish(
    ctx: ToolContext,
    summary: str,
    tests_run: list[str] | None = None,
    open_issues: list[str] | None = None,
) -> ToolResult:
    ctx.run.summary = (summary or "").strip()
    ctx.run.tests_run = [str(t) for t in (tests_run or []) if str(t).strip()]
    ctx.run.open_issues = [str(i) for i in (open_issues or []) if str(i).strip()]
    open_todos = ctx.run.todos_open()
    warning = ""
    if open_todos:
        listed = ", ".join(f"{todo.id} ({todo.text[:40]})" for todo in open_todos)
        ctx.run.open_issues.append(f"the plan was not finished: {listed}")
        warning = f"\nwarning: {len(open_todos)} plan step(s) still open and recorded as open issues: {listed}"
    ctx.scratch["finished"] = True
    return ToolResult(
        ok=True,
        output="run marked finished; writing the report" + warning,
        meta={"todos": [todo.as_dict() for todo in ctx.run.todos]} if ctx.run.todos else {},
    )


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="todo",
            description=(
                "Write or replace the plan for this run: a short ordered list of steps. Call it once near the start, "
                "then keep it honest with `todo_update`. The plan is shown to the user and in the report."
            ),
            parameters=schema(
                {
                    "items": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Steps in order, e.g. [\"write search.py\", \"run the tests\"].",
                    }
                },
                ["items"],
            ),
            handler=todo_set,
            tags=("meta",),
        ),
        Tool(
            name="todo_update",
            description="Mark one plan step active, done or blocked, with an optional note.",
            parameters=schema(
                {
                    "id": {**STR, "description": "Step id from the plan, e.g. t1."},
                    "status": {**STR, "description": "pending | active | done | blocked."},
                    "note": {**STR, "description": "One line on what happened."},
                },
                ["id"],
            ),
            handler=todo_update,
            tags=("meta",),
        ),
        Tool(
            name="load_skill",
            description=(
                "Load one or more skill packs into context. Skills are plain-language playbooks; load the matching "
                "one before doing unfamiliar work instead of guessing. Max 3 per call."
            ),
            parameters=schema(
                {
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Skill names, e.g. [\"luau-roblox\"].",
                    }
                },
                ["names"],
            ),
            handler=load_skill,
            tags=("meta",),
        ),
        Tool(
            name="find_skill",
            description="Search the skill library by keywords when the index does not obviously name the right pack.",
            parameters=schema(
                {
                    "query": {**STR, "description": "What you are about to do."},
                    "limit": {"type": "integer", "description": "How many candidates, default 5."},
                },
                ["query"],
            ),
            handler=find_skill,
            tags=("meta", "read"),
            readonly=True,
        ),
        Tool(
            name="note",
            description="Save a short working note, or read one back by key with an empty text.",
            parameters=schema(
                {
                    "key": {**STR, "description": "Note name."},
                    "text": {**STR, "description": "Content to store; empty to read."},
                },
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
            tags=("meta", "read"),
            readonly=True,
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
                    "tests_run": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Verification commands that passed.",
                    },
                    "open_issues": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Anything unresolved.",
                    },
                },
                ["summary"],
            ),
            handler=finish,
            tags=("meta",),
        ),
    ]
