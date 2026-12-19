---
name: roblox-remote-events
description: RemoteEvents and RemoteFunctions without the exploits: validation, rate limits, and ordering.
when_to_use: Anything the Roblox client sends to the server, or the server pushes to clients.
tags: [roblox, luau, networking]
---

# Roblox remote events

## When to load this

Any RemoteEvent or RemoteFunction, any "the client can do X", any anti-cheat or
duplication concern, or a script that fires a remote from a LocalScript.

## Procedure

1. Decide the direction and the owner. A remote the client can fire is a public
   API for every exploiter; the server must treat every argument as hostile.
2. Validate on the server, always: type, range, ownership, and state. `if typeof(arg)
   ~= "string" then return end`, then length, then permission, then business rule.
3. Rate limit per player, not globally: a token bucket on the server keyed by
   UserId, with a small allowance and a hard drop after it.
4. Keep one purpose per remote. A generic `DoThing(action, payload)` remote is an
   invitation to call actions the client was never meant to reach.
5. Never trust the client's timing or amounts: prices, damage, cooldowns and
   inventory changes are computed server-side.
6. Prefer RemoteFunction only when you truly need a return value; it yields and
   can be abused to stall a server thread. Use it for reads, not for effects.

## Traps

- Validating on the client "for speed" and skipping the server check.
- Passing Instances or tables straight into a data store write without a schema
  check; exploiters send tables with metatables and huge sizes.
- Firing a remote in a loop from a RunService event; it floods the network and the
  server log.
- Assuming the client cannot see the server script. Everything replicated is
  readable; keep secrets in ServerStorage and never in a RemoteEvent payload.

## How you know you got it right

An exploiter firing your remote with wrong types, wrong order, huge values and
spam gets rejected without changing server state, and the legitimate path still
works with a latency spike.
