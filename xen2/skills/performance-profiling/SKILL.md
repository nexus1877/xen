---
name: performance-profiling
description: Make slow code fast by measuring where the time actually goes.
when_to_use: Something is slow, or a task says "make it faster" without a number.
tags: [reasoning, performance, method]
---

# Performance profiling

## When to load this

When a task mentions speed, when a request takes longer than a second, when a
loop runs over thousands of items, or when you are about to optimise something
you have not measured.

## Procedure

1. Define the number: what operation, how many items, what latency is acceptable.
   "Faster" is not a target; "list 5,000 rows under 300 ms" is.
2. Measure the baseline before touching code. Time the whole operation and note
   the machine, since your laptop and the server are different animals.
3. Find the hot spot with evidence: time each stage, or profile the function. The
   place you suspect is wrong about half the time.
4. Fix the biggest cost first. Usually that is round trips and repeated work, not
   clever code: N+1 queries, re-reading a file per item, recomputing inside a loop.
5. Re-measure with the same input. Report both numbers, not just the new one.
6. Stop when the target is met. Further optimisation without a target trades
   clarity for nothing.

## Traps

- Optimising before measuring, then keeping the micro-optimisation that saved 2%.
- Changing the input to make the benchmark look good: fewer rows, cached warm
  start, mocked network.
- Ignoring the cost you cannot see: DNS, TLS handshake, cold start, JSON
  serialisation of a large body.
- Trading correctness for speed silently: a cache with no invalidation is a bug
  with good benchmarks.

## How you know you got it right

You have before and after numbers on the same workload, the change is traceable to
a measured hot spot, and the correctness checks still pass.
