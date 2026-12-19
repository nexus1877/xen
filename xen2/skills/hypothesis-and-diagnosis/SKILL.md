---
name: hypothesis-and-diagnosis
description: Find the cause of a bug by testing one falsifiable hypothesis at a time.
when_to_use: Something misbehaves and the cause is not already proven by an error message.
tags: [reasoning, debugging, method]
---

# Hypothesis and diagnosis

## When to load this

Any bug where you are about to change code because it "looks wrong". Any failure
whose message names a symptom rather than a cause. Any intermittent behaviour.

## Procedure

1. Write the observation as a fact, not a guess: what you did, what happened, what
   you expected. "The endpoint returns 500" is a fact; "the DB is down" is not.
2. List two to four candidate causes. For each, write the observation that would
   be true *only if* that cause were real. That observation is your test.
3. Pick the cheapest test that discriminates between the top two candidates. One
   command or one print beats an hour of reading.
4. Run it. Record the result before interpreting it. If the result matches a
   cause, you have a suspect, not a diagnosis: find the line where the wrong
   value is first wrong.
5. Fix the cause, then re-run the *original* observation. Not a nearby one.
6. If two tests in a row contradict your model, stop and rebuild the model from
   the facts. Do not add a third patch to a broken mental model.

## Traps

- Changing several things at once. You learn nothing and cannot attribute the fix.
- Trusting a stack trace's last line. The frame that raised is often a victim; the
  cause is usually one or two frames up, or in the value that arrived there.
- Testing the hypothesis you can test instead of the one that matters.
- Declaring "fixed" when the symptom moved. A different error is progress, not
  success; say so and keep going.

## How you know you got it right

You can state the causal chain in one sentence: "X was null because Y never ran,
which happened because Z was not imported." And the original reproduction now
passes, with the test you used to find it still in place or deliberately removed.
