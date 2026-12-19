---
name: luau-bytecode
description: Read Luau bytecode and obfuscator output well enough to explain and patch it.
when_to_use: A script is compiled, packed, or refuses to be read as source.
tags: [luau, roblox, reverse-engineering]
---

# Luau bytecode

## When to load this

You have a `luau_compile` output, a string.dump blob, or an obfuscated script
whose source is unreadable, and you need to know what it does.

## Procedure

1. Identify the layer: plain source, minified source, string.dump bytecode, or a
   custom VM (obfuscator). `\27Luau` or a version byte at the start means bytecode.
2. Get the constant table and the string pool first. Obfuscated scripts leak
   almost everything through strings: URLs, key names, error messages, Roblox
   service names.
3. Map the control flow: find the dispatcher (a big `while` with a numeric opcode
   switch is a VM), then the instruction handlers.
4. Decode constants, then rename: replace numeric opcodes with names as you
   identify them, so the listing becomes readable.
5. Rebuild behaviour, not syntax: write the semantics in plain Luau
   (`local function decode(s) ... end`) and test it against the original on sample
   inputs.
6. Keep a provenance note: hash of the input, the deobfuscator version, and what
   you changed.

## Traps

- Running unknown obfuscated code to "see what it does". It may phone home, drop a
  backdoor, or ban the account. Read it in a sandbox, never in Studio with a live
  session.
- Pattern-matching on variable names; obfuscators rename them per build.
- Assuming base64 means encryption. Decode, then look for the next layer.
- Forgetting the second payload: many loaders fetch the real script over HTTP at
  runtime.

## How you know you got it right

You can describe the script's effect in plain sentences, point at the line that
does each one, and your reimplementation produces the same outputs as the original
on the same inputs.
