---
name: javascript-typescript
description: JS and TS that behave the same in the browser and on the server.
when_to_use: Front-end code, Node services, or anything with async, types and bundlers.
tags: [javascript, typescript, web]
---

# JavaScript and TypeScript

## When to load this

Writing or debugging JS/TS, wiring a front end, or hitting a type error that does
not make sense.

## Procedure

1. Know the runtime: browser, Node, or an edge worker. Available APIs and module
   systems differ; check `package.json` `type` before using `import`.
2. Handle async deliberately: `await` in `try/catch`, no floating promises, and
   `Promise.all` only for independent work.
3. In TypeScript, type the boundary, not the internals: parse untrusted input into
   a typed value, then trust it inside.
4. Prefer `const`, early returns, and small pure functions. Avoid `any`; use
   `unknown` plus a narrowing check.
5. For the DOM: query once, cache the node, attach one listener per element, and
   use event delegation for lists.
6. Test in the runtime it ships in. A Node-only API in browser code fails at the
   first click, not at build.

## Traps

- `==` instead of `===`, and truthiness on `0` or `""`.
- Mutating an array while iterating it; `forEach` with `await` (it does not wait).
- Losing `this` by passing a method as a callback.
- Date and timezone handling: `new Date("2026-01-01")` is UTC, `new
  Date(2026,0,1)` is local.
- Type assertions (`as Foo`) to silence the compiler, which is the compiler
  telling you the truth.

## How you know you got it right

The type checker passes without `any` escapes you added, the async paths have a
catch, and the behaviour is the same in the environment it actually runs in.
