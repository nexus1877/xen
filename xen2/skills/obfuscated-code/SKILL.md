---
name: obfuscated-code
description: How Luau/Lua obfuscators work and how to take them apart safely instead of running them blind.
when_to_use: Analyzing, deobfuscating, or writing detection for obfuscated Luau, Lua or VM-protected scripts.
tags: [luau, lua, obfuscation, reverse-engineering, security]
---

# Reading obfuscated Luau

Obfuscators do not make code unreadable. They add layers, and every layer can be
peeled because the machine still has to execute it. The job is to find the
layers, in order, without executing anything hostile.

## The four layers, in the order you meet them

1. **Lexical noise** - renamed locals (`l_1`, `IIlIIl`), junk strings, `goto`
   spaghetti, string concatenation instead of literals. Cosmetically ugly, no
   real protection. Read it slowly, or run it through a formatter.
2. **Encoded constants** - strings and numbers stored as base64/hex/byte tables
   and decoded at runtime by a small function. Find the decoder, call it on the
   table, and the literals come back.
3. **Serialized bytecode** - the real program is a Lua/Luau bytecode blob loaded
   with `loadstring` / `load` / a custom loader. The visible script is just the
   loader plus a VM.
4. **Custom VM** - bytecode for a private instruction set, with a dispatch loop
   that decodes each instruction and calls a handler. Luraph, Moonsec and
   similar tools sit here.

## A safe way to work

Never run an unknown obfuscated script where it can reach credentials, a
Roblox session, or the network with your accounts. Do the analysis in a scratch
environment: a local Lua interpreter, a sandboxed Python process, or a
throwaway place in Studio with HTTP requests off.

Step 1 - **map the loader.** Read the top-level script. Find what it does in
order: builds a table, calls a decode function, calls `loadstring`, calls the
result. That call chain is the whole map.

Step 2 - **dump constants.** Static extraction beats execution:

```python
import re, base64, binascii

source = open("script.lua", encoding="utf-8", errors="replace").read()

# byte tables: {12, 45, 3, ...}
for match in re.finditer(r"\{(\s*\d+\s*,){4,}\s*\d+\s*\}", source):
    numbers = [int(n) for n in re.findall(r"\d+", match.group(0))]
    blob = bytes(n % 256 for n in numbers)
    for decoder in (lambda b: b, base64.b64decode, binascii.unhexlify):
        try:
            text = decoder(blob).decode("utf-8")
        except Exception:
            continue
        if text.isprintable() and len(text) > 3:
            print(repr(text[:120]))
```

Step 3 - **instrument, do not trust.** If you must execute the decoder, replace
the dangerous calls (`loadstring`, `require`, `game:HttpGet`, `HttpService`,
`os.execute`, `io.open`) with functions that record their arguments and return
nothing. Then the decode function runs and you see what it would have run.

```lua
-- sandbox shim
local captured = {}
local realLoad = loadstring or load
loadstring = function(code, name)
    table.insert(captured, code)
    return function() end   -- do not execute the payload
end
```

Step 4 - **recover structure.** Once you have the decoded strings, group them:
service names, remote names, URLs, error messages, key strings. Names alone
often reveal the script's purpose (a key system, an aimbot, a dupe, a
backdoor).

Step 5 - **trace the dispatch loop.** In a VM, find the loop that reads the next
instruction and branches on its opcode. Count the handlers, label the common
ones by their effect (`OP_ADD`, `OP_GETGLOBAL`, `OP_CALL`), and dump a trace of
`(opcode, operands)` for a short run. A trace of a hundred instructions usually
tells you what the script touches.

## Detecting malicious behaviour without running it

Look for these strings or calls; any of them in an obfuscated payload is a
reason to stop and report rather than run:

- `HttpService:GetAsync` / `request` / `syn.request` / `http_request` to a raw IP
  or a paste site.
- `getgenv`, `getfenv`, `hookfunction`, `getrawmetatable` (executor-only APIs).
- Reading `game.Players.LocalPlayer` inventory or `DataStore` keys.
- `while true` plus `pcall` plus HTTP: a beacon loop.
- Base64 of a URL, or a domain assembled from string fragments.

## Writing a deobfuscation pass

Good deobfuscators are a pipeline of small, testable passes:

1. **Normalize** - parse to an AST, not text (Luau: `luau-analyze` or a Lua
   parser such as `luaparser` in Python).
2. **Constant-fold** - evaluate pure expressions (`"a" .. "b"`, arithmetic,
   `string.char(...)` chains) and replace them with literals.
3. **Inline decoders** - find a function that is called once with a constant,
   evaluate it in the sandbox, substitute the result.
4. **Rename** - give locals readable names from their usage, not from the
   original gibberish.
5. **Dead-code strip** - remove branches behind `if false`, unused locals,
   `while false` blocks.
6. **Verify** - re-run the original test or a behaviour comparison; a
   deobfuscator that changes behaviour is a bug.

Every pass must be idempotent and must have a test with a known input/output
pair. If you cannot test a pass, do not merge it.

## Ethics and scope

Analyzing code you were given, or code running on your own place, is normal
security work. Publishing someone else's paid obfuscated script, or using the
analysis to attack another player's account, is not. Keep the analysis, drop
the payload.
