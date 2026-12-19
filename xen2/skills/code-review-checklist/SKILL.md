---
name: code-review-checklist
description: Review a diff for the things that actually break in production.
when_to_use: Before committing, before calling work done, or when reviewing someone else's change.
tags: [reasoning, review, method]
---

# Code review checklist

## When to load this

Before you commit a change of any size, and whenever you are asked to review one.
This is the pass you do after the code runs, not before.

## Procedure

1. Read the diff as a whole first, then line by line. Ask: does this do what the
   task asked, and nothing else?
2. Correctness: off-by-one, empty and null input, the second call, the error path,
   the concurrent path, the value that arrives as a string.
3. Boundaries: is every input validated at the edge? Is every external call
   wrapped with a timeout and a failure behaviour?
4. State: what does this change persist, and who cleans it up? Any write without a
   delete, any file without a close, any lock without a release.
5. Readability: would a stranger know why this line exists? Names say what, not
   how. No dead code, no commented-out blocks, no debug prints.
6. Consistency: does it follow the file's existing conventions, or invent a
   parallel one?
7. Tests: is there a test that fails without this change? If not, the change is
   unproven.

## Traps

- Reviewing style and missing a missing auth check. Prioritise: correctness,
  security, data loss, then style.
- Approving because the tests pass. Tests cover what someone thought of.
- Letting a large diff hide a small dangerous change. Ask for the risky part to be
  separate.
- Reviewing your own code with the memory of writing it. Read it as if someone
  else wrote it, out loud if needed.

## How you know you got it right

You can name the three places this change is most likely to break, and you have
either tested them or written down why they cannot happen.
