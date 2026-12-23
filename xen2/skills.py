from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

FRONTMATTER_RE = re.compile(r"^---\s*\n(?P<body>.*?)\n---\s*\n", re.DOTALL)

DEFAULT_MAX_SKILL_CHARS = 24_000
MAX_SKILLS_PER_LOAD = 3
INDEX_DESCRIPTION_CHARS = 62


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

    def index_line(self, width: int = INDEX_DESCRIPTION_CHARS) -> str:
        description = self.description.strip().splitlines()[0] if self.description.strip() else ""
        if width <= 0:
            return f"- {self.name}"
        if len(description) > width:
            description = description[: width - 1].rstrip(" ,.;:") + "…"
        return f"- {self.name}: {description}"

    def render(self) -> str:
        return f"### Skill: {self.name}\n\n{self.body.strip()}\n"


class SkillRegistry:
    def __init__(self, roots: list[Path] | tuple[Path, ...]):
        self.roots = [Path(r) for r in roots if Path(r).is_dir()]
        self._skills: dict[str, Skill] = {}
        self._errors: list[str] = []
        self.reload()

    def reload(self) -> None:
        self._skills.clear()
        self._errors.clear()
        for root in self.roots:
            for path in sorted(root.rglob("SKILL.md")):
                category = path.parent.parent.name if path.parent.parent != root else root.name
                self._add(path, category=category)
            for path in sorted(root.glob("*.md")):
                if path.name.upper() == "SKILL.MD":
                    continue
                self._add(path, category=root.name)
        self._skills = dict(sorted(self._skills.items()))

    def _add(self, path: Path, category: str) -> None:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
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
            return
        self._skills[skill.name] = skill

    def all(self) -> list[Skill]:
        return list(self._skills.values())

    def names(self) -> list[str]:
        return list(self._skills)

    def categories(self) -> dict[str, list[Skill]]:
        grouped: dict[str, list[Skill]] = {}
        for skill in self.all():
            grouped.setdefault(skill.category, []).append(skill)
        return grouped

    def get(self, name: str) -> Skill | None:
        key = str(name or "").strip().lower()
        if key in self._skills:
            return self._skills[key]
        for skill in self._skills.values():
            if skill.name.lower() == key or skill.path.stem.lower() == key:
                return skill
        return None

    def index(self, max_chars: int = 2600) -> str:
        grouped = self.categories()
        for width in (INDEX_DESCRIPTION_CHARS, 48, 36, 24, 12, 0):
            lines = self._render_index(grouped, width)
            if len("\n".join(lines)) <= max_chars:
                return "\n".join(lines)
        lines = self._render_index(grouped, 0)
        kept: list[str] = []
        used = 0
        for line in lines:
            if used + len(line) + 1 > max_chars - 40:
                kept.append(f"... {len(lines) - len(kept)} more skills, findable with find_skill")
                break
            kept.append(line)
            used += len(line) + 1
        return "\n".join(kept)

    def _render_index(self, grouped: dict[str, list["Skill"]], width: int) -> list[str]:
        lines: list[str] = []
        for category, skills in grouped.items():
            lines.append(f"{category}:")
            lines.extend(f"  {skill.index_line(width)}" for skill in skills)
        return lines

    def search(self, query: str, limit: int = 5) -> list[Skill]:
        words = [w for w in re.split(r"[^a-z0-9]+", str(query or "").lower()) if len(w) > 2]
        if not words:
            return []
        scored: list[tuple[float, Skill]] = []
        for skill in self.all():
            name = skill.name.lower()
            tags = " ".join(skill.tags).lower()
            summary = f"{skill.description} {skill.when_to_use}".lower()
            body = skill.body.lower()
            score = 0.0
            for word in words:
                if word in name:
                    score += 6
                if word in tags:
                    score += 3
                score += 2 * summary.count(word)
                score += min(3, body.count(word) * 0.2)
            if score:
                scored.append((score, skill))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [skill for _, skill in scored[:limit]]

    def load(self, names: list[str], max_total_chars: int = DEFAULT_MAX_SKILL_CHARS) -> list[Skill]:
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
                trimmed = Skill(
                    **{
                        **skill.__dict__,
                        "body": skill.body[:remaining] + "\n\n[skill truncated to fit the context budget]",
                    }
                )
                loaded.append(trimmed)
                used += remaining
                continue
            loaded.append(skill)
            used += len(skill.body)
        return loaded

    def errors(self) -> list[str]:
        return list(self._errors)
