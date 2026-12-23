from __future__ import annotations

import json
import re
from typing import Any

TOKEN_ROLES = (
    "user",
    "assistant",
    "system",
    "tool",
    "output",
    "analysis",
    "commentary",
    "final",
    "observation",
)

_ROLE_TOKEN_RE = re.compile(
    r"<\|\s*[A-Za-z_][A-Za-z0-9_.\- ]{0,40}\s*\|>\s*(?:" + "|".join(TOKEN_ROLES) + r")\s*>?",
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(r"<\|\s*[A-Za-z_][A-Za-z0-9_.\- ]{0,40}\s*\|>")
_FRAGMENT_RE = re.compile(r"<\|\s*[A-Za-z_][A-Za-z0-9_.\-]{0,40}\s*\|?|\|\s*[A-Za-z_][A-Za-z0-9_.\-]{0,20}\s*\|>")
_OPEN_FRAGMENT_RE = re.compile(r"<\|\s*[A-Za-z_][A-Za-z0-9_.\-]{0,40}\s*$")

REFUSAL_MARKERS = (
    "i can't help with that",
    "i cannot help with that",
    "i can't assist",
    "i cannot assist",
    "i'm not able to help",
    "i am not able to help",
    "as an ai language model",
    "i don't have the ability to",
    "i do not have the ability to",
)


def strip_control_tokens(text: str) -> str:
    if not text or "<|" not in text:
        return text
    cleaned = _ROLE_TOKEN_RE.sub("", text)
    cleaned = _TOKEN_RE.sub("", cleaned)
    cleaned = _FRAGMENT_RE.sub("", cleaned)
    cleaned = _OPEN_FRAGMENT_RE.sub("", cleaned)
    return cleaned


def has_control_tokens(text: str) -> bool:
    if not text or "<|" not in text:
        return False
    return strip_control_tokens(text) != text


def clean_value(value: Any) -> Any:
    if isinstance(value, str):
        return strip_control_tokens(value)
    if isinstance(value, list):
        return [clean_value(item) for item in value]
    if isinstance(value, dict):
        return {strip_control_tokens(str(key)): clean_value(item) for key, item in value.items()}
    return value


def clean_arguments(arguments: dict) -> dict:
    cleaned = clean_value(arguments)
    return cleaned if isinstance(cleaned, dict) else {}


def canonical(arguments: dict) -> str:
    try:
        return json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(arguments)


def call_signature(name: str, arguments: dict) -> str:
    return f"{name}:{canonical(arguments)}"


def balanced(text: str) -> bool:
    depth = 0
    in_string = False
    escape = False
    for char in text:
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0 and not in_string


def looks_cut(text: str) -> bool:
    body = (text or "").strip()
    if not body:
        return False
    return not balanced(body)


def parse_arguments(raw: str) -> tuple[dict, str]:
    body = strip_control_tokens(raw or "").strip()
    if not body:
        return {}, "the call had no arguments"
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        if looks_cut(body):
            return {}, "the arguments were cut off before the JSON closed"
        return {}, "the arguments were not valid JSON"
    if isinstance(parsed, dict):
        return parsed, ""
    return {"value": parsed}, ""


def arguments_problem(name: str, arguments: dict, required: list[str]) -> str:
    if "__raw__" in arguments:
        raw = str(arguments.get("__raw__") or "")
        if looks_cut(raw):
            return (
                f"the arguments for `{name}` were cut off mid-JSON, so the call was not run. "
                "Send a smaller call: shorten the text, split a large write into several edits, or pass fewer arguments."
            )
        return (
            f"the arguments for `{name}` were not valid JSON, so the call was not run. "
            "Send one object with every value quoted correctly."
        )
    missing = [key for key in required if key not in arguments or arguments[key] in (None, "")]
    if missing:
        return f"`{name}` is missing required argument(s): {', '.join(missing)}. The call was not run."
    return ""


def looks_like_refusal(text: str) -> bool:
    lowered = (text or "").lower()
    if len(lowered) > 1200:
        return False
    return any(marker in lowered for marker in REFUSAL_MARKERS)


def truncation_notice(limit: int) -> str:
    return (
        f"the model hit the {limit}-token output cap and its reply was cut off. "
        "The next turn gets a larger cap and a shorter instruction."
    )
