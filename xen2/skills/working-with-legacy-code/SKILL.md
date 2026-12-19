---
name: working-with-legacy-code
description: Change code nobody understands without breaking what it quietly does.
when_to_use: The file has no tests, the style is old, or "do not touch that" applies.
tags: [reasoning, legacy, method]
---

# Working with legacy code

## When to load this

Before editing code with no tests, unclear ownership, or behaviour that other
things depend on in ways nobody wrote down.

## Procedure

1. Treat current behaviour as the spec, including the bugs. Your job is to change
   one thing, not to correct everything you dislike.
2. Build a safety net first: a characterisation test that pins what the code does
   today, wrong or right. Run it before and after.
3. Find the seams: where can you call this code without the whole world? A
   function, a route, a CLI entry. Test at the seam.
4. Make the smallest change that satisfies the task. Refactor only the lines you
   must touch, and only far enough to make the change safe.
5. Leave a trail: a comment at the seam explaining the behaviour you pinned, and a
   note on anything you deliberately left alone.
6. Verify by running the pinned test plus the real caller, not just the unit.

## Traps

- Rewriting the module because it is ugly. You will change behaviour nobody asked
  about and discover it in production.
- Assuming dead code is dead. Grep for dynamic references, config strings and
  reflection before deleting.
- Adding tests that assert the intended behaviour instead of the actual one, then
  "fixing" the code to match your test.
- Ignoring the data: legacy code often depends on rows that violate the schema.

## How you know you got it right

The characterisation test is unchanged and still passes, the diff touches only
what the task needed, and you can say which old behaviours you preserved on
purpose.
