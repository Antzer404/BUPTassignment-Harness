"""Shared constants for the deck format, task limits and allowed values.

This module is the single source of truth used by the planner prompts, the
validation layer, the renderer and the preview generator.  Keeping the
constants here avoids drift between those modules.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Deck / slide format
# ---------------------------------------------------------------------------
LAYOUTS: tuple[str, ...] = (
    "cover",
    "agenda",
    "section",
    "bullets",
    "two_col",
    "chart",
    "table",
    "stats",
    "quote",
    "closing",
)

LAYOUT_LABELS: dict[str, str] = {
    "cover": "封面",
    "agenda": "目录",
    "section": "章节过渡页",
    "bullets": "要点页",
    "two_col": "双栏对比页",
    "chart": "图表页",
    "table": "表格页",
    "stats": "数据亮点页",
    "quote": "金句/观点页",
    "closing": "结束页",
}

CHART_TYPES: tuple[str, ...] = ("bar", "line", "pie")

DEFAULT_SKILL_ID = "business-blue"
DEFAULT_SLIDE_COUNT = 10
MIN_SLIDES = 3
MAX_SLIDES = 14

# 16:9 widescreen
SLIDE_WIDTH_IN = 13.333
SLIDE_HEIGHT_IN = 7.5

# Content limits (used by prompts and the validator)
MAX_TITLE_CHARS = 32
MAX_SUBTITLE_CHARS = 48
MAX_BULLETS = 6
MAX_BULLET_CHARS = 42
MAX_COLUMNS = 3
MAX_CHART_CATEGORIES = 8
MAX_CHART_SERIES = 4
MAX_TABLE_HEADERS = 6
MAX_TABLE_ROWS = 8
MAX_TABLE_CELL_CHARS = 22
MAX_STATS = 4
MAX_STAT_VALUE_CHARS = 12
MAX_NOTES_CHARS = 220

# ---------------------------------------------------------------------------
# Orchestration limits
# ---------------------------------------------------------------------------
MAX_PLAN_STEPS = 12
MAX_REPLANS = 2
MAX_REPAIR_ROUNDS = 2
MAX_STEP_RETRIES = 2  # extra attempts after the first one

# ---------------------------------------------------------------------------
# Tool names (kept in sync with tools/registry.py)
# ---------------------------------------------------------------------------
TOOL_NAMES: tuple[str, ...] = (
    "list_files",
    "read_file",
    "write_file",
    "delete_file",
    "analyze_data",
    "generate_outline",
    "draft_slides",
    "revise_deck",
    "review_deck",
    "render_pptx",
    "render_preview",
    "validate_deck",
)

# Tools whose arguments the planner may safely leave empty: the executor
# injects the current task context (deck, outline, analysis, skill, ...).
SKILL_TOOLS: tuple[str, ...] = (
    "generate_outline",
    "draft_slides",
    "revise_deck",
    "review_deck",
)

# Read / compute / produce categories used in docs and the plan prompt.
TOOL_CATEGORIES: dict[str, str] = {
    "list_files": "read",
    "read_file": "read",
    "write_file": "produce",
    "delete_file": "danger",
    "analyze_data": "compute",
    "generate_outline": "llm",
    "draft_slides": "llm",
    "revise_deck": "llm",
    "review_deck": "llm",
    "render_pptx": "produce",
    "render_preview": "produce",
    "validate_deck": "validate",
}
