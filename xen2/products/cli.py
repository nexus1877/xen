from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ..config import load_settings
from ..skills import SkillRegistry
from ..tools import build_registry
from ..tools.kb import KnowledgeBase
from .definitions import catalog, get, slugs
from .base import ProductRunner

EXIT_CODES = {"delivered": 0, "delivered_with_gaps": 2, "failed": 1}


async def _printer(event: dict) -> None:
    kind = event.get("type")
    if kind == "tool_start":
        sys.stderr.write(f"  -> {event.get('name')} {json.dumps(event.get('args') or {}, ensure_ascii=False)[:120]}\n")
    elif kind == "tool_result":
        mark = "ok" if event.get("ok") else "FAILED"
        first = (event.get("output") or "").strip().splitlines()
        sys.stderr.write(f"     {mark}: {first[0][:140] if first else ''}\n")
    elif kind in {"notice", "compact"}:
        sys.stderr.write(f"  ! {event.get('text')}\n")
    elif kind == "critic":
        sys.stderr.write(f"  critic: {event.get('verdict')}\n")
    elif kind == "verifier":
        sys.stderr.write(f"  verifier: {event.get('verdict')}\n")
    sys.stderr.flush()


async def _run(args) -> int:
    product = get(args.product)
    if product is None:
        sys.stderr.write(f"unknown product '{args.product}'. Available: {', '.join(slugs())}\n")
        return 1
    request = args.request
    if not request:
        path = Path(args.request_file) if args.request_file else None
        if path is None or not path.exists():
            sys.stderr.write("give the request with --request or --request-file\n")
            return 1
        request = path.read_text(encoding="utf-8")
    settings = load_settings()
    skills = SkillRegistry([*settings.extra_skill_dirs, settings.skills_dir])
    kb = KnowledgeBase(settings.data_dir / "kb.sqlite")
    runner = ProductRunner(settings, skills, build_registry(), kb)
    result = await runner.run(product, request, emit=_printer)
    if args.json:
        sys.stdout.write(json.dumps(result.as_dict(), indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(result.markdown() + "\n")
    if args.out:
        Path(args.out).write_text(result.markdown(), encoding="utf-8")
    sys.stderr.write(f"\n{product.title}: {result.status}\n")
    for gap in result.gaps:
        sys.stderr.write(f"  gap: {gap}\n")
    return EXIT_CODES.get(result.status, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="xen2.products", description="Run one Xen product end to end.")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list", help="List the products.")
    run_parser = sub.add_parser("run", help="Run a product on a request.")
    run_parser.add_argument("product")
    run_parser.add_argument("--request", default="")
    run_parser.add_argument("--request-file", default="")
    run_parser.add_argument("--out", default="")
    run_parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.command in {None, "list"}:
        for item in catalog():
            print(f"{item['slug']:<16} {item['title']:<22} {item['tagline']}")
            print(f"{'':<16} delivers: {item['deliverable']}")
        return 0
    if args.command == "run":
        return asyncio.run(_run(args))
    parser.print_help()
    return 1
