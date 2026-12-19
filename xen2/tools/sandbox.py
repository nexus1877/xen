"""Sandboxed code execution.

Every command runs in its own process group with an address-space cap, a CPU
cap, a wall-clock timeout, a scrubbed environment and a working directory
inside the workspace. Secrets in the parent process are never inherited.
"""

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

MAX_CAPTURE = 20000


def _limit_setter(memory_mb: int, cpu_seconds: int):
    def apply() -> None:
        try:
            limit = memory_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (ValueError, OSError):
            pass

    return apply


def _clean_env(ctx: ToolContext) -> dict[str, str]:
    home = ctx.workspace / ".xen" / "home"
    tmp = ctx.workspace / ".xen" / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin",
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "XEN_SANDBOX": "1",
        "TERM": "dumb",
    }


async def _execute(
    argv: list[str],
    ctx: ToolContext,
    *,
    label: str,
    tool: str,
    timeout: float,
) -> ToolResult:
    settings = ctx.settings
    started = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(ctx.workspace),
            env=_clean_env(ctx),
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
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        try:
            os.killpg(os.getpgid(process.pid), 9)
        except ProcessLookupError:
            pass
        stdout, stderr = await process.communicate()

    duration = round(time.monotonic() - started, 3)
    out = stdout.decode("utf-8", "replace")[-MAX_CAPTURE:]
    err = stderr.decode("utf-8", "replace")[-MAX_CAPTURE:]
    exit_code = process.returncode if process.returncode is not None else -9
    if timed_out:
        exit_code = 124
        err = f"{err}\n[killed after {timeout:.0f}s timeout]".strip()

    ctx.run.record_command(command=label, tool=tool, exit_code=exit_code, duration=duration, stdout=out, stderr=err)
    parts = []
    if out.strip():
        parts.append(f"stdout:\n{out.rstrip()}")
    if err.strip():
        parts.append(f"stderr:\n{err.rstrip()}")
    if not parts:
        parts.append("(no output)")
    ok = exit_code == 0
    return ToolResult(ok=ok, output="\n\n".join(parts), meta={"exit_code": exit_code, "duration": duration})


async def run_shell(ctx: ToolContext, command: str, timeout: int | None = None) -> ToolResult:
    shell = shutil.which("bash") or "/bin/sh"
    limit = min(float(timeout or ctx.settings.tool_timeout), 600.0)
    return await _execute([shell, "-c", command], ctx, label=command, tool="run_shell", timeout=limit)


async def run_python(ctx: ToolContext, code: str, timeout: int | None = None) -> ToolResult:
    tmp = ctx.workspace / ".xen" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="snippet_", suffix=".py", dir=str(tmp))
    os.close(handle)
    path = Path(name)
    path.write_text(code, encoding="utf-8")
    limit = min(float(timeout or ctx.settings.tool_timeout), 600.0)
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
                "Use it to run tests, install nothing, list files, and drive programs. The environment is scrubbed: "
                "no secrets are visible to the command."
            ),
            parameters=schema(
                {
                    "command": {**STR, "description": "The shell command to run, e.g. `python3 test_search.py`."},
                    "timeout": {**INT, "description": "Seconds before the process group is killed (default 90, max 600)."},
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
