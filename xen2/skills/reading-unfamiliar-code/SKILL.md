---
name: reading-unfamiliar-code
description: Get oriented in an unknown codebase in minutes, from entry point to data.
when_to_use: First contact with a repo, or before changing code you have never opened.
tags: [reasoning, code-reading, method]
---

# Reading unfamiliar code

## When to load this

You have been handed a repository, a file with 800 lines, or a task that starts
"in this project...". Before any edit.

## Procedure

1. Find the entry point, not the biggest file: `main`, `app.py`, `index.ts`,
   `Dockerfile` CMD, package.json scripts. Read it end to end; it is usually
   short and names everything else.
2. Follow one request through the system: the route, the handler, the service,
   the data layer. One vertical slice teaches more than ten horizontal reads.
3. Read the data shapes first: models, schemas, migrations, the response bodies.
   Types explain intent faster than prose.
4. Note the conventions you must not break: error format, logging, config loading,
   test layout. Copy them rather than inventing a parallel style.
5. Find the tests for the area you will touch. They are the executable spec and
   the fastest way to learn what the code promises.
6. Write down the three files you will change and why, before changing them.

## Traps

- Grepping for your keyword and editing the first hit. The first hit is often a
  dead copy, a fixture or a vendored library.
- Reading breadth-first across the whole tree. You will retain nothing and touch
  everything.
- Assuming the README is current. Check it against the code; trust the code.
- Skipping the config layer, then wondering why your change has no effect (the
  value came from an env var, not the default).

## How you know you got it right

You can explain to someone else, in five sentences, how a request becomes a
response in this codebase, and name the file where each hop happens.
