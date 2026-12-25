from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

DEFAULT_INSTRUCTION = (
    "You are Xen, an assistant for Luau, Roblox and script deobfuscation. "
    "Answer the request the way the channel answer does: give the working result, "
    "not a description of what you would do."
)


def load_messages(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"skip {path}: {exc}", file=sys.stderr)
        return []
    if isinstance(data, dict):
        messages = data.get("messages")
        return messages if isinstance(messages, list) else []
    if isinstance(data, list):
        return data
    return []


def is_pair_list(messages: list[dict]) -> bool:
    return bool(messages) and isinstance(messages[0], dict) and "question" in messages[0]


def author_of(message: dict) -> dict:
    author = message.get("author")
    return author if isinstance(author, dict) else {}


def content_of(message: dict) -> str:
    text = message.get("content")
    return text.strip() if isinstance(text, str) else ""


def pairs_from_export(messages: list[dict]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    pending = ""
    for message in messages:
        if not isinstance(message, dict):
            continue
        text = content_of(message)
        if not text:
            continue
        if author_of(message).get("isBot"):
            if pending:
                pairs.append((pending, text))
                pending = ""
            continue
        pending = text
    return pairs


def pairs_from_list(messages: list[dict]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        answer = str(item.get("answer") or "").strip()
        if question and answer:
            pairs.append((question, answer))
    return pairs


def render(instruction: str, question: str, answer: str) -> str:
    return f"<s>[INST] {instruction}\n\n{question} [/INST] {answer} </s>"


def main() -> int:
    parser = argparse.ArgumentParser(description="Turn a Discord deobf export into a LoRA training CSV.")
    parser.add_argument("inputs", nargs="+", help="DiscordChatExporter JSON files, or a JSON list of question/answer pairs")
    parser.add_argument("--out", default="train.csv", help="CSV to write")
    parser.add_argument("--instruction", default=DEFAULT_INSTRUCTION)
    parser.add_argument("--min-chars", type=int, default=40)
    parser.add_argument("--max-chars", type=int, default=8000)
    parser.add_argument("--limit", type=int, default=0, help="stop after this many pairs, 0 means no limit")
    args = parser.parse_args()

    found: list[tuple[str, str]] = []
    for name in args.inputs:
        path = Path(name)
        messages = load_messages(path)
        if not messages:
            continue
        if is_pair_list(messages):
            found.extend(pairs_from_list(messages))
        else:
            found.extend(pairs_from_export(messages))

    seen: set[str] = set()
    rows: list[str] = []
    dropped = 0
    for question, answer in found:
        if len(question) < args.min_chars or len(answer) < args.min_chars:
            dropped += 1
            continue
        if len(question) > args.max_chars or len(answer) > args.max_chars:
            dropped += 1
            continue
        digest = hashlib.sha256((question + "\x00" + answer).encode("utf-8")).hexdigest()
        if digest in seen:
            dropped += 1
            continue
        seen.add(digest)
        rows.append(render(args.instruction, question, answer))
        if args.limit and len(rows) >= args.limit:
            break

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["text"])
        for row in rows:
            writer.writerow([row])

    print(f"pairs written: {len(rows)}")
    print(f"pairs dropped: {dropped}")
    print(f"file: {out} ({out.stat().st_size} bytes)")
    if rows:
        print(f"longest row: {max(len(row) for row in rows)} chars")
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
