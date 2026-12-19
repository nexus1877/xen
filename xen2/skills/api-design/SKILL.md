---
name: api-design
description: Design HTTP endpoints and function interfaces that are hard to misuse.
when_to_use: Adding or changing a route, a request/response shape, or a public function signature.
tags: [reasoning, api, design]
---

# API design

## When to load this

Any new endpoint, any change to a response body, any function other code will
call. Also when a client is doing something awkward: that is usually the API's
fault.

## Procedure

1. Name the resource, not the action: `/runs`, `/runs/{id}/report`. Verbs are for
   things that are not resources (search, replay).
2. Decide the request contract: required fields, types, what happens when one is
   missing. Validation errors return 400 with a body that names the field.
3. Decide the response contract for every outcome: success, empty, invalid input,
   not found, conflict, rate limited. Write the bodies down; clients will code
   against them.
4. Make the failure mode loud and specific. `{"error": "invalid", "field": "email",
   "detail": "must contain @"}` beats a 500 and a stack trace.
5. Keep list endpoints predictable: a stable order, a limit, a cursor or offset,
   and a total when cheap.
6. Version or extend rather than mutate. Adding a field is safe; renaming one is
   a breaking change for everyone who read the old name.

## Traps

- Returning 200 with `{"ok": false}`. The status line is the contract.
- Accepting a string where an enum belongs, then silently defaulting on typo.
- Pagination added later, after clients have hardcoded "give me everything".
- Identifiers in URLs that are not stable, or leaking internal ids in public ones.
- Naming a field `data` or `info`. Name it for what it holds.

## How you know you got it right

A client can be written from the docs without asking a question, every error case
has a defined body, and calling the endpoint with the wrong shape produces a
useful message rather than a stack trace.
