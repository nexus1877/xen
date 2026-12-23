from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from .base import Message, Provider, StreamEvent, ToolCall

Policy = Callable[[list[Message]], list[dict[str, Any]]]

DATA_CSV = """id,url,title,text
1,https://example.com/roblox-1,Roblox scripting basics,learn luau roblox script basics
2,https://example.com/roblox-2,Luau obfuscation notes,roblox obfuscator luau vm
3,https://example.com/python-1,Python for beginners,python lists loops functions
4,https://example.com/roblox-3,Roblox remote events,roblox script remote events client
5,https://example.com/git-1,Git undo guide,git reset revert commit
"""


SEARCH_PY_V1 = '''import argparse
import csv
import sys

ROWS = "data.csv"


def load(path=ROWS):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def search(query, rows):
    words = [w for w in query.lower().split() if w]
    scored = []
    for row in rows:
        text = (row["Title"] + " " + row["text"]).lower()
        score = sum(text.count(word) for word in words)
        if score:
            scored.append((score, row))
    scored.sort(key=lambda pair: -pair[0])
    return scored


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", required=True)
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    results = search(args.query, load())
    if not results:
        print("no matches")
        return 1
    for score, row in results[: args.limit]:
        print(f"{score:>3}  {row['title']}  {row['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

SEARCH_TEST_SIMPLE = '''import search

rows = search.load()
assert rows, "no rows loaded"

hits = search.search("roblox script", rows)
assert hits, "expected at least one hit for 'roblox script'"
assert hits[0][0] >= 1, "top score should be positive"
assert hits[0][1]["url"].startswith("http"), "url should be a link"

empty = search.search("zzzzzz", rows)
assert empty == [], "unexpected matches for nonsense query"

print(f"ok: {len(rows)} rows, {len(hits)} hits, top={hits[0][1]['title']}")
'''


SEARCH_PY_UNRANKED = '''import argparse
import csv
import sys

ROWS = "data.csv"


def load(path=ROWS):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def search(query, rows):
    words = [w for w in query.lower().split() if w]
    scored = []
    for row in rows:
        text = (row["title"] + " " + row["text"]).lower()
        score = sum(text.count(word) for word in words)
        if score:
            scored.append((score, row))
    return scored


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", required=True)
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    results = search(args.query, load())
    if not results:
        print("no matches")
        return 1
    for score, row in results[: args.limit]:
        print(f"{score:>3}  {row['title']}  {row['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

SEARCH_TEST_WEAK = '''import search

rows = search.load()
assert rows, "no rows loaded"

hits = search.search("roblox script", rows)
assert hits, "expected at least one hit"
print(f"ok: {len(rows)} rows, {len(hits)} hits")
'''

SEARCH_TEST_STRONG = '''import search

rows = search.load()
assert rows, "no rows loaded"

hits = search.search("roblox script", rows)
assert hits, "expected at least one hit"
assert hits[0][0] >= 1, "top score should be positive"
assert hits[0][1]["url"].startswith("http"), "url should be a link"

scores = [score for score, _ in hits]
assert scores == sorted(scores, reverse=True), f"results are not ranked: {scores}"

empty = search.search("zzzzzz", rows)
assert empty == [], "unexpected matches for nonsense query"

print(f"ok: {len(rows)} rows, {len(hits)} ranked hits, top={hits[0][1]['title']}")
'''

PLAN_TEXT = """1. Finish: a CLI that searches a CSV of scraped pages and prints the top matches, with a test.
2. Files: data.csv (sample corpus), search.py (load + search + CLI), test_search.py (asserts ranking and no-match behaviour).
3. Order: data first, then search.py, then run it, then the test.
4. Verify: `python3 search.py --query 'roblox script'` and `python3 test_search.py` must both exit 0.
5. Traps: CSV headers are lowercase; a test that only checks "some hits" would pass even if ranking were broken, so assert the score order."""


def _last_user_text(messages: list[Message]) -> str:
    for message in reversed(messages):
        if message.role == "user":
            return message.content.strip()
    return ""


def _last_tool_text(messages: list[Message]) -> str:
    for message in reversed(messages):
        if message.role == "tool":
            return message.content
    return ""


def _turns_after_last_task(messages: list[Message]) -> int:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if message.role == "user" and message.content.strip().startswith(("Task:", "Repair:")):
            return sum(1 for later in messages[index:] if later.role == "assistant")
    return sum(1 for message in messages if message.role == "assistant")


PLAN_STEPS = [
    "write the sample corpus",
    "write the search CLI",
    "run it and fix what breaks",
    "add a test and run it",
]


class DemoPolicy:
    def __call__(self, messages: list[Message]) -> list[dict[str, Any]]:
        turn = _turns_after_last_task(messages)
        if turn == 0:
            task = _last_user_text(messages)
            return [
                {"text": f"Task seen: {task[:140]}\n\nPlan: load the Python and debugging skills, write the "
                         "corpus and the CLI, run it, fix whatever breaks, add a test, report."},
                {"tool": "todo", "args": {"items": PLAN_STEPS}},
                {"tool": "load_skill", "args": {"names": ["python", "debugging"]}},
            ]
        if turn == 1:
            return [{"text": "Writing the sample corpus first so the CLI has something real to search."},
                    {"tool": "write_file", "args": {"path": "data.csv", "content": DATA_CSV}},
                    {"tool": "todo_update", "args": {"id": "t1", "status": "done"}}]
        if turn == 2:
            return [{"text": "Now the CLI itself."},
                    {"tool": "write_file", "args": {"path": "search.py", "content": SEARCH_PY_V1}},
                    {"tool": "todo_update", "args": {"id": "t2", "status": "done"}}]
        if turn == 3:
            return [{"text": "Running it to see whether it actually works."},
                    {"tool": "run_shell", "args": {"command": "python3 search.py --query 'roblox script'"}}]
        if turn == 4:
            last = _last_tool_text(messages)
            if "Traceback" in last or "KeyError" in last:
                return [
                    {"text": "It failed on a real bug: the CSV header is lowercase `title`, the code "
                             "reads `Title`. Fixing the key rather than the data."},
                    {"tool": "edit_file", "args": {"path": "search.py", "old_text": 'row["Title"]',
                                                   "new_text": 'row["title"]'}},
                ]
            return [{"tool": "finish", "args": {"summary": "search.py already ran clean", "tests_run": []}}]
        if turn == 5:
            return [{"text": "Re-running the same command to confirm the fix."},
                    {"tool": "run_shell", "args": {"command": "python3 search.py --query 'roblox script'"}},
                    {"tool": "todo_update", "args": {"id": "t3", "status": "done", "note": "fixed the CSV key"}}]
        if turn == 6:
            return [{"text": "It works. Adding a test so the next change is checked, not guessed."},
                    {"tool": "write_file", "args": {"path": "test_search.py", "content": SEARCH_TEST_SIMPLE}}]
        if turn == 7:
            return [{"tool": "run_shell", "args": {"command": "python3 test_search.py"}},
                    {"tool": "todo_update", "args": {"id": "t4", "status": "done"}}]
        if turn == 8:
            last = _last_tool_text(messages)
            ok = "exit_code: 0" in last or "ok:" in last
            return [{"tool": "finish", "args": {
                "summary": ("Built search.py over data.csv. It failed on a case-sensitive CSV key, the key was "
                            "fixed, the CLI now returns ranked hits, and test_search.py passes."
                            if ok else "Built search.py but the test did not pass; see the command output."),
                "tests_run": ["python3 test_search.py"],
                "open_issues": [] if ok else ["test_search.py is failing"],
            }}]
        return [{"text": "Nothing left to do.", "tool": "finish", "args": {"summary": "done", "tests_run": []}}]


class PlannerPolicy:
    def __call__(self, messages: list[Message]) -> list[dict[str, Any]]:
        return [{"text": PLAN_TEXT}]


class CriticPolicy:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, messages: list[Message]) -> list[dict[str, Any]]:
        self.calls += 1
        if self.calls == 1:
            verdict = {
                "verdict": "changes",
                "summary": "The CLI runs, but results come back in file order and nothing checks the ranking.",
                "defects": [
                    {
                        "what": "Matches are not ranked; the task asked for the top matches by relevance.",
                        "where": "search.py search()",
                        "required_change": "Sort scored by score descending before returning.",
                    },
                    {
                        "what": "The test only asserts that some hits exist, so it would pass with ranking broken.",
                        "where": "test_search.py",
                        "required_change": "Assert that the returned scores are in descending order.",
                    },
                ],
            }
        else:
            verdict = {
                "verdict": "approve",
                "summary": "Results are ranked and the test now fails if the ordering breaks.",
                "defects": [],
            }
        return [{"text": json.dumps(verdict, ensure_ascii=False)}]


class VerifierPolicy:
    def __call__(self, messages: list[Message]) -> list[dict[str, Any]]:
        verdict = {
            "verdict": "approve",
            "summary": "Every claim in the summary is backed by a command with exit code 0.",
            "claims": [
                {
                    "claim": "the test passes",
                    "status": "verified",
                    "evidence": "python3 test_search.py exited 0",
                }
            ],
        }
        return [{"text": json.dumps(verdict, ensure_ascii=False)}]


class ExecutorPolicy:
    def __call__(self, messages: list[Message]) -> list[dict[str, Any]]:
        task = _last_user_text(messages)
        if task.startswith("Repair:"):
            return self._repair(messages)
        if task.startswith("Task:"):
            return self._attempt(messages)
        return DemoPolicy()(messages)

    def _attempt(self, messages: list[Message]) -> list[dict[str, Any]]:
        turn = _turns_after_last_task(messages)
        if turn == 0:
            return [
                {"text": "Plan is clear. Loading the Python skill, then writing the corpus and the CLI."},
                {"tool": "todo", "args": {"items": PLAN_STEPS}},
                {"tool": "load_skill", "args": {"names": ["python", "debugging"]}},
            ]
        if turn == 1:
            return [{"tool": "write_file", "args": {"path": "data.csv", "content": DATA_CSV}},
                    {"tool": "todo_update", "args": {"id": "t1", "status": "done"}}]
        if turn == 2:
            return [{"text": "Search first, ranking later if it is needed."},
                    {"tool": "write_file", "args": {"path": "search.py", "content": SEARCH_PY_UNRANKED}},
                    {"tool": "todo_update", "args": {"id": "t2", "status": "done"}}]
        if turn == 3:
            return [{"tool": "run_shell", "args": {"command": "python3 search.py --query 'roblox script'"}}]
        if turn == 4:
            return [{"text": "It returns matches. Adding a test."},
                    {"tool": "write_file", "args": {"path": "test_search.py", "content": SEARCH_TEST_WEAK}}]
        if turn == 5:
            return [{"tool": "run_shell", "args": {"command": "python3 test_search.py"}},
                    {"tool": "todo_update", "args": {"id": "t3", "status": "done"}}]
        return [{"tool": "finish", "args": {
            "summary": "Built search.py: loads data.csv, matches query terms, prints the top 3 results.",
            "tests_run": ["python3 test_search.py"],
        }}]

    def _repair(self, messages: list[Message]) -> list[dict[str, Any]]:
        turn = _turns_after_last_task(messages)
        if turn == 0:
            return [
                {"text": "The critic is right: the matches are not ranked, and the test would not notice. "
                         "Reading the file before changing it."},
                {"tool": "read_file", "args": {"path": "search.py", "offset": 15, "limit": 20}},
                {"tool": "todo_update", "args": {"id": "t4", "status": "active", "note": "repairing the ranking"}},
            ]
        if turn == 1:
            return [{"tool": "edit_file", "args": {
                "path": "search.py",
                "old_text": "    return scored",
                "new_text": "    scored.sort(key=lambda pair: -pair[0])\n    return scored",
            }}]
        if turn == 2:
            return [{"text": "And a test that actually checks the ordering."},
                    {"tool": "write_file", "args": {"path": "test_search.py", "content": SEARCH_TEST_STRONG}}]
        if turn == 3:
            return [{"tool": "run_shell", "args": {"command": "python3 test_search.py"}},
                    {"tool": "todo_update", "args": {"id": "t4", "status": "done"}}]
        return [{"tool": "finish", "args": {
            "summary": "Ranked the results by score and made the test assert the ordering.",
            "tests_run": ["python3 test_search.py"],
        }}]


class StubProvider(Provider):
    name = "stub"
    supports_tools = True
    offline = True

    def __init__(
        self,
        policy: Policy | None = None,
        model: str = "stub-policy-v1",
        role: str = "executor",
        chunk_delay: float = 0.0,
    ):
        self.role = role
        self.policy = policy or _default_policy(role)
        self.model = model
        self.chunk_delay = chunk_delay

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> Any:
        turn = self.policy(messages)
        index = 0
        for item in turn:
            if item.get("text"):
                for piece in _chunks(item["text"]):
                    yield StreamEvent.say(piece)
                    if self.chunk_delay:
                        await asyncio.sleep(self.chunk_delay)
            if item.get("tool"):
                index += 1
                args = item.get("args") or {}
                yield StreamEvent.call(
                    ToolCall(
                        id=f"stub_{index}_{abs(hash(json.dumps(args, sort_keys=True))) % 10**6}",
                        name=item["tool"],
                        arguments=args,
                        raw_arguments=json.dumps(args, ensure_ascii=False),
                    )
                )
        yield StreamEvent(kind="usage", usage={"prompt_tokens": 0, "completion_tokens": 0})


def _default_policy(role: str) -> Policy:
    if role == "planner":
        return PlannerPolicy()
    if role == "critic":
        return CriticPolicy()
    if role == "verifier":
        return VerifierPolicy()
    return ExecutorPolicy()


def _chunks(text: str, size: int = 48) -> list[str]:
    words = text.split(" ")
    out, current = [], ""
    for word in words:
        if len(current) + len(word) + 1 > size:
            out.append(current + " ")
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        out.append(current)
    return out
