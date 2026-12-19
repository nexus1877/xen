---
name: http-and-apis
description: Call someone else's API without guessing: auth, pagination, retries, and the shape of the error.
when_to_use: Integrating a third-party API, or debugging a request that returns the wrong thing.
tags: [http, api, integration]
---

# HTTP and APIs

## When to load this

Any integration, any 4xx you did not expect, any response that parses but is
empty, any token or webhook.

## Procedure

1. Read the provider's auth model before writing code: bearer token, API key
   header, query param, or signed request. Send exactly what the docs show.
2. Build the request with an explicit method, URL, headers and JSON body. Set a
   timeout and a `User-Agent` you can identify in their logs.
3. Check the status code before parsing the body. A 200 with an error body and a
   4xx with HTML are both real.
4. Handle pagination explicitly: cursor, offset, or link header. Never assume the
   first page is everything.
5. Retry only idempotent requests, only on 429/5xx/timeouts, with backoff and a
   cap; honour `Retry-After` when present.
6. Log the request id from the response headers. It is the only thing support will
   ask for.

## Traps

- Assuming a JSON body when an error returns HTML, then crashing in the parser.
- Sending `Content-Type: application/json` with a form-encoded body.
- Storing a token in the repo or in a URL. Tokens go in headers, from env or vault.
- Ignoring rate limit headers until the first 429.
- Treating a webhook as trusted without verifying its signature.

## How you know you got it right

You have seen a real 200 with real data, a real error handled without a crash, and
you know what happens on a timeout: retry, degrade, or fail, but by design.
