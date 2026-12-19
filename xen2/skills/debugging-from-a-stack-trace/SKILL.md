---
name: debugging-from-a-stack-trace
description: Read a trace bottom-up, find the real frame, and reproduce it locally.
when_to_use: A crash or exception with a trace, log or error body in hand.
tags: [reasoning, debugging, method]
---

# Debugging from a stack trace

## When to load this

The moment you see a traceback, a 500 with a stack, a browser console error, or a
log line with "Exception in thread".

## Procedure

1. Read the exception type and message first. `KeyError: 'user_id'` already tells
   you the shape of the bug.
2. Read the frames bottom-up: the last frame is where it raised, the frame above
   is usually where the bad value came from. Find the first frame that is *your*
   code, not a library.
3. Reproduce it with the smallest input that still fails. If you cannot reproduce
   it, you do not yet know the cause.
4. Inspect the values at the failing frame: the argument that was wrong, and where
   it was set. Add one temporary print or use the debugger; do not add five.
5. Fix the origin, not the crash site. A `try/except` at the raise point hides the
   bug rather than fixing it.
6. Remove the temporary instrumentation and re-run the reproduction.

## Traps

- Fixing the last frame because it is the one that is red.
- Ignoring "During handling of the above exception, another exception occurred":
  the first trace is usually the cause, the second is the noise.
- Assuming the trace is complete. Async, threads and worker boundaries truncate
  traces; look for the log line from the other side.
- Reproducing with different data than production. Same types, same shape.

## How you know you got it right

You can point at the line that produced the bad value, and the original trace no
longer occurs with the original input.
