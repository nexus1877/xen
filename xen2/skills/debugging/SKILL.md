---
name: debugging
description: A repeatable way to find a bug instead of guessing at it.
when_to_use: Anything fails: a traceback, a test that will not pass, a page that will not load, a script that does nothing.
tags: [debugging, errors, tests, diagnosis]
---

# Debugging

The rule that matters: **the output is the truth, your expectation is the
hypothesis.** Most wasted hours come from fixing a bug you assumed instead of
the one the machine reported.

## The loop

1. **Reproduce it.** One command that fails, every time. If you cannot
   reproduce it, you cannot know you fixed it.
2. **Read the error completely.** The last line names the failure. The line above
   names the location. The middle is the path that got there. Read all three
   before touching code.
3. **Locate the first wrong value.** Not where it crashed, where the value
   stopped being what you thought. Print it there:
   `print("DEBUG", repr(value), type(value))`.
4. **One hypothesis, one change.** Write the hypothesis in a sentence: "the CSV
   header is lowercase, so `row['Title']` raises KeyError." Then test exactly
   that.
5. **Re-run the same command.** Not a different one, not "it works now" from a
   different entry point.
6. **Remove the debug prints** and run once more.

## Reading errors

| Error | Means | First thing to check |
| --- | --- | --- |
| `KeyError: 'Title'` | dict key does not exist | print `list(d.keys())` |
| `TypeError: unsupported operand type(s) for +: 'int' and 'str'` | mixed types | `type(x)` at the line |
| `AttributeError: 'NoneType' object has no attribute 'x'` | something returned None | the function above the call |
| `ModuleNotFoundError` | not installed, or wrong env | `python3 -c "import x"` |
| `IndentationError` / `TabError` | mixed tabs and spaces | reformat the file |
| `SyntaxError` at a line that looks fine | the error is on the line *above* | check unclosed brackets |
| `Address already in use` | a server is already running | `lsof -i :8000`, kill it |
| `command not found` | not on PATH, or not installed | `which name` |
| exit code 137 | killed, usually out of memory | reduce the workload |
| exit code 124 | timeout | narrow the loop or raise the timeout |
| HTTP 502 from a host | the app crashed on start | check the start command and logs |

## Bisect instead of staring

When you do not know where a regression came from, cut the search space in half
instead of reading the whole file.

```bash
git bisect start
git bisect bad                 # current commit is broken
git bisect good <old-sha>      # this one worked
# git checks out the middle; run the test, then:
git bisect good                # or `git bisect bad`
# repeat until it names the commit
git bisect reset
```

For data or input, the same idea: halve the input until the failure disappears,
then reintroduce the last piece you removed.

## Minimal reproduction

Strip everything that is not needed to fail. Keep removing until it stops
failing; the last thing you removed is the cause. A ten-line reproduction is
worth more than an hour of reading a 500-line file.

## Print or debugger

- `print` is enough for values and order of execution.
- A debugger (`breakpoint()` in Python) is better when you need to walk a loop
  or inspect a whole object. `p db` in Python, `debugger` in JS.
- Logging beats print for anything long-running: `logging.warning("x=%s", x)`.

## Failures that are not bugs

- **Works locally, fails deployed**: different environment. Check the version,
  the working directory, env vars, and whether the file path is relative to the
  wrong root.
- **Works once, then stops**: state. A cached value, a closed connection, a
  consumed iterator, a global that was mutated.
- **Fails only sometimes**: ordering or timing. Run it ten times, look for a
  race, a set iteration order, or a missing `await`.
- **Fails only for some input**: encoding. `repr()` the bytes; look for `\r\n`,
  BOM, non-UTF-8, or an empty string where you expected a value.

## Before saying it is fixed

- [ ] The original failing command now exits 0.
- [ ] A test exists that would fail if the bug came back.
- [ ] No debug prints or commented-out code left behind.
- [ ] You can say in one sentence what was wrong and why the fix works.
