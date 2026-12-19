"""The run record: everything a run did, in the order it did it.

Every tool writes here as it works, so the report is a rendering of real events
rather than a model's memory of them. If the agent says it ran the tests, the
record shows the command and its exit code; if it says it changed a file, the
record holds the before and after.
"""

from __future__ import annotations

import difflib
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class StepRecord:
    index: int
    kind: str  # text | tool | error | note
    name: str = ""
    detail: str = ""
    ok: bool = True
    at: str = field(default_factory=_now)


@dataclass
class CommandRecord:
    command: str
    tool: str
    exit_code: int | None
    duration: float
    stdout: str = ""
    stderr: str = ""
    at: str = field(default_factory=_now)


@dataclass
class FileRecord:
    path: str
    before: str | None
    after: str | None
    first_after: str | None = None
    writes: int = 0
    at: str = field(default_factory=_now)

    @property
    def change(self) -> str:
        if self.before is None:
            return "created" if self.writes <= 1 else "created, then edited"
        if self.after is None:
            return "deleted"
        return "modified"

    def diff(self) -> str:
        # For a new file that was edited later, diff the first version against
        # the final one so the fix is visible, not hidden inside a "created" blob.
        base = self.before
        if base is None and self.first_after is not None and self.first_after != self.after:
            base = self.first_after
        before = (base or "").splitlines(keepends=True)
        after = (self.after or "").splitlines(keepends=True)
        lines = list(
            difflib.unified_diff(
                before,
                after,
                fromfile=f"a/{self.path}",
                tofile=f"b/{self.path}",
                n=3,
            )
        )
        return "".join(l if isinstance(l, str) else str(l) for l in lines) if lines else "(no textual diff)"


@dataclass
class HttpRecord:
    id: str
    method: str
    url: str
    status: int | None
    duration: float
    request_headers: dict = field(default_factory=dict)
    response_snippet: str = ""
    at: str = field(default_factory=_now)


@dataclass
class RunRecord:
    task: str
    provider: str = ""
    model: str = ""
    id: str = field(default_factory=lambda: f"run-{uuid.uuid4().hex[:10]}")
    started_at: str = field(default_factory=_now)
    finished_at: str = ""
    status: str = "running"  # running | finished | stopped | error
    final_text: str = ""
    summary: str = ""
    tests_run: list[str] = field(default_factory=list)
    open_issues: list[str] = field(default_factory=list)
    skills_loaded: list[str] = field(default_factory=list)
    steps: list[StepRecord] = field(default_factory=list)
    commands: list[CommandRecord] = field(default_factory=list)
    files: list[FileRecord] = field(default_factory=list)
    http: list[HttpRecord] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    nudges: int = 0
    session_id: str = ""
    mode: str = "single"
    models: dict = field(default_factory=dict)
    rounds: list[dict] = field(default_factory=list)
    degraded: bool = False
    notes: list[str] = field(default_factory=list)
    _started_monotonic: float = field(default_factory=time.monotonic, repr=False)
    _file_index: dict[str, int] = field(default_factory=dict, repr=False)

    # -- writers -----------------------------------------------------------
    def add_step(self, kind: str, name: str = "", detail: str = "", ok: bool = True) -> StepRecord:
        step = StepRecord(index=len(self.steps) + 1, kind=kind, name=name, detail=detail[:2000], ok=ok)
        self.steps.append(step)
        return step

    def record_command(self, command: str, tool: str, exit_code: int | None, duration: float,
                       stdout: str = "", stderr: str = "") -> CommandRecord:
        record = CommandRecord(
            command=command,
            tool=tool,
            exit_code=exit_code,
            duration=round(duration, 3),
            stdout=stdout[-4000:],
            stderr=stderr[-4000:],
        )
        self.commands.append(record)
        return record

    def snapshot(self, path: str, before: str | None) -> None:
        """Remember the pre-write content for the first write to this path."""
        if path in self._file_index:
            return
        self._file_index[path] = len(self.files)
        self.files.append(FileRecord(path=path, before=before, after=before, first_after=before, writes=0))

    def record_file(self, path: str, after: str | None) -> None:
        if path in self._file_index:
            record = self.files[self._file_index[path]]
            if record.writes == 0:
                record.first_after = after
            record.after = after
            record.writes += 1
            return
        self._file_index[path] = len(self.files)
        self.files.append(FileRecord(path=path, before=None, after=after, first_after=after, writes=1))

    def record_http(self, record: HttpRecord) -> None:
        self.http.append(record)

    def record_skill(self, names: list[str]) -> None:
        for name in names:
            if name not in self.skills_loaded:
                self.skills_loaded.append(name)

    def add_usage(self, usage: dict) -> None:
        for key, value in (usage or {}).items():
            self.usage[key] = int(self.usage.get(key, 0)) + int(value or 0)

    def merge(self, other: "RunRecord") -> None:
        """Fold one attempt (a team round) into this record."""
        for step in other.steps:
            self.steps.append(
                StepRecord(index=0, kind=step.kind, name=step.name, detail=step.detail, ok=step.ok, at=step.at)
            )
        for index, step in enumerate(self.steps, 1):
            step.index = index
        self.commands.extend(other.commands)
        self.http.extend(other.http)
        self.add_usage(other.usage)
        self.record_skill(other.skills_loaded)
        self.open_issues.extend(issue for issue in other.open_issues if issue not in self.open_issues)
        self.tests_run.extend(test for test in other.tests_run if test not in self.tests_run)
        self.nudges += other.nudges
        for file in other.files:
            if file.path in self._file_index:
                current = self.files[self._file_index[file.path]]
                if current.first_after is None:
                    current.first_after = file.first_after
                current.after = file.after
                current.writes += max(1, file.writes)
            else:
                self._file_index[file.path] = len(self.files)
                self.files.append(file)
        if other.summary:
            self.summary = other.summary
        if other.final_text:
            self.final_text = other.final_text

    # -- readers -----------------------------------------------------------
    def failing_commands(self) -> list[CommandRecord]:
        return [c for c in self.commands if c.exit_code not in (0, None)]

    def changed_files(self) -> list[FileRecord]:
        return [f for f in self.files if f.before != f.after]

    def duration(self) -> float:
        return round(time.monotonic() - self._started_monotonic, 2)

    def finish(self, status: str = "finished") -> None:
        self.status = status
        self.finished_at = _now()

    def meta(self) -> dict:
        """What the UI needs to draw a run header."""
        return {
            "id": self.id,
            "task": self.task,
            "status": self.status,
            "mode": self.mode,
            "models": self.models or {"executor": self.model},
            "duration": self.duration(),
            "turns": sum(1 for step in self.steps if step.kind == "text"),
            "commands": len(self.commands),
            "files": len(self.changed_files()),
            "rounds": len([r for r in self.rounds if r.get("index", 0) > 0]),
            "degraded": self.degraded,
            "summary": self.summary,
            "started_at": self.started_at,
        }

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "task": self.task,
            "provider": self.provider,
            "model": self.model,
            "session_id": self.session_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status,
            "duration": self.duration(),
            "summary": self.summary,
            "final_text": self.final_text,
            "tests_run": self.tests_run,
            "open_issues": self.open_issues,
            "skills_loaded": self.skills_loaded,
            "usage": self.usage,
            "steps": [s.__dict__ for s in self.steps],
            "commands": [c.__dict__ for c in self.commands],
            "files": [
                {"path": f.path, "change": f.change, "diff": f.diff(), "at": f.at} for f in self.changed_files()
            ],
            "http": [h.__dict__ for h in self.http],
            "nudges": self.nudges,
            "mode": self.mode,
            "models": self.models,
            "rounds": self.rounds,
            "degraded": self.degraded,
            "notes": self.notes,
        }
