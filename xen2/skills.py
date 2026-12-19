"""Skill packs.

A skill is a plain-language capability file. The agent sees a one-line index of
every installed skill and pulls the full body in only when it needs it, so a
long skill library costs a few hundred tokens instead of filling the context.

Layout, both accepted:

    skills/<category>/<name>/SKILL.md
    skills/<category>/<name>.md

Frontmatter (YAML, optional but recommended):

    ---
    name: luau-roblox
    description: One line shown in the index.
    when_to_use: One line the agent reads before deciding to load it.
    tags: [luau, roblox]
    ---
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

FRONTMATTER_RE = re.compile(r"^---\s*\n(?P<body>.*?)\n---\s*\n", re.DOTALL)

DEFAULT_MAX_SKILL_CHARS = 24_000
MAX_SKILLS_PER_LOAD = 3


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group("body").splitlines():
        if ":" not in line or line.strip().startswith("#"):
            continue
        key, _, value = line.partition(":")
        meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    return meta, text[match.end():].lstrip()


@dataclass
class Skill:
    name: str
    description: str
    when_to_use: str
    category: str
    path: Path
    body: str = ""
    tags: list[str] = field(default_factory=list)

    def index_line(self) -> str:
        hint = f" Load when: {self.when_to_use}" if self.when_to_use else ""
        return f"- {self.name} [{self.category}]: {self.description}{hint}"

    def render(self) -> str:
        return f"### Skill: {self.name}\n\n{self.body.strip()}\n"


class SkillRegistry:
    """Discovers skills on disk and hands them out by name."""

    def __init__(self, roots: list[Path] | tuple[Path, ...]):
        self.roots = [Path(r) for r in roots if Path(r).is_dir()]
        self._skills: dict[str, Skill] = {}
        self._errors: list[str] = []
        self.reload()

    # -- discovery ---------------------------------------------------------
    def reload(self) -> None:
        self._skills.clear()
        self._errors.clear()
        for root in self.roots:
            for path in sorted(root.rglob("SKILL.md")):
                self._add(path, category=path.parent.parent.name if path.parent.parent != root else root.name)
            for path in sorted(root.glob("*.md")):
                if path.name.upper() == "SKILL.MD":
                    continue
                self._add(path, category=root.name)
        self._skills = dict(sorted(self._skills.items()))

    def _add(self, path: Path, category: str) -> None:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:  # pragma: no cover - unreadable file
            self._errors.append(f"{path}: {exc}")
            return
        meta, body = _parse_frontmatter(raw)
        default_name = path.parent.name if path.name.upper() == "SKILL.MD" else path.stem
        name = meta.get("name") or default_name
        if not name:
            return
        tags = [t.strip() for t in meta.get("tags", "").strip("[]").split(",") if t.strip()]
        skill = Skill(
            name=name,
            description=meta.get("description", "").strip() or "No description.",
            when_to_use=meta.get("when_to_use", "").strip(),
            category=category,
            path=path,
            body=body,
            tags=tags,
        )
        if skill.name in self._skills:
            return  # first root wins, so extra dirs can shadow built-ins
        self._skills[skill.name] = skill

    # -- reads -------------------------------------------------------------
    def all(self) -> list[Skill]:
        return list(self._skills.values())

    def names(self) -> list[str]:
        return list(self._skills)

    def get(self, name: str) -> Skill | None:
        key = name.strip().lower()
        if key in self._skills:
            return self._skills[key]
        for skill in self._skills.values():
            if skill.name.lower() == key or skill.path.stem.lower() == key:
                return skill
        return None

    def index(self, max_chars: int = 6400) -> str:
        lines: list[str] = []
        used = 0
        for skill in self.all():
            line = skill.index_line()
            if used + len(line) > max_chars:
                lines.append(f"- ... {len(self.all()) - len(lines)} more skills available through search")
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines)

    def search(self, query: str, limit: int = 5) -> list[Skill]:
        words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if len(w) > 2]
        if not words:
            return []
        scored: list[tuple[int, Skill]] = []
        for skill in self.all():
            haystack = " ".join(
                [skill.name, skill.description, skill.when_to_use, " ".join(skill.tags), skill.body]
            ).lower()
            score = sum(haystack.count(word) for word in words)
            if score:
                scored.append((score, skill))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [skill for _, skill in scored[:limit]]

    def load(self, names: list[str], max_total_chars: int = DEFAULT_MAX_SKILL_CHARS) -> list[Skill]:
        """Resolve names, cap the count, and cap the total size."""
        loaded: list[Skill] = []
        used = 0
        for name in names:
            skill = self.get(name)
            if skill is None or skill in loaded:
                continue
            if len(loaded) >= MAX_SKILLS_PER_LOAD:
                break
            remaining = max_total_chars - used
            if remaining < 500:
                break
            if len(skill.body) > remaining:
                trimmed = Skill(**{**skill.__dict__, "body": skill.body[:remaining] + "\n\n[skill truncated to fit the context budget]"})
                loaded.append(trimmed)
                used += remaining
                continue
            loaded.append(skill)
            used += len(skill.body)
        return loaded

    def errors(self) -> list[str]:
        return list(self._errors)
