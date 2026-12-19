---
name: python
description: Python that runs first time: layout, stdlib tools, testing, and the mistakes that cost an hour.
when_to_use: Writing, fixing or testing Python code, scripts, CLIs or small services.
tags: [python, testing, cli, stdlib]
---

# Python

## Before writing code

- Check the version: `python3 -V`. Features differ (`match`, `X | None`, f-string
  `=` specifier need 3.10+).
- Check what is installed: `python3 -c "import fastapi"` before importing it.
  Do not add a dependency for something the standard library does.
- Check whether the file already exists: `read_file` before `write_file`.

## Structure that survives

```
project/
  app.py            entry point, thin
  core/             logic, importable, no prints
    search.py
  tests/
    test_search.py
  requirements.txt
  README.md
```

Rules: logic in importable functions, `if __name__ == "__main__":` only in the
entry point, no global mutable state, no work at import time.

## Stdlib that replaces a dependency

| Need | Use |
| --- | --- |
| paths | `pathlib.Path` |
| CSV | `csv.DictReader` / `DictWriter` |
| JSON | `json` |
| SQL | `sqlite3` (with `row_factory = sqlite3.Row`) |
| HTTP client | `urllib.request` (or `httpx` if installed) |
| CLI args | `argparse` |
| timestamps | `datetime.now(timezone.utc)` |
| retries | a `for attempt in range(3)` loop with `time.sleep` |

## Testing

```python
# tests/test_search.py
from core.search import search


def test_finds_match():
    rows = [{"title": "roblox", "text": "luau script", "url": "https://x"}]
    hits = search("roblox", rows)
    assert hits and hits[0][1]["url"] == "https://x"


def test_no_match_returns_empty():
    assert search("zzz", [{"title": "a", "text": "b", "url": "u"}]) == []
```

Run: `python3 -m pytest -q` if pytest is installed, otherwise plain asserts and
`python3 tests/test_search.py`. Either way, run it and read the output.

A test that never fails is not a test. Break the code once on purpose and watch
the test go red, then put it back.

## The mistakes that cost the most time

```python
# 1. mutable default argument: shared across every call
def add(item, bucket=[]):        # wrong
    bucket.append(item)
def add(item, bucket=None):      # right
    bucket = [] if bucket is None else bucket
    bucket.append(item)

# 2. late binding in loops
funcs = [lambda: i for i in range(3)]      # all return 2
funcs = [lambda i=i: i for i in range(3)]  # 0, 1, 2

# 3. catching everything and losing the error
try:
    work()
except Exception:
    pass          # wrong: at minimum log it

# 4. money and floats
0.1 + 0.2 == 0.3   # False. Use Decimal or integer cents.

# 5. reading a file without encoding on Windows
open(path)                      # locale-dependent
open(path, encoding="utf-8")    # right

# 6. comparing to None with ==
if x == None:   # works, but `if x is None` is the convention and catches less
```

## Debugging a failing script

1. Run it. Copy the last line of the traceback, not the whole thing.
2. Read the traceback bottom-up: the last frame in your code is where it broke.
3. Print the actual value, not what you think it is:
   `print(repr(value), type(value))`.
4. Reduce to the smallest script that still fails. If it passes at ten lines,
   the bug is in the part you removed.
5. Fix one thing, re-run the same command.

## CLI skeleton

```python
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="Search a CSV")
    parser.add_argument("--query", required=True)
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args(argv)
    results = search(args.query, load())
    if not results:
        print("no matches", file=sys.stderr)
        return 1
    for row in results[: args.limit]:
        print(row["title"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

Return exit codes, print errors to stderr, and keep `main()` testable by
accepting `argv`.

## Checklist

- [ ] Ran it, not just wrote it.
- [ ] Imports exist in the current environment.
- [ ] Errors are not swallowed.
- [ ] Encoding is explicit on file I/O.
- [ ] One test that would fail if the logic broke.
