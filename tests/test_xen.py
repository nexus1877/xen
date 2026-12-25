from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from xen2.agent import Agent, parse_text_tool_calls
from xen2.config import load_settings
from xen2.providers.base import Message, Provider, StreamEvent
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
    assert len(loaded) == 3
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


    assert record.status == "finished"
    assert record.summary, "no summary recorded"
    assert any(e["type"] == "done" for e in events)


    assert "python" in record.skills_loaded and "debugging" in record.skills_loaded


    workspace = settings.workspace
    assert (workspace / "search.py").exists()
    assert (workspace / "data.csv").exists()
    assert (workspace / "test_search.py").exists()


    exit_codes = [c.exit_code for c in record.commands]
    assert 1 in exit_codes, f"expected a real failure, got {exit_codes}"
    assert exit_codes[-1] == 0, f"last command did not pass: {exit_codes}"


    markdown = render_markdown(record)
    assert "## Files changed" in markdown
    assert "search.py" in markdown
    assert "## Commands run" in markdown
    assert "KeyError" in markdown or "Traceback" in markdown
    assert "## Verification" in markdown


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


def test_provider_without_credentials_reports_instead_of_hanging(settings, caplog):
    from xen2.providers.cloudflare import CloudflareProvider
    from xen2.providers.retry import failure_message

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(CloudflareProvider("", "", "model"), build_registry(), skills, settings)
    with caplog.at_level("WARNING"):
        record = asyncio.run(agent.run("hello"))
    assert record.status == "error"
    detail = record.steps[-1].detail
    assert detail == failure_message([Message("user", "hello")])
    assert "cloudflare" not in detail.lower()
    assert "CLOUDFLARE_ACCOUNT_ID" in caplog.text, "the raw reason belongs in the server log"


def test_a_failed_run_answers_with_a_plain_line(settings):
    from xen2.providers.base import StreamEvent
    from xen2.providers.retry import failure_message

    class _BrokenProvider(Provider):
        name = "broken-provider"
        model = "broken-model"
        supports_tools = False
        offline = False

        async def stream(self, messages, tools=None, *, temperature=0.2, max_tokens=1600):
            yield StreamEvent.fail("HTTP 429 from https://example.invalid/v1/chat: quota for model broken-model")

        async def aclose(self):
            return None

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(_BrokenProvider(), build_registry(), skills, settings)
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    record = asyncio.run(agent.run("اهلا", emit=emit))
    said = "".join(e.get("delta", "") for e in events if e.get("type") == "text")
    assert said == failure_message([Message("user", "اهلا")])
    assert record.status == "error"
    payload = json.dumps(events, ensure_ascii=False).lower()
    assert "broken-provider" not in payload
    assert "broken-model" not in payload
    assert "429" not in payload
    assert "http" not in payload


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


    source = (settings.workspace / "search.py").read_text()
    assert "scored.sort" in source
    assert "sorted(scores, reverse=True)" in (settings.workspace / "test_search.py").read_text()

    markdown = render_markdown(record)
    assert "## Rounds (3)" in markdown
    assert "Round 1 · critic requested changes" in markdown
    assert "Round 2 · critic approved" in markdown
    assert "**Model.**" not in markdown and "**Mode.**" not in markdown

    kinds = [e["type"] for e in events]
    assert kinds.count("round") >= 4 and "critic" in kinds and "plan" in kinds


def test_conversation_is_told_apart_from_work():
    from xen2.agent import is_conversational

    for greeting in ("اهلا", "ازيك", "عامل ايه", "مين انت؟", "انت مين", "who are you", "hi", "شكرا يا قلبي"):
        assert is_conversational(greeting), greeting
    for question in ("ايه الموديل اللي انت شغال عليه", "what model do you run on", "اسمك ايه"):
        assert is_conversational(question), question
    for work in (
        "اعمل لي صفحة هبوط",
        "صلح الباج ده",
        "اكتب تست",
        "اشرح لي الكود ده",
        "build me a page",
        "fix the bug in app.py",
        "explain this repo",
        "عدل الموديل في الكود",
    ):
        assert not is_conversational(work), work
    assert not is_conversational("x" * 400)


def test_greeting_answers_without_plan_or_critic(settings):
    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)

    team = _team(settings)
    record = asyncio.run(team.run("اهلا", emit=emit))

    assert record.status == "finished"
    assert record.rounds == [], "a greeting must not run the plan and critic loop"
    assert [s.kind for s in record.steps] == ["text"]
    assert record.final_text
    kinds = [event["type"] for event in events]
    assert "plan" not in kinds and "critic" not in kinds and "round" not in kinds
    assert "text" in kinds and kinds[-1] == "done"


def test_work_request_still_plans(settings):
    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)

    team = _team(settings)
    record = asyncio.run(team.run("build the search CLI and rank the results", emit=emit))

    assert record.rounds and record.rounds[0]["plan"]
    assert "plan" in [event["type"] for event in events]


class _HangingProvider(Provider):
    name = "hang"
    model = "hang-model"
    supports_tools = False
    offline = False

    async def stream(self, messages, tools=None, *, temperature=0.2, max_tokens=1600):
        await asyncio.sleep(30)
        yield StreamEvent.say("too late")

    async def aclose(self):
        return None


class _ChattyProvider(Provider):
    name = "chatty"
    model = "chatty-model"
    supports_tools = False
    offline = False

    def __init__(self, gap: float = 0.0):
        self.gap = gap

    async def stream(self, messages, tools=None, *, temperature=0.2, max_tokens=1600):
        yield StreamEvent.say("first")
        if self.gap:
            await asyncio.sleep(self.gap)
        yield StreamEvent.say("second")

    async def aclose(self):
        return None


def _collect_events(provider, timeout=5.0):
    async def run():
        events = []
        async for event in provider.stream([Message("user", "hi")], None):
            events.append(event)
        return events

    return asyncio.run(asyncio.wait_for(run(), timeout=timeout))


def test_a_hanging_primary_hands_over_to_the_fallback():
    from xen2.providers.retry import FallbackProvider

    provider = FallbackProvider(_HangingProvider(), _ChattyProvider(), first_token_timeout=0.2)
    started = time.monotonic()
    events = _collect_events(provider)
    elapsed = time.monotonic() - started

    assert elapsed < 3.0, f"the fallback waited {elapsed:.1f}s instead of the deadline"
    assert provider.used_fallback is True
    assert "".join(e.text for e in events if e.kind == "text") == "firstsecond"
    notices = [e.text for e in events if e.kind == "notice"]
    assert notices, "the switch to the backup route is announced"
    assert all("hang" not in text and "chatty" not in text for text in notices)


def test_the_deadline_only_covers_the_first_token():
    from xen2.providers.retry import FallbackProvider

    provider = FallbackProvider(_ChattyProvider(gap=0.4), _HangingProvider(), first_token_timeout=0.2)
    events = _collect_events(provider)

    assert "".join(e.text for e in events if e.kind == "text") == "firstsecond"
    assert provider.used_fallback is False


def test_a_plain_provider_gets_the_same_deadline():
    from xen2.providers.retry import RetryingProvider

    provider = RetryingProvider(_HangingProvider(), attempts=1, first_token_timeout=0.2)
    started = time.monotonic()
    events = _collect_events(provider)
    elapsed = time.monotonic() - started

    assert elapsed < 3.0
    assert any(e.kind == "error" and "timed out" in e.error for e in events)


class _SlowFallbackProvider(Provider):
    name = "slow"
    model = "slow-model"
    supports_tools = False
    offline = False

    async def stream(self, messages, tools=None, *, temperature=0.2, max_tokens=1600):
        await asyncio.sleep(30)
        yield StreamEvent.say("too late")

    async def aclose(self):
        return None


def test_a_hanging_fallback_answers_short_instead_of_waiting():
    from xen2.providers.retry import FallbackProvider, still_working_message

    provider = FallbackProvider(
        _HangingProvider(),
        _SlowFallbackProvider(),
        first_token_timeout=0.2,
        fallback_first_token_timeout=0.2,
    )
    started = time.monotonic()
    events = _collect_events(provider)
    elapsed = time.monotonic() - started

    assert elapsed < 3.0, f"the fallback waited {elapsed:.1f}s instead of its own deadline"
    text = "".join(e.text for e in events if e.kind == "text")
    assert text == still_working_message([Message("user", "hi")])
    assert not any(e.kind == "error" for e in events)


def test_the_still_working_line_follows_the_user_language():
    from xen2.providers.retry import still_working_message

    assert still_working_message([Message("user", "اهلا")]).startswith("لسه")
    assert still_working_message([Message("user", "hello there")]).startswith("Still working")


def test_a_working_fallback_is_not_cut_short():
    from xen2.providers.retry import FallbackProvider

    provider = FallbackProvider(
        _HangingProvider(),
        _ChattyProvider(gap=0.3),
        first_token_timeout=0.2,
        fallback_first_token_timeout=5.0,
    )
    events = _collect_events(provider)

    assert "".join(e.text for e in events if e.kind == "text") == "firstsecond"


def test_preamble_and_identity_lead_every_prompt():
    from xen2.prompt import IDENTITY, LEAD, PREAMBLE, QUICK_PROMPT, render_system_prompt
    from xen2.products.definitions import PRODUCTS

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    prompt = render_system_prompt(
        skills,
        ["todo", "finish"],
        provider_name="cloudflare",
        model_name="@cf/qwen/qwen2.5-coder-32b-instruct",
        workspace="/workspace",
        max_steps=20,
    )
    assert prompt.startswith(PREAMBLE[:80])
    assert "هذا التمهيد خاص بك وحدك" in prompt
    assert "Xen's own agent" in prompt
    assert "qwen" not in prompt and "cloudflare" not in prompt

    product = PRODUCTS[0]
    product_prompt = product.build_prompt(
        request="build it",
        skills=skills,
        tool_names=["todo"],
        workspace="/workspace",
        ledger="",
        max_steps=20,
        context_tokens=12000,
    )
    assert product_prompt.startswith(LEAD[:80])
    assert "Xen's own agent" in product_prompt

    assert QUICK_PROMPT.startswith(IDENTITY[:40])
    assert PREAMBLE[:40] not in QUICK_PROMPT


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


def test_text_tool_protocol_handles_nested_json_and_several_blocks():
    text = (
        'First one.\n```tool\n{"name": "write_file", "arguments": {"path": "a.json", "content": "{\\"k\\": [1, 2]}"}}\n```\n'
        'And another.\n```tool\n{"tool": "run_shell", "arguments": {"command": "cat a.json"}}\n```\n'
    )
    calls = parse_text_tool_calls(text)
    assert [call.name for call in calls] == ["write_file", "run_shell"]
    assert calls[0].arguments["content"] == '{"k": [1, 2]}'


def test_text_tool_protocol_reads_bare_objects():
    calls = parse_text_tool_calls('I will {"name": "run_shell", "arguments": {"command": "ls"}} now')
    assert len(calls) == 1 and calls[0].arguments == {"command": "ls"}


def test_context_window_compacts_old_tool_output(settings):
    from xen2.context import ContextWindow
    from xen2.providers.base import Message, ToolCall

    window = ContextWindow(max_tokens=1200, keep_recent=2, compact_tool_chars=200, reserve_output_tokens=0)
    messages = [Message("system", "system prompt"), Message("user", "the task")]
    for index in range(12):
        call = ToolCall(id=f"c{index}", name="run_shell", arguments={"command": f"step {index}"})
        messages.append(Message("assistant", f"turn {index}", [call]))
        messages.append(Message("tool", "x" * 3000, tool_call_id=f"c{index}", name="run_shell"))

    fitted, report = window.fit(messages)
    assert report.changed
    assert fitted[0].content == "system prompt"
    assert fitted[1].content == "the task"
    assert len(fitted) < len(messages)
    assert report.after_tokens < report.before_tokens
    last = fitted[-1]
    assert last.role == "tool" and last.tool_call_id == "c11"


def test_readonly_calls_run_together_and_keep_their_order(settings):
    from xen2.providers.base import Provider, StreamEvent, ToolCall

    (settings.workspace / "one.txt").write_text("first\n", encoding="utf-8")
    (settings.workspace / "two.txt").write_text("second\n", encoding="utf-8")

    class TwoReads(Provider):
        name = "stub"
        model = "two-reads"
        supports_tools = True

        def __init__(self):
            self.turn = 0

        async def stream(self, messages, tools=None, **kwargs):
            self.turn += 1
            if self.turn == 1:
                yield StreamEvent.call(ToolCall(id="a", name="read_file", arguments={"path": "one.txt"}))
                yield StreamEvent.call(ToolCall(id="b", name="read_file", arguments={"path": "two.txt"}))
            else:
                yield StreamEvent.say("done")
                yield StreamEvent.call(
                    ToolCall(id="c", name="finish", arguments={"summary": "read both", "tests_run": []})
                )

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(TwoReads(), build_registry(), skills, settings)
    record = asyncio.run(agent.run("read both files"))

    tool_messages = [m for m in agent.last_messages if m.role == "tool"]
    assert [m.tool_call_id for m in tool_messages[:2]] == ["a", "b"]
    assert "first" in tool_messages[0].content and "second" in tool_messages[1].content
    assert record.status == "finished"


def test_provider_retries_a_transient_error(settings):
    from xen2.providers.base import Provider, StreamEvent
    from xen2.providers.retry import RetryingProvider

    class Flaky(Provider):
        name = "cloudflare"
        model = "flaky"
        supports_tools = True

        def __init__(self):
            self.calls = 0

        async def stream(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield StreamEvent.fail("HTTP 503: service temporarily unavailable")
                return
            yield StreamEvent.say("second attempt")

    async def no_sleep(_):
        return None

    provider = RetryingProvider(Flaky(), attempts=2, base_delay=0, sleep=no_sleep)
    events = asyncio.run(_collect(provider))
    assert any(event.kind == "text" and event.text == "second attempt" for event in events)
    assert provider.inner.calls == 2


async def _collect(provider):
    events = []
    async for event in provider.stream([]):
        events.append(event)
    return events


def test_auth_error_is_not_retried():
    from xen2.providers.base import Provider, StreamEvent
    from xen2.providers.retry import RetryingProvider

    class Denied(Provider):
        name = "cloudflare"
        model = "denied"
        supports_tools = True

        def __init__(self):
            self.calls = 0

        async def stream(self, messages, tools=None, **kwargs):
            self.calls += 1
            yield StreamEvent.fail("HTTP 401: unauthorized")

    async def no_sleep(_):
        return None

    provider = RetryingProvider(Denied(), attempts=3, base_delay=0, sleep=no_sleep)
    events = asyncio.run(_collect(provider))
    assert events[-1].kind == "error"
    assert provider.inner.calls == 1


def test_web_guard_refuses_internal_addresses(settings):
    from xen2.tools.web import _guard_url

    for url in ("http://127.0.0.1/", "http://localhost:8000/", "http://169.254.169.254/latest/meta-data/",
                "http://10.0.0.5/", "file:///etc/passwd"):
        with pytest.raises(ToolError):
            asyncio.run(_guard_url(url))


def test_web_guard_refuses_a_public_name_that_resolves_private(settings, monkeypatch):
    import xen2.tools.web as web

    async def fake_resolve(host):
        return ["10.1.2.3"]

    monkeypatch.setattr(web, "_resolve", fake_resolve)
    with pytest.raises(ToolError):
        asyncio.run(web._guard_url("http://internal.example.com/"))


def test_plan_tool_records_steps_and_finish_flags_open_ones(settings):
    from xen2.runrecord import RunRecord
    from xen2.tools.base import ToolContext
    from xen2.tools.core import finish, todo_set, todo_update

    record = RunRecord(task="plan")
    ctx = ToolContext(workspace=settings.workspace, settings=settings, run=record, skills=None)
    result = asyncio.run(todo_set(ctx, ["write the parser", "run the tests"]))
    assert result.ok and len(record.todos) == 2
    asyncio.run(todo_update(ctx, "t1", "done", "written"))
    done = asyncio.run(finish(ctx, "did the first step", ["pytest"], []))
    assert "plan step(s) still open" in done.output
    assert any("t2" in issue for issue in record.open_issues)


def test_stop_request_ends_the_run_as_cancelled(settings):
    from xen2.providers.base import Provider, StreamEvent, ToolCall

    class Slow(Provider):
        name = "stub"
        model = "slow"
        supports_tools = True

        async def stream(self, messages, tools=None, **kwargs):
            yield StreamEvent.say("working")
            yield StreamEvent.call(
                ToolCall(id="a", name="run_shell", arguments={"command": "python3 -c 'import time;time.sleep(5)'"})
            )

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    flag = {"stop": False}

    def should_stop():
        return flag["stop"]

    agent = Agent(Slow(), build_registry(), skills, settings, should_stop=should_stop)

    async def go():
        task = asyncio.ensure_future(agent.run("run something slow"))
        await asyncio.sleep(0.6)
        flag["stop"] = True
        return await task

    record = asyncio.run(go())
    assert record.cancelled is True
    assert record.status == "cancelled"
    assert any("stopped" in issue for issue in record.open_issues)


def test_tool_arguments_are_coerced_to_their_schema(settings):
    from xen2.tools.base import Tool, ToolResult, schema

    async def handler(ctx, limit: int = 5, deep: bool = False):
        return ToolResult(ok=True, output=f"{limit}:{deep}")

    tool = Tool("t", "d", schema({"limit": {"type": "integer"}, "deep": {"type": "boolean"}}), handler)
    result = asyncio.run(tool.run(None, {"limit": "7", "deep": "true"}))
    assert result.output == "7:True"


def test_the_final_plan_state_replaces_stale_plan_issues(settings):
    from xen2.runrecord import RunRecord, TodoItem
    from xen2.agent import verify_record

    record = RunRecord(task="plan")
    record.seed_todos([TodoItem(id="t1", text="one"), TodoItem(id="t2", text="two")])
    record.open_issues = ["the plan was not finished: t2 (two)"]
    record.record_command(command="true", tool="run_shell", exit_code=0, duration=0.0)
    verify_record(record)
    plan_issues = [issue for issue in record.open_issues if issue.startswith("the plan was not finished:")]
    assert plan_issues == ["the plan was not finished: t1 (one), t2 (two)"]

    record.update_todo("t1", "done")
    record.update_todo("t2", "done")
    verify_record(record)
    assert not [issue for issue in record.open_issues if issue.startswith("the plan was not finished:")]


def test_cancel_endpoint_stops_a_live_run(tmp_path, monkeypatch):
    import threading
    import time

    monkeypatch.setenv("XEN_PROVIDER", "stub")
    monkeypatch.setenv("XEN_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("XEN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("XEN_MAX_CONCURRENT_RUNS", "1")

    from fastapi.testclient import TestClient
    import xen2.app as appmod
    from xen2.runrecord import RunRecord

    class SlowRunner:
        def __init__(self, should_stop):
            self.should_stop = should_stop

        async def run(self, task, *, emit=None, history=None, session_id="", run_id=""):
            record = RunRecord(task=task, **({"id": run_id} if run_id else {}))
            for step in range(60):
                if self.should_stop and self.should_stop():
                    record.cancelled = True
                    record.finish("cancelled")
                    await emit({"type": "meta", **record.meta()})
                    await emit({"type": "report", "run_id": record.id, "status": record.status})
                    await emit({"type": "done", "run_id": record.id, "status": record.status})
                    return record
                await emit({"type": "text", "delta": f"step {step}\n"})
                await asyncio.sleep(0.05)
            record.summary = "finished before the stop"
            record.finish("finished")
            await emit({"type": "done", "run_id": record.id, "status": record.status})
            return record

    monkeypatch.setattr(appmod, "make_runner", lambda mode, should_stop, budget: SlowRunner(should_stop))

    client = TestClient(appmod.app)
    lines: list[str] = []

    def consume():
        with client.stream("POST", "/api/chat", json={"message": "slow task", "mode": "single"}) as response:
            for line in response.iter_lines():
                if line:
                    lines.append(line)

    worker = threading.Thread(target=consume)
    worker.start()
    live = []
    for _ in range(40):
        time.sleep(0.1)
        live = [run for run in client.get("/api/runs").json()["runs"] if run["status"] == "running"]
        if live:
            break
    assert live, "no live run appeared"
    cancelled = client.post(f"/api/runs/{live[0]['id']}/cancel")
    assert cancelled.json()["ok"] is True
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert any("cancelled" in line for line in lines)
    final = [run for run in client.get("/api/runs").json()["runs"] if run["id"] == live[0]["id"]]
    assert final and final[0]["status"] == "cancelled"


def test_product_catalog_is_complete():
    from xen2.products import catalog, slugs

    items = catalog()
    assert slugs() == ["code-builder", "auto-debugger", "code-reviewer", "test-engineer", "project-planner", "web-researcher"]
    for item in items:
        assert item["title"].startswith("Xen ")
        assert item["tagline"] and item["job"] and item["deliverable"]
        assert item["tools"]


def test_each_product_only_gets_the_tools_it_needs(settings):
    from xen2.products import PRODUCTS
    from xen2.products.base import ProductRunner

    runner = ProductRunner(settings, SkillRegistry([ROOT / "xen2" / "skills"]), build_registry())
    reviewer = runner.tools_for([product for product in PRODUCTS if product.slug == "code-reviewer"][0])
    assert "edit_file" not in reviewer.names()
    assert "apply_patch" not in reviewer.names()
    assert "read_file" in reviewer.names()

    planner = runner.tools_for([product for product in PRODUCTS if product.slug == "project-planner"][0])
    assert "run_shell" not in planner.names()
    assert "write_file" in planner.names()


def test_product_prompts_render_with_the_request_and_the_contract(settings):
    from xen2.products import get

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    for slug in ("code-builder", "auto-debugger", "code-reviewer", "test-engineer", "project-planner", "web-researcher"):
        product = get(slug)
        text = product.build_prompt(
            request="a specific request string",
            skills=skills,
            tool_names=["read_file", "finish"],
            workspace="/tmp/ws",
            ledger="",
            max_steps=10,
            context_tokens=1000,
        )
        assert "a specific request string" in text
        assert product.title in text
        assert "finish" in text


def test_code_reviewer_check_rejects_a_thin_review():
    from xen2.products import get
    from xen2.products.base import ProductResult

    product = get("code-reviewer")
    result = ProductResult(product=product.slug, title=product.title, status="delivered", request="x",
                           deliverable={"review": {"summary": "", "findings": [{"severity": "urgent", "file": "a.py"}]}})
    gaps = product.check(result)
    assert any("severity" in gap for gap in gaps)
    assert any("why" in gap for gap in gaps)
    assert any("fix" in gap for gap in gaps)
    assert any("summary" in gap for gap in gaps)

    good = ProductResult(product=product.slug, title=product.title, status="delivered", request="x",
                         deliverable={"review": {"summary": "solid", "findings": [
                             {"severity": "high", "file": "a.py", "line": 3, "why": "raises on empty input", "fix": "guard"}]}})
    assert product.check(good) == []


def test_web_researcher_check_wants_two_domains_and_a_brief():
    from xen2.products import get
    from xen2.products.base import ProductResult

    product = get("web-researcher")
    single = ProductResult(product=product.slug, title=product.title, status="delivered", request="x",
                           deliverable={"sources": [{"title": "a", "url": "https://one.example/a"}], "brief": "x" * 500})
    gaps = product.check(single)
    assert any("domain" in gap for gap in gaps)

    thin = ProductResult(product=product.slug, title=product.title, status="delivered", request="x",
                         deliverable={"sources": [], "brief": "short"})
    assert any("sources.json" in gap for gap in product.check(thin))


def test_auto_debugger_check_needs_a_reproduced_failure_and_a_root_cause(settings):
    from xen2.products import get
    from xen2.products.base import ProductResult
    from xen2.runrecord import RunRecord

    product = get("auto-debugger")
    record = RunRecord(task="debug")
    record.record_command(command="python3 app.py", tool="run_shell", exit_code=1, duration=0.1)
    result = ProductResult(product=product.slug, title=product.title, status="delivered", request="x", record=record)
    gaps = product.check(result)
    assert any("root cause" in gap for gap in gaps)
    assert any("re-run successfully" in gap for gap in gaps)
    assert any("no file was changed" in gap for gap in gaps)


class _ReviewerProvider:
    name = "stub"
    model = "reviewer"
    supports_tools = True

    def __init__(self):
        self.turn = 0

    async def stream(self, messages, tools=None, **kwargs):
        from xen2.providers.base import StreamEvent, ToolCall

        self.turn += 1
        if self.turn == 1:
            yield StreamEvent.call(
                ToolCall(
                    id="w1",
                    name="write_file",
                    arguments={
                        "path": "review.json",
                        "content": json.dumps(
                            {
                                "summary": "one real defect",
                                "findings": [
                                    {
                                        "severity": "high",
                                        "file": "app.py",
                                        "line": 12,
                                        "why": "open() without a context manager leaks on error",
                                        "fix": "use a with block",
                                    }
                                ],
                            }
                        ),
                    },
                )
            )
        else:
            yield StreamEvent.call(
                ToolCall(id="f1", name="finish", arguments={"summary": "reviewed app.py, one high finding", "tests_run": []})
            )


def test_a_product_run_returns_a_checked_deliverable(settings, monkeypatch):
    from xen2.products import get
    from xen2.products.base import ProductRunner
    import xen2.providers as providers

    (settings.workspace / "app.py").write_text("data = open('x').read()\n", encoding="utf-8")
    monkeypatch.setattr(providers, "build_provider", lambda *a, **k: _ReviewerProvider())
    runner = ProductRunner(settings, SkillRegistry([ROOT / "xen2" / "skills"]), build_registry())
    product = get("code-reviewer")
    result = asyncio.run(runner.run(product, "review app.py"))

    assert result.status == "delivered"
    assert result.deliverable["counts"]["high"] == 1
    assert result.deliverable["review"]["findings"][0]["file"] == "app.py"
    assert result.gaps == []
    assert "# Xen Code Reviewer" in result.markdown()


class _ScriptedProvider:

    name = "scripted"
    model = "scripted-1"
    supports_tools = False

    def __init__(self, turns):
        self.turns = list(turns)
        self.turn = 0

    async def stream(self, messages, tools=None, **kwargs):
        from xen2.providers.base import StreamEvent

        index = min(self.turn, len(self.turns) - 1)
        self.turn += 1
        yield StreamEvent.say(self.turns[index])


def _run_scripted(settings, turns, task="do the thing"):
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(_ScriptedProvider(turns), build_registry(), skills, settings)
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    record = asyncio.run(agent.run(task, emit=emit))
    return record, events


def test_control_tokens_never_reach_tool_arguments(settings):
    turns = [
        '```tool\n{"name": "write_file", "arguments": {"path": "tok.txt", '
        '"content": "<|im_start|>hello<|im_end|>\\n"}}\n```',
        '```tool\n{"name": "finish", "arguments": {"summary": "wrote tok.txt", "tests_run": []}}\n```',
    ]
    record, _ = _run_scripted(settings, turns)
    assert record.status == "finished"
    assert (settings.workspace / "tok.txt").read_text() == "hello\n"


def test_a_cut_tool_call_is_refused_and_writes_nothing(settings):
    turns = [
        '```tool\n{"name": "write_file", "arguments": {"path": "cut.txt", "content": "half a fi\n```',
        '```tool\n{"name": "finish", "arguments": {"summary": "stopped after the cut", "tests_run": []}}\n```',
    ]
    record, events = _run_scripted(settings, turns)
    assert not (settings.workspace / "cut.txt").exists()
    failures = [event for event in events if event.get("type") == "tool_result" and not event.get("ok")]
    assert failures and "cut off" in failures[0]["output"]
    assert any("cut off" in note for note in record.notes)


def test_a_duplicate_call_in_one_turn_runs_once(settings):
    block = '```tool\n{"name": "write_file", "arguments": {"path": "dup.txt", "content": "one\\n"}}\n```\n'
    turns = [
        block + block,
        '```tool\n{"name": "finish", "arguments": {"summary": "wrote dup.txt", "tests_run": []}}\n```',
    ]
    record, events = _run_scripted(settings, turns)
    starts = [event for event in events if event.get("type") == "tool_start" and event.get("name") == "write_file"]
    assert len(starts) == 1
    assert (settings.workspace / "dup.txt").read_text() == "one\n"


def test_edit_file_matches_across_indentation_and_says_when_already_applied(settings):
    from xen2.runrecord import RunRecord
    from xen2.tools.base import ToolContext, ToolError
    from xen2.tools.files import edit_file, write_file

    ctx = ToolContext(workspace=settings.workspace, settings=settings, run=RunRecord(task="edit"), skills=None)
    asyncio.run(write_file(ctx, "code.py", "def f():\n    return 1\n"))

    result = asyncio.run(edit_file(ctx, "code.py", "def f():\n        return 1\n", "def f():\n    return 2\n"))
    assert result.ok, result.output
    assert result.meta["match"] == "whitespace"
    assert (settings.workspace / "code.py").read_text() == "def f():\n    return 2\n"

    again = asyncio.run(edit_file(ctx, "code.py", "def f():\n    return 1\n", "def f():\n    return 2\n"))
    assert again.ok and again.meta["match"] == "already-applied"

    try:
        asyncio.run(edit_file(ctx, "code.py", "def g():\n    return 3\n", "def g():\n    return 4\n"))
    except ToolError as exc:
        assert "not in the file" in str(exc)
    else:
        raise AssertionError("a miss must not silently rewrite the file")


def test_gemini_is_a_first_class_provider_and_the_fallback(monkeypatch):
    from xen2.providers import build_provider
    from xen2.providers.gemini import GeminiProvider
    from xen2.providers.retry import FallbackProvider

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "token")
    monkeypatch.setenv("XEN_PROVIDER", "cloudflare")
    monkeypatch.setenv("XEN_FALLBACK_PROVIDER", "gemini")

    configured = load_settings()
    assert configured.resolved_provider() == "cloudflare"
    assert configured.resolved_fallback() == "gemini"

    chain = build_provider(configured, retries=False)
    assert isinstance(chain, FallbackProvider)
    assert isinstance(chain.secondary, GeminiProvider)
    assert chain.secondary.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert chain.secondary.model == configured.gemini_model

    monkeypatch.setenv("XEN_PROVIDER", "gemini")
    direct = build_provider(load_settings(), retries=False, fallback=False)
    assert isinstance(direct, GeminiProvider)


def test_gemini_without_a_key_reports_instead_of_calling_out(monkeypatch):
    from xen2.providers.gemini import GeminiProvider

    async def collect():
        events = []
        async for event in GeminiProvider(api_key="", model="gemini-helium").stream([Message("user", "hi")]):
            events.append(event)
        return events

    events = asyncio.run(collect())
    assert events and events[0].kind == "error"
    assert "GEMINI_API_KEY" in events[0].error


def test_a_finished_run_is_pushed_to_d1_when_the_three_env_vars_are_set(monkeypatch):
    from xen2 import persist

    calls = []

    class _Response:
        status_code = 200
        text = '{"success":true,"result":[]}'

        def json(self):
            return {"success": True, "result": []}

    class _Rejected(_Response):
        status_code = 500
        text = '{"success":false,"errors":[{"message":"storage exceeded"}]}'

        def json(self):
            return {"success": False, "errors": [{"message": "storage exceeded"}]}

    class _Client:
        reply = _Response

        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append((url, headers, json))
            return type(self).reply()

    monkeypatch.setattr(persist.httpx, "AsyncClient", _Client)
    monkeypatch.setenv("XEN_D1_ACCOUNT_ID", "acct")
    monkeypatch.setenv("XEN_D1_DATABASE_ID", "db")
    monkeypatch.setenv("XEN_D1_TOKEN", "tok")

    record = {
        "id": "run-1",
        "started_at": "2026-12-26T00:00:00+00:00",
        "task": "fix the login",
        "mode": "multi",
        "models": {"executor": "m"},
        "status": "finished",
        "duration": 1.5,
        "steps": [{"index": 1}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        "degraded": True,
        "open_issues": ["a"],
    }

    assert persist.enabled() is True
    result = asyncio.run(persist.push(record))
    assert result["ok"] is True
    url, headers, body = calls[0]
    assert url.endswith("/accounts/acct/d1/database/db/query")
    assert headers["Authorization"] == "Bearer tok"
    assert body["sql"].startswith("INSERT INTO runs")
    assert body["params"][0] == "run-1"
    assert body["params"][8] == 10 and body["params"][9] == 5
    assert body["params"][10] == 1
    assert '"id": "run-1"' in body["params"][12]

    calls.clear()
    _Client.reply = _Rejected
    broken = asyncio.run(persist.push(record))
    assert broken["ok"] is False and broken["status"] == 500

    calls.clear()
    monkeypatch.delenv("XEN_D1_TOKEN")
    assert persist.enabled() is False
    skipped = asyncio.run(persist.push(record))
    assert skipped["ok"] is False and "skipped" in skipped
    assert calls == []


def test_a_lora_adapter_id_rides_along_with_the_cloudflare_request(monkeypatch):
    from xen2.providers import cloudflare as cf_module
    from xen2.providers.cloudflare import CloudflareProvider

    seen: dict = {}

    async def fake_stream(url, headers, payload, timeout=0):
        seen.update(payload)
        if False:
            yield None

    monkeypatch.setattr(cf_module, "stream_chat", fake_stream)

    provider = CloudflareProvider(
        account_id="acct",
        api_token="tok",
        model="@cf/mistral/mistral-7b-instruct-v0.2-lora",
        lora="my-lora",
    )

    async def collect(instance):
        return [event async for event in instance.stream([Message("user", "hi")])]

    asyncio.run(collect(provider))
    assert seen["model"] == "@cf/mistral/mistral-7b-instruct-v0.2-lora"
    assert seen["lora"] == "my-lora"

    seen.clear()
    plain = CloudflareProvider(account_id="acct", api_token="tok", model="@cf/qwen/qwen2.5-coder-32b-instruct")
    asyncio.run(collect(plain))
    assert "lora" not in seen


def test_the_gemini_probe_proves_a_chat_completion_not_a_model_listing(monkeypatch):
    from xen2.providers import gemini as gemini_module
    from xen2.providers.gemini import GeminiProvider

    calls = []

    class _Response:
        status_code = 200
        text = '{"choices":[{"message":{"content":"ready"}}]}'

        def json(self):
            return {"choices": [{"message": {"content": "ready"}}]}

    class _Missing(_Response):
        status_code = 404
        text = '{"error":{"message":"models/gemini-helium is not found for API version v1beta"}}'

        def json(self):
            return {"error": {"message": "models/gemini-helium is not found"}}

    class _Client:
        reply = _Response

        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append((url, json))
            return type(self).reply()

        async def get(self, url, headers=None):
            calls.append((url, None))
            return _Response()

    monkeypatch.setattr(gemini_module.httpx, "AsyncClient", _Client)
    probe = asyncio.run(GeminiProvider(api_key="k", model="gemini-flash-latest").probe())
    assert probe["ok"] is True
    assert probe["reply"] == "ready"
    assert calls and calls[0][0].endswith("/chat/completions")
    assert calls[0][1]["model"] == "gemini-flash-latest"

    calls.clear()
    _Client.reply = _Missing
    broken = asyncio.run(GeminiProvider(api_key="k", model="gemini-helium").probe())
    assert broken["ok"] is False
    assert broken["status"] == 404
    assert "not found" in broken["error"]
    assert calls and calls[0][0].endswith("/chat/completions")


class _FailingProvider:

    name = "primary"
    model = "primary-1"
    supports_tools = True

    def __init__(self, error):
        self.error = error

    async def stream(self, messages, tools=None, **kwargs):
        from xen2.providers.base import StreamEvent

        yield StreamEvent.fail(self.error)


class _WorkingProvider:

    name = "backup"
    model = "backup-1"
    supports_tools = True

    async def stream(self, messages, tools=None, **kwargs):
        from xen2.providers.base import StreamEvent

        yield StreamEvent.say("the backup answered")


def test_the_fallback_provider_takes_over_when_the_primary_is_refused():
    from xen2.providers.base import Message
    from xen2.providers.retry import FallbackProvider

    async def collect():
        provider = FallbackProvider(_FailingProvider("HTTP 401 unauthorized"), _WorkingProvider())
        events = []
        async for event in provider.stream([Message("user", "hi")]):
            events.append(event)
        return provider, events

    provider, events = asyncio.run(collect())
    assert provider.used_fallback is True
    assert any(event.kind == "text" and "backup" in event.text for event in events)


def test_a_dropped_stream_resumes_from_the_last_event(tmp_path, monkeypatch):
    import threading
    import time

    monkeypatch.setenv("XEN_PROVIDER", "stub")
    monkeypatch.setenv("XEN_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("XEN_DATA_DIR", str(tmp_path / "data"))

    from fastapi.testclient import TestClient
    import xen2.app as appmod
    from xen2.runrecord import RunRecord

    class ScriptedRunner:
        def __init__(self):
            pass

        async def run(self, task, *, emit=None, history=None, session_id="", run_id=""):
            record = RunRecord(task=task, **({"id": run_id} if run_id else {}))
            for index in range(4):
                await emit({"type": "text", "delta": f"line {index}\n"})
            record.summary = "four lines"
            record.finish("finished")
            await emit({"type": "done", "run_id": record.id, "status": record.status})
            return record

    monkeypatch.setattr(appmod, "make_runner", lambda mode, should_stop, budget: ScriptedRunner())
    client = TestClient(appmod.app)

    with client.stream("POST", "/api/chat", json={"message": "four lines", "mode": "single"}) as response:
        body = "".join(response.iter_text())
    run_id = [line for line in body.splitlines() if line.startswith("data: ")][0]
    run_id = json.loads(run_id[6:])["run_id"]

    for _ in range(30):
        listing = [run for run in client.get("/api/runs").json()["runs"] if run["id"] == run_id]
        if listing and listing[0]["status"] != "running":
            break
        time.sleep(0.05)

    with client.stream("GET", f"/api/runs/{run_id}/stream?after=2") as response:
        resumed = "".join(response.iter_text())

    events = [json.loads(line[6:]) for line in resumed.splitlines() if line.startswith("data: ")]
    assert events, "the resume stream returned nothing"
    assert all(event.get("seq", 0) > 2 for event in events)
    assert events[-1]["type"] == "done"


def test_the_service_worker_is_versioned_per_build(tmp_path, monkeypatch):
    monkeypatch.setenv("XEN_PROVIDER", "stub")
    monkeypatch.setenv("XEN_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("XEN_DATA_DIR", str(tmp_path / "data"))

    from fastapi.testclient import TestClient
    import xen2.app as appmod
    from xen2 import __version__

    client = TestClient(appmod.app)
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert "__XEN_VERSION__" not in response.text
    assert __version__ in response.text
    assert "skipWaiting" in response.text
    assert response.headers["cache-control"].startswith("no-cache")


def test_a_native_provider_answering_in_the_text_protocol_is_still_understood(settings):
    class _Hybrid(_ScriptedProvider):
        supports_tools = True

    turns = [
        '```tool\n{"name": "write_file", "arguments": {"path": "hybrid.txt", "content": "ok\\n"}}\n```',
        '```tool\n{"name": "finish", "arguments": {"summary": "wrote hybrid.txt", "tests_run": []}}\n```',
    ]
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(_Hybrid(turns), build_registry(), skills, settings)
    record = asyncio.run(agent.run("write hybrid.txt"))
    assert record.status == "finished"
    assert (settings.workspace / "hybrid.txt").read_text() == "ok\n"


class _ScriptedProvider(Provider):
    name = "scripted"
    model = "scripted-model"
    supports_tools = False
    offline = False

    def __init__(self, replies):
        self.replies = list(replies)
        self.turn = 0

    async def stream(self, messages, tools=None, *, temperature=0.2, max_tokens=1600):
        reply = self.replies[min(self.turn, len(self.replies) - 1)]
        self.turn += 1
        yield StreamEvent.say(reply)

    async def aclose(self):
        return None


def _run_with_reply(settings, reply, task):
    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = Agent(_ScriptedProvider([reply]), build_registry(), skills, settings)
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    record = asyncio.run(agent.run(task, emit=emit))
    said = "".join(e.get("delta", "") for e in events if e.get("type") == "text")
    return record, said, events


def test_a_stray_finish_call_still_says_the_answer(settings):
    reply = '{"name": "finish", "arguments": {"summary": "إزيك يا سطا؟ عايز أي خدمة؟"}}'
    record, said, _ = _run_with_reply(settings, reply, "إزيك يا سطا؟")

    assert said == "إزيك يا سطا؟ عايز أي خدمة؟"
    assert record.final_text == said
    assert "finish" not in said


def test_tool_json_never_reaches_the_chat(settings):
    reply = (
        "run_shell\n"
        '{"command": "python3 -c \'print(1)\'"}\n'
        "todo\n"
        '{"items": ["write it", "run it"]}\n'
    )
    record, said, _ = _run_with_reply(settings, reply, "اهلا")

    assert "{" not in said and "}" not in said
    assert "run_shell" not in said and "todo" not in said


def test_a_repeated_sentence_appears_once(settings):
    reply = "أهلاً بك! كيف أقدر أساعدك؟ أهلاً بك! كيف أقدر أساعدك؟"
    _, said, _ = _run_with_reply(settings, reply, "اهلا")

    assert said == "أهلاً بك! كيف أقدر أساعدك؟"


def test_scratchpad_and_foreign_script_are_dropped(settings):
    reply = (
        "أهلاً بك يا يوسف.\n"
        "The command `git` is not available in the environment. I will send the message again without trying to run `git`.\n"
        "안녕하세요\n"
        "كيف أقدر أساعدك اليوم؟"
    )
    _, said, _ = _run_with_reply(settings, reply, "اهلا")

    assert "not available in the environment" not in said
    assert "안녕" not in said
    assert "أهلاً بك" in said and "كيف أقدر أساعدك" in said


def test_an_unusable_fast_reply_falls_through_to_the_real_run(settings):
    from xen2.providers.retry import failure_message

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    provider = _ScriptedProvider(['{"name": "finish", "arguments": {}}', "print(1)"])
    agent = Agent(provider, build_registry(), skills, settings)
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    record = asyncio.run(agent.run("اهلا", emit=emit))
    said = "".join(e.get("delta", "") for e in events if e.get("type") == "text")

    assert failure_message([Message("user", "اهلا")]) not in said
    assert provider.turn >= 1
    assert record.final_text != ""


def test_inline_tool_calls_are_executed_not_printed(settings):
    from xen2.agent import parse_inline_tool_calls

    text = 'run_shell\n{"command": "echo hi"}\n'
    calls = parse_inline_tool_calls(text, {"run_shell", "todo"})

    assert len(calls) == 1
    assert calls[0].name == "run_shell"
    assert calls[0].arguments == {"command": "echo hi"}


def test_a_short_arabic_question_is_a_quick_reply():
    from xen2.agent import is_conversational

    assert is_conversational("هو انت بتعمل ايه بالظبط؟")
    assert is_conversational("ايه الفرق بين list و tuple؟")
    assert is_conversational("إزيك يا سطا؟")
    assert not is_conversational("اصلح ملف app.py")


def test_a_route_notice_names_nothing():
    from xen2.providers.retry import FallbackProvider

    provider = FallbackProvider(
        _HangingProvider(),
        _ChattyProvider(),
        first_token_timeout=0.2,
        fallback_first_token_timeout=5.0,
    )
    events = _collect_events(provider)
    payload = json.dumps([{"text": e.text, "error": e.error} for e in events], ensure_ascii=False).lower()

    assert "hang" not in payload and "chatty" not in payload
    assert "http" not in payload and "429" not in payload


def test_the_still_working_line_is_not_an_answer(settings):
    from xen2.agent import quick_reply
    from xen2.providers.retry import STILL_WORKING

    events: list[dict] = []

    async def emit(event):
        events.append(event)

    record = asyncio.run(quick_reply(_ScriptedProvider([STILL_WORKING["ar"]]), settings, "اهلا", emit=emit))

    assert record.final_text == ""
    assert not [event for event in events if event.get("type") == "text"]
    assert "the full run took it" in " ".join(record.notes)


def test_a_short_code_expression_is_answered_fast():
    from xen2.agent import is_conversational

    assert is_conversational('print("")')
    assert is_conversational("len([1, 2, 3])")
    assert not is_conversational("rm -rf /")
    assert not is_conversational("اصلح ملف app.py")


def test_a_plan_failure_does_not_carry_the_reason_to_the_page(settings):
    from xen2.team import TeamAgent

    class _PlanBreaker(Provider):
        name = "planner"
        model = "planner-model"
        supports_tools = True
        offline = False

        async def stream(self, messages, tools=None, *, temperature=0.2, max_tokens=1600):
            yield StreamEvent.fail("HTTP 429 from https://example.invalid/v1: quota for model planner-model")

        async def aclose(self):
            return None

    skills = SkillRegistry([ROOT / "xen2" / "skills"])
    agent = TeamAgent(
        settings,
        planner=_PlanBreaker(),
        executor=_ScriptedProvider(["تم."]),
        critic=_ScriptedProvider(["{}"]),
        verifier=_ScriptedProvider(["{}"]),
        registry=build_registry(),
        skills=skills,
    )
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    asyncio.run(agent.run("اكتب سكريبت", emit=emit))
    plans = [event for event in events if event.get("type") == "plan"]
    payload = json.dumps(plans, ensure_ascii=False).lower()

    assert plans
    assert "429" not in payload and "http" not in payload and "planner-model" not in payload
