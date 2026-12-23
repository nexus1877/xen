from __future__ import annotations

from pathlib import Path

from ..runrecord import RunRecord
from .base import Product, ProductResult, _read_json, _read_text, common_deliverable

READ = ("read_file", "list_dir", "glob_files", "grep_files")
META = ("todo", "todo_update", "load_skill", "find_skill", "note", "list_notes", "finish")
EDIT = ("write_file", "edit_file", "apply_patch")
RUN = ("run_shell", "run_python")
WEB = ("web_search", "browse", "http_request", "proxy_log", "proxy_view")

SEVERITIES = {"critical", "high", "medium", "low"}


def _check_code_builder(result: ProductResult) -> list[str]:
    gaps = []
    record = result.record
    changed = record.changed_files() if record else []
    if not changed:
        gaps.append("no files were created or changed")
    if record and not any(command.exit_code == 0 for command in record.commands):
        gaps.append("nothing was run successfully, so the build is unproven")
    if record and not record.summary:
        gaps.append("the run ended without a summary of what was built")
    return gaps


def _extract_code_builder(record: RunRecord, workspace: Path) -> dict:
    payload = common_deliverable(record, workspace)
    green = [command for command in record.commands if command.exit_code == 0]
    payload["how_to_run"] = green[0].command.splitlines()[0] if green else ""
    payload["entry_files"] = [file.path for file in record.changed_files() if not file.path.startswith("test")]
    return payload


def _check_auto_debugger(result: ProductResult) -> list[str]:
    gaps = []
    record = result.record
    if not result.notes.get("root_cause"):
        gaps.append("the root cause was never written: call note with key root_cause before finish")
    if record:
        failures = [command for command in record.commands if command.exit_code not in (0, None)]
        if not failures:
            gaps.append("no failing command was reproduced, so there was no bug to fix")
        fixed = any(
            other.command == failure.command and other.exit_code == 0
            for failure in failures
            for other in record.commands
        )
        if failures and not fixed:
            gaps.append("the failing command was never re-run successfully")
        if not record.changed_files():
            gaps.append("no file was changed, so nothing was fixed")
        tests = [command for command in record.commands if "test" in command.command.lower()]
        if not tests:
            gaps.append("no regression test was run, so the fix is not protected")
    return gaps


def _extract_auto_debugger(record: RunRecord, workspace: Path) -> dict:
    payload = common_deliverable(record, workspace)
    failures = [command for command in record.commands if command.exit_code not in (0, None)]
    payload["root_cause"] = ""
    payload["before"] = [
        {"command": command.command.splitlines()[0][:200], "exit_code": command.exit_code} for command in failures[:3]
    ]
    payload["after"] = [
        {"command": command.command.splitlines()[0][:200], "exit_code": command.exit_code}
        for command in record.commands
        if failures and command.command == failures[0].command
    ]
    return payload


def _check_code_reviewer(result: ProductResult) -> list[str]:
    gaps = []
    record = result.record
    payload = result.deliverable.get("review")
    if payload is None:
        gaps.append("review.json was not written or is not valid JSON")
        return gaps
    findings = payload.get("findings")
    if not isinstance(findings, list):
        gaps.append("review.json needs a findings list")
        findings = []
    if not payload.get("summary"):
        gaps.append("review.json needs a summary")
    for index, finding in enumerate(findings, 1):
        if not isinstance(finding, dict):
            gaps.append(f"finding {index} is not an object")
            continue
        if str(finding.get("severity", "")).lower() not in SEVERITIES:
            gaps.append(f"finding {index} has no severity in {sorted(SEVERITIES)}")
        if not finding.get("file"):
            gaps.append(f"finding {index} does not name a file")
        if not finding.get("why"):
            gaps.append(f"finding {index} has no why: it must name the case that breaks")
        if not finding.get("fix"):
            gaps.append(f"finding {index} has no fix: it must say what to change")
    if record:
        edited = [
            file.path
            for file in record.changed_files()
            if file.path not in {"review.json", "review.md"}
        ]
        if edited:
            gaps.append("a review must not edit the code under review: " + ", ".join(edited[:5]))
    return gaps


def _extract_code_reviewer(record: RunRecord, workspace: Path) -> dict:
    review, error = _read_json(workspace, "review.json")
    payload = common_deliverable(record, workspace)
    payload["review"] = review
    payload["review_error"] = error
    findings = (review or {}).get("findings") or []
    payload["counts"] = {
        severity: sum(1 for finding in findings if str(finding.get("severity", "")).lower() == severity)
        for severity in ("critical", "high", "medium", "low")
    }
    return payload


def _check_test_engineer(result: ProductResult) -> list[str]:
    gaps = []
    record = result.record
    if record:
        test_files = [
            file.path
            for file in record.changed_files()
            if Path(file.path).name.startswith("test") or "_test." in Path(file.path).name or "spec" in Path(file.path).name
        ]
        if not test_files:
            gaps.append("no test file was written")
        green = [command for command in record.commands if command.exit_code == 0]
        if not green:
            gaps.append("the tests were never run successfully")
        if not result.notes.get("mutation_check"):
            gaps.append(
                "no mutation check: break the code once, show the test fails, restore it, and record it with note"
            )
    return gaps


def _extract_test_engineer(record: RunRecord, workspace: Path) -> dict:
    payload = common_deliverable(record, workspace)
    payload["test_files"] = [
        file.path
        for file in record.changed_files()
        if Path(file.path).name.startswith("test") or "_test." in Path(file.path).name or "spec" in Path(file.path).name
    ]
    payload["test_commands"] = [
        {"command": command.command.splitlines()[0][:200], "exit_code": command.exit_code}
        for command in record.commands
        if "test" in command.command.lower() or "pytest" in command.command.lower()
    ]
    return payload


def _check_project_planner(result: ProductResult) -> list[str]:
    gaps = []
    plan = result.deliverable.get("plan")
    if plan is None:
        gaps.append("plan.json was not written or is not valid JSON")
        return gaps
    if not plan.get("goal"):
        gaps.append("plan.json needs a goal")
    milestones = plan.get("milestones")
    if not isinstance(milestones, list) or not milestones:
        gaps.append("plan.json needs a non-empty milestones list")
        milestones = []
    for index, milestone in enumerate(milestones, 1):
        if not isinstance(milestone, dict):
            gaps.append(f"milestone {index} is not an object")
            continue
        if not milestone.get("name"):
            gaps.append(f"milestone {index} has no name")
        if not isinstance(milestone.get("tasks"), list) or not milestone.get("tasks"):
            gaps.append(f"milestone {index} has no tasks")
        if not milestone.get("verify"):
            gaps.append(f"milestone {index} has no way to verify it is done")
    if not isinstance(plan.get("risks"), list) or not plan.get("risks"):
        gaps.append("plan.json needs a risks list")
    return gaps


def _extract_project_planner(record: RunRecord, workspace: Path) -> dict:
    plan, error = _read_json(workspace, "plan.json")
    payload = common_deliverable(record, workspace)
    payload["plan"] = plan
    payload["plan_error"] = error
    if plan:
        milestones = plan.get("milestones") or []
        payload["milestone_count"] = len(milestones)
        payload["task_count"] = sum(len(item.get("tasks") or []) for item in milestones if isinstance(item, dict))
    return payload


def _check_web_researcher(result: ProductResult) -> list[str]:
    gaps = []
    sources = result.deliverable.get("sources")
    if not isinstance(sources, list) or not sources:
        gaps.append("sources.json was not written or holds no sources")
        sources = []
    domains = set()
    for index, source in enumerate(sources, 1):
        if not isinstance(source, dict):
            gaps.append(f"source {index} is not an object")
            continue
        url = str(source.get("url") or "")
        if not url.startswith(("http://", "https://")):
            gaps.append(f"source {index} has no usable url")
            continue
        domain = url.split("//", 1)[-1].split("/", 1)[0].lower()
        domains.add(domain)
        if not source.get("title"):
            gaps.append(f"source {index} has no title")
    if sources and len(domains) < 2:
        gaps.append("the brief rests on a single domain: find at least one independent source")
    brief = result.deliverable.get("brief") or ""
    if len(brief) < 400:
        gaps.append("brief.md is missing or too thin to answer the question")
    if brief and sources and not any(str(source.get("url")) in brief for source in sources if isinstance(source, dict)):
        gaps.append("the brief does not cite any of the sources it lists")
    return gaps


def _extract_web_researcher(record: RunRecord, workspace: Path) -> dict:
    sources, error = _read_json(workspace, "sources.json")
    brief, brief_error = _read_text(workspace, "brief.md")
    payload = common_deliverable(record, workspace)
    payload["sources"] = (sources or {}).get("sources") if isinstance(sources, dict) else sources
    payload["sources_error"] = error
    payload["brief"] = brief
    payload["brief_error"] = brief_error
    payload["domains"] = sorted(
        {
            str(source.get("url", "")).split("//", 1)[-1].split("/", 1)[0].lower()
            for source in (payload.get("sources") or [])
            if isinstance(source, dict)
        }
    )
    return payload


PRODUCTS: tuple[Product, ...] = (
    Product(
        slug="code-builder",
        title="Xen Code Builder",
        tagline="Turns a spec into files that run.",
        job="Build a small working project from a written spec, run it, and prove it runs.",
        tools=READ + EDIT + RUN + META,
        prompt="code_builder.jinja",
        request_hint="Build this:",
        deliverable="the files, the command that runs them, and the exit codes that prove it",
        skills=("planning-before-coding", "python", "error-handling-and-failure-modes"),
        check=_check_code_builder,
        extract=_extract_code_builder,
    ),
    Product(
        slug="auto-debugger",
        title="Xen Auto Debugger",
        tagline="Reproduces a failure, finds the cause, fixes it, proves it.",
        job="Reproduce a failure, find the root cause, make the smallest fix, and prove it with the same command.",
        tools=READ + EDIT + RUN + META + ("kb_search", "kb_add"),
        prompt="auto_debugger.jinja",
        request_hint="Debug this:",
        deliverable="the root cause, the patch, the before and after exit codes, and a regression test",
        skills=("debugging-from-a-stack-trace", "hypothesis-and-diagnosis", "debugging"),
        check=_check_auto_debugger,
        extract=_extract_auto_debugger,
    ),
    Product(
        slug="code-reviewer",
        title="Xen Code Reviewer",
        tagline="Reads the code and names the defects, without touching it.",
        job="Review code for real defects and return findings with severity, location, reason and fix.",
        tools=READ + META + ("run_shell", "web_search", "browse", "kb_search", "write_file"),
        prompt="code_reviewer.jinja",
        request_hint="Review this:",
        deliverable="review.json with findings (severity, file, line, why, fix) and a summary",
        skills=("code-review-checklist", "security-review", "reading-unfamiliar-code"),
        artifact="review.json",
        check=_check_code_reviewer,
        extract=_extract_code_reviewer,
    ),
    Product(
        slug="test-engineer",
        title="Xen Test Engineer",
        tagline="Writes tests that can actually fail.",
        job="Write tests for existing code, prove they pass, and prove at least one of them catches a real break.",
        tools=READ + EDIT + RUN + META,
        prompt="test_engineer.jinja",
        request_hint="Write tests for this:",
        deliverable="the test files, a green run, and a mutation check showing a test going red",
        skills=("testing-strategy", "verification-and-falsification", "python"),
        check=_check_test_engineer,
        extract=_extract_test_engineer,
    ),
    Product(
        slug="project-planner",
        title="Xen Project Planner",
        tagline="Turns a goal into milestones you can verify.",
        job="Turn a goal into a plan: milestones, tasks, order, estimates, risks and a check for each milestone.",
        tools=READ + META + ("web_search", "browse", "kb_search", "write_file"),
        prompt="project_planner.jinja",
        request_hint="Plan this:",
        deliverable="plan.json with goal, milestones (tasks, estimate, verify) and risks",
        skills=("estimating-and-scoping", "problem-decomposition", "planning-before-coding"),
        artifact="plan.json",
        check=_check_project_planner,
        extract=_extract_project_planner,
    ),
    Product(
        slug="web-researcher",
        title="Xen Web Researcher",
        tagline="Answers a question with sources you can check.",
        job="Answer a research question from the live web, with at least two independent sources and a brief that cites them.",
        tools=("web_search", "browse", "http_request", "proxy_log", "proxy_view", "kb_search", "kb_add",
               "write_file", "read_file", "note", "list_notes", "todo", "todo_update", "load_skill",
               "find_skill", "finish"),
        prompt="web_researcher.jinja",
        request_hint="Research this:",
        deliverable="brief.md that answers the question, and sources.json with at least two domains",
        skills=("verification-and-falsification", "http-and-apis"),
        check=_check_web_researcher,
        extract=_extract_web_researcher,
    ),
)

BY_SLUG = {product.slug: product for product in PRODUCTS}


def get(slug: str) -> Product | None:
    return BY_SLUG.get(str(slug or "").strip().lower())


def slugs() -> list[str]:
    return [product.slug for product in PRODUCTS]


def catalog() -> list[dict]:
    return [
        {
            "slug": product.slug,
            "title": product.title,
            "tagline": product.tagline,
            "job": product.job,
            "deliverable": product.deliverable,
            "mode": product.mode,
            "artifact": product.artifact,
            "tools": list(product.tools),
        }
        for product in PRODUCTS
    ]
