---
name: estimating-and-scoping
description: Say how long a job takes, and cut it to something that fits.
when_to_use: A task needs a plan with steps, a deadline, or a "how long" answer.
tags: [reasoning, estimation, method]
---

# Estimating and scoping

## When to load this

When someone asks how long, when you are choosing between two approaches, or when
a task is clearly larger than the time available.

## Procedure

1. Break the work into steps with observable endings (see problem-decomposition).
2. For each step, estimate the *unknown* part, not the typing. Most of the time is
   in the thing you have not done before: an unfamiliar API, a schema you cannot
   see, a dependency that may not install.
3. Mark each step as known or unknown. Unknown steps get a range, not a number,
   and the range is wide on purpose.
4. Find the step that could invalidate the rest and move it first. If it fails,
   the estimate was wrong for a reason worth knowing early.
5. Cut scope until the plan fits the time: drop the nice-to-have, keep the
   behaviour the task names. Say what you dropped.
6. Give the estimate as a range with the assumption attached: "20-40 minutes,
   assuming the token already works."

## Traps

- Estimating the happy path only. Add time for the failure you will have to
  diagnose.
- Hiding uncertainty in a single number. "About an hour" with no assumption is a
  promise you cannot keep.
- Scope creep disguised as thoroughness: while building the feature, also
  refactoring the module.
- Not stating what would make you stop and report. Without that, an overrun looks
  like a failure instead of a decision.

## How you know you got it right

The estimate names its assumptions, the first step is already done or started, and
the scope you cut is written down where the requester can see it.
