from __future__ import annotations

import asyncio
import os
import resource
import shutil
import sys
import tempfile
import time
from pathlib import Path

from .base import INT, STR, Tool, ToolContext, ToolError, ToolResult, schema

HEAD_CAPTURE = 12000
TAIL_CAPTURE = 12000
MAX_TIMEOUT = 600.0


def _limit_setter(memory_mb: int, cpu_seconds: int):
    def apply() -> None:
        for limit, value in (
            (resource.RLIMIT_AS, memory_mb * 1024 * 1024),
            (resource.RLIMIT_CPU, cpu_seconds),
            (resource.RLIMIT_NOFILE, 256),
            (resource.RLIMIT_CORE, 0),
        ):
            try:
                resource.setrlimit(limit, (value, value if limit != resource.RLIMIT_CPU else value + 1))
            except (ValueError, OSError):
                pass

    return apply


def _clean_env(ctx: ToolContext, extra: dict | None = None) -> dict[str, str]:
    home = ctx.workspace / ".xen" / "home"
    tmp = ctx.workspace / ".xen" / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin",
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "XEN_SANDBOX": "1",
        "TERM": "dumb",
    }
    for key, value in (extra or {}).items():
        if isinstance(key, str) and isinstance(value, str) and key.upper() == key:
            env[key] = value
    return env


def _clip(text: str) -> str:
    if len(text) <= HEAD_CAPTURE + TAIL_CAPTURE:
        return text
    cut = len(text) - HEAD_CAPTURE - TAIL_CAPTURE
    return f"{text[:HEAD_CAPTURE]}\n\n... [{cut} chars cut] ...\n\n{text[-TAIL_CAPTURE:]}"


async def _execute(
    argv: list[str],
    ctx: ToolContext,
    *,
    label: str,
    tool: str,
    timeout: float,
    cwd: Path | None = None,
    env_extra: dict | None = None,
) -> ToolResult:
    settings = ctx.settings
    started = time.monotonic()
    workdir = cwd or ctx.workspace
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(workdir),
            env=_clean_env(ctx, env_extra),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            preexec_fn=_limit_setter(settings.memory_limit_mb, int(timeout) + 5),
        )
    except FileNotFoundError:
        return ToolResult(ok=False, output=f"command not found: {argv[0]}")
    except OSError as exc:
        raise ToolError(f"could not start process: {exc}") from exc

    timed_out = False
    stopped = False
    deadline = started + timeout
    task = asyncio.ensure_future(process.communicate())
    while True:
        done, _ = await asyncio.wait({task}, timeout=0.4)
        if done:
            break
        if ctx.stopping():
            stopped = True
            _kill(process)
            break
        if time.monotonic() > deadline:
            timed_out = True
            _kill(process)
            break
    try:
        stdout, stderr = await asyncio.wait_for(task, timeout=10)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        stdout, stderr = b"", b""

    duration = round(time.monotonic() - started, 3)
    out = _clip(stdout.decode("utf-8", "replace"))
    err = _clip(stderr.decode("utf-8", "replace"))
    exit_code = process.returncode if process.returncode is not None else -9
    if timed_out:
        exit_code = 124
        err = f"{err}\n[killed after {timeout:.0f}s timeout]".strip()
    if stopped:
        exit_code = 130
        err = f"{err}\n[stopped by the user]".strip()

    ctx.run.record_command(command=label, tool=tool, exit_code=exit_code, duration=duration, stdout=out, stderr=err)
    parts = []
    if out.strip():
        parts.append(f"stdout:\n{out.rstrip()}")
    if err.strip():
        parts.append(f"stderr:\n{err.rstrip()}")
    if not parts:
        parts.append("(no output)")
    return ToolResult(
        ok=exit_code == 0,
        output="\n\n".join(parts),
        meta={"exit_code": exit_code, "duration": duration},
    )


def _kill(process: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(os.getpgid(process.pid), 9)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass


async def run_shell(ctx: ToolContext, command: str, timeout: int | None = None, cwd: str = "") -> ToolResult:
    if not str(command or "").strip():
        raise ToolError("command is required")
    shell = shutil.which("bash") or "/bin/sh"
    limit = min(float(timeout or ctx.settings.tool_timeout), MAX_TIMEOUT)
    workdir = ctx.resolve(cwd) if cwd else ctx.workspace
    if not workdir.is_dir():
        raise ToolError(f"no such directory: {cwd}")
    return await _execute([shell, "-c", command], ctx, label=command, tool="run_shell", timeout=limit, cwd=workdir)


async def run_python(ctx: ToolContext, code: str, timeout: int | None = None) -> ToolResult:
    if not str(code or "").strip():
        raise ToolError("code is required")
    tmp = ctx.workspace / ".xen" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="snippet_", suffix=".py", dir=str(tmp))
    os.close(handle)
    path = Path(name)
    path.write_text(code, encoding="utf-8")
    limit = min(float(timeout or ctx.settings.tool_timeout), MAX_TIMEOUT)
    label = f"python3 <snippet {path.name}>\n{code if len(code) < 400 else code[:400] + '...'}"
    try:
        return await _execute([sys.executable, "-u", str(path)], ctx, label=label, tool="run_python", timeout=limit)
    finally:
        path.unlink(missing_ok=True)


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="run_shell",
            description=(
                "Run a shell command inside the sandboxed workspace and return its stdout, stderr and exit code. "
                "Use it to run tests, inspect files and drive programs. The environment is scrubbed: no secrets are "
                "visible to the command, and nothing survives between calls except files on disk."
            ),
            parameters=schema(
                {
                    "command": {**STR, "description": "The shell command to run, e.g. `python3 test_search.py`."},
                    "timeout": {**INT, "description": "Seconds before the process group is killed (default 90, max 600)."},
                    "cwd": {**STR, "description": "Directory to run in, relative to the workspace root."},
                },
                ["command"],
            ),
            handler=run_shell,
            tags=("exec",),
        ),
        Tool(
            name="run_python",
            description=(
                "Run a Python snippet in a fresh process inside the workspace and return its output. "
                "Prefer a real file plus run_shell for anything longer than a few lines."
            ),
            parameters=schema(
                {
                    "code": {**STR, "description": "Python source to execute."},
                    "timeout": {**INT, "description": "Seconds before the process group is killed."},
                },
                ["code"],
            ),
            handler=run_python,
            tags=("exec",),
        ),
    ]
