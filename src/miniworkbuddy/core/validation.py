"""Static deck validation + PPTX / preview re-read checks + repair text builder.

Validation never raises for bad *content*: it returns structured issues so the
executor can decide whether to trigger an automatic repair round.  Only truly
broken artifacts (missing/corrupt files) count as errors that must be fixed.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from ..schema import (
    CHART_TYPES,
    LAYOUTS,
    MAX_BULLET_CHARS,
    MAX_BULLETS,
    MAX_CHART_CATEGORIES,
    MAX_CHART_SERIES,
    MAX_NOTES_CHARS,
    MAX_SLIDES,
    MAX_STAT_VALUE_CHARS,
    MAX_STATS,
    MAX_SUBTITLE_CHARS,
    MAX_TABLE_CELL_CHARS,
    MAX_TABLE_HEADERS,
    MAX_TABLE_ROWS,
    MAX_TITLE_CHARS,
    MIN_SLIDES,
)

PLACEHOLDER_RE = re.compile(r"(待补充|待填写|此处填写|占位|XXX|TODO|TBD|lorem ipsum)", re.IGNORECASE)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _page_label(index: int, slide: Any) -> str:
    sid = _text(slide.get("id")) if isinstance(slide, dict) else ""
    return f"第 {index + 1} 页" + (f"（{sid}）" if sid else "")


def validate_deck(deck: Any) -> dict[str, Any]:
    """Validate the structured deck content.  Returns ``{ok, errors, warnings, issues}``."""
    issues: list[dict[str, Any]] = []

    def err(slide: str, code: str, message: str) -> None:
        issues.append({"level": "error", "slide": slide, "code": code, "message": message})

    def warn(slide: str, code: str, message: str) -> None:
        issues.append({"level": "warning", "slide": slide, "code": code, "message": message})

    if not isinstance(deck, dict):
        err("deck", "deck_not_object", "幻灯片数据不是 JSON 对象")
        return _report(issues)

    deck_title = _text(deck.get("title"))
    if not deck_title:
        warn("deck", "missing_deck_title", "演示文稿缺少总标题 title")

    slides = deck.get("slides")
    if not isinstance(slides, list) or not slides:
        err("deck", "empty_slides", "幻灯片列表 slides 为空或不是数组")
        return _report(issues)

    n = len(slides)
    if n < MIN_SLIDES:
        err("deck", "too_few_slides", f"幻灯片页数过少（{n} 页，至少 {MIN_SLIDES} 页）")
    if n > MAX_SLIDES:
        err("deck", "too_many_slides", f"幻灯片页数过多（{n} 页，最多 {MAX_SLIDES} 页）")

    layouts_seen: list[str] = []
    titles_seen: dict[str, int] = {}
    for i, slide in enumerate(slides):
        label = _page_label(i, slide)
        if not isinstance(slide, dict):
            err(label, "slide_not_object", "页面不是 JSON 对象")
            continue
        layout = _text(slide.get("layout"))
        layouts_seen.append(layout)
        title = _text(slide.get("title"))
        subtitle = _text(slide.get("subtitle"))
        notes = _text(slide.get("notes"))

        if layout not in LAYOUTS:
            err(label, "unknown_layout", f"未知版式 layout={layout!r}（可选：{'、'.join(LAYOUTS)}）")
            continue
        if layout != "quote" and not title:
            err(label, "missing_title", f"{layout} 版式缺少标题 title")
        if title and len(title) > MAX_TITLE_CHARS:
            err(label, "title_too_long", f"标题过长（{len(title)} 字 > {MAX_TITLE_CHARS}）：{title[:20]}…")
        if subtitle and len(subtitle) > MAX_SUBTITLE_CHARS:
            warn(label, "subtitle_too_long", f"副标题过长（{len(subtitle)} 字 > {MAX_SUBTITLE_CHARS}）")
        if notes and len(notes) > MAX_NOTES_CHARS:
            warn(label, "notes_too_long", f"演讲者备注过长（{len(notes)} 字 > {MAX_NOTES_CHARS}）")
        if not notes and layout not in ("cover", "closing", "quote"):
            warn(label, "missing_notes", "缺少演讲者备注 notes")
        if title:
            if title in titles_seen:
                warn(label, "duplicate_title", f"标题与第 {titles_seen[title]} 页重复：{title}")
            else:
                titles_seen[title] = i + 1

        # placeholder scan over all textual content
        blob_parts: list[str] = [title, subtitle, notes]
        for key in ("bullets", "items", "insights"):
            val = slide.get(key)
            if isinstance(val, list):
                blob_parts.extend(_text(v) for v in val)
        if layout == "table":
            blob_parts.extend(_text(c) for row in (slide.get("rows") or []) if isinstance(row, list) for c in row)
        if layout == "chart":
            chart = slide.get("chart")
            if isinstance(chart, dict):
                blob_parts.append(_text(chart.get("title")))
                blob_parts.extend(_text(c) for c in (chart.get("categories") or []) if not isinstance(c, dict))
                for s in chart.get("series") or []:
                    if isinstance(s, dict):
                        blob_parts.append(_text(s.get("name")))
        blob = " ".join(p for p in blob_parts if p)
        if PLACEHOLDER_RE.search(blob):
            warn(label, "placeholder_text", "内容包含占位符/待补充字样，请替换为真实内容")

        # ---- layout-specific rules ----------------------------------------
        if layout == "agenda":
            items = slide.get("items")
            if not isinstance(items, list) or not items:
                err(label, "agenda_items_missing", "agenda 版式缺少 items 列表")
            else:
                if not (2 <= len(items) <= 6):
                    err(label, "agenda_items_count", f"agenda items 需 2–6 条（当前 {len(items)} 条）")
                for k, it in enumerate(items):
                    if not _text(it):
                        err(label, "agenda_item_empty", f"agenda 第 {k + 1} 条为空")
                    elif len(_text(it)) > MAX_BULLET_CHARS:
                        warn(label, "agenda_item_long", f"agenda 第 {k + 1} 条过长（{len(_text(it))} 字）")
        elif layout == "bullets":
            bullets = slide.get("bullets")
            if not isinstance(bullets, list) or not bullets:
                err(label, "bullets_missing", "bullets 版式缺少 bullets 列表")
            else:
                if len(bullets) > MAX_BULLETS:
                    err(label, "bullets_count", f"bullets 过多（{len(bullets)} 条 > {MAX_BULLETS}）")
                for k, b in enumerate(bullets):
                    text = _text(b)
                    if not text:
                        err(label, "bullet_empty", f"第 {k + 1} 条要点为空")
                    elif len(text) > MAX_BULLET_CHARS:
                        warn(label, "bullet_too_long", f"第 {k + 1} 条要点过长（{len(text)} 字 > {MAX_BULLET_CHARS}）")
        elif layout == "two_col":
            for side in ("left", "right"):
                col = slide.get(side)
                if not isinstance(col, dict):
                    err(label, f"two_col_{side}_missing", f"two_col 版式缺少 {side} 栏对象")
                    continue
                heading = _text(col.get("heading"))
                if not heading:
                    warn(label, f"two_col_{side}_heading", f"{side} 栏缺少小标题 heading")
                items = col.get("items")
                if not isinstance(items, list) or not items:
                    err(label, f"two_col_{side}_items", f"{side} 栏缺少 items 列表")
                else:
                    if len(items) > 5:
                        err(label, f"two_col_{side}_count", f"{side} 栏要点过多（{len(items)} 条 > 5）")
                    for k, it in enumerate(items):
                        if not _text(it):
                            err(label, f"two_col_{side}_empty", f"{side} 栏第 {k + 1} 条为空")
        elif layout == "chart":
            chart = slide.get("chart")
            if not isinstance(chart, dict):
                err(label, "chart_missing", "chart 版式缺少 chart 对象")
            else:
                ctype = _text(chart.get("type"))
                if ctype not in CHART_TYPES:
                    err(label, "chart_type", f"chart.type={ctype!r} 非法（可选 bar/line/pie）")
                cats = chart.get("categories")
                if not isinstance(cats, list) or not cats:
                    err(label, "chart_categories", "chart.categories 必须是非空数组")
                    cats = []
                elif len(cats) > MAX_CHART_CATEGORIES:
                    err(label, "chart_categories_count", f"chart.categories 过多（{len(cats)} 个 > {MAX_CHART_CATEGORIES}）")
                series = chart.get("series")
                if not isinstance(series, list) or not series:
                    err(label, "chart_series", "chart.series 必须是非空数组")
                    series = []
                elif len(series) > MAX_CHART_SERIES:
                    err(label, "chart_series_count", f"chart.series 过多（{len(series)} 组 > {MAX_CHART_SERIES}）")
                if ctype == "pie" and len(series) > 1:
                    err(label, "chart_pie_series", f"pie 图只能有 1 组 series（当前 {len(series)} 组）")
                for k, s in enumerate(series):
                    if not isinstance(s, dict):
                        err(label, "chart_series_item", f"第 {k + 1} 组 series 不是对象")
                        continue
                    if not _text(s.get("name")):
                        warn(label, "chart_series_name", f"第 {k + 1} 组 series 缺少 name")
                    values = s.get("values")
                    if not isinstance(values, list):
                        err(label, "chart_values", f"第 {k + 1} 组 series 的 values 不是数组")
                        continue
                    if cats and len(values) != len(cats):
                        err(label, "chart_values_len", f"第 {k + 1} 组 values 数量（{len(values)}）与 categories（{len(cats)}）不一致")
                    bad = [v for v in values if not _is_num(v)]
                    if bad:
                        err(label, "chart_values_type", f"第 {k + 1} 组 values 含非数字/非有限值：{bad[:3]}")
                insights = slide.get("insights")
                if insights is not None:
                    if not isinstance(insights, list) or len(insights) > 3:
                        err(label, "chart_insights", "chart.insights 必须是最多 3 条的数组")
        elif layout == "table":
            headers = slide.get("headers")
            rows = slide.get("rows")
            if not isinstance(headers, list) or not headers:
                err(label, "table_headers", "table 版式缺少 headers 数组")
                headers = []
            elif not (2 <= len(headers) <= MAX_TABLE_HEADERS):
                err(label, "table_headers_count", f"table.headers 需 2–{MAX_TABLE_HEADERS} 列（当前 {len(headers)} 列）")
            if not isinstance(rows, list) or not rows:
                err(label, "table_rows", "table 版式缺少 rows 数组")
            else:
                if len(rows) > MAX_TABLE_ROWS:
                    err(label, "table_rows_count", f"table.rows 过多（{len(rows)} 行 > {MAX_TABLE_ROWS}）")
                if headers:
                    for r, row in enumerate(rows):
                        if not isinstance(row, list):
                            err(label, "table_row_shape", f"第 {r + 1} 行不是数组")
                            continue
                        if len(row) != len(headers):
                            err(label, "table_row_len", f"第 {r + 1} 行单元格数（{len(row)}）与表头（{len(headers)}）不一致")
                        for c, cell in enumerate(row):
                            text = _text(cell)
                            if not text:
                                err(label, "table_cell_empty", f"第 {r + 1} 行第 {c + 1} 列为空")
                            elif len(text) > MAX_TABLE_CELL_CHARS:
                                warn(label, "table_cell_long", f"第 {r + 1} 行第 {c + 1} 列过长（{len(text)} 字 > {MAX_TABLE_CELL_CHARS}）")
        elif layout == "stats":
            stats = slide.get("stats")
            if not isinstance(stats, list) or not stats:
                err(label, "stats_missing", "stats 版式缺少 stats 数组")
            else:
                if not (2 <= len(stats) <= MAX_STATS):
                    err(label, "stats_count", f"stats 需 2–{MAX_STATS} 个（当前 {len(stats)} 个）")
                for k, st in enumerate(stats):
                    if not isinstance(st, dict):
                        err(label, "stats_item", f"第 {k + 1} 个 stats 项不是对象")
                        continue
                    if not _text(st.get("value")):
                        err(label, "stats_value", f"第 {k + 1} 个 stats 项缺少 value")
                    elif len(_text(st.get("value"))) > MAX_STAT_VALUE_CHARS:
                        warn(label, "stats_value_long", f"第 {k + 1} 个 stats 项的 value 过长")
                    if not _text(st.get("label")):
                        err(label, "stats_label", f"第 {k + 1} 个 stats 项缺少 label")
        elif layout == "quote":
            if not _text(slide.get("quote")):
                err(label, "quote_missing", "quote 版式缺少 quote 文本")

    if "cover" not in layouts_seen:
        warn("deck", "missing_cover", "缺少封面页（cover）")
    if "closing" not in layouts_seen:
        warn("deck", "missing_closing", "缺少结束页（closing）")
    if n >= 5 and "agenda" not in layouts_seen:
        warn("deck", "missing_agenda", "页数 ≥ 5 但缺少目录页（agenda）")
    if not any(layout in ("chart", "table", "stats") for layout in layouts_seen):
        warn("deck", "no_data_slide", "没有图表/表格/数据亮点页，数据呈现可能不足")

    return _report(issues)


def _report(issues: list[dict[str, Any]]) -> dict[str, Any]:
    errors = sum(1 for i in issues if i["level"] == "error")
    warnings = sum(1 for i in issues if i["level"] == "warning")
    return {"ok": errors == 0, "errors": errors, "warnings": warnings, "issues": issues}


# ---------------------------------------------------------------------------
# Artifact re-read checks
# ---------------------------------------------------------------------------
def validate_pptx(path: str | Path, *, expected_slides: int | None = None) -> list[dict[str, Any]]:
    """Re-open the rendered PPTX and check it is structurally usable."""
    issues: list[dict[str, Any]] = []
    p = Path(path)
    if not p.is_file():
        return [{"level": "error", "slide": "pptx", "code": "pptx_missing", "message": f"PPTX 文件不存在：{p.name}"}]
    try:
        from pptx import Presentation  # local import: keeps validator import light

        prs = Presentation(str(p))
    except Exception as exc:  # pragma: no cover - corrupt output is rare
        return [{"level": "error", "slide": "pptx", "code": "pptx_corrupt", "message": f"PPTX 无法打开：{exc}"}]
    slides = list(prs.slides)
    if not slides:
        issues.append({"level": "error", "slide": "pptx", "code": "pptx_empty", "message": "PPTX 中没有幻灯片"})
        return issues
    if expected_slides is not None and len(slides) != expected_slides:
        issues.append(
            {
                "level": "error",
                "slide": "pptx",
                "code": "pptx_page_mismatch",
                "message": f"PPTX 页数（{len(slides)}）与幻灯片数据（{expected_slides}）不一致",
            }
        )
    for i, slide in enumerate(slides, 1):
        shapes = list(slide.shapes)
        if not shapes:
            issues.append({"level": "error", "slide": f"第 {i} 页", "code": "pptx_slide_empty", "message": f"PPTX 第 {i} 页没有任何内容元素"})
            continue
        readable = False
        for shape in shapes:
            try:
                if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                    readable = True
                    break
                if getattr(shape, "has_chart", False) or getattr(shape, "has_table", False):
                    readable = True
                    break
            except Exception:  # pragma: no cover
                continue
        if not readable:
            issues.append({"level": "error", "slide": f"第 {i} 页", "code": "pptx_slide_blank", "message": f"PPTX 第 {i} 页没有可读的文字/图表/表格内容"})
    try:
        ratio = float(prs.slide_width) / float(prs.slide_height)
        if abs(ratio - 16 / 9) > 0.02:
            issues.append({"level": "warning", "slide": "pptx", "code": "pptx_aspect", "message": f"PPTX 画幅比例不是 16:9（当前 {ratio:.2f}）"})
    except Exception:  # pragma: no cover
        pass
    return issues


def validate_preview(path: str | Path, *, expected_slides: int | None = None) -> list[dict[str, Any]]:
    """Light structural check of the generated HTML preview."""
    issues: list[dict[str, Any]] = []
    p = Path(path)
    if not p.is_file():
        return [{"level": "error", "slide": "preview", "code": "preview_missing", "message": f"网页预览文件不存在：{p.name}"}]
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:  # pragma: no cover
        return [{"level": "error", "slide": "preview", "code": "preview_unreadable", "message": f"网页预览无法读取：{exc}"}]
    if len(text) < 200 or "<html" not in text.lower():
        issues.append({"level": "error", "slide": "preview", "code": "preview_invalid", "message": "网页预览内容异常（不是完整的 HTML 文档）"})
    if expected_slides is not None:
        count = len(re.findall(r'data-slide["\s=]', text)) or len(re.findall(r'class="[^"]*\bslide\b', text))
        if count and count != expected_slides:
            issues.append(
                {
                    "level": "warning",
                    "slide": "preview",
                    "code": "preview_page_mismatch",
                    "message": f"网页预览页数（{count}）与幻灯片数据（{expected_slides}）不一致",
                }
            )
    return issues


# ---------------------------------------------------------------------------
# Repair instruction builder
# ---------------------------------------------------------------------------
def _issue_line(issue: dict[str, Any], with_level: bool = False) -> str:
    slide = _text(issue.get("slide")) or "整体"
    msg = _text(issue.get("message"))
    if with_level:
        sev = {"high": "严重", "medium": "一般", "low": "轻微"}.get(_text(issue.get("severity")), "一般")
        suggestion = _text(issue.get("suggestion"))
        base = f"{slide}（{sev}）：{msg}"
        return f"{base}；建议：{suggestion}" if suggestion else base
    return f"{slide}：{msg}"


def build_repair_instruction(
    *,
    validation_issues: list[dict[str, Any]] | None = None,
    review_issues: list[dict[str, Any]] | None = None,
) -> str:
    """Turn validation errors / review findings into a concrete repair brief."""
    lines: list[str] = []
    errors = [i for i in (validation_issues or []) if i.get("level") == "error"]
    if errors:
        lines.append("【校验错误（必须逐条修复）】")
        lines.extend(f"{k}. {_issue_line(i)}" for k, i in enumerate(errors[:12], 1))
    review = [i for i in (review_issues or []) if _text(i.get("severity")) in ("high", "medium")]
    if review:
        lines.append("【审校意见（逐条落实）】")
        lines.extend(f"{k}. {_issue_line(i, with_level=True)}" for k, i in enumerate(review[:8], 1))
    if not lines:
        return ""
    lines.append("请修复以上问题后输出完整的新 deck JSON：页面顺序与未涉及的页面保持不变，只改需要修复的地方。")
    return "\n".join(lines)


def validation_errors(report: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not report:
        return []
    return [i for i in report.get("issues") or [] if i.get("level") == "error"]


def review_findings(review: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not review:
        return []
    return [i for i in review.get("issues") or [] if _text(i.get("severity")) in ("high", "medium")]
