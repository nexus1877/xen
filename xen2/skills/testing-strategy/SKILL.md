---
name: testing-strategy
description: Choose which tests to write, and what each one is allowed to claim.
when_to_use: Adding tests, or a task says "prove it works" and there is no suite.
tags: [reasoning, testing, method]
---

# Testing strategy

## When to load this

When writing a test suite from nothing, when a suite exists but never catches
anything, or when you need to prove a behaviour to someone else.

## Procedure

1. List the behaviours, not the functions: "reversing a string", "rejecting a
   non-string", "returning 404 for a missing run". One test per behaviour.
2. For each, pick the cheapest level that still exercises the real thing: pure
   unit for logic, integration for a query or a route, end to end only for the
   path the user actually takes.
3. Write the assertion first, in the terms of the requirement: expected value,
   not "no exception raised".
4. Include the negative cases: empty, wrong type, boundary, duplicate. Bugs live
   at the edges.
5. Make failures legible: a failing test should say what was expected and what
   came back, without opening a debugger.
6. Run the suite. If a test passes the first time, break the code on purpose once
   to confirm the test can fail.

## Traps

- Tests that assert on implementation details (a private helper was called) and
  break on every refactor while missing real bugs.
- Mocking the thing under test, so the test only proves the mock works.
- One giant test that checks six things: when it fails you learn nothing.
- Flaky tests from real clocks, real sleeps and shared state. Freeze time, inject
  the clock, isolate the data.
- Coverage as a goal. A high number with no assertions is decoration.

## How you know you got it right

Every test names a behaviour, at least one test would fail if the feature were
removed, and the failure message tells you what broke without reading the test
body.
