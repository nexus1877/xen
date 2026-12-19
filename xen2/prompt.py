"""System prompt assembly.

The prompt is a Jinja template plus two runtime facts: the skill index (names
and one-line descriptions) and the tool list. Skill bodies stay out of the
prompt until the agent asks for one, which is what keeps a large skill library
cheap.
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .skills import SkillRegistry

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

TEXT_TOOL_PROTOCOL = """\
## Tool protocol (text mode)

This model has no native function calling, so tools are called by writing one
fenced block per turn:

```tool
{"name": "run_shell", "arguments": {"command": "python3 test.py"}}
```

Rules:
- One block per turn. Everything outside the block is your message to the user.
- The tool result comes back as the next message, with `ok` or `failed` and the
  output. Read it before deciding the next step.
- Never invent a tool result. If you have not seen it come back, it did not happen.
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
    )
