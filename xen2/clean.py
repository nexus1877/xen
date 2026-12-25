"""What the user is allowed to see.

Models sometimes answer with tool-call syntax, their own scratchpad, a
sentence repeated twice, or a stray script from another language. None of
that belongs in the chat. Everything a reply passes through here is the
text the user reads; the raw text is kept for the log.
"""

from __future__ import annotations

import json
import re

FENCED_BLOCK_RE = re.compile(r"```[ \t]*([A-Za-z_]{0,20})[ \t]*\n?(.*?)```", re.DOTALL)

NAME_LINE_RE = re.compile(r"^[ \t]*([a-z][a-z0-9_]{1,40})[ \t]*$", re.MULTILINE)

CALL_KEYS = ("name", "tool", "arguments", "args", "parameters", "command", "items", "summary")

SCRATCH_PHRASES = (
    "not available in the environment",
    "is not available in this environment",
    "without trying to run",
    "i will send the message again",
    "i'll send the message again",
    "i cannot run commands",
    "i can't run commands",
    "i do not have access to the shell",
    "as an ai language model",
    "tool result:",
    "tool output:",
    "observation:",
    "thought:",
    "analysis:",
)

SCRATCH_PREFIXES = ("assistant:", "system:", "user:", "assistant :", "### instruction")

FOREIGN_SCRIPT_RE = re.compile(
    "[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af"  # Hangul
    "\u3040-\u30ff\u4e00-\u9fff"  # kana, han
    "\u0400-\u04ff"  # Cyrillic
    "]+"
)

ARABIC_RE = re.compile("[\u0600-\u06ff]")
LATIN_RE = re.compile(r"[A-Za-z]")

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?؟])\s+")


def _normalise(line: str) -> str:
    return re.sub(r"\s+", " ", line or "").strip().strip("\"'`").lower()


def _is_json_line(line: str) -> bool:
    text = (line or "").strip()
    if len(text) < 2 or text[0] not in "{[" or text[-1] not in "}]":
        return False
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return False
    if isinstance(payload, dict):
        return any(key in payload for key in CALL_KEYS)
    return True


def strip_tool_syntax(text: str, known_names: set[str] | None = None) -> str:
    """Remove fenced blocks and tool-call JSON from a reply."""
    known = {name.lower() for name in (known_names or set())}
    body = text or ""

    def drop_block(match: re.Match) -> str:
        tag = (match.group(1) or "").lower()
        chunk = match.group(2) or ""
        if tag in {"tool", "json", "tool_call", "function", "python"}:
            stripped = chunk.strip()
            if not stripped or stripped.startswith("{") or stripped.startswith("["):
                return ""
        if _is_json_line(chunk.strip()):
            return ""
        return match.group(0)

    body = FENCED_BLOCK_RE.sub(drop_block, body)

    lines = body.split("\n")
    kept: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        lowered = stripped.lower()
        if not stripped:
            kept.append(line)
            continue
        if _is_json_line(stripped):
            previous = lines[index - 1].strip().lower() if index else ""
            following = lines[index + 1].strip().lower() if index + 1 < len(lines) else ""
            if (
                (known and previous in known)
                or (known and following in known)
                or previous in known
                or _looks_like_call_json(stripped)
            ):
                continue
        if known and lowered in known:
            continue
        if any(lowered.startswith(prefix) for prefix in SCRATCH_PREFIXES):
            continue
        if any(phrase in lowered for phrase in SCRATCH_PHRASES):
            continue
        kept.append(line)
    return "\n".join(kept)


def _looks_like_call_json(line: str) -> bool:
    try:
        payload = json.loads(line)
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    keys = {str(key).lower() for key in payload}
    return bool(keys & {"name", "tool", "arguments", "args", "parameters", "command"})


def dedupe_repeats(text: str) -> str:
    """A sentence or line the model wrote twice appears once."""
    lines = [line for line in (text or "").split("\n")]
    kept_lines: list[str] = []
    for line in lines:
        if kept_lines and _normalise(line) and _normalise(line) == _normalise(kept_lines[-1]):
            continue
        kept_lines.append(line)

    out_lines: list[str] = []
    for line in kept_lines:
        if not line.strip():
            out_lines.append(line)
            continue
        parts = [part for part in SENTENCE_SPLIT_RE.split(line)]
        kept_parts: list[str] = []
        for part in parts:
            if kept_parts and _normalise(part) and _normalise(part) == _normalise(kept_parts[-1]):
                continue
            kept_parts.append(part)
        out_lines.append(" ".join(_drop_repeated_block(kept_parts)))
    return "\n".join(out_lines)


def _drop_repeated_block(parts: list[str]) -> list[str]:
    """The model wrote the same sentence, or the same two sentences, twice."""
    count = len(parts)
    if count < 2:
        return parts
    normalised = [_normalise(part) for part in parts]
    for period in range(1, count // 2 + 1):
        if count % period:
            continue
        if all(normalised[index] == normalised[index % period] for index in range(count)):
            return parts[:period]
    return parts


def drop_foreign_script(text: str, user_text: str) -> str:
    """A reply does not pick up a script the user never used."""
    if FOREIGN_SCRIPT_RE.search(text or "") is None:
        return text
    if FOREIGN_SCRIPT_RE.search(user_text or ""):
        return text
    return FOREIGN_SCRIPT_RE.sub("", text)


def tidy(text: str) -> str:
    body = re.sub(r"[ \t]+\n", "\n", text or "")
    body = re.sub(r"\n{3,}", "\n\n", body)
    body = re.sub(r"[ \t]{2,}", " ", body)
    return body.strip()


def clean_reply(text: str, *, user_text: str = "", known_names: set[str] | None = None) -> str:
    body = strip_tool_syntax(text, known_names)
    body = drop_foreign_script(body, user_text)
    body = dedupe_repeats(body)
    return tidy(body)


def answers_in_the_same_language(reply: str, user_text: str) -> bool:
    """True when the reply is in a script the user used.

    A short answer, a code snippet or a single word is never rejected for
    this: only a reply that reads as prose in another language.
    """
    body = (reply or "").strip()
    if not body:
        return False
    user_arabic = bool(ARABIC_RE.search(user_text or ""))
    user_latin = bool(LATIN_RE.search(user_text or ""))
    reply_arabic = bool(ARABIC_RE.search(body))
    reply_latin = bool(LATIN_RE.search(body))
    same = reply_arabic or reply_latin
    if user_arabic and not user_latin:
        same = reply_arabic
    elif user_latin and not user_arabic:
        same = reply_latin
    if same:
        return True
    words = len(body.split())
    return words < 4 and len(body) < 40


def answer_from_finish_call(text: str) -> str:
    """A stray finish call still carries the sentence the user asked for."""
    for payload in _json_objects(text or ""):
        name = str(payload.get("name") or payload.get("tool") or "").lower()
        if name != "finish":
            continue
        arguments = payload.get("arguments") or payload.get("args") or payload.get("parameters")
        if isinstance(arguments, dict):
            summary = arguments.get("summary") or arguments.get("message") or arguments.get("answer")
            if isinstance(summary, str) and summary.strip():
                return summary.strip()
    return ""


def _json_objects(text: str):
    cursor = 0
    while True:
        start = text.find("{", cursor)
        if start < 0:
            return
        decoder = json.JSONDecoder()
        try:
            payload, end = decoder.raw_decode(text[start:])
        except ValueError:
            cursor = start + 1
            continue
        cursor = start + max(end, 1)
        if isinstance(payload, dict):
            yield payload
