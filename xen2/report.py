"""Run report: markdown built from the record, plus a light HTML rendering."""

from __future__ import annotations

import html
import json
import re

from .runrecord import RunRecord


def _fmt_duration(seconds: float) -> str:
    if seconds < 1:
        return f"{int(seconds * 1000)} ms"
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds // 60)}m {int(seconds % 60)}s"


def render_markdown(record: RunRecord) -> str:
    lines: list[str] = []
    lines.append("# Run report")
    lines.append("")
    lines.append(f"**Task.** {record.task}")
    lines.append("")
    turns = sum(1 for s in record.steps if s.kind == "text")
    if record.mode == "multi":
        status_line = (
            f"**Status.** {record.status} · **Turns.** {turns} · "
            f"**Time.** {_fmt_duration(record.duration())}"
        )
    else:
        status_line = (
            f"**Status.** {record.status} · **Model.** {record.provider}/{record.model} · "
            f"**Turns.** {turns} · **Time.** {_fmt_duration(record.duration())}"
        )
    if record.usage:
        prompt = record.usage.get("prompt_tokens", 0)
        completion = record.usage.get("completion_tokens", 0)
        status_line += f" · **Tokens.** {prompt:,} in / {completion:,} out"
    lines.append(status_line)
    lines.append("")
    if record.mode == "multi":
        models = record.models or {}
        lines.append(
            f"**Mode.** multi-model · planner `{models.get('planner', '?')}` · "
            f"executor `{models.get('executor', '?')}` · critic `{models.get('critic', '?')}`"
        )
        lines.append("")
    if record.degraded:
        lines.append("> **Degraded run.** The Workers AI allowance ran out mid-run, so the team fell back to "
                     "one model. The work below is real; the review loop is what stopped.")
        lines.append("")

    lines.append("## Summary")
    lines.append("")
    lines.append(record.summary or record.final_text or "_The run ended without a written summary._")
    lines.append("")

    verifier_rows = [r for r in (record.rounds or []) if isinstance(r, dict) and r.get("verifier")]
    if verifier_rows:
        lines.append("## Verifier")
        lines.append("")
        for row in verifier_rows:
            v = row.get("verifier") or {}
            verdict = v.get("verdict", "?")
            note = v.get("summary") or v.get("error") or ""
            lines.append(f"- round {row.get('index', '?')}: **{verdict}**" + (f" — {note}" if note else ""))
            for claim in (v.get("defects") or [])[:6]:
                what = claim.get("what") or claim.get("claim") or ""
                where = claim.get("where") or claim.get("evidence") or ""
                if what:
                    lines.append(f"  - unverified: {what}" + (f" ({where})" if where else ""))
        lines.append("")

    if record.rounds:
        lines.extend(_rounds_section(record))

    changed = record.changed_files()
    lines.append(f"## Files changed ({len(changed)})")
    lines.append("")
    if not changed:
        lines.append("_No files were changed._")
    for file in changed:
        lines.append(f"### `{file.path}` ({file.change})")
        lines.append("")
        lines.append("```diff")
        lines.append(file.diff().rstrip())
        lines.append("```")
        lines.append("")

    lines.append(f"## Commands run ({len(record.commands)})")
    lines.append("")
    if not record.commands:
        lines.append("_No commands were run._")
    else:
        lines.append("| # | command | exit | time |")
        lines.append("| --- | --- | --- | --- |")
        for index, command in enumerate(record.commands, 1):
            label = command.command.splitlines()[0].replace("|", "\\|")[:110]
            lines.append(f"| {index} | `{label}` | {command.exit_code} | {_fmt_duration(command.duration)} |")
        lines.append("")
        failures = [c for c in record.commands if c.exit_code not in (0, None)]
        if failures:
            lines.append("### Output of failed commands")
            lines.append("")
            for command in failures:
                lines.append(f"`{command.command.splitlines()[0][:100]}`")
                lines.append("")
                lines.append("```")
                lines.append((command.stderr or command.stdout or "").strip()[-1500:])
                lines.append("```")
                lines.append("")

    lines.append("## Verification")
    lines.append("")
    if record.tests_run:
        for test in record.tests_run:
            lines.append(f"- `{test}`")
    else:
        lines.append("- No verification command was recorded.")
    lines.append("")

    if record.skills_loaded:
        lines.append("## Skills used")
        lines.append("")
        for skill in record.skills_loaded:
            lines.append(f"- {skill}")
        lines.append("")

    if record.http:
        lines.append(f"## HTTP requests ({len(record.http)})")
        lines.append("")
        for entry in record.http:
            lines.append(f"- `{entry.id}` {entry.method} {entry.url} → {entry.status}")
        lines.append("")

    lines.append("## Open issues")
    lines.append("")
    if record.open_issues:
        for issue in record.open_issues:
            lines.append(f"- {issue}")
    else:
        lines.append("- None. Every command in this run ended at exit 0.")
    lines.append("")

    lines.append("## Timeline")
    lines.append("")
    for step in record.steps:
        if step.kind == "text":
            first = step.detail.strip().splitlines()[0] if step.detail.strip() else ""
            lines.append(f"{step.index}. **thought** · {first[:160]}")
        elif step.kind == "tool":
            lines.append(f"{step.index}. **{step.name}** · `{step.detail[:160]}`")
        else:
            lines.append(f"{step.index}. **{step.kind}** · {step.detail[:160]}")
    lines.append("")
    return "\n".join(l if isinstance(l, str) else str(l) for l in lines)


def _rounds_section(record: RunRecord) -> list[str]:
    lines = [f"## Rounds ({len(record.rounds)})", ""]
    for entry in record.rounds:
        index = entry.get("index", 0)
        if index == 0:
            lines.append("### Plan")
            lines.append("")
            lines.append(entry.get("plan") or "_(the planner produced no plan)_")
            lines.append("")
            continue
        verdict = entry.get("verdict")
        label = {
            "approve": "critic approved",
            "changes": "critic requested changes",
            "unparsed": "critic reply unreadable",
            None: "no review",
        }.get(verdict, str(verdict))
        lines.append(f"### Round {index} · {label}")
        lines.append("")
        if entry.get("executor_summary"):
            lines.append(f"**Executor.** {entry['executor_summary']}")
        if entry.get("files"):
            lines.append(f"**Files touched.** {', '.join(f'`{f}`' for f in entry['files'])}")
        lines.append(f"**Commands in this round.** {entry.get('commands', 0)}")
        if entry.get("summary"):
            lines.append(f"**Critic.** {entry['summary']}")
        for defect in entry.get("defects") or []:
            where = f" ({defect.get('where')})" if defect.get("where") else ""
            change = f" → {defect.get('required_change')}" if defect.get("required_change") else ""
            lines.append(f"- {defect.get('what', 'defect')}{where}{change}")
        lines.append("")
    if record.notes:
        lines.append("### Team notes")
        lines.append("")
        for note in record.notes:
            lines.append(f"- {note}")
        lines.append("")
    return lines


DIFF_BLOCK_RE = re.compile(r'(<pre><code class="language-diff">)(.*?)(</code></pre>)', re.DOTALL)


def _colorize_diffs(markup: str) -> str:
    """Turn diff code blocks into add/remove/context lines the eye can scan."""

    def replace(match: re.Match) -> str:
        head, body, tail = match.group(1), match.group(2), match.group(3)
        rendered = []
        for line in body.split("\n"):
            if line.startswith(("@@", "---", "+++")):
                css = "hunk"
            elif line.startswith("+"):
                css = "add"
            elif line.startswith("-"):
                css = "del"
            else:
                css = "ctx"
            rendered.append(f'<span class="{css}">{line}</span>')
        return head + "\n".join(rendered) + tail

    return DIFF_BLOCK_RE.sub(replace, markup)


def render_html(markdown_text: str) -> str:
    try:
        import markdown as md  # type: ignore[import-not-found]

        return _colorize_diffs(md.markdown(markdown_text, extensions=["fenced_code", "tables"]))
    except Exception:  # pragma: no cover - fallback when the package is absent
        return f"<pre>{html.escape(markdown_text)}</pre>"


def render_json(record: RunRecord) -> str:
    return json.dumps(record.to_dict(), indent=2, ensure_ascii=False)
