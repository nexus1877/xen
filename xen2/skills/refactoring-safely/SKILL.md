---
name: refactoring-safely
description: Change structure without changing behaviour, with proof at every step.
when_to_use: Cleaning up code, splitting a function, renaming, or moving logic before adding to it.
tags: [reasoning, refactoring, method]
---

# Refactoring safely

## When to load this

Before any change that is meant to keep behaviour identical: extraction, rename,
move, deduplicate, reformat-with-intent. Also before "I will just tidy this while
I am here".

## Procedure

1. Pin the behaviour first. If tests exist, run them and record the result. If
   they do not, write the smallest characterisation test around the code you are
   about to move, and run it.
2. Change one axis at a time: rename, or move, or extract, never all three in one
   edit. Each step must be reviewable on its own.
3. After each step, run the pinned checks. A refactor that breaks a test is a
   behaviour change you did not intend; revert the step, do not "fix the test".
4. Keep the public interface stable until the last step, then change it once and
   update every caller in the same change.
5. Delete what you replaced. Leaving the old path commented out is how two
   implementations drift apart.

## Traps

- Refactoring and adding a feature in the same change. Now a failure has two
  possible parents.
- Extracting a function that needs eight parameters. The parameter list is the
  real finding: the code has a missing concept.
- Renaming with find-and-replace across strings, docs and JSON keys that happen
  to share the word.
- "While I am here" scope growth. Note the improvement, finish the task, come back.

## How you know you got it right

The characterisation tests are unchanged and still pass, the diff is mechanical
enough to read in one pass, and no caller was left pointing at a name that no
longer exists.
