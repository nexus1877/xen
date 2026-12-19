---
name: problem-decomposition
description: Turn a vague task into ordered, verifiable steps before writing code.
when_to_use: The task is broad, multi-part, or the first move is not obvious.
tags: [reasoning, planning, method]
---

# Problem decomposition

## When to load this

Load it when the request contains "and" more than twice, when you cannot name the
first file you would touch, or when the task is a verb without an object ("fix it",
"make it better", "build the thing"). Skip it for a single-file change with a
known target.

## Procedure

1. Restate the task in one sentence with a testable outcome. If you cannot, the
   task is underspecified: write the question you would ask, then answer it with
   the most conservative assumption and say so.
2. List the pieces of *state* involved: files, tables, services, env vars,
   accounts. State is where work hides. Each piece you cannot locate is a
   research step, not an implementation step.
3. Cut the task into steps that each end in an observable fact: a file exists, a
   command exits 0, an endpoint returns a body, a test goes red then green.
   A step whose completion you cannot check is two steps wearing a coat.
4. Order by dependency, not by appeal. Anything that can invalidate a later step
   goes first: schema before queries, interface before implementation, auth
   before the protected call.
5. Name the riskiest step and do it earliest. If it is going to fail, it should
   fail before you have built three things on top of it.
6. Write the verification for each step at the same time as the step. The
   verification is part of the plan, not an afterthought.

## Traps

- Decomposing into activities ("work on the API") instead of outcomes ("POST
  /items returns 201 with an id"). Activities hide progress.
- Planning the whole system when the task is one behaviour. Ask what the smallest
  change is that satisfies the sentence from step 1.
- Treating unknowns as decisions. If you do not know whether a table exists, the
  step is "inspect the schema", not "assume it does".
- Slicing by file instead of by behaviour: you finish three files and can still
  demonstrate nothing.

## How you know you got it right

Every step has a check you have already run or know how to run, and the first
step's check can be run right now. If a reviewer asked "how do you know step 3 is
done?", you have the command and its expected output.
