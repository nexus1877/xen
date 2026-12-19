---
name: error-handling-and-failure-modes
description: Decide what happens when the network, the disk, the model or the user fails.
when_to_use: Writing I/O, network calls, parsing, or anything that can fail at runtime.
tags: [reasoning, reliability, method]
---

# Error handling and failure modes

## When to load this

Every time you write code that touches the network, the filesystem, another
process, a model or user input. Also when a service has no defined behaviour for
being slow, being down or being wrong.

## Procedure

1. Enumerate the failure modes at the boundary: timeout, connection refused, 4xx,
   5xx, malformed body, empty body, partial write, permission denied, out of
   memory, rate limit. For each, decide: retry, degrade, or fail loudly.
2. Retry only what is safe to repeat, with a bounded count, a delay that grows,
   and jitter. Retrying a non-idempotent write creates duplicates.
3. Set a timeout on every network call. A call with no timeout is an outage
   waiting for a slow day.
4. Fail with context: what was attempted, on what, and what came back. Log the
   cause, not just the symptom, and never log secrets.
5. Degrade explicitly when a non-critical part fails, and tell the caller you did:
   a note in the response beats a silent lie.
6. Clean up on the failure path: close the connection, delete the partial file,
   release the lock.

## Traps

- Catching an exception and passing. The bug reappears three layers away with no
  trace.
- A bare `except Exception` around a whole function, which converts programming
  errors into "service unavailable".
- Retry storms: three retries times five workers times two layers is a denial of
  service you wrote yourself.
- Treating a timeout as "it did not happen". It may have happened and the answer
  was lost.
- Assuming the happy path when testing, then shipping the untested failure path.

## How you know you got it right

For each boundary you can say what happens on timeout, on 500 and on garbage
input, and you have made at least one of those happen on purpose and watched the
system behave as designed.
