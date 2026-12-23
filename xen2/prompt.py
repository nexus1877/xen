from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .skills import SkillRegistry

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

TEXT_TOOL_PROTOCOL = """\
## Tool protocol (text mode)

This model has no native function calling, so a tool call is a fenced block:

```tool
{"name": "run_shell", "arguments": {"command": "python3 test.py"}}
```

Rules:
- One block per turn, valid JSON, on its own line. Anything outside the block is your message to the user.
- The tool result comes back as the next message, with `ok` or `failed` and the output. Read it before deciding the next step.
- Never write a tool result yourself. If it did not come back, it did not happen.
- Do not wrap a call in prose that pretends it already ran.
"""


def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(PROMPT_DIR)),
        autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def render_system_prompt(
    skills: SkillRegistry,
    tool_names: list[str],
    *,
    provider_name: str = "",
    model_name: str = "",
    supports_tools: bool = True,
    workspace: str = "",
    max_steps: int = 24,
    browser_backend: str = "http",
    search_enabled: bool = True,
    context_tokens: int = 14000,
    role: str = "executor",
    ledger: str = "",
) -> str:
    template = _environment().get_template("system_prompt.jinja")
    return template.render(
        skill_index=skills.index(),
        skill_count=len(skills.names()),
        tool_names=", ".join(tool_names),
        provider_name=provider_name,
        model_name=model_name,
        supports_tools=supports_tools,
        text_tool_protocol=TEXT_TOOL_PROTOCOL if not supports_tools else "",
        workspace=workspace,
        max_steps=max_steps,
        browser_backend=browser_backend,
        search_enabled=search_enabled,
        context_tokens=context_tokens,
        role=role,
        ledger=ledger,
    )
