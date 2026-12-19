---
name: shell-and-linux
description: Bash that fails loudly, quotes its variables, and cleans up after itself.
when_to_use: Writing scripts, chaining commands, or debugging something that only works in your terminal.
tags: [shell, bash, linux]
---

# Shell and Linux

## When to load this

Any script, any multi-command line, any "it works when I run it by hand" bug.

## Procedure

1. Start with `set -euo pipefail`. Without it, a failed command in the middle of a
   pipeline is silently ignored.
2. Quote every expansion: `"$var"`, `"${arr[@]}"`. Unquoted variables split on
   spaces and expand globs.
3. Check before you destroy: `rm -rf "$dir"` only after `[ -n "$dir" ]`, and never
   with a variable that could be empty.
4. Use `mktemp -d` for scratch space and a `trap 'rm -rf "$tmp"' EXIT` to clean up
   even on failure.
5. Prefer explicit exit codes and messages: `echo "missing config: $path" >&2; exit 1`.
6. Read the error output of every command you run. Redirecting to `/dev/null`
   throws away the only evidence you will get.

## Traps

- `cd` without checking it succeeded, then deleting files in the wrong directory.
- `for f in $(ls)`; filenames with spaces break it. Use a glob.
- Parsing `ls` output. Use `find -print0` with `xargs -0`, or a glob.
- Assuming GNU flags on macOS (`sed -i` needs an argument there).
- Pipelines where only the last command's status is checked.

## How you know you got it right

The script fails with a clear message when a step fails, works with paths
containing spaces, and leaves no temporary files behind on either the success or
the failure path.
