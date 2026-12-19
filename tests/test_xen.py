"""End-to-end proof that the harness works without a model.

The stub provider supplies the words; every tool call it makes is executed for
real in a temporary workspace. If the loop, the sandbox, the file layer, the
self-repair cycle or the report were broken, these tests fail.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from xen2.agent import Agent, parse_text_tool_calls
from xen2.config import load_settings
from xen2.providers.base import Message
from xen2.providers.stub import StubProvider
from xen2.report import render_markdown
from xen2.skills import SkillRegistry
from xen2.tools import build_registry
from xen2.tools.base import ToolContext, ToolError
from xen2.tools.kb import KnowledgeBase

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def settings(tmp_path):
    return load_settings(
        provider="stub",
        workspace=tmp_path / "workspace",
        data_dir=tmp_path / "data",
        max_steps=20,
    )


def test_skill_library_is_complete():
    registry = SkillRegistry([ROOT / "xen2" / "skills"])
    names = set(registry.names())
    expected = {"luau-roblox", "obfuscated-code", "python", "web-apps", "git", "debugging", "ai-apps"}
    assert expected <= names, f"missing skills: {expected - names}"
    for skill in registry.all():
        assert skill.description, f"{skill.name} has no description"
        assert len(skill.body) > 500, f"{skill.name} body is too thin"


def test_skill_index_is_compact_and_load_is_capped():
    registry = SkillRegistry([ROOT / "xen2" / "skills"])
    index = registry.index()
    assert "luau-roblox" in index
    assert len(index) < 3000

    loaded = registry.load(["python", "debugging", "git", "web-apps"])
    assert len(loaded) == 3  # MAX_SKILLS_PER_LOAD
    assert loaded[0].name == "python"


def test_text_tool_protocol_parses_blocks():
    text = (
        "Looking at the file first.\n\n"
        '```tool\n{"name": "read_file", "arguments": {"path": "app.py"}}\n```\n'
    )
    calls = parse_text_tool_calls(text)
    assert len(calls) == 1
    assert calls[0].name == "read_file"
    assert calls[0].arguments == {"path": "app.py"}


def test_paths_are_confined_to_the_workspace(settings):
    ctx = ToolContext(workspace=settings.workspace, settings=settings, run=None, skills=None)
    with pytest.raises(ToolError):
        ctx.resolve("../../etc/passwd")
    assert ctx.resolve("src/app.py").is_relative_to(settings.workspace.resolve())


def test_full_run_with_real_tools(settings):
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    registry = build_registry()
    kb = KnowledgeBase(settings.data_dir / "kb.sqlite")
    agent = Agent(StubProvider(), registry, skills, settings, kb=kb)

    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)

    record = asyncio.run(agent.run("Build the search CLI and prove it works.", emit=emit))

    # the loop ran to completion
    assert record.status == "finished"
    assert record.summary, "no summary recorded"
    assert any(e["type"] == "done" for e in events)

    # skills were loaded through the tool, not injected
    assert "python" in record.skills_loaded and "debugging" in record.skills_loaded

    # real files exist on disk
    workspace = settings.workspace
    assert (workspace / "search.py").exists()
    assert (workspace / "data.csv").exists()
    assert (workspace / "test_search.py").exists()

    # a real command failed, and a later one succeeded: the repair loop did work
    exit_codes = [c.exit_code for c in record.commands]
    assert 1 in exit_codes, f"expected a real failure, got {exit_codes}"
    assert exit_codes[-1] == 0, f"last command did not pass: {exit_codes}"

    # the report is built from the record
    markdown = render_markdown(record)
    assert "## Files changed" in markdown
    assert "search.py" in markdown
    assert "## Commands run" in markdown
    assert "KeyError" in markdown or "Traceback" in markdown
    assert "## Verification" in markdown

    # every event the UI needs was emitted
    kinds = {e["type"] for e in events}
    assert {"status", "text", "tool_start", "tool_result", "report", "done"} <= kinds


def test_verification_catches_an_unproven_claim(settings):
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(StubProvider(), build_registry(), skills, settings)

    from xen2.runrecord import RunRecord

    record = RunRecord(task="claim without evidence", provider="stub", model="stub")
    record.tests_run = ["python3 test_that_never_ran.py"]
    record.record_command(command="python3 other.py", tool="run_shell", exit_code=1, duration=0.1)
    agent.verify(record)

    joined = " ".join(record.open_issues)
    assert "test_that_never_ran.py" in joined
    assert "never re-run successfully" in joined


def test_report_json_is_serialisable(settings):
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(StubProvider(), build_registry(), skills, settings)
    record = asyncio.run(agent.run("Write a one-line hello file and check it."))
    payload = json.dumps(record.to_dict())
    assert record.id in payload


class _TextOnlyProvider:
    """A local model with no native tool calling: text blocks only."""

    name = "local"
    model = "fake-gguf"
    supports_tools = False

    def __init__(self):
        self.turn = 0

    async def stream(self, messages, tools=None, **kwargs):
        from xen2.providers.base import StreamEvent

        self.turn += 1
        if self.turn == 1:
            yield StreamEvent.say(
                'Writing it.\n```tool\n{"name": "write_file", "arguments": {"path": "hello.txt", "content": "hi\\n"}}\n```'
            )
        elif self.turn == 2:
            yield StreamEvent.say('```tool\n{"name": "run_shell", "arguments": {"command": "cat hello.txt"}}\n```')
        else:
            yield StreamEvent.say(
                'Done.\n```tool\n{"name": "finish", "arguments": {"summary": "wrote hello.txt", "tests_run": ["cat hello.txt"]}}\n```'
            )


def test_text_tool_protocol_runs_end_to_end(settings):
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(_TextOnlyProvider(), build_registry(), skills, settings)
    record = asyncio.run(agent.run("write hello.txt"))
    assert record.status == "finished"
    assert (settings.workspace / "hello.txt").read_text() == "hi\n"
    assert [c.command for c in record.commands] == ["cat hello.txt"]
    assert record.open_issues == []


def test_provider_without_credentials_reports_instead_of_hanging(settings):
    from xen2.providers.cloudflare import CloudflareProvider

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(CloudflareProvider("", "", "model"), build_registry(), skills, settings)
    record = asyncio.run(agent.run("hello"))
    assert record.status == "error"
    assert "CLOUDFLARE_ACCOUNT_ID" in record.steps[-1].detail


def test_apply_patch_edits_a_file(settings):
    from xen2.tools.base import ToolContext
    from xen2.tools.files import apply_patch, write_file
    from xen2.runrecord import RunRecord

    ctx = ToolContext(workspace=settings.workspace, settings=settings, run=RunRecord(task="patch"), skills=None)
    asyncio.run(write_file(ctx, "a.txt", "one\ntwo\nthree\n"))
    patch = "@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"
    result = asyncio.run(apply_patch(ctx, "a.txt", patch))
    assert result.ok, result.output
    assert (settings.workspace / "a.txt").read_text() == "one\nTWO\nthree\n"


def test_edit_file_refuses_ambiguous_match(settings):
    from xen2.tools.base import ToolContext
    from xen2.tools.files import edit_file, write_file
    from xen2.runrecord import RunRecord

    ctx = ToolContext(workspace=settings.workspace, settings=settings, run=RunRecord(task="edit"), skills=None)
    asyncio.run(write_file(ctx, "b.txt", "x\nx\n"))
    with pytest.raises(ToolError) as error:
        asyncio.run(edit_file(ctx, "b.txt", "x", "y"))
    assert "appears 2 times" in str(error.value)

    # through the registry the same failure comes back as a tool result
    from xen2.tools.base import ToolRegistry
    from xen2.tools.files import build_tools

    registry = ToolRegistry(build_tools())
    result = asyncio.run(registry.run("edit_file", {"path": "b.txt", "old_text": "x", "new_text": "y"}, ctx))
    assert not result.ok and "appears 2 times" in result.output


def test_created_then_edited_file_shows_the_edit(settings):
    from xen2.tools.base import ToolContext
    from xen2.tools.files import edit_file, write_file
    from xen2.runrecord import RunRecord

    record = RunRecord(task="edit a new file")
    ctx = ToolContext(workspace=settings.workspace, settings=settings, run=record, skills=None)
    asyncio.run(write_file(ctx, "c.py", "print('Title')\n"))
    asyncio.run(edit_file(ctx, "c.py", "'Title'", "'title'"))

    changed = record.changed_files()
    assert len(changed) == 1
    assert changed[0].change == "created, then edited"
    diff = changed[0].diff()
    assert "-print('Title')" in diff and "+print('title')" in diff


# -- multi-model team ------------------------------------------------------
def _team(settings, critic=None, planner=None, executor=None):
    from xen2.providers import build_provider
    from xen2.team import TeamAgent

    settings.mode = "multi"
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    return TeamAgent(
        settings,
        build_registry(),
        skills,
        planner=planner or build_provider(settings, role="planner"),
        executor=executor or build_provider(settings, role="executor"),
        critic=critic or build_provider(settings, role="critic"),
    )


def test_parse_verdict_handles_json_and_prose():
    from xen2.team import parse_verdict

    approve = parse_verdict('{"verdict": "approve", "summary": "fine", "defects": []}')
    assert approve.verdict == "approve" and approve.defects == []

    changes = parse_verdict('```json\n{"verdict":"changes","defects":[{"what":"x","where":"y","required_change":"z"}]}\n```')
    assert changes.verdict == "changes" and changes.defects[0]["required_change"] == "z"

    prose = parse_verdict("This needs changes: the ranking is missing.")
    assert prose.verdict == "changes"

    assert parse_verdict("no idea").verdict == "unparsed"


def test_multi_model_rounds_critic_then_repair(settings):
    from xen2.report import render_markdown

    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)

    team = _team(settings)
    record = asyncio.run(team.run("Task: build the search CLI and rank the results.", emit=emit))

    assert record.mode == "multi"
    assert record.status == "finished"

    plan_round = record.rounds[0]
    assert plan_round["index"] == 0 and plan_round["plan"]

    reviewed = [r for r in record.rounds if r["index"] > 0]
    assert len(reviewed) == 2, f"expected one repair round, got {len(reviewed)}"
    assert reviewed[0]["verdict"] == "changes"
    assert reviewed[0]["defects"], "the critic must name at least one defect"
    assert "ranked" in reviewed[0]["defects"][0]["what"].lower()
    assert reviewed[1]["verdict"] == "approve"

    # the repair is on disk, not just in the transcript
    source = (settings.workspace / "search.py").read_text()
    assert "scored.sort" in source
    assert "sorted(scores, reverse=True)" in (settings.workspace / "test_search.py").read_text()

    markdown = render_markdown(record)
    assert "## Rounds (3)" in markdown
    assert "Round 1 · critic requested changes" in markdown
    assert "Round 2 · critic approved" in markdown
    assert "multi-model" in markdown

    kinds = [e["type"] for e in events]
    assert kinds.count("round") >= 4 and "critic" in kinds and "plan" in kinds


def test_quota_exhaustion_degrades_to_single_model(settings):
    from xen2.providers.base import Provider, StreamEvent
    from xen2.providers import build_provider

    class QuotaProvider(Provider):
        name = "cloudflare"
        model = "quota"
        supports_tools = True

        async def stream(self, messages, tools=None, **kwargs):
            yield StreamEvent.fail(
                "HTTP 429: you have exceeded the daily free allocation of 10,000 neurons"
            )

    team = _team(settings, critic=QuotaProvider())
    record = asyncio.run(team.run("Task: build the search CLI"))

    assert record.degraded is True
    assert any("critic skipped" in note for note in record.notes)
    # the executor's work still landed
    assert (settings.workspace / "search.py").exists()
    assert "Degraded run" in render_markdown(record)


def test_multi_mode_is_refused_when_provider_has_one_model():
    local = load_settings(provider="local", mode="multi", local_model_path="/nonexistent.gguf",
                          workspace="/tmp/xen-mm", data_dir="/tmp/xen-mm-data")
    assert local.multi_model() is False
    cloud = load_settings(provider="cloudflare", mode="multi", cf_account_id="a", cf_api_token="b",
                          workspace="/tmp/xen-mm2", data_dir="/tmp/xen-mm2-data")
    assert cloud.multi_model() is True
    assert cloud.model_for("critic") == cloud.critic_model
