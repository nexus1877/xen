---
name: regex
description: Patterns that match what you mean, tested on the strings that break them.
when_to_use: Parsing text, validating input, or replacing inside a file.
tags: [regex, text, parsing]
---

# Regex

## When to load this

Any pattern, any "extract everything between", any validation rule that is not a
simple equality check.

## Procedure

1. Write three test strings first: one that must match, one that must not, one
   that is nearly right. Then write the pattern against them.
2. Anchor it: `^...$` for validation, boundaries for extraction. An unanchored
   pattern matches inside a longer string and looks correct on your sample.
3. Prefer character classes over dot, and non-greedy quantifiers when capturing
   between delimiters: `\{(.*?)\}` not `\{(.*)\}`.
4. Escape the metacharacters in the literal parts (`.`, `+`, `(`, `[`, `\`).
5. Test the failure cases: empty string, very long line, unicode, the delimiter
   missing.
6. If the pattern is longer than a line, use named groups and comments, or write a
   small parser instead.

## Traps

- Catastrophic backtracking: nested quantifiers like `(a+)+` on a long non-match
  hang the process.
- `\d` and `\w` matching unicode digits and letters in some engines; be explicit.
- Using regex for HTML or JSON. Parse them.
- Email validation by regex. Check for one `@` and a dot, then send a confirmation.
- Forgetting that `.` does not match newlines without the `s` flag.

## How you know you got it right

Every test string behaves as intended, including the empty and the pathological
one, and the pattern still runs fast on a 10,000-character input.
