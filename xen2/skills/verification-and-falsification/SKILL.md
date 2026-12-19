---
name: verification-and-falsification
description: Prove a change works by trying to break it, not by looking at it.
when_to_use: Before saying anything is done, fixed, passing or working.
tags: [reasoning, verification, method]
---

# Verification and falsification

## When to load this

Every time you are about to write "done", "fixed", "should work" or "tests pass".
Also load it when a task's success criterion is a claim you have not personally
observed.

## Procedure

1. Write the claim in a form a machine could check: "POST /items with a valid
   body returns 201 and the row exists in the table."
2. Run the check. Not a proxy for it, not a smaller version of it. If the task
   says "from the phone", the check runs at mobile viewport.
3. Try to falsify: the empty input, the wrong type, the missing file, the second
   call, the concurrent call. The bug you ship is the case you did not try.
4. Check the negative space: what else did the change touch? Run the neighbouring
   behaviour, the old test suite, the other caller.
5. Distinguish "I ran it and saw X" from "it should do X". Only the first is
   evidence. Quote the command and its output when you report.

## Traps

- Verifying the thing you just built rather than the thing that was asked for.
- A green test that never asserted anything. Read the assertion, not the colour.
- Mocked verification presented as real verification. If the DB was mocked, say so.
- Confirming with the same code path that produced the bug: it will agree with
  itself. Verify from outside, through the interface the user uses.
- Partial credit dressed as success: "the endpoint works" when the write path was
  never exercised.

## How you know you got it right

You can paste the exact command and output that would have failed before your
change and passes after it. If someone reverted your fix, at least one of those
checks would go red.
