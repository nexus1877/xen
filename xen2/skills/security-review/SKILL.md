---
name: security-review
description: Look for the ways this code can be made to do something it should not.
when_to_use: Handling user input, auth, secrets, file paths, SQL, HTML output, or anything public.
tags: [reasoning, security, method]
---

# Security review

## When to load this

Any code that takes input from outside, builds a query, writes HTML, handles a
token, reads a path from a request, or runs a command.

## Procedure

1. Trace every input from the boundary to where it is used. For each, ask: can it
   change a query, a path, a command, a template, a redirect or a permission?
2. Check the classic four: SQL injection (parameterise, never format), path
   traversal (resolve and confirm the result stays inside the allowed root),
   command injection (no shell string built from input), XSS (escape on output,
   not on input).
3. Check authorisation on every object, not just authentication: does this user
   own this row? An id in a URL is a request, not a permission.
4. Check secret handling: nothing in the repo, nothing in logs, nothing echoed in
   an error, nothing in a URL query.
5. Check the failure direction: on error, does it deny or allow? Default deny.
6. Note what you could not verify and say so. "No auth check found on this route"
   is a finding even if you cannot exploit it.

## Traps

- Escaping input instead of parameterising. Encoding is not the same as binding.
- Trusting a client-supplied role, price, user id or file name.
- `..` checks that miss URL-encoded or unicode forms; resolve the path instead of
  pattern-matching it.
- Logging the request body on an auth route, which writes passwords to disk.
- Assuming the framework protects you everywhere. It protects the parts you route
  through it.

## How you know you got it right

For each input you can state the worst thing an attacker could do with it and why
the code prevents it, and every object access has an ownership or role check you
can point at.
