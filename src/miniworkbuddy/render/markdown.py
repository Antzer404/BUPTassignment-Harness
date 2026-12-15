"""Markdown artifact builders: deck outline and speaker notes.

Both helpers are pure functions (no file I/O): the tool layer decides where to
write ``outline_v{n}.md`` / ``notes_v{n}.md``. Dynamic text is markdown-safe:
``&``, ``<`` and ``>`` are entity-escaped so a deck that ends up embedded in an
HTML markdown viewer cannot inject markup, and table cells escape ``|``.
"""

from __future__ import annotations

from typing import Any

from . import layouts as L

_LAYOUT_LABELS: dict[str, str] = {
    "cover": "封面",
    "agenda": "目录",
    "section": "章节",
    "bullets": "要点",
    "two_col": "对比",
    "chart": "图表",
    "table": "表格",
    "stats": "数据",
    "quote": "引用",
    "closing": "结束",
}

_CHART_LABELS: dict[str, str] = {"bar": "柱状图", "line": "折线图", "pie": "饼图"}


def _md(value: Any) -> str:
    """Markdown-safe text for a non-table position."""
    text = L.clean_text(value)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _cell(value: Any) -> str:
    """Markdown-safe text for a table cell."""
    return _md(value).replace("|", "\\|")


def _layout_label(layout: str) -> str:
    return _LAYOUT_LABELS.get(layout, "内容")


def _bullet_lines(items: list[Any]) -> list[str]:
    return [f"- {_md(item)}" for item in items]


def _outline_slide(slide: dict[str, Any]) -> list[str]:
    """Markdown lines for one slide of the outline."""
    layout = slide.get("layout") or "bullets"
    label = _layout_label(layout)
    page = int(slide.get("page") or 1)
    title = slide.get("title") or label
    lines: list[str] = [f"## {page:02d} · {_md(title)}", ""]
    body: list[str] = []

    if layout == "cover":
        if slide.get("kicker"):
            body.append(f"- 引题：{_md(slide['kicker'])}")
        if slide.get("subtitle"):
            body.append(f"- 副标题：{_md(slide['subtitle'])}")
        if slide.get("author"):
            body.append(f"- 作者：{_md(slide['author'])}")
        if slide.get("date"):
            body.append(f"- 日期：{_md(slide['date'])}")
        if not body:
            body.append("- 封面页")
    elif layout == "agenda":
        items = slide.get("items") or []
        body = [f"{index}. {_md(item)}" for index, item in enumerate(items, 1)]
    elif layout == "section":
        if slide.get("number"):
            body.append(f"- 章节号：{_md(slide['number'])}")
        if slide.get("subtitle"):
            body.append(f"- 副标题：{_md(slide['subtitle'])}")
        items = slide.get("items") or []
        if items:
            body.extend(_bullet_lines(items))
        if not body:
            body.append("- 章节页")
    elif layout == "bullets":
        body = _bullet_lines(slide.get("bullets") or [])
    elif layout == "two_col":
        for key in ("left", "right"):
            col = slide.get(key) if isinstance(slide.get(key), dict) else {}
            heading = col.get("heading") or "要点"
            body.append(f"**{_md(heading)}**")
            body.append("")
            body.extend(_bullet_lines(col.get("items") or []))
            body.append("")
    elif layout == "chart":
        chart = slide.get("chart") if isinstance(slide.get("chart"), dict) else {}
        ctype = chart.get("type") if chart.get("type") in _CHART_LABELS else "bar"
        chart_title = chart.get("title") or "图表"
        unit = chart.get("unit") or ""
        unit_part = f"，单位：{_md(unit)}" if unit else ""
        body.append(f"- 图表：{_md(chart_title)}（{_CHART_LABELS[ctype]}{unit_part}）")
        categories = chart.get("categories") or []
        if categories:
            body.append(f"- 分类：{'、'.join(_md(c) for c in categories)}")
        for series in chart.get("series") or []:
            if not isinstance(series, dict):
                continue
            name = series.get("name") or "系列"
            values = series.get("values") or []
            body.append(f"- 系列「{_md(name)}」：{' / '.join(L.format_number(v) for v in values)}")
        insights = slide.get("insights") or []
        if insights:
            body.extend(["", "**关键洞察**", ""])
            body.extend(_bullet_lines(insights))
    elif layout == "table":
        table = slide.get("table") if isinstance(slide.get("table"), dict) else {}
        headers = [*table.get("headers", [])]
        rows = [row for row in table.get("rows", []) if isinstance(row, (list, tuple))]
        if headers:
            body.append("| " + " | ".join(_cell(h) for h in headers) + " |")
            body.append("| " + " | ".join("---" for _ in headers) + " |")
            for row in rows:
                cells = (list(row) + [""] * len(headers))[: len(headers)]
                body.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    elif layout == "stats":
        for stat in slide.get("stats") or []:
            if not isinstance(stat, dict):
                continue
            value = L.clean_text(stat.get("value")) or "—"
            stat_label = L.clean_text(stat.get("label"))
            note = L.clean_text(stat.get("note"))
            note_part = f"（{_md(note)}）" if note else ""
            body.append(f"- **{_md(value)}** {_md(stat_label)}{note_part}".rstrip())
    elif layout == "quote":
        quote = _md(slide.get("quote") or L.PLACEHOLDER_QUOTE)
        body.append(f"> {quote}")
        author = L.clean_text(slide.get("author"))
        role = L.clean_text(slide.get("role"))
        if author or role:
            by = author
            if role:
                by = f"{by}（{role}）" if by else role
            body.extend([">", f"> —— {_md(by)}"])
    elif layout == "closing":
        if slide.get("subtitle"):
            body.append(f"- 副标题：{_md(slide['subtitle'])}")
        items = slide.get("items") or []
        if items:
            body.extend(_bullet_lines(items))
        contact = L.clean_text(slide.get("contact"))
        if contact and contact not in items:
            body.append(f"- 联系方式：{_md(contact)}")
        if not body:
            body.append("- 结束页")

    lines.extend(body)
    source = L.source_text(slide.get("source"))
    if source:
        lines.append("")
        lines.append(f"- {_md(source)}")
    lines.append("")
    return lines


def build_outline_md(deck: dict, theme: dict) -> str:
    """Build a Markdown outline of ``deck`` (pure function, no file I/O).

    ``theme`` is accepted for interface symmetry with the renderers; the
    outline itself is plain Markdown and does not depend on colours or fonts.
    """
    del theme
    plan = L.prepare_deck(deck)
    title = plan["title"] or L.DEFAULT_DECK_TITLE
    lines: list[str] = [f"# {_md(title)}", ""]
    if plan["subtitle"]:
        lines.extend([f"> {_md(plan['subtitle'])}", ""])
    lines.extend([f"共 {len(plan['slides'])} 页。", ""])
    for slide in plan["slides"]:
        lines.extend(_outline_slide(slide))
    return "\n".join(lines).rstrip() + "\n"


def build_notes_md(deck: dict, theme: dict) -> str:
    """Build a Markdown speaker-notes document for ``deck`` (pure, no I/O).

    Slides without an explicit ``notes`` field get the same short generated
    note that is written into the PPTX notes pane.
    """
    del theme
    plan = L.prepare_deck(deck)
    title = plan["title"] or L.DEFAULT_DECK_TITLE
    slides = plan["slides"]
    lines: list[str] = [f"# {_md(title)} · 演讲备注", ""]
    if plan["subtitle"]:
        lines.extend([f"> {_md(plan['subtitle'])}", ""])
    lines.extend(
        [
            f"共 {len(slides)} 页；以下备注与 PPTX 每页备注栏一致，可逐页对照讲解。",
            "",
        ]
    )
    for slide in slides:
        page = int(slide.get("page") or 1)
        layout = slide.get("layout") or "bullets"
        label = _layout_label(layout)
        heading = slide.get("title") or label
        notes = L.clean_text(slide.get("notes"))
        if not notes:
            notes = f"本页为{label}页，可结合画面内容展开讲解。"
        lines.extend(["---", "", f"## 第 {page} 页 · {_md(heading)}", "", _md(notes), ""])
    return "\n".join(lines).rstrip() + "\n"
