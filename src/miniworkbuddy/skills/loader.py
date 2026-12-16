"""Skill plugin loader.

A skill is a directory under ``skills/`` containing a ``skill.json`` file.
Adding a new visual/content style is literally "add one directory" — the
registry scans the directory at startup, validates each pack and exposes it
through the API, the planner prompt and the renderer.

Required fields::

    {
      "id": "business-blue",
      "name": "商务蓝",
      "description": "...",
      "tags": ["商务", "汇报"],
      "example_prompt": "……",
      "default_slide_count": 10,
      "theme": {
        "colors": {"bg": "#FFFFFF", "ink": "#0F172A", "muted": "#5B6B82",
                   "primary": "#1D4ED8", "accent": "#0EA5E9",
                   "on_primary": "#FFFFFF", "surface": "#F1F5FB",
                   "line": "#DCE4F0", "cover_bg": "#0B1F3A",
                   "cover_ink": "#FFFFFF", "cover_muted": "#9DB4D6",
                   "chart": ["#1D4ED8", "#0EA5E9", "#22C55E", "#F59E0B"]},
        "fonts": {"title": "Microsoft YaHei", "body": "Microsoft YaHei"},
        "motif": "corner_bars",
        "radius": "md"
      },
      "content_guide": "给写作模型的风格指导……",
      "default_structure": ["cover", "agenda", "bullets", "chart", "closing"]
    }
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..render.theme import MOTIFS, REQUIRED_COLORS, normalize_theme
from ..schema import DEFAULT_SKILL_ID, DEFAULT_SLIDE_COUNT, LAYOUTS, MAX_SLIDES, MIN_SLIDES

log = logging.getLogger(__name__)


class SkillError(ValueError):
    """Raised when a skill pack is malformed."""


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    description: str
    tags: tuple[str, ...]
    example_prompt: str
    default_slide_count: int
    theme: dict[str, Any]
    content_guide: str
    default_structure: tuple[str, ...]
    path: str = ""

    def public(self) -> dict[str, Any]:
        """JSON-serialisable view used by the API and the UI."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "tags": list(self.tags),
            "example_prompt": self.example_prompt,
            "default_slide_count": self.default_slide_count,
            "theme": self.theme,
            "default_structure": list(self.default_structure),
        }


def validate_skill_data(data: Any, *, expected_id: str | None = None) -> dict[str, Any]:
    """Validate a raw ``skill.json`` payload and return a normalised dict.

    Raises :class:`SkillError` when a required field is missing or malformed.
    """
    if not isinstance(data, dict):
        raise SkillError("skill.json 必须是 JSON 对象")
    sid = str(data.get("id") or expected_id or "").strip()
    if not sid:
        raise SkillError("缺少 id")
    if expected_id and sid != expected_id:
        raise SkillError(f"id ({sid}) 与目录名 ({expected_id}) 不一致")
    name = str(data.get("name") or "").strip()
    if not name:
        raise SkillError("缺少 name")
    description = str(data.get("description") or "").strip()
    content_guide = str(data.get("content_guide") or "").strip()
    if not content_guide:
        raise SkillError("缺少 content_guide")
    example_prompt = str(data.get("example_prompt") or "").strip()

    raw_theme = data.get("theme")
    if not isinstance(raw_theme, dict):
        raise SkillError("缺少 theme 对象")
    raw_colors = raw_theme.get("colors")
    if not isinstance(raw_colors, dict):
        raise SkillError("theme.colors 缺失")
    missing = [key for key in REQUIRED_COLORS if key not in raw_colors]
    if missing:
        raise SkillError(f"theme.colors 缺少字段: {', '.join(missing)}")
    raw_chart = raw_colors.get("chart")
    if not isinstance(raw_chart, list) or len(raw_chart) < 4:
        raise SkillError("theme.colors.chart 至少需要 4 个颜色")
    raw_fonts = raw_theme.get("fonts")
    if not isinstance(raw_fonts, dict) or not raw_fonts.get("title") or not raw_fonts.get("body"):
        raise SkillError("theme.fonts 需要 title 与 body")
    motif = raw_theme.get("motif", "corner_bars")
    if motif not in MOTIFS:
        raise SkillError(f"未知 motif: {motif}（可选 {', '.join(MOTIFS)}）")

    try:
        default_count = int(data.get("default_slide_count", DEFAULT_SLIDE_COUNT))
    except (TypeError, ValueError):
        default_count = DEFAULT_SLIDE_COUNT
    default_count = max(MIN_SLIDES, min(MAX_SLIDES, default_count))

    structure_raw = data.get("default_structure") or []
    structure: list[str] = []
    if isinstance(structure_raw, list):
        for item in structure_raw:
            if isinstance(item, str) and item in LAYOUTS and item not in structure:
                structure.append(item)

    tags_raw = data.get("tags") or []
    tags = [str(t) for t in tags_raw if str(t).strip()] if isinstance(tags_raw, list) else []

    return {
        "id": sid,
        "name": name,
        "description": description,
        "tags": tags,
        "example_prompt": example_prompt,
        "default_slide_count": default_count,
        "theme": normalize_theme(raw_theme),
        "content_guide": content_guide,
        "default_structure": structure or ["cover", "agenda", "bullets", "chart", "closing"],
    }


def load_skill_file(path: Path) -> Skill:
    """Load and validate one ``skill.json`` file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SkillError(f"skill.json 不是合法 JSON: {exc}") from exc
    skill_dir = path.parent.name
    data = validate_skill_data(raw, expected_id=skill_dir)
    return Skill(
        id=data["id"],
        name=data["name"],
        description=data["description"],
        tags=tuple(data["tags"]),
        example_prompt=data["example_prompt"],
        default_slide_count=data["default_slide_count"],
        theme=data["theme"],
        content_guide=data["content_guide"],
        default_structure=tuple(data["default_structure"]),
        path=str(path.parent),
    )


class SkillRegistry:
    """Loads every valid skill pack under ``skills_dir``."""

    def __init__(self, skills_dir: str | Path, personal_dir: Path | None = None):
        self.personal_dir = personal_dir
        self.skills_dir = Path(skills_dir)
        self._skills: dict[str, Skill] = {}
        self.errors: list[str] = []
        self.reload()

    def reload(self) -> None:
        self._skills = {}
        self.errors = []
        if not self.skills_dir.is_dir():
            self.errors.append(f"技能目录不存在: {self.skills_dir}")
            return
        paths = sorted(self.skills_dir.glob("*/skill.json"))
        if self.personal_dir:
            paths.extend(sorted(self.personal_dir.glob("user-*/skill.json")))
        for path in paths:
            try:
                skill = load_skill_file(path)
            except (SkillError, TypeError, ValueError, OSError) as exc:
                msg = f"跳过无效技能 {path.parent.name}: {exc}"
                self.errors.append(msg)
                log.warning(msg)
                continue
            if skill.id in self._skills:
                msg = f"跳过重复技能 {skill.id}: {path}"
                self.errors.append(msg)
                log.warning(msg)
                continue
            self._skills[skill.id] = skill

    def install(self, data: dict) -> Skill:
        if not self.personal_dir or not isinstance(data, dict):
            raise SkillError("无法安装此技能")
        if len(json.dumps(data, ensure_ascii=False).encode()) > 65536:
            raise SkillError("技能文件不能超过 64 KB")
        sid = "user-" + uuid.uuid4().hex
        normalized = validate_skill_data({**data, "id": sid})
        if len(normalized["name"]) > 40 or len(normalized["content_guide"]) > 3000:
            raise SkillError("名称最多 40 字，内容指南最多 3000 字")
        for font in normalized["theme"]["fonts"].values():
            if not re.fullmatch(r"[\w .-]{1,80}", font):
                raise SkillError("字体名称无效")
        path = self.personal_dir / sid / "skill.json"
        path.parent.mkdir(parents=True, exist_ok=False)
        path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
        skill = load_skill_file(path)
        self._skills[sid] = skill
        return skill

    def remove(self, sid: str) -> None:
        if not self.personal_dir or not re.fullmatch("user-[0-9a-f]{32}", sid) or sid not in self._skills:
            raise SkillError("只能移除个人技能")
        directory = self.personal_dir / sid
        (directory / "skill.json").unlink()
        del self._skills[sid]
        if not any(directory.iterdir()):
            directory.rmdir()

    # -- accessors ---------------------------------------------------------
    def list(self) -> list[Skill]:
        return list(self._skills.values())

    def get(self, skill_id: str | None) -> Skill | None:
        if not skill_id:
            return None
        return self._skills.get(str(skill_id).strip())

    def has(self, skill_id: str | None) -> bool:
        return self.get(skill_id) is not None

    def default(self) -> Skill:
        skill = self._skills.get(DEFAULT_SKILL_ID)
        if skill is not None:
            return skill
        if self._skills:
            return next(iter(self._skills.values()))
        # Last-resort built-in skill so the app still works with an empty dir.
        return Skill(
            id=DEFAULT_SKILL_ID,
            name="默认",
            description="内置默认风格",
            tags=(),
            example_prompt="",
            default_slide_count=DEFAULT_SLIDE_COUNT,
            theme=normalize_theme(None),
            content_guide="表达清晰、结论先行，每页聚焦一个观点。",
            default_structure=("cover", "agenda", "bullets", "chart", "closing"),
        )

    def __len__(self) -> int:
        return len(self._skills)

    def __contains__(self, skill_id: object) -> bool:
        return isinstance(skill_id, str) and skill_id in self._skills
