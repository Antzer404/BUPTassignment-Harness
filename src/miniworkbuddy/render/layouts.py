"""Shared geometry, text-fitting and deck-normalisation helpers.

Both the PPTX renderer and the HTML preview renderer consume the normalised
slide plan produced by :func:`prepare_deck`, so the two output formats stay
semantically aligned (same text, same truncation, same warnings).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..schema import (
    CHART_TYPES,
    LAYOUTS,
    MAX_BULLETS,
    MAX_CHART_CATEGORIES,
    MAX_CHART_SERIES,
    MAX_NOTES_CHARS,
    MAX_SLIDES,
    MAX_STATS,
    MAX_TABLE_HEADERS,
    MAX_TABLE_ROWS,
    MAX_TITLE_CHARS,
    SLIDE_HEIGHT_IN,
    SLIDE_WIDTH_IN,
)

# ---------------------------------------------------------------------------
# Geometry (inches, 16:9 canvas)
# ---------------------------------------------------------------------------
SLIDE_W = SLIDE_WIDTH_IN
SLIDE_H = SLIDE_HEIGHT_IN
MARGIN_X = 0.75
CONTENT_LEFT = MARGIN_X
CONTENT_RIGHT = round(SLIDE_W - MARGIN_X, 3)  # 12.583
CONTENT_W = round(CONTENT_RIGHT - CONTENT_LEFT, 3)  # 11.833
CONTENT_TOP = 1.98
CONTENT_BOTTOM = 6.42
CONTENT_H = round(CONTENT_BOTTOM - CONTENT_TOP, 3)  # 4.44
TITLE_X = 1.0
TITLE_Y = 0.48
TITLE_W = 10.45
TITLE_H = 0.86
SUBTITLE_Y = 1.36
SUBTITLE_H = 0.34
SOURCE_Y = 6.46
SOURCE_H = 0.24
FOOTER_LINE_Y = 6.84
FOOTER_TEXT_Y = 6.92
FOOTER_TEXT_H = 0.26

# Content limits applied at render time. They are deliberately a little more
# permissive than the JSON schema so the renderer degrades gracefully when an
# LLM produces over-long fields instead of rejecting the whole deck.
TITLE_LIMIT = MAX_TITLE_CHARS
SUBTITLE_LIMIT = 80
BULLET_LIMIT = 80
TWO_COL_ITEM_LIMIT = 60
AGENDA_ITEM_LIMIT = 40
SECTION_ITEM_LIMIT = 20
CLOSING_ITEM_LIMIT = 20
CHART_TITLE_LIMIT = 48
CATEGORY_LIMIT = 24
SERIES_NAME_LIMIT = 32
INSIGHT_LIMIT = 60
HEADER_LIMIT = 24
CELL_LIMIT = 40
STAT_VALUE_LIMIT = 12
STAT_LABEL_LIMIT = 24
STAT_NOTE_LIMIT = 40
QUOTE_LIMIT = 160
FOOTER_LABEL_LIMIT = 36

# Default text used when a required field is missing, so every layout can still
# be drawn as a coherent page.
PLACEHOLDER_BULLET = "（本页暂无内容）"
PLACEHOLDER_AGENDA = "（暂无议程内容）"
PLACEHOLDER_COLUMN = "（暂无内容）"
PLACEHOLDER_TABLE = "暂无数据"
PLACEHOLDER_QUOTE = "（暂无引用内容）"
PLACEHOLDER_STAT_VALUE = "—"
PLACEHOLDER_STAT_LABEL = "暂无数据"
PLACEHOLDER_CHART_SERIES = "数据"
DEFAULT_DECK_TITLE = "未命名演示文稿"
CLOSING_TITLE = "谢谢聆听"
SECTION_TITLE = "章节"

# Em-width safety factor accounting for renderer-specific padding and kerning.
FIT_SAFETY = 0.95
MIN_FIT_PT = 9.0

_NARROW_ASCII = set("ilI.,:;'|!()[]{}`")
_WIDE_ASCII = set("mwMW@%")
_WIDE_PUNCT = {
    0x00B7,
    0x2013,
    0x2014,
    0x2018,
    0x2019,
    0x201C,
    0x201D,
    0x2022,
    0x2026,
    0x2190,
    0x2192,
}


def _is_wide(code: int) -> bool:
    return (
        0x1100 <= code <= 0x115F
        or 0x2E80 <= code <= 0xA4CF
        or 0xAC00 <= code <= 0xD7A3
        or 0xF900 <= code <= 0xFAFF
        or 0xFE30 <= code <= 0xFE4F
        or 0xFF00 <= code <= 0xFF60
        or 0xFFE0 <= code <= 0xFFE6
        or 0x20000 <= code <= 0x3FFFD
        or code in _WIDE_PUNCT
    )


def char_em(ch: str) -> float:
    """Approximate advance width of one character in em units."""
    code = ord(ch)
    if code < 128:
        if ch in _NARROW_ASCII:
            return 0.28
        if ch in _WIDE_ASCII:
            return 0.90
        if ch == " ":
            return 0.30
        if ch.isdigit():
            return 0.56
        if ch.isupper():
            return 0.66
        return 0.55
    if _is_wide(code):
        return 1.0
    return 0.62


def text_em_width(text: str, *, bold: bool = False) -> float:
    """Approximate rendered width of ``text`` in em units."""
    factor = 1.05 if bold else 1.0
    return sum(char_em(ch) for ch in text) * factor


def wrap_em(text: str, cap_em: float, *, bold: bool = False) -> tuple[int, float]:
    """Greedy character wrap; returns ``(line_count, widest_line_em)``."""
    if not text:
        return 1, 0.0
    cap = max(cap_em, 1.0)
    factor = 1.05 if bold else 1.0
    lines = 1
    line_w = 0.0
    widest = 0.0
    for ch in text:
        cw = char_em(ch) * factor
        if line_w > 0.0 and line_w + cw > cap:
            widest = max(widest, line_w)
            lines += 1
            line_w = cw
        else:
            line_w += cw
    widest = max(widest, line_w)
    return lines, widest


_CJK_NO_START = frozenset("，。、；：！？）》」』】”’·％‰℃…,.;:!?%)]}")

_BREAK_AFTER = frozenset("，。；：、,;:！？!?")


def split_em(text: str, cap_em: float, *, bold: bool = False) -> list[str]:
    """Greedy character wrap returning the actual lines (same breaks as :func:`wrap_em`)."""
    if not text:
        return [""]
    cap = max(cap_em, 1.0)
    factor = 1.05 if bold else 1.0
    lines: list[str] = []
    current = ""
    width = 0.0
    for ch in text:
        cw = char_em(ch) * factor
        if current and width + cw > cap:
            lines.append(current)
            current = ch
            width = cw
        else:
            current += ch
            width += cw
    if current:
        lines.append(current)
    return lines or [""]


def balanced_lines(text: str, *, size_pt: float, width_in: float, bold: bool = False) -> list[str]:
    """Split wrapped text into lines of similar visual width, avoiding orphan tails.

    The caller renders the returned lines explicitly (e.g. as PowerPoint line
    breaks).  Every returned line is guaranteed to fit ``width_in`` with the
    same ``FIT_SAFETY`` margin as :func:`wrap_text`; if a balanced split cannot
    satisfy that, the greedy split is returned unchanged.

    Breaks at punctuation are preferred, then breaks at spaces that keep a
    number and its following unit (``50 岁``, ``40% 目标线``) together; only
    when neither yields a fitting two-line split does the text fall back to a
    character-balanced split.
    """
    cap_em = max(width_in, 0.05) * 72.0 / max(size_pt, 1.0) * FIT_SAFETY
    greedy = split_em(text, cap_em, bold=bold)
    count = len(greedy)
    if count <= 1 or not text:
        return greedy
    factor = 1.05 if bold else 1.0
    if count == 2:
        punct: list[tuple[float, list[str]]] = []
        spaced: list[tuple[float, list[str]]] = []
        for i, ch in enumerate(text[:-1]):
            if ch in _BREAK_AFTER:
                left, right = text[: i + 1].strip(), text[i + 1 :].strip()
                if not left or not right:
                    continue
                lw, rw = text_em_width(left, bold=bold), text_em_width(right, bold=bold)
                if lw <= cap_em and rw <= cap_em:
                    punct.append((max(lw, rw), [left, right]))
            elif ch == " ":
                left, right = text[:i].strip(), text[i + 1 :].strip()
                if not left or not right:
                    continue
                prev, nxt = text[i - 1], text[i + 1]
                if prev.isascii() and prev.isalnum() and not nxt.isascii():
                    continue  # keep "50 岁" / "40% 目标线" together
                lw, rw = text_em_width(left, bold=bold), text_em_width(right, bold=bold)
                if lw <= cap_em and rw <= cap_em and max(lw, rw) <= min(lw, rw) * 2.2:
                    spaced.append((max(lw, rw), [left, right]))
        if punct:
            punct.sort(key=lambda item: item[0])
            return punct[0][1]
        if spaced:
            spaced.sort(key=lambda item: item[0])
            return spaced[0][1]
    target = max(1.0, sum(char_em(ch) for ch in text) * factor / count)
    cap_bal = min(cap_em, target * 1.10)
    lines: list[str] = []
    current = ""
    width = 0.0
    for ch in text:
        cw = char_em(ch) * factor
        over = bool(current) and width + cw > cap_bal
        if over and ch in _CJK_NO_START and width + cw <= cap_em:
            over = False
        if over:
            lines.append(current)
            current = ch
            width = cw
        else:
            current += ch
            width += cw
    if current:
        lines.append(current)
    if len(lines) != count or any(text_em_width(line, bold=bold) > cap_em for line in lines):
        return greedy
    return lines


def wrap_text(text: str, *, size_pt: float, width_in: float, bold: bool = False) -> tuple[int, float]:
    """Wrap ``text`` at ``size_pt`` inside ``width_in`` inches."""
    cap_em = max(width_in, 0.05) * 72.0 / max(size_pt, 1.0) * FIT_SAFETY
    return wrap_em(text, cap_em, bold=bold)


@dataclass(frozen=True)
class TextFit:
    """Result of fitting one block of text into a box."""

    size: float
    lines: int
    fits: bool


def fit_text(
    text: str,
    *,
    width_in: float,
    height_in: float,
    max_pt: float,
    min_pt: float = MIN_FIT_PT,
    line_spacing: float = 1.3,
    bold: bool = False,
    max_lines: int | None = None,
) -> TextFit:
    """Pick the largest font size (0.5pt steps) that fits the box."""
    text = text or ""
    size = float(max_pt)
    best = TextFit(size=round(min(size, min_pt), 1), lines=1, fits=False)
    while size >= min_pt - 1e-9:
        lines, _ = wrap_text(text, size_pt=size, width_in=width_in, bold=bold)
        line_ok = max_lines is None or lines <= max_lines
        height_ok = lines * size * line_spacing / 72.0 <= height_in + 1e-9
        if line_ok and height_ok:
            return TextFit(size=round(size, 1), lines=lines, fits=True)
        best = TextFit(size=round(size, 1), lines=lines, fits=False)
        size -= 0.5
    return best


def fit_value(
    text: str,
    *,
    width_in: float,
    height_in: float,
    max_pt: float = 46.0,
    single_min_pt: float = 24.0,
    min_pt: float = 15.0,
    line_spacing: float = 1.08,
    bold: bool = True,
) -> TextFit:
    """Fit a large stat value: prefer one line, fall back to a two-line wrap.

    A value such as ``"8—15 万"`` looks much better shrunk onto one line than
    broken into ``"8—15"`` / ``"万"``; only when even ``single_min_pt`` cannot
    hold the text on one line do we allow wrapping and keep the bigger size.
    """
    one = fit_text(
        text,
        width_in=width_in,
        height_in=height_in,
        max_pt=max_pt,
        min_pt=single_min_pt,
        line_spacing=line_spacing,
        bold=bold,
        max_lines=1,
    )
    if one.fits:
        return one
    return fit_text(
        text,
        width_in=width_in,
        height_in=height_in,
        max_pt=max_pt,
        min_pt=min_pt,
        line_spacing=line_spacing,
        bold=bold,
        max_lines=2,
    )


@dataclass(frozen=True)
class RowPlan:
    """Vertical layout of a list of single-paragraph rows."""

    size: float
    line_spacing: float
    gap: float
    top_offset: float
    row_heights: tuple[float, ...]
    lines: tuple[int, ...]
    fits: bool

    def offsets(self) -> list[float]:
        """Y offsets (relative to the box top) for each row."""
        result: list[float] = []
        y = 0.0
        for height in self.row_heights:
            result.append(y)
            y += height + self.gap
        return result


def plan_rows(
    items: list[str] | tuple[str, ...],
    *,
    width_in: float,
    height_in: float,
    max_pt: float,
    min_pt: float = 11.0,
    line_spacing: float = 1.38,
    bold: bool = False,
    gap_ratio: float = 0.62,
    extra_gap_ratio: float = 0.45,
    max_lines: int | None = None,
    center: bool = True,
) -> RowPlan:
    """Fit a list of rows into a box, returning font size, gaps and heights."""
    texts = [str(item) for item in items]
    if not texts:
        return RowPlan(
            size=round(min_pt, 1),
            line_spacing=line_spacing,
            gap=0.0,
            top_offset=0.0,
            row_heights=(),
            lines=(),
            fits=True,
        )
    avail = max(height_in, 0.1)
    fallback: tuple[float, list[int], list[float]] | None = None
    size = float(max_pt)
    while size >= min_pt - 1e-9:
        lines: list[int] = []
        heights: list[float] = []
        for text in texts:
            count, _ = wrap_text(text, size_pt=size, width_in=width_in, bold=bold)
            lines.append(count)
            heights.append(count * size * line_spacing / 72.0)
        fallback = (size, lines, heights)
        lines_ok = max_lines is None or all(count <= max_lines for count in lines)
        gap = gap_ratio * size / 72.0
        total = sum(heights) + gap * (len(texts) - 1)
        if lines_ok and total <= avail + 1e-9:
            extra_room = avail - total
            extra = 0.0
            if len(texts) > 1:
                extra = min(extra_room / (len(texts) - 1), extra_gap_ratio * size / 72.0)
            final_gap = gap + extra
            used = total + extra * (len(texts) - 1)
            top = 0.0
            if center:
                top = max(0.0, min((avail - used) * 0.45, 0.28))
            return RowPlan(
                size=round(size, 1),
                line_spacing=line_spacing,
                gap=round(final_gap, 4),
                top_offset=round(top, 4),
                row_heights=tuple(round(h, 4) for h in heights),
                lines=tuple(lines),
                fits=True,
            )
        size -= 0.5
    # Nothing fits: keep the smallest size and squeeze gaps so content starts at
    # the top and overflows as little as possible (renderer still draws it).
    if fallback is None:  # pragma: no cover - defensive, loop always runs once
        fallback = (min_pt, [1] * len(texts), [min_pt * line_spacing / 72.0] * len(texts))
    fsize, flines, fheights = fallback
    total_rows = sum(fheights)
    gap = 0.06
    if len(texts) > 1:
        gap = min(gap_ratio * fsize / 72.0, max(0.03, (avail - total_rows) / (len(texts) - 1)))
    if total_rows + gap * (len(texts) - 1) > avail:
        gap = 0.0
    return RowPlan(
        size=round(fsize, 1),
        line_spacing=line_spacing,
        gap=round(gap, 4),
        top_offset=0.0,
        row_heights=tuple(round(h, 4) for h in fheights),
        lines=tuple(flines),
        fits=False,
    )


@dataclass(frozen=True)
class TablePlan:
    """Column widths, row heights and font size for a native table."""

    size: float
    col_widths: tuple[float, ...]
    row_heights: tuple[float, ...]
    fits: bool


def plan_table(
    headers: list[str] | tuple[str, ...],
    rows: list[list[str]] | tuple[tuple[str, ...], ...],
    *,
    width_in: float,
    height_in: float,
    max_pt: float = 15.0,
    min_pt: float = 10.0,
    pad_x: float = 0.12,
    pad_y: float = 0.06,
    line_spacing: float = 1.30,
    min_row_h: float = 0.42,
    header_min_h: float = 0.46,
) -> TablePlan:
    """Fit a table into its box; returns font size, column widths and row heights."""
    ncols = len(headers)
    if ncols == 0:
        return TablePlan(size=round(min_pt, 1), col_widths=(), row_heights=(), fits=True)
    # Column widths proportional to natural content width, with floors/caps.
    weights: list[float] = []
    for c in range(ncols):
        weight = text_em_width(headers[c], bold=True) + 0.8
        for row in rows:
            if c < len(row):
                weight = max(weight, text_em_width(str(row[c])) + 0.6)
        weights.append(max(1.6, min(16.0, weight)))
    total_weight = sum(weights)
    col_widths = [max(1.05, width_in * weight / total_weight) for weight in weights]
    scale = width_in / sum(col_widths)
    if scale < 1.0:
        col_widths = [w * scale for w in col_widths]

    fallback: tuple[float, list[float]] | None = None
    size = float(max_pt)
    while size >= min_pt - 1e-9:
        caps = [max(1.0, (w - 2 * pad_x) * 72.0 / size * FIT_SAFETY) for w in col_widths]
        heights: list[float] = []
        header_lines = 1
        for c in range(ncols):
            count, _ = wrap_em(headers[c], caps[c], bold=True)
            header_lines = max(header_lines, count)
        heights.append(max(header_min_h, header_lines * size * line_spacing / 72.0 + 2 * pad_y))
        body_lines_max = 1
        for row in rows:
            row_lines = 1
            for c in range(ncols):
                text = str(row[c]) if c < len(row) else ""
                count, _ = wrap_em(text, caps[c])
                row_lines = max(row_lines, count)
            body_lines_max = max(body_lines_max, row_lines)
            heights.append(max(min_row_h, row_lines * size * line_spacing / 72.0 + 2 * pad_y))
        fallback = (size, heights)
        total = sum(heights)
        if header_lines <= 2 and body_lines_max <= 3 and total <= height_in + 1e-9:
            return TablePlan(
                size=round(size, 1),
                col_widths=tuple(round(w, 3) for w in col_widths),
                row_heights=tuple(round(h, 3) for h in heights),
                fits=True,
            )
        size -= 0.5
    fsize, fheights = fallback if fallback is not None else (min_pt, [min_row_h] * (len(rows) + 1))
    return TablePlan(
        size=round(fsize, 1),
        col_widths=tuple(round(w, 3) for w in col_widths),
        row_heights=tuple(round(h, 3) for h in fheights),
        fits=False,
    )


# ---------------------------------------------------------------------------
# Value cleaning / formatting
# ---------------------------------------------------------------------------


def safe_number(value: Any) -> float:
    """Coerce a chart value to a finite float; anything else becomes 0.0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    return number if math.isfinite(number) else 0.0


def format_number(value: Any, *, decimals: int = 1) -> str:
    """Human-friendly number text: thousands separators, at most 1 decimal."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return clean_text(value)
    number = float(value)
    if not math.isfinite(number):
        return "—"
    rounded = round(number)
    if abs(number - rounded) < 1e-9:
        return f"{int(rounded):,}"
    text = f"{number:,.{decimals}f}"
    if text in {"-0", "-0.0"}:
        text = "0"
    return text


def clean_text(value: Any) -> str:
    """Turn an arbitrary JSON value into single-line plain text."""
    if value is None:
        return ""
    if isinstance(value, str):
        raw = value
    elif isinstance(value, bool):
        raw = "是" if value else "否"
    elif isinstance(value, (int, float)):
        raw = format_number(value)
    elif isinstance(value, dict):
        for key in ("text", "value", "label", "title", "name"):
            if value.get(key) is not None:
                return clean_text(value[key])
        return ""
    elif isinstance(value, (list, tuple, set)):
        return ""
    else:
        raw = str(value)
    return " ".join(raw.replace("\u3000", " ").split())


def elide(text: str, limit: int) -> tuple[str, bool]:
    """Truncate ``text`` to ``limit`` characters, appending an ellipsis."""
    text = (text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text, False
    if limit == 1:
        return "…", True
    return text[: limit - 1].rstrip() + "…", True


def _where(page: int) -> str:
    """Warning prefix: ``第 n 页：`` for slides, empty for deck-level fields."""
    return f"第 {page} 页：" if page > 0 else ""


def _clip_text(raw: Any, *, page: int, label: str, limit: int, warnings: list[str]) -> str:
    text = clean_text(raw)
    if not text:
        return ""
    short, changed = elide(text, limit)
    if changed:
        warnings.append(f"{_where(page)}{label}过长，已截断为 {limit} 字以内。")
    return short


def _clip_items(
    value: Any,
    *,
    page: int,
    label: str,
    item_limit: int,
    max_items: int,
    warnings: list[str],
) -> list[str]:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        raw_items: list[Any] = [value]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        raw_items = []
    items: list[str] = []
    clipped = 0
    for raw in raw_items:
        text = clean_text(raw)
        if not text:
            continue
        short, changed = elide(text, item_limit)
        clipped += int(changed)
        items.append(short)
    if clipped:
        warnings.append(f"{_where(page)}{label}中有 {clipped} 条内容过长，已截断为 {item_limit} 字以内。")
    if len(items) > max_items:
        warnings.append(f"{_where(page)}{label}超过 {max_items} 条，仅保留前 {max_items} 条。")
        items = items[:max_items]
    return items


# ---------------------------------------------------------------------------
# Slide preparation
# ---------------------------------------------------------------------------


def _blank_slide(index: int, page: int, layout: str) -> dict[str, Any]:
    return {
        "index": index,
        "page": page,
        "layout": layout,
        "title": "",
        "subtitle": "",
        "notes": "",
        "source": "",
        "kicker": "",
        "author": "",
        "date": "",
        "number": "",
        "items": [],
        "bullets": [],
        "left": None,
        "right": None,
        "chart": None,
        "insights": [],
        "table": None,
        "stats": [],
        "quote": "",
        "role": "",
        "contact": "",
    }


def _default_notes(slide: dict[str, Any]) -> str:
    title = slide.get("title") or ""
    layout = slide.get("layout")
    if title:
        return f"本页围绕「{title}」展开，请结合页面内容进行讲解。"
    if layout == "quote":
        return "本页引用了一段观点，可放慢语速并强调核心句。"
    if layout == "closing":
        return "本页用于收尾，向听众致谢并邀请提问。"
    return "本页为过渡页面。"


def _prepare_column(raw: Any, *, page: int, label: str, warnings: list[str]) -> dict[str, Any]:
    col = raw if isinstance(raw, dict) else {}
    heading = _clip_text(col.get("heading"), page=page, label=f"{label}标题", limit=24, warnings=warnings)
    items = _clip_items(
        col.get("items"),
        page=page,
        label=f"{label}要点",
        item_limit=TWO_COL_ITEM_LIMIT,
        max_items=MAX_BULLETS,
        warnings=warnings,
    )
    if not isinstance(raw, dict) or not raw:
        warnings.append(f"第 {page} 页：缺少{label}内容，已使用占位内容。")
    elif not items:
        warnings.append(f"第 {page} 页：{label}缺少要点，已使用占位内容。")
    if not items:
        items = [PLACEHOLDER_COLUMN]
    if not heading:
        heading = "要点"
    return {"heading": heading, "items": items}


def _prepare_chart(raw: Any, *, page: int, warnings: list[str]) -> dict[str, Any]:
    chart = raw if isinstance(raw, dict) else {}
    if not isinstance(raw, dict) or not raw:
        warnings.append(f"第 {page} 页：缺少图表数据，已使用占位图表。")
    ctype = clean_text(chart.get("type")).lower()
    if ctype not in CHART_TYPES:
        if ctype:
            warnings.append(f"第 {page} 页：不支持的图表类型「{ctype}」，已回退为柱状图。")
        else:
            warnings.append(f"第 {page} 页：缺少图表类型，已使用柱状图。")
        ctype = "bar"

    title = _clip_text(chart.get("title"), page=page, label="图表标题", limit=CHART_TITLE_LIMIT, warnings=warnings)
    unit, _ = elide(clean_text(chart.get("unit")), 6)

    categories: list[str] = []
    clipped_cats = 0
    raw_cats = chart.get("categories")
    if isinstance(raw_cats, (list, tuple)):
        for item in raw_cats:
            text = clean_text(item)
            if not text:
                continue
            short, changed = elide(text, CATEGORY_LIMIT)
            clipped_cats += int(changed)
            categories.append(short)
    if clipped_cats:
        warnings.append(f"第 {page} 页：图表分类名过长，已截断 {clipped_cats} 项。")
    if len(categories) > MAX_CHART_CATEGORIES:
        warnings.append(f"第 {page} 页：图表分类超过 {MAX_CHART_CATEGORIES} 个，已截断。")
        categories = categories[:MAX_CHART_CATEGORIES]

    raw_series = chart.get("series")
    series: list[dict[str, Any]] = []
    if isinstance(raw_series, (list, tuple)):
        for s_index, item in enumerate(raw_series):
            if not isinstance(item, dict):
                warnings.append(f"第 {page} 页：图表第 {s_index + 1} 个系列格式无效，已忽略。")
                continue
            name = clean_text(item.get("name")) or f"系列 {s_index + 1}"
            name, changed = elide(name, SERIES_NAME_LIMIT)
            if changed:
                warnings.append(f"第 {page} 页：图表系列名过长，已截断为 {SERIES_NAME_LIMIT} 字以内。")
            raw_values = item.get("values")
            values: list[float] = []
            bad = 0
            if isinstance(raw_values, (list, tuple)):
                for raw_value in raw_values:
                    if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
                        values.append(safe_number(raw_value))
                    else:
                        bad += 1
                        values.append(0.0)
            elif isinstance(raw_values, (int, float)) and not isinstance(raw_values, bool):
                values = [safe_number(raw_values)]
            else:
                bad += 1
            if bad:
                warnings.append(f"第 {page} 页：图表系列「{name}」含 {bad} 个非数值数据点，已按 0 处理。")
            series.append({"name": name, "values": values})
    elif raw_series is not None:
        warnings.append(f"第 {page} 页：图表系列格式无效，已使用占位数据。")

    if len(series) > MAX_CHART_SERIES:
        warnings.append(f"第 {page} 页：图表系列超过 {MAX_CHART_SERIES} 组，已截断。")
        series = series[:MAX_CHART_SERIES]
    if not series:
        warnings.append(f"第 {page} 页：图表缺少有效系列，已使用占位数据。")
        series = [{"name": PLACEHOLDER_CHART_SERIES, "values": []}]

    if not categories:
        longest = max((len(item["values"]) for item in series), default=0)
        count = min(MAX_CHART_CATEGORIES, max(longest, 3))
        categories = [f"类别 {i + 1}" for i in range(count)]
        warnings.append(f"第 {page} 页：图表缺少分类，已使用默认分类。")

    if ctype == "pie" and len(series) > 1:
        warnings.append(f"第 {page} 页：饼图仅展示第一组系列数据，已忽略其余 {len(series) - 1} 组。")
        series = series[:1]

    target = len(categories)
    for item in series:
        values = item["values"]
        if not values:
            item["values"] = [0.0] * target
            warnings.append(f"第 {page} 页：图表系列「{item['name']}」缺少数据点，已补 0。")
        elif len(values) < target:
            item["values"] = values + [0.0] * (target - len(values))
            warnings.append(f"第 {page} 页：图表系列「{item['name']}」数据点不足，已补 0。")
        elif len(values) > target:
            item["values"] = values[:target]
            warnings.append(f"第 {page} 页：图表系列「{item['name']}」数据点多余分类数，已截断。")

    return {"type": ctype, "title": title, "unit": unit, "categories": categories, "series": series}


def _prepare_table(raw: Any, *, page: int, warnings: list[str]) -> dict[str, Any]:
    table = raw if isinstance(raw, dict) else {}
    if not isinstance(raw, dict) or not raw:
        warnings.append(f"第 {page} 页：缺少表格数据，已使用占位表格。")
    headers: list[str] = []
    clipped_headers = 0
    raw_headers = table.get("headers")
    if isinstance(raw_headers, (list, tuple)):
        for item in raw_headers:
            text = clean_text(item)
            if not text:
                continue
            short, changed = elide(text, HEADER_LIMIT)
            clipped_headers += int(changed)
            headers.append(short)
    if clipped_headers:
        warnings.append(f"第 {page} 页：表头文字过长，已截断 {clipped_headers} 项。")
    if len(headers) > MAX_TABLE_HEADERS:
        warnings.append(f"第 {page} 页：表格列数超过 {MAX_TABLE_HEADERS} 列，已截断。")
        headers = headers[:MAX_TABLE_HEADERS]
    if not headers:
        warnings.append(f"第 {page} 页：表格缺少表头，已使用默认表头。")
        headers = ["项目", "内容"]
    elif len(headers) == 1:
        warnings.append(f"第 {page} 页：表格仅 1 列，已补充一列占位表头。")
        headers.append("说明")

    raw_rows = table.get("rows")
    rows: list[list[str]] = []
    clipped_cells = 0
    mismatched_rows = 0
    clipped_row_count = 0
    if isinstance(raw_rows, (list, tuple)):
        for raw_row in raw_rows:
            if not isinstance(raw_row, (list, tuple)):
                warnings.append(f"第 {page} 页：表格存在格式无效的数据行，已忽略。")
                continue
            cells = [clean_text(cell) for cell in raw_row]
            if len(cells) > len(headers):
                mismatched_rows += 1
                cells = cells[: len(headers)]
            elif len(cells) < len(headers):
                mismatched_rows += 1
                cells = cells + [""] * (len(headers) - len(cells))
            short_cells: list[str] = []
            for cell in cells:
                short, changed = elide(cell, CELL_LIMIT)
                clipped_cells += int(changed)
                short_cells.append(short)
            rows.append(short_cells)
    if clipped_cells:
        warnings.append(f"第 {page} 页：表格中有 {clipped_cells} 个单元格文字过长，已截断为 {CELL_LIMIT} 字以内。")
    if mismatched_rows:
        warnings.append(f"第 {page} 页：表格有 {mismatched_rows} 行单元格数与表头不一致，已自动补齐或截断。")
    if len(rows) > MAX_TABLE_ROWS:
        clipped_row_count = len(rows) - MAX_TABLE_ROWS
        rows = rows[:MAX_TABLE_ROWS]
    if clipped_row_count:
        warnings.append(f"第 {page} 页：表格行数超过 {MAX_TABLE_ROWS} 行，已截断 {clipped_row_count} 行。")
    if not rows:
        warnings.append(f"第 {page} 页：表格缺少数据行，已使用占位行。")
        rows = [[PLACEHOLDER_TABLE] + ["—"] * (len(headers) - 1)]
    return {"headers": headers, "rows": rows}


def _prepare_stats(raw: Any, *, page: int, warnings: list[str]) -> list[dict[str, str]]:
    raw_list = list(raw) if isinstance(raw, (list, tuple)) else []
    stats: list[dict[str, str]] = []
    clipped = 0
    for item in raw_list:
        if not isinstance(item, dict):
            warnings.append(f"第 {page} 页：存在格式无效的统计卡片，已忽略。")
            continue
        value = clean_text(item.get("value"))
        label = clean_text(item.get("label"))
        note = clean_text(item.get("note"))
        if not value and not label:
            continue
        if not value:
            value = PLACEHOLDER_STAT_VALUE
        short_value, c1 = elide(value, STAT_VALUE_LIMIT)
        short_label, c2 = elide(label, STAT_LABEL_LIMIT)
        short_note, c3 = elide(note, STAT_NOTE_LIMIT)
        clipped += int(c1) + int(c2) + int(c3)
        stats.append({"value": short_value, "label": short_label, "note": short_note})
    if clipped:
        warnings.append(f"第 {page} 页：统计卡片文字过长，已截断 {clipped} 处。")
    if len(stats) > MAX_STATS:
        warnings.append(f"第 {page} 页：统计卡片超过 {MAX_STATS} 个，已截断。")
        stats = stats[:MAX_STATS]
    if not stats:
        warnings.append(f"第 {page} 页：缺少统计数据，已使用占位卡片。")
        stats = [{"value": PLACEHOLDER_STAT_VALUE, "label": PLACEHOLDER_STAT_LABEL, "note": ""}]
    return stats


def _prepare_slide(raw: Any, index: int, deck_title: str, warnings: list[str]) -> dict[str, Any]:
    page = index + 1
    if not isinstance(raw, dict):
        warnings.append(f"第 {page} 页：页面数据格式无效，已回退为要点页。")
        raw = {}
    slide = _blank_slide(index, page, "bullets")

    raw_layout = clean_text(raw.get("layout"))
    layout = raw_layout
    if layout not in LAYOUTS:
        if layout:
            warnings.append(f"第 {page} 页：未知布局「{layout}」，已回退为要点页。")
        else:
            warnings.append(f"第 {page} 页：缺少布局类型，已回退为要点页。")
        layout = "bullets"
    slide["layout"] = layout

    slide["title"] = _clip_text(raw.get("title"), page=page, label="标题", limit=TITLE_LIMIT, warnings=warnings)
    slide["subtitle"] = _clip_text(
        raw.get("subtitle"), page=page, label="副标题", limit=SUBTITLE_LIMIT, warnings=warnings
    )
    slide["source"], _ = elide(clean_text(raw.get("source")), 64)
    slide["kicker"], _ = elide(clean_text(raw.get("kicker")), 24)
    slide["author"], _ = elide(clean_text(raw.get("author")), 32)
    slide["date"], _ = elide(clean_text(raw.get("date")), 32)
    slide["quote"] = ""
    slide["role"] = ""
    slide["contact"] = ""

    if layout == "cover":
        if not slide["title"]:
            slide["title"] = deck_title

    elif layout == "agenda":
        items = _clip_items(
            raw.get("items"),
            page=page,
            label="议程条目",
            item_limit=AGENDA_ITEM_LIMIT,
            max_items=6,
            warnings=warnings,
        )
        if not items:
            warnings.append(f"第 {page} 页：缺少议程条目，已使用占位内容。")
            items = [PLACEHOLDER_AGENDA]
        slide["items"] = items

    elif layout == "section":
        number = clean_text(raw.get("number"))
        if not number:
            number = f"{page:02d}"
        else:
            number, _ = elide(number, 6)
        slide["number"] = number
        slide["items"] = _clip_items(
            raw.get("items"),
            page=page,
            label="章节要点",
            item_limit=SECTION_ITEM_LIMIT,
            max_items=4,
            warnings=warnings,
        )
        if not slide["title"]:
            slide["title"] = SECTION_TITLE

    elif layout == "bullets":
        raw_bullets = raw.get("bullets")
        if not raw_bullets:
            raw_bullets = raw.get("items")
        if not raw_bullets:
            left = raw.get("left")
            right = raw.get("right")
            merged: list[Any] = []
            if isinstance(left, dict) and isinstance(left.get("items"), (list, tuple)):
                merged.extend(left["items"])
            if isinstance(right, dict) and isinstance(right.get("items"), (list, tuple)):
                merged.extend(right["items"])
            raw_bullets = merged or None
        bullets = _clip_items(
            raw_bullets,
            page=page,
            label="要点",
            item_limit=BULLET_LIMIT,
            max_items=MAX_BULLETS,
            warnings=warnings,
        )
        if not bullets:
            warnings.append(f"第 {page} 页：缺少要点内容，已使用占位文本。")
            bullets = [PLACEHOLDER_BULLET]
        slide["bullets"] = bullets

    elif layout == "two_col":
        slide["left"] = _prepare_column(raw.get("left"), page=page, label="左栏", warnings=warnings)
        slide["right"] = _prepare_column(raw.get("right"), page=page, label="右栏", warnings=warnings)

    elif layout == "chart":
        slide["chart"] = _prepare_chart(raw.get("chart"), page=page, warnings=warnings)
        slide["insights"] = _clip_items(
            raw.get("insights"),
            page=page,
            label="图表洞察",
            item_limit=INSIGHT_LIMIT,
            max_items=3,
            warnings=warnings,
        )

    elif layout == "table":
        slide["table"] = _prepare_table(raw.get("table"), page=page, warnings=warnings)

    elif layout == "stats":
        slide["stats"] = _prepare_stats(raw.get("stats"), page=page, warnings=warnings)

    elif layout == "quote":
        quote = _clip_text(raw.get("quote"), page=page, label="引用内容", limit=QUOTE_LIMIT, warnings=warnings)
        if not quote:
            warnings.append(f"第 {page} 页：缺少引用内容，已使用占位文本。")
            quote = PLACEHOLDER_QUOTE
        slide["quote"] = quote
        slide["author"], _ = elide(clean_text(raw.get("author")), 24)
        slide["role"], _ = elide(clean_text(raw.get("role")), 24)

    elif layout == "closing":
        if not slide["title"]:
            slide["title"] = CLOSING_TITLE
        slide["items"] = _clip_items(
            raw.get("items"),
            page=page,
            label="结束页条目",
            item_limit=CLOSING_ITEM_LIMIT,
            max_items=4,
            warnings=warnings,
        )
        contact = clean_text(raw.get("contact"))
        contact, _ = elide(contact, 40)
        slide["contact"] = contact
        if contact and not slide["items"]:
            slide["items"] = [contact]

    notes = clean_text(raw.get("notes"))
    if notes:
        clipped_notes, changed = elide(notes, MAX_NOTES_CHARS)
        if changed:
            warnings.append(f"第 {page} 页：演讲者备注过长，已截断为 {MAX_NOTES_CHARS} 字以内。")
        slide["notes"] = clipped_notes
    if not slide["notes"]:
        slide["notes"] = _default_notes(slide)
    return slide


def _placeholder_slide(index: int, deck_title: str, warnings: list[str]) -> dict[str, Any]:
    slide = _blank_slide(index, index + 1, "bullets")
    slide["title"] = deck_title
    slide["subtitle"] = ""
    slide["bullets"] = ["当前 deck 未包含任何页面内容，请补充要点后重新生成。"]
    slide["notes"] = "本页为占位页：deck 未包含任何幻灯片内容。"
    warnings.append("deck 中没有可渲染的幻灯片，已生成 1 页占位页。")
    return slide


def prepare_deck(deck: Any) -> dict[str, Any]:
    """Normalise an arbitrary deck object into a render-ready plan.

    Returns ``{"title", "subtitle", "slides", "warnings"}``. Never raises for
    malformed input: missing fields are filled with placeholders and reported
    in ``warnings``.
    """
    warnings: list[str] = []
    raw = deck if isinstance(deck, dict) else {}
    if not isinstance(deck, dict):
        warnings.append("deck 数据格式无效，已按空 deck 处理。")

    title = _clip_text(raw.get("title"), page=0, label="演示文稿标题", limit=60, warnings=warnings)
    if not title:
        title = DEFAULT_DECK_TITLE
        if isinstance(deck, dict) and not clean_text(raw.get("title")):
            warnings.append("演示文稿标题为空，已使用默认标题。")
    subtitle = _clip_text(raw.get("subtitle"), page=0, label="演示文稿副标题", limit=80, warnings=warnings)

    raw_slides = raw.get("slides")
    if not isinstance(raw_slides, (list, tuple)) or len(raw_slides) == 0:
        slides = [_placeholder_slide(0, title, warnings)]
        return {"title": title, "subtitle": subtitle, "slides": slides, "warnings": warnings}

    raw_list = list(raw_slides)
    if len(raw_list) > MAX_SLIDES:
        warnings.append(f"幻灯片数量超过 {MAX_SLIDES} 页，已截断。")
        raw_list = raw_list[:MAX_SLIDES]
    slides = [_prepare_slide(item, index, title, warnings) for index, item in enumerate(raw_list)]
    return {"title": title, "subtitle": subtitle, "slides": slides, "warnings": warnings}


def footer_label(title: str, skill: dict[str, Any] | None = None) -> str:
    """Footer/left label: deck title first, then skill name."""
    label, _ = elide(clean_text(title), FOOTER_LABEL_LIMIT)
    if label:
        return label
    if isinstance(skill, dict):
        name = clean_text(skill.get("name")) or clean_text(skill.get("id"))
        if name:
            return name
    return "MiniWorkBuddy"


def skill_name(skill: dict[str, Any] | None) -> str:
    """Display name for a skill dict (used by the preview toolbar)."""
    if isinstance(skill, dict):
        return clean_text(skill.get("name")) or clean_text(skill.get("id"))
    return ""


def source_text(raw: Any) -> str:
    """Display form of a slide ``source`` note (prefixed with ``来源：`` once)."""
    text = clean_text(raw)
    if not text:
        return ""
    prefixes = ("来源", "数据来源", "资料来源", "注", "资料", "Source", "source", "图表", "数据")
    if text.startswith(prefixes):
        return text
    return f"来源：{text}"
