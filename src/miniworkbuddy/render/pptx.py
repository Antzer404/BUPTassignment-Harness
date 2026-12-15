"""PPTX renderer: a normalised deck plan -> themed 16:9 presentation.

Every slide is drawn from scratch on the blank layout: background fill, native
shapes for the theme motif, real text boxes styled through
:func:`miniworkbuddy.render.theme.style_run`, native charts, native tables and
speaker notes.  No external images or fonts are embedded.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Inches, Pt

from . import layouts as L
from .errors import RenderError
from .theme import mix, normalize_theme, style_run, to_rgb

_RADIUS_IN: dict[str, float] = {"none": 0.0, "sm": 0.08, "md": 0.15, "lg": 0.25}

_NUMERIC_RE = re.compile(r"^[+\-]?[¥$€£]?\d[\d,]*(?:\.\d+)?\s*(?:%|万|亿|元|辆|台|人|个|次|家|项|分|天)?$")

_PIE_SERIES_NOTE = "关键洞察"


@dataclass
class _Ctx:
    theme: dict[str, Any]
    total: int
    label: str
    warnings: list[str]

    def warn(self, page: int, message: str) -> None:
        self.warnings.append(f"第 {page} 页：{message}")


# ---------------------------------------------------------------------------
# Low-level shape / text helpers
# ---------------------------------------------------------------------------


def _round_adj(radius_in: float, w: float, h: float) -> float:
    return max(0.0, min(0.5, radius_in / max(min(w, h), 0.01)))


def _add_shape(
    slide: Any,
    kind: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: str | None = None,
    alpha: float | None = None,
    line: str | None = None,
    line_width: float = 1.0,
    adj: float | None = None,
) -> Any:
    """Add an autoshape with explicit fill/outline and no theme style effects."""
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(max(w, 0.01)), Inches(max(h, 0.01)))
    style = shape._element.find(qn("p:style"))
    if style is not None:
        shape._element.remove(style)
    shape.shadow.inherit = False
    if fill is None:
        shape.fill.background()
    else:
        shape.fill.solid()
        shape.fill.fore_color.rgb = to_rgb(fill)
        if alpha is not None and alpha < 0.999:
            sp_pr = shape._element.find(qn("p:spPr"))
            srgb = sp_pr.find(qn("a:solidFill")).find(qn("a:srgbClr"))
            alpha_el = parse_xml(f'<a:alpha {nsdecls("a")} val="{int(round(max(0.0, min(1.0, alpha)) * 100000))}"/>')
            srgb.append(alpha_el)
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = to_rgb(line)
        shape.line.width = Pt(max(line_width, 0.25))
    if adj is not None and kind == MSO_SHAPE.ROUNDED_RECTANGLE:
        shape.adjustments[0] = max(0.0, min(0.5, adj))
    return shape


def _rounded(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: str | None = None,
    alpha: float | None = None,
    line: str | None = None,
    line_width: float = 1.0,
    radius_in: float = 0.0,
) -> Any:
    if radius_in > 0.01:
        return _add_shape(
            slide,
            MSO_SHAPE.ROUNDED_RECTANGLE,
            x,
            y,
            w,
            h,
            fill=fill,
            alpha=alpha,
            line=line,
            line_width=line_width,
            adj=_round_adj(radius_in, w, h),
        )
    return _add_shape(slide, MSO_SHAPE.RECTANGLE, x, y, w, h, fill=fill, alpha=alpha, line=line, line_width=line_width)


def _textbox(slide: Any, x: float, y: float, w: float, h: float, *, anchor: Any = MSO_ANCHOR.TOP) -> tuple[Any, Any]:
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(max(w, 0.05)), Inches(max(h, 0.05)))
    tf = box.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = anchor
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    return box, tf


def _write_paragraph(
    tf: Any,
    text: str,
    *,
    font: str,
    size_pt: float,
    color: str,
    bold: bool = False,
    italic: bool = False,
    align: Any = PP_ALIGN.LEFT,
    line_spacing: float | None = None,
    paragraph: Any | None = None,
    balanced: bool = False,
    width_in: float | None = None,
) -> Any:
    p = paragraph if paragraph is not None else tf.paragraphs[0]
    p.alignment = align
    if line_spacing is not None:
        p.line_spacing = Pt(round(line_spacing * size_pt, 2))
    p.space_before = Pt(0)
    p.space_after = Pt(0)
    pieces = [text]
    if balanced and width_in is not None and len(text) > 8:
        lines = L.balanced_lines(text, size_pt=size_pt, width_in=width_in, bold=bold)
        if len(lines) > 1:
            pieces = lines
    for index, piece in enumerate(pieces):
        if index:
            p.add_line_break()
        run = p.add_run()
        run.text = piece
        style_run(run, font_name=font, size_pt=size_pt, bold=bold, color=color, italic=italic)
    return p


def _shape_text(
    shape: Any,
    text: str,
    *,
    font: str,
    size_pt: float,
    color: str,
    bold: bool = True,
    align: Any = PP_ALIGN.CENTER,
) -> None:
    tf = shape.text_frame
    tf.word_wrap = False
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.03)
    tf.margin_right = Inches(0.03)
    tf.margin_top = 0
    tf.margin_bottom = 0
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    style_run(run, font_name=font, size_pt=size_pt, bold=bold, color=color)


def _set_bg(slide: Any, color: str) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = to_rgb(color)


# ---------------------------------------------------------------------------
# Motif decorations (fully native shapes)
# ---------------------------------------------------------------------------


def _draw_art(slide: Any, theme: dict[str, Any], cx: float, cy: float, span: float) -> None:
    """Large cover/section/closing ornament centred on ``(cx, cy)``."""
    colors = theme["colors"]
    motif = theme["motif"]
    primary = colors["primary"]
    accent = colors["accent"]
    bg = colors["cover_bg"]
    ink = colors["cover_ink"]
    left = cx - span / 2.0
    top = cy - span / 2.0
    bottom = cy + span / 2.0

    if motif == "corner_bars":
        bar_w = span * 0.16
        gap = span * 0.10
        total = 4 * bar_w + 3 * gap
        x0 = cx - total / 2.0
        heights = [0.40, 0.63, 0.84, 1.0]
        palette = [mix(primary, bg, 0.55), primary, mix(primary, accent, 0.55), accent]
        alphas = [0.95, 0.95, 0.95, 0.90]
        for i, (factor, color, alpha) in enumerate(zip(heights, palette, alphas, strict=False)):
            bar_h = span * factor
            _rounded(slide, x0 + i * (bar_w + gap), bottom - bar_h, bar_w, bar_h, fill=color, alpha=alpha, radius_in=bar_w / 2.0)

    elif motif == "dot_grid":
        n = 6
        d = span * 0.05
        gap = (span - n * d) / (n - 1)
        for row in range(n):
            for col in range(n):
                is_accent = row == col
                _add_shape(
                    slide,
                    MSO_SHAPE.OVAL,
                    left + col * (d + gap),
                    top + row * (d + gap),
                    d,
                    d,
                    fill=accent if is_accent else primary,
                    alpha=0.95 if is_accent else 0.72,
                )

    elif motif == "ring":
        rings = [(0.50, mix(primary, bg, 0.45), 2.25), (0.37, primary, 2.5), (0.24, accent, 2.75)]
        for factor, color, width in rings:
            r = span * factor
            _add_shape(slide, MSO_SHAPE.OVAL, cx - r, cy - r, 2 * r, 2 * r, fill=None, line=color, line_width=width)
        center = span * 0.14
        _add_shape(slide, MSO_SHAPE.OVAL, cx - center / 2.0, cy - center / 2.0, center, center, fill=accent, alpha=0.95)
        orbit_r = span * 0.37
        orbit_d = span * 0.085
        ox = cx + orbit_r * math.cos(math.radians(140.0)) - orbit_d / 2.0
        oy = cy + orbit_r * math.sin(math.radians(140.0)) - orbit_d / 2.0
        _add_shape(slide, MSO_SHAPE.OVAL, ox, oy, orbit_d, orbit_d, fill=mix(accent, ink, 0.25), alpha=0.95)

    elif motif == "line_grid":
        n = 5
        step = span / (n - 1)
        grid_color = mix(bg, ink, 0.20)
        for i in range(n):
            _add_shape(slide, MSO_SHAPE.RECTANGLE, left + i * step - 0.006, top, 0.012, span, fill=grid_color, alpha=0.9)
            _add_shape(slide, MSO_SHAPE.RECTANGLE, left, top + i * step - 0.006, span, 0.012, fill=grid_color, alpha=0.9)
        _rounded(slide, cx + span * 0.02, cy - span * 0.26, span * 0.42, span * 0.42, fill=accent, alpha=0.95, radius_in=0.08)
        d = span * 0.30
        _add_shape(slide, MSO_SHAPE.OVAL, cx - span * 0.50, cy + span * 0.10, d, d, fill=primary, alpha=0.90)
        dd = span * 0.10
        _add_shape(slide, MSO_SHAPE.OVAL, cx + span * 0.36 - dd / 2.0, cy + span * 0.30 - dd / 2.0, dd, dd, fill=ink, alpha=0.85)

    elif motif == "blob":
        blobs = [
            (cx - span * 0.10, cy - span * 0.05, span * 0.82, primary, 0.80),
            (cx + span * 0.12, cy + span * 0.22, span * 0.52, accent, 0.70),
            (cx - span * 0.34, cy + span * 0.30, span * 0.30, mix(primary, ink, 0.5), 0.60),
        ]
        for bx, by, d, color, alpha in blobs:
            _add_shape(slide, MSO_SHAPE.OVAL, bx - d / 2.0, by - d / 2.0, d, d, fill=color, alpha=alpha)
        dot = span * 0.10
        _add_shape(
            slide,
            MSO_SHAPE.OVAL,
            cx + span * 0.34 - dot / 2.0,
            cy - span * 0.36 - dot / 2.0,
            dot,
            dot,
            fill=accent,
            alpha=0.95,
        )


def _draw_content_motif(slide: Any, theme: dict[str, Any]) -> None:
    """Small top-right ornament for content pages."""
    colors = theme["colors"]
    motif = theme["motif"]
    primary = colors["primary"]
    accent = colors["accent"]
    bg = colors["bg"]
    right = L.CONTENT_RIGHT
    top = 0.36

    if motif == "corner_bars":
        bar_w = 0.14
        gap = 0.09
        heights = [0.38, 0.60, 0.82]
        palette = [mix(primary, bg, 0.55), primary, accent]
        x0 = right - (3 * bar_w + 2 * gap)
        bottom = top + 0.82
        for i, (bar_h, color) in enumerate(zip(heights, palette, strict=False)):
            _rounded(slide, x0 + i * (bar_w + gap), bottom - bar_h, bar_w, bar_h, fill=color, radius_in=bar_w / 2.0)

    elif motif == "dot_grid":
        n = 4
        d = 0.085
        gap = 0.185
        total = n * d + (n - 1) * gap
        x0 = right - total
        y0 = top + 0.04
        for row in range(n):
            for col in range(n):
                is_accent = (row + col) % 4 == 0
                _add_shape(
                    slide,
                    MSO_SHAPE.OVAL,
                    x0 + col * (d + gap),
                    y0 + row * (d + gap),
                    d,
                    d,
                    fill=accent if is_accent else primary,
                    alpha=0.95 if is_accent else 0.55,
                )

    elif motif == "ring":
        rcx = right - 0.52
        rcy = top + 0.52
        rings = [(0.48, mix(bg, primary, 0.35), 1.25), (0.33, primary, 1.5), (0.18, accent, 1.75)]
        for radius, color, width in rings:
            _add_shape(slide, MSO_SHAPE.OVAL, rcx - radius, rcy - radius, 2 * radius, 2 * radius, fill=None, line=color, line_width=width)
        _add_shape(slide, MSO_SHAPE.OVAL, rcx - 0.05, rcy - 0.05, 0.10, 0.10, fill=accent)

    elif motif == "line_grid":
        span = 0.96
        x0 = right - span
        y0 = top
        n = 4
        step = span / (n - 1)
        grid_color = mix(bg, primary, 0.45)
        for i in range(n):
            _add_shape(slide, MSO_SHAPE.RECTANGLE, x0 + i * step - 0.005, y0, 0.010, span, fill=grid_color, alpha=0.8)
            _add_shape(slide, MSO_SHAPE.RECTANGLE, x0, y0 + i * step - 0.005, span, 0.010, fill=grid_color, alpha=0.8)
        _rounded(slide, right - 0.42, top + 0.52, 0.26, 0.26, fill=accent, alpha=0.95, radius_in=0.05)
        _add_shape(slide, MSO_SHAPE.OVAL, right - 0.72, top + 0.18, 0.14, 0.14, fill=primary, alpha=0.85)

    elif motif == "blob":
        _add_shape(slide, MSO_SHAPE.OVAL, right - 0.98, top, 0.86, 0.86, fill=accent, alpha=0.32)
        _add_shape(slide, MSO_SHAPE.OVAL, right - 0.62, top + 0.22, 0.56, 0.56, fill=primary, alpha=0.28)
        _add_shape(slide, MSO_SHAPE.OVAL, right - 0.24, top + 0.02, 0.24, 0.24, fill=primary, alpha=0.60)


# ---------------------------------------------------------------------------
# Shared page chrome
# ---------------------------------------------------------------------------


def _draw_title_block(slide: Any, data: dict[str, Any], ctx: _Ctx) -> float:
    """Draw title/subtitle and return the y where page content may start."""
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    title = data["title"]
    if not title:
        return 1.20
    _add_shape(slide, MSO_SHAPE.RECTANGLE, 0.75, 0.70, 0.09, 0.46, fill=colors["accent"])
    tfit = L.fit_text(
        title,
        width_in=L.TITLE_W,
        height_in=L.TITLE_H,
        max_pt=30.0,
        min_pt=20.0,
        line_spacing=1.12,
        bold=True,
        max_lines=2,
    )
    if not tfit.fits:
        ctx.warn(data["page"], "标题过长，已使用最小字号。")
    _box, tf = _textbox(slide, L.TITLE_X, L.TITLE_Y, L.TITLE_W, L.TITLE_H, anchor=MSO_ANCHOR.MIDDLE)
    _write_paragraph(tf, title, font=theme["fonts"]["title"], size_pt=tfit.size, color=colors["ink"], bold=True, line_spacing=1.12)
    subtitle = data["subtitle"]
    if subtitle:
        sfit = L.fit_text(
            subtitle,
            width_in=L.TITLE_W,
            height_in=L.SUBTITLE_H,
            max_pt=12.5,
            min_pt=9.0,
            line_spacing=1.25,
            max_lines=1,
        )
        if not sfit.fits:
            ctx.warn(data["page"], "副标题过长，已使用最小字号。")
        _box, tf = _textbox(slide, L.TITLE_X, L.SUBTITLE_Y, L.TITLE_W, L.SUBTITLE_H, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, subtitle, font=body, size_pt=sfit.size, color=colors["muted"], line_spacing=1.25)
    return L.CONTENT_TOP


def _draw_footer(slide: Any, data: dict[str, Any], ctx: _Ctx, *, dark: bool = False) -> None:
    colors = ctx.theme["colors"]
    body = ctx.theme["fonts"]["body"]
    muted = colors["cover_muted"] if dark else colors["muted"]
    strong = colors["cover_ink"] if dark else colors["primary"]
    rule = mix(colors["cover_bg"], colors["cover_ink"], 0.24) if dark else colors["line"]
    _add_shape(slide, MSO_SHAPE.RECTANGLE, L.MARGIN_X, L.FOOTER_LINE_Y, L.CONTENT_W, 0.012, fill=rule, alpha=0.9)
    _box, tf = _textbox(slide, L.MARGIN_X, L.FOOTER_TEXT_Y, 7.6, L.FOOTER_TEXT_H, anchor=MSO_ANCHOR.MIDDLE)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT
    run = p.add_run()
    run.text = ctx.label
    style_run(run, font_name=body, size_pt=9.0, color=muted)
    page_x = 10.68
    _box, tf = _textbox(slide, page_x, L.FOOTER_TEXT_Y, L.CONTENT_RIGHT - page_x, L.FOOTER_TEXT_H, anchor=MSO_ANCHOR.MIDDLE)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.RIGHT
    r1 = p.add_run()
    r1.text = f"{data['page']:02d}"
    style_run(r1, font_name=body, size_pt=9.5, bold=True, color=strong)
    r2 = p.add_run()
    r2.text = f" / {ctx.total:02d}"
    style_run(r2, font_name=body, size_pt=9.5, color=muted)


def _draw_source(
    slide: Any,
    data: dict[str, Any],
    ctx: _Ctx,
    *,
    x: float = L.MARGIN_X,
    w: float = L.CONTENT_W,
    align: Any = PP_ALIGN.RIGHT,
    y: float = L.SOURCE_Y,
) -> None:
    text = L.source_text(data["source"])
    if not text:
        return
    _box, tf = _textbox(slide, x, y, w, L.SOURCE_H, anchor=MSO_ANCHOR.MIDDLE)
    _write_paragraph(tf, text, font=ctx.theme["fonts"]["body"], size_pt=9.0, color=ctx.theme["colors"]["muted"], align=align)


# ---------------------------------------------------------------------------
# Layout renderers
# ---------------------------------------------------------------------------


def _render_cover(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_art(slide, theme, 10.80, 3.65, 3.50)
    x = 0.92
    title_y = 1.72 if data["kicker"] else 1.98
    if data["kicker"]:
        _box, tf = _textbox(slide, x, 1.28, 7.4, 0.36, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, data["kicker"], font=body, size_pt=13.0, color=colors["accent"], bold=True)
    title = data["title"]
    tfit = L.fit_text(
        title, width_in=7.9, height_in=1.90, max_pt=44.0, min_pt=26.0, line_spacing=1.12, bold=True, max_lines=3
    )
    if not tfit.fits:
        ctx.warn(data["page"], "封面标题过长，已使用最小字号。")
    _box, tf = _textbox(slide, x - 0.02, title_y, 7.9, 1.92, anchor=MSO_ANCHOR.TOP)
    _write_paragraph(tf, title, font=theme["fonts"]["title"], size_pt=tfit.size, color=colors["cover_ink"], bold=True, line_spacing=1.12)
    title_h = tfit.lines * tfit.size * 1.12 / 72.0
    bar_y = min(title_y + title_h + 0.30, 5.10)
    _add_shape(slide, MSO_SHAPE.RECTANGLE, x, bar_y, 1.15, 0.07, fill=colors["accent"])
    sub_y = bar_y + 0.28
    if data["subtitle"]:
        sfit = L.fit_text(
            data["subtitle"], width_in=7.7, height_in=0.70, max_pt=17.0, min_pt=13.0, line_spacing=1.35, max_lines=2
        )
        if not sfit.fits:
            ctx.warn(data["page"], "封面副标题过长，已使用最小字号。")
        _box, tf = _textbox(slide, x, sub_y, 7.7, 0.74, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(tf, data["subtitle"], font=body, size_pt=sfit.size, color=colors["cover_muted"], line_spacing=1.35)
    meta = " · ".join(part for part in (data["author"], data["date"]) if part)
    if meta:
        _add_shape(slide, MSO_SHAPE.RECTANGLE, x, 6.08, 0.60, 0.045, fill=colors["accent"], alpha=0.85)
        _box, tf = _textbox(slide, x, 6.24, 7.6, 0.34, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, meta, font=body, size_pt=12.0, color=colors["cover_muted"])


def _render_agenda(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_content_motif(slide, theme)
    top = _draw_title_block(slide, data, ctx)
    items = data["items"]
    area_x = 0.85
    area_y = top + 0.04
    area_h = L.CONTENT_BOTTOM - area_y
    text_x = area_x + 0.52 + 0.30
    text_w = 10.55
    plan = L.plan_rows(
        items,
        width_in=text_w,
        height_in=area_h,
        max_pt=22.0,
        min_pt=14.0,
        line_spacing=1.28,
        gap_ratio=0.95,
        extra_gap_ratio=0.55,
        max_lines=2,
    )
    if not plan.fits:
        ctx.warn(data["page"], "议程条目过多或过长，已使用最小字号，页面可能较紧凑。")
    diameter = max(0.30, min(0.54, 0.30 + (plan.size - 14.0) * 0.028))
    num_size = max(10.0, min(13.0, diameter * 32.0))
    offsets = plan.offsets()
    for i, off in enumerate(offsets):
        if i == len(items) - 1:
            continue
        y = area_y + plan.top_offset + off + plan.row_heights[i] + plan.gap * 0.5
        _add_shape(slide, MSO_SHAPE.RECTANGLE, text_x, y - 0.006, text_w, 0.012, fill=colors["line"], alpha=0.85)
    for i, (item, off) in enumerate(zip(items, offsets, strict=False)):
        y = area_y + plan.top_offset + off
        row_h = plan.row_heights[i]
        circle = _add_shape(
            slide,
            MSO_SHAPE.OVAL,
            area_x,
            y + max(0.0, (row_h - diameter) / 2.0),
            diameter,
            diameter,
            fill=colors["primary"],
        )
        _shape_text(circle, f"{i + 1:02d}", font=body, size_pt=num_size, color=colors["on_primary"], bold=True)
        _box, tf = _textbox(slide, text_x, y, text_w, row_h + 0.04, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(
            tf,
            item,
            font=body,
            size_pt=plan.size,
            color=colors["ink"],
            line_spacing=plan.line_spacing,
            balanced=True,
            width_in=text_w,
        )
    _draw_source(slide, data, ctx)
    _draw_footer(slide, data, ctx)


def _render_section(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_art(slide, theme, 10.75, 3.60, 3.45)
    ghost = _textbox(slide, 0.78, 0.60, 4.8, 1.9, anchor=MSO_ANCHOR.TOP)
    _box, tf = ghost
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT
    p.line_spacing = Pt(112.0)
    run = p.add_run()
    run.text = data["number"]
    style_run(run, font_name=theme["fonts"]["title"], size_pt=110.0, bold=True, color=mix(colors["cover_bg"], colors["cover_ink"], 0.24))
    _add_shape(slide, MSO_SHAPE.RECTANGLE, 0.92, 2.44, 1.10, 0.07, fill=colors["accent"])
    title = data["title"]
    tfit = L.fit_text(
        title, width_in=7.4, height_in=1.15, max_pt=40.0, min_pt=22.0, line_spacing=1.12, bold=True, max_lines=3
    )
    if not tfit.fits:
        ctx.warn(data["page"], "章节标题过长，已使用最小字号。")
    _box, tf = _textbox(slide, 0.88, 2.62, 7.4, 1.18, anchor=MSO_ANCHOR.TOP)
    _write_paragraph(tf, title, font=theme["fonts"]["title"], size_pt=tfit.size, color=colors["cover_ink"], bold=True, line_spacing=1.12)
    sub_y = 3.94
    if data["subtitle"]:
        sfit = L.fit_text(
            data["subtitle"], width_in=7.4, height_in=0.66, max_pt=18.0, min_pt=13.0, line_spacing=1.32, max_lines=2
        )
        if not sfit.fits:
            ctx.warn(data["page"], "章节副标题过长，已使用最小字号。")
        _box, tf = _textbox(slide, 0.90, sub_y, 7.4, 0.68, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(tf, data["subtitle"], font=body, size_pt=sfit.size, color=colors["cover_muted"], line_spacing=1.32)
    items = data["items"]
    if items:
        pill_y = 4.88 if data["subtitle"] else 4.30
        _draw_pills(
            slide,
            data,
            ctx,
            items,
            x=0.92,
            y=pill_y,
            max_w=7.5,
            max_h=max(0.42, 6.36 - pill_y),
            base_pt=13.0,
            fill=mix(colors["cover_bg"], colors["cover_ink"], 0.10),
            text_color=colors["cover_muted"],
            line=mix(colors["cover_bg"], colors["cover_ink"], 0.24),
        )
    _draw_footer(slide, data, ctx, dark=True)


def _draw_pills(
    slide: Any,
    data: dict[str, Any],
    ctx: _Ctx,
    items: list[str],
    *,
    x: float,
    y: float,
    max_w: float,
    max_h: float,
    base_pt: float,
    fill: str,
    text_color: str,
    line: str | None = None,
    row_h: float = 0.42,
    gap: float = 0.10,
    pad: float = 0.52,
) -> float:
    """Flow pill-shaped labels left-to-right; returns the used height."""
    body = ctx.theme["fonts"]["body"]
    size, rows, used_h = _pill_rows(items, max_w=max_w, max_h=max_h, base_pt=base_pt, row_h=row_h, gap=gap, pad=pad)
    for row_index, row in enumerate(rows):
        px = x
        py = y + row_index * (row_h + gap)
        for text, width in row:
            pill = _rounded(slide, px, py, width, row_h, fill=fill, line=line, line_width=0.75, radius_in=row_h / 2.0)
            _shape_text(pill, text, font=body, size_pt=size, color=text_color, bold=False)
            px += width + gap
    return used_h


def _pill_rows(
    items: list[str],
    *,
    max_w: float,
    max_h: float,
    base_pt: float = 13.0,
    min_pt: float = 9.0,
    row_h: float = 0.42,
    gap: float = 0.10,
    pad: float = 0.52,
) -> tuple[float, list[list[tuple[str, float]]], float]:
    max_rows = max(1, int((max_h + gap) // (row_h + gap)))
    chosen: tuple[float, list[list[tuple[str, float]]]] | None = None
    size = float(base_pt)
    while size >= min_pt - 1e-9:
        rows: list[list[tuple[str, float]]] = []
        cur: list[tuple[str, float]] = []
        cur_w = 0.0
        for item in items:
            width = min(max_w, L.text_em_width(item, bold=True) * size / 72.0 + pad)
            width = max(width, 0.9)
            need = width if not cur else cur_w + gap + width
            if cur and need > max_w + 1e-9:
                rows.append(cur)
                cur = [(item, width)]
                cur_w = width
            else:
                cur.append((item, width))
                cur_w = need
        if cur:
            rows.append(cur)
        chosen = (size, rows)
        if len(rows) <= max_rows:
            break
        size -= 0.5
    if chosen is None:  # pragma: no cover - defensive, loop always runs once
        return (min_pt, [], 0.0)
    final_size, final_rows = chosen
    if len(final_rows) > max_rows:
        final_rows = final_rows[:max_rows]
    used_h = len(final_rows) * row_h + max(0, len(final_rows) - 1) * gap
    return final_size, final_rows, used_h


def _render_bullets(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_content_motif(slide, theme)
    top = _draw_title_block(slide, data, ctx)
    items = data["bullets"]
    area_y = top + 0.04
    area_h = L.CONTENT_BOTTOM - area_y
    marker_x = 0.85
    text_x = marker_x + 0.42
    text_w = 10.05
    plan = L.plan_rows(
        items,
        width_in=text_w,
        height_in=area_h,
        max_pt=22.0,
        min_pt=12.0,
        line_spacing=1.38,
        gap_ratio=0.62,
        extra_gap_ratio=0.45,
        max_lines=3,
    )
    if not plan.fits:
        ctx.warn(data["page"], "要点内容过多或过长，已使用最小字号，部分内容可能接近页面底部。")
    for item, off, row_h in zip(items, plan.offsets(), plan.row_heights, strict=False):
        y = area_y + plan.top_offset + off
        marker_h = max(0.16, min(0.34, plan.size * 0.95 / 72.0, row_h - 0.04))
        _rounded(slide, marker_x, y + 0.035, 0.09, marker_h, fill=colors["primary"], radius_in=0.045)
        _box, tf = _textbox(slide, text_x, y, text_w, row_h + 0.04, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(tf, item, font=body, size_pt=plan.size, color=colors["ink"], line_spacing=plan.line_spacing)
    if data["title"]:
        _rounded(slide, 11.72, 5.92, 0.68, 0.28, fill=colors["accent"], alpha=0.30, radius_in=0.14)
    _draw_source(slide, data, ctx)
    _draw_footer(slide, data, ctx)


def _render_two_col(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_content_motif(slide, theme)
    top = _draw_title_block(slide, data, ctx)
    card_y = top + 0.02
    card_h = L.CONTENT_BOTTOM - card_y
    radius = _RADIUS_IN[theme["radius"]]
    columns = [(0.75, data["left"], colors["primary"]), (6.84, data["right"], colors["accent"])]
    card_w = 5.74
    for index, (cx, col, accent) in enumerate(columns):
        _rounded(slide, cx, card_y, card_w, card_h, fill=colors["surface"], line=colors["line"], line_width=1.0, radius_in=radius)
        _box, tf = _textbox(slide, cx + card_w - 1.05, card_y + 0.20, 0.75, 0.46, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(
            tf,
            f"{index + 1:02d}",
            font=theme["fonts"]["title"],
            size_pt=26.0,
            color=mix(colors["surface"], colors["ink"], 0.20),
            bold=True,
            align=PP_ALIGN.RIGHT,
        )
        heading = col["heading"] or "要点"
        pill_max = card_w - 0.64 - 0.78
        hfit = L.fit_text(
            heading, width_in=pill_max - 0.56, height_in=0.32, max_pt=15.0, min_pt=9.0, line_spacing=1.1, bold=True, max_lines=1
        )
        if not hfit.fits:
            ctx.warn(data["page"], "双栏标题过长，已使用最小字号。")
        pill_w = min(pill_max, max(1.1, L.text_em_width(heading, bold=True) * hfit.size / 72.0 + 0.56))
        pill = _rounded(slide, cx + 0.32, card_y + 0.30, pill_w, 0.44, fill=colors["primary"], radius_in=0.22)
        _shape_text(pill, heading, font=body, size_pt=hfit.size, color=colors["on_primary"], bold=True)
        items = col["items"]
        ix = cx + 0.72
        iw = card_w - 0.72 - 0.34
        iy = card_y + 0.98
        ih = card_y + card_h - 0.26 - iy
        plan = L.plan_rows(
            items,
            width_in=iw,
            height_in=ih,
            max_pt=16.0,
            min_pt=11.0,
            line_spacing=1.36,
            gap_ratio=0.62,
            extra_gap_ratio=0.45,
            max_lines=4,
        )
        if not plan.fits:
            ctx.warn(data["page"], "双栏要点过多或过长，已使用最小字号，页面可能较紧凑。")
        for item, off, row_h in zip(items, plan.offsets(), plan.row_heights, strict=False):
            y = iy + plan.top_offset + off
            marker_h = max(0.14, min(0.26, plan.size * 0.9 / 72.0, row_h - 0.03))
            _rounded(slide, cx + 0.42, y + 0.035, 0.075, marker_h, fill=accent, radius_in=0.0375)
            _box, tf = _textbox(slide, ix, y, iw, row_h + 0.04, anchor=MSO_ANCHOR.TOP)
            _write_paragraph(
                tf,
                item,
                font=body,
                size_pt=plan.size,
                color=colors["ink"],
                line_spacing=plan.line_spacing,
                balanced=True,
                width_in=iw,
            )
    _draw_source(slide, data, ctx)
    _draw_footer(slide, data, ctx)


def _render_chart(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_content_motif(slide, theme)
    top = _draw_title_block(slide, data, ctx)
    chart_data = data["chart"]
    insights = data["insights"]
    y = top + 0.02
    h = L.CONTENT_BOTTOM - y
    if insights:
        chart_x, chart_w = 0.75, 7.55
    else:
        chart_x, chart_w = 0.75, 11.83
    _add_native_chart(slide, theme, chart_data, chart_x, y, chart_w, h)
    if insights:
        card_x = 8.55
        card_w = L.CONTENT_RIGHT - card_x
        _rounded(slide, card_x, y, card_w, h, fill=colors["surface"], line=colors["line"], line_width=1.0, radius_in=_RADIUS_IN[theme["radius"]])
        _rounded(slide, card_x + 0.34, y + 0.32, 0.08, 0.30, fill=colors["accent"], radius_in=0.04)
        _box, tf = _textbox(slide, card_x + 0.54, y + 0.28, card_w - 0.86, 0.38, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, _PIE_SERIES_NOTE, font=body, size_pt=12.5, color=colors["ink"], bold=True)
        ix = card_x + 0.58
        iw = card_w - 0.58 - 0.34
        iy = y + 0.86
        ih = y + h - 0.26 - iy
        plan = L.plan_rows(
            insights,
            width_in=iw,
            height_in=ih,
            max_pt=14.5,
            min_pt=11.0,
            line_spacing=1.38,
            gap_ratio=0.72,
            extra_gap_ratio=0.50,
            max_lines=4,
        )
        if not plan.fits:
            ctx.warn(data["page"], "图表洞察内容过长，已使用最小字号。")
        for item, off, row_h in zip(insights, plan.offsets(), plan.row_heights, strict=False):
            yy = iy + plan.top_offset + off
            marker_h = max(0.13, min(0.24, plan.size * 0.9 / 72.0, row_h - 0.03))
            _rounded(slide, card_x + 0.36, yy + 0.035, 0.07, marker_h, fill=colors["accent"], radius_in=0.035)
            _box, tf = _textbox(slide, ix, yy, iw, row_h + 0.04, anchor=MSO_ANCHOR.TOP)
            _write_paragraph(
                tf,
                item,
                font=body,
                size_pt=plan.size,
                color=colors["ink"],
                line_spacing=plan.line_spacing,
                balanced=True,
                width_in=iw,
            )
    _draw_source(slide, data, ctx)
    _draw_footer(slide, data, ctx)


def _render_table(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_content_motif(slide, theme)
    top = _draw_title_block(slide, data, ctx)
    table_data = data["table"]
    headers = table_data["headers"]
    rows = table_data["rows"]
    tx = 0.75
    ty = top + 0.02
    tw = L.CONTENT_W
    th = L.CONTENT_BOTTOM - ty
    plan = L.plan_table(headers, rows, width_in=tw, height_in=th, max_pt=15.0, min_pt=10.0)
    if not plan.fits:
        ctx.warn(data["page"], "表格内容较多，已使用最小字号，可能超出表格区域。")
    nrows = len(rows) + 1
    ncols = len(headers)
    total_h = sum(plan.row_heights)
    gf = slide.shapes.add_table(nrows, ncols, Inches(tx), Inches(ty), Inches(tw), Inches(max(total_h, 0.46)))
    tbl = gf.table
    tbl.first_row = True
    tbl.first_col = False
    tbl.last_row = False
    tbl.last_col = False
    tbl.horz_banding = False
    tbl.vert_banding = False
    for ci, width in enumerate(plan.col_widths):
        tbl.columns[ci].width = Inches(width)
    for ri, height in enumerate(plan.row_heights):
        tbl.rows[ri].height = Inches(height)
    border = mix(colors["bg"], colors["line"], 0.9)
    for ri in range(nrows):
        is_header = ri == 0
        values = headers if is_header else rows[ri - 1]
        fill_color = colors["primary"] if is_header else (colors["surface"] if ri % 2 == 1 else colors["bg"])
        for ci in range(ncols):
            cell = tbl.cell(ri, ci)
            value = values[ci] if ci < len(values) else ""
            cell.margin_left = Inches(0.12)
            cell.margin_right = Inches(0.12)
            cell.margin_top = Inches(0.06)
            cell.margin_bottom = Inches(0.06)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = to_rgb(fill_color)
            _set_cell_borders(cell, border)
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            if is_header:
                p.alignment = PP_ALIGN.CENTER
            elif _NUMERIC_RE.match(value):
                p.alignment = PP_ALIGN.RIGHT
            else:
                p.alignment = PP_ALIGN.LEFT
            p.line_spacing = Pt(round(plan.size * 1.30, 2))
            p.space_before = Pt(0)
            p.space_after = Pt(0)
            run = p.add_run()
            run.text = value
            style_run(run, font_name=body, size_pt=plan.size, bold=is_header, color=colors["on_primary"] if is_header else colors["ink"])
    _draw_source(slide, data, ctx)
    _draw_footer(slide, data, ctx)


def _set_cell_borders(cell: Any, color: str, width_emu: int = 9525) -> None:
    """Add hairline borders to a table cell via DrawingML (no native API)."""
    tc_pr = cell._tc.get_or_add_tcPr()
    hex_color = color.lstrip("#").upper()
    anchor = tc_pr.find(qn("a:solidFill"))
    for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
        old = tc_pr.find(qn(tag))
        if old is not None:
            tc_pr.remove(old)
    for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
        ln = parse_xml(
            f"<{tag} {nsdecls('a')} w=\"{width_emu}\" cap=\"flat\" cmpd=\"sng\" algn=\"ctr\">"
            f"<a:solidFill><a:srgbClr val=\"{hex_color}\"/></a:solidFill><a:prstDash val=\"solid\"/></{tag}>"
        )
        if anchor is not None:
            anchor.addprevious(ln)
        else:
            tc_pr.append(ln)


def _nice_axis(values: list[float]) -> tuple[float, float, float, str]:
    """Deterministic value-axis domain plus a number format without trailing dots.

    PowerPoint renders integer values with a trailing ``.`` for ``#,##0.#``,
    so the format is chosen from the tick step: whole steps use ``#,##0`` and
    fractional steps keep the matching number of decimals.
    """
    clean = [float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(float(v))]
    lo_data = min([0.0] + clean)
    hi_data = max([0.0] + clean)
    if hi_data - lo_data <= 1e-12:
        hi_data = lo_data + 1.0
    raw = (hi_data - lo_data) / 5.0
    magnitude = 10.0 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    norm = raw / magnitude
    if norm < 1.5:
        step = 1.0 * magnitude
    elif norm < 3.0:
        step = 2.0 * magnitude
    elif norm < 7.0:
        step = 5.0 * magnitude
    else:
        step = 10.0 * magnitude
    lo = math.floor(lo_data / step + 1e-9) * step
    hi = math.ceil(hi_data / step - 1e-9) * step
    if hi <= lo:
        hi = lo + step
    if step >= 1.0 - 1e-9:
        fmt = "#,##0"
    elif step >= 0.1 - 1e-9:
        fmt = "#,##0.0"
    else:
        fmt = "#,##0.00"
    return round(lo, 6), round(hi, 6), round(step, 6), fmt


def _value_format(values: list[float]) -> str:
    """Data-label format: thousands separators, no bogus trailing decimal point."""
    clean = [float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(float(v))]
    if not clean:
        return "#,##0"
    if all(abs(v - round(v)) < 1e-9 for v in clean):
        return "#,##0"
    return "#,##0.0#"


def _add_native_chart(slide: Any, theme: dict[str, Any], chart_data: dict[str, Any], x: float, y: float, w: float, h: float) -> None:
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    ctype = chart_data["type"]
    kind = {
        "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "pie": XL_CHART_TYPE.PIE,
    }[ctype]
    series_list = chart_data["series"][:1] if ctype == "pie" else chart_data["series"]
    cd = CategoryChartData()
    cd.categories = list(chart_data["categories"])
    for s in series_list:
        cd.add_series(s["name"], list(s["values"]))
    gf = slide.shapes.add_chart(kind, Inches(x), Inches(y), Inches(w), Inches(h), cd)
    chart = gf.chart
    _style_chart_area(chart, colors["bg"])
    chart.font.name = body
    chart.font.size = Pt(10.5)
    chart.font.color.rgb = to_rgb(colors["muted"])

    title = chart_data["title"]
    if title:
        chart.has_title = True
        tf = chart.chart_title.text_frame
        tf.clear()
        tf.word_wrap = True
        run = tf.paragraphs[0].add_run()
        run.text = title
        style_run(run, font_name=body, size_pt=15.0, bold=True, color=colors["ink"])
    else:
        chart.has_title = False

    unit = chart_data["unit"]
    if ctype == "pie":
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.RIGHT
        chart.legend.include_in_layout = False
        _style_legend(chart, body, colors["muted"])
        _style_pie(chart, colors["chart"], colors["bg"], body, colors["ink"])
        if unit:
            _box, tf = _textbox(slide, x + w - 2.2, y + 0.02, 2.1, 0.28, anchor=MSO_ANCHOR.TOP)
            _write_paragraph(tf, f"单位：{unit}", font=body, size_pt=9.0, color=colors["muted"], align=PP_ALIGN.RIGHT)
    else:
        chart.has_legend = len(series_list) > 1
        if chart.has_legend:
            chart.legend.position = XL_LEGEND_POSITION.BOTTOM
            chart.legend.include_in_layout = False
            _style_legend(chart, body, colors["muted"])
        plot_values: list[float] = []
        for s in series_list:
            plot_values.extend(float(v) for v in s["values"])
        axis_lo, axis_hi, axis_step, axis_fmt = _nice_axis(plot_values)
        va = chart.value_axis
        va.minimum_scale = axis_lo
        va.maximum_scale = axis_hi
        va.major_unit = axis_step
        va.has_major_gridlines = True
        va.major_gridlines.format.line.color.rgb = to_rgb(mix(colors["bg"], colors["line"], 0.85))
        va.major_gridlines.format.line.width = Pt(0.75)
        va.format.line.color.rgb = to_rgb(mix(colors["bg"], colors["muted"], 0.45))
        va.format.line.width = Pt(0.75)
        va.tick_labels.font.size = Pt(10.0)
        va.tick_labels.font.name = body
        va.tick_labels.font.color.rgb = to_rgb(colors["muted"])
        va.tick_labels.number_format = axis_fmt
        va.tick_labels.number_format_is_linked = False
        ca = chart.category_axis
        ca.has_major_gridlines = False
        ca.format.line.color.rgb = to_rgb(mix(colors["bg"], colors["muted"], 0.45))
        ca.format.line.width = Pt(0.75)
        ca.tick_labels.font.size = Pt(10.0)
        ca.tick_labels.font.name = body
        ca.tick_labels.font.color.rgb = to_rgb(colors["muted"])
        if unit:
            va.has_title = True
            va.axis_title.text_frame.text = f"单位：{unit}"
            run = va.axis_title.text_frame.paragraphs[0].runs[0]
            style_run(run, font_name=body, size_pt=10.0, color=colors["muted"])
        else:
            va.has_title = False
        if ctype == "bar":
            _style_bar(chart, colors["chart"], len(series_list), body, colors["ink"])
        else:
            _style_line(chart, colors["chart"])


def _style_chart_area(chart: Any, bg: str) -> None:
    """Paint the chart area with the page background and clear plot-area fills."""
    cs = chart._chartSpace
    chart_el = cs.find(qn("c:chart"))
    if chart_el is None:  # pragma: no cover - defensive
        return
    for old in cs.findall(qn("c:spPr")):
        cs.remove(old)
    sp_pr = parse_xml(
        f'<c:spPr {nsdecls("c", "a")}><a:solidFill><a:srgbClr val="{bg.lstrip("#").upper()}"/></a:solidFill>'
        "<a:ln><a:noFill/></a:ln></c:spPr>"
    )
    chart_el.addnext(sp_pr)
    plot_area = chart_el.find(qn("c:plotArea"))
    if plot_area is not None:
        for old in plot_area.findall(qn("c:spPr")):
            plot_area.remove(old)
        plot_area.append(parse_xml(f'<c:spPr {nsdecls("c", "a")}><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>'))


def _style_legend(chart: Any, body: str, color: str) -> None:
    chart.legend.include_in_layout = False
    chart.legend.font.size = Pt(10.5)
    chart.legend.font.name = body
    chart.legend.font.color.rgb = to_rgb(color)


def _style_bar(chart: Any, palette: list[str], series_count: int, body: str, ink: str) -> None:
    plot = chart.plots[0]
    label_format = _value_format([float(v) for series in chart.series for v in series.values])
    plot.gap_width = 70 if series_count > 1 else 90
    plot.overlap = -8 if series_count > 1 else 0
    for i, series in enumerate(chart.series):
        color = to_rgb(palette[i % len(palette)])
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = color
        series.format.line.color.rgb = color
        series.format.line.width = Pt(0.75)
    if series_count == 1:
        plot.has_data_labels = True
        labels = plot.data_labels
        labels.show_value = True
        labels.position = XL_LABEL_POSITION.OUTSIDE_END
        labels.number_format = label_format
        labels.number_format_is_linked = False
        labels.font.size = Pt(9.0)
        labels.font.name = body
        labels.font.color.rgb = to_rgb(ink)


def _style_line(chart: Any, palette: list[str]) -> None:
    for i, series in enumerate(chart.series):
        color = to_rgb(palette[i % len(palette)])
        series.smooth = False
        series.format.line.color.rgb = color
        series.format.line.width = Pt(2.5)
        series.marker.style = XL_MARKER_STYLE.CIRCLE
        series.marker.size = 7
        series.marker.format.fill.solid()
        series.marker.format.fill.fore_color.rgb = color
        series.marker.format.line.color.rgb = color
        series.marker.format.line.width = Pt(1.0)


def _style_pie(chart: Any, palette: list[str], bg: str, body: str, ink: str) -> None:
    plot = chart.plots[0]
    plot.vary_by_categories = True
    plot.has_data_labels = True
    labels = plot.data_labels
    labels.show_value = False
    labels.show_category_name = False
    labels.show_percentage = True
    labels.show_series_name = False
    labels.position = XL_LABEL_POSITION.OUTSIDE_END
    labels.number_format = "0%"
    labels.number_format_is_linked = False
    labels.font.size = Pt(10.0)
    labels.font.bold = True
    labels.font.name = body
    labels.font.color.rgb = to_rgb(ink)
    series = chart.series[0]
    for i in range(len(series.points)):
        point = series.points[i]
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = to_rgb(palette[i % len(palette)])
        point.format.line.color.rgb = to_rgb(bg)
        point.format.line.width = Pt(1.5)


def _render_stats(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_content_motif(slide, theme)
    top = _draw_title_block(slide, data, ctx)
    stats = data["stats"]
    n = len(stats)
    gap = {1: 0.0, 2: 0.53, 3: 0.32, 4: 0.28}.get(n, 0.28)
    area_bottom = 6.06
    card_h = min(3.72, max(2.60, (area_bottom - top) - 0.34))
    card_y = top + max(0.04, ((area_bottom - top) - card_h) / 2.0)
    if n == 1:
        card_w = min(5.6, L.CONTENT_W)
        xs = [L.CONTENT_LEFT + (L.CONTENT_W - card_w) / 2.0]
    else:
        card_w = (L.CONTENT_W - gap * (n - 1)) / n
        xs = [L.CONTENT_LEFT + i * (card_w + gap) for i in range(n)]
    radius = _RADIUS_IN[theme["radius"]]
    inner_w = card_w - 0.72
    for i, (stat, cx) in enumerate(zip(stats, xs, strict=False)):
        _rounded(slide, cx, card_y, card_w, card_h, fill=colors["surface"], line=colors["line"], line_width=1.0, radius_in=radius)
        value_color = colors["primary"] if i % 2 == 0 else colors["accent"]
        _rounded(slide, cx + 0.36, card_y + 0.40, 0.54, 0.075, fill=value_color, radius_in=0.0375)
        vfit = L.fit_value(
            stat["value"],
            width_in=inner_w,
            height_in=1.24,
            max_pt=46.0 if n <= 2 else 40.0,
            single_min_pt=24.0,
            min_pt=15.0,
            line_spacing=1.08,
        )
        _box, tf = _textbox(slide, cx + 0.36, card_y + 0.74, inner_w, 1.28, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(tf, stat["value"], font=body, size_pt=vfit.size, color=value_color, bold=True, line_spacing=1.08)
        lfit = L.fit_text(
            stat["label"], width_in=inner_w, height_in=0.66, max_pt=16.0, min_pt=10.5, line_spacing=1.25, bold=True, max_lines=2
        )
        _box, tf = _textbox(slide, cx + 0.36, card_y + 2.12, inner_w, 0.70, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(tf, stat["label"], font=body, size_pt=lfit.size, color=colors["ink"], bold=True, line_spacing=1.25)
        fits_all = vfit.fits and lfit.fits
        if stat["note"]:
            nfit = L.fit_text(
                stat["note"],
                width_in=inner_w - 0.06,
                height_in=0.56,
                max_pt=10.5,
                min_pt=9.0,
                line_spacing=1.32,
                max_lines=2,
            )
            _box, tf = _textbox(slide, cx + 0.36, card_y + 2.82, inner_w, 0.58, anchor=MSO_ANCHOR.TOP)
            _write_paragraph(tf, stat["note"], font=body, size_pt=nfit.size, color=colors["muted"], line_spacing=1.32)
            fits_all = fits_all and nfit.fits
        if not fits_all:
            ctx.warn(data["page"], "统计卡片文字较长，已自动缩小字号。")
    if data["source"]:
        _draw_source(slide, data, ctx, align=PP_ALIGN.CENTER, y=6.14)
    _draw_footer(slide, data, ctx)


def _render_quote(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    title_font = theme["fonts"]["title"]
    _draw_content_motif(slide, theme)
    _draw_title_block(slide, data, ctx)
    y0 = 2.30 if data["title"] else 1.70
    _box, tf = _textbox(slide, 0.98, y0 - 0.42, 1.5, 1.3, anchor=MSO_ANCHOR.TOP)
    _write_paragraph(
        tf,
        "“",
        font=title_font,
        size_pt=96.0,
        color=mix(colors["surface"], colors["primary"], 0.45),
        bold=True,
        line_spacing=1.0,
    )
    quote = data["quote"]
    qfit = L.fit_text(quote, width_in=9.9, height_in=2.60, max_pt=30.0, min_pt=17.0, line_spacing=1.34, max_lines=6)
    if not qfit.fits:
        ctx.warn(data["page"], "引用内容过长，已使用最小字号，可能接近页面底部。")
    _box, tf = _textbox(slide, 1.35, y0, 9.9, 2.66, anchor=MSO_ANCHOR.TOP)
    _write_paragraph(tf, quote, font=title_font, size_pt=qfit.size, color=colors["ink"], line_spacing=1.34)
    # Position the closing mark and the attribution relative to the real text
    # height so short quotes do not leave a floating quote mark mid-slide.
    q_h = max(1.0, qfit.lines * qfit.size * 1.34 / 72.0)
    mark_y = min(y0 + q_h - 0.45, 5.60)
    _box, tf = _textbox(slide, 11.34, mark_y, 1.16, 1.15, anchor=MSO_ANCHOR.TOP)
    _write_paragraph(
        tf,
        "”",
        font=title_font,
        size_pt=96.0,
        color=mix(colors["surface"], colors["primary"], 0.30),
        bold=True,
        align=PP_ALIGN.RIGHT,
        line_spacing=1.0,
    )
    bar_y = min(y0 + q_h + 0.62, 5.62)
    _add_shape(slide, MSO_SHAPE.RECTANGLE, 1.35, bar_y, 1.15, 0.065, fill=colors["accent"])
    author = data["author"]
    role = data["role"]
    if author:
        _box, tf = _textbox(slide, 1.35, bar_y + 0.16, 9.6, 0.38, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, f"— {author}", font=body, size_pt=16.0, color=colors["ink"], bold=True)
    if role:
        ry = bar_y + 0.60 if author else bar_y + 0.16
        _box, tf = _textbox(slide, 1.35, ry, 9.6, 0.34, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, role, font=body, size_pt=12.5, color=colors["muted"])
    _draw_source(slide, data, ctx)
    _draw_footer(slide, data, ctx)


def _render_closing(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    colors = theme["colors"]
    body = theme["fonts"]["body"]
    _draw_art(slide, theme, 10.80, 3.75, 3.45)
    x = 0.92
    _add_shape(slide, MSO_SHAPE.RECTANGLE, x, 2.02, 1.10, 0.07, fill=colors["accent"])
    title = data["title"]
    tfit = L.fit_text(
        title, width_in=7.6, height_in=1.25, max_pt=46.0, min_pt=28.0, line_spacing=1.12, bold=True, max_lines=2
    )
    if not tfit.fits:
        ctx.warn(data["page"], "结束页标题过长，已使用最小字号。")
    title_y = 2.22
    _box, tf = _textbox(slide, x - 0.02, title_y, 7.6, 1.27, anchor=MSO_ANCHOR.TOP)
    _write_paragraph(tf, title, font=theme["fonts"]["title"], size_pt=tfit.size, color=colors["cover_ink"], bold=True, line_spacing=1.12)
    title_h = tfit.lines * tfit.size * 1.12 / 72.0
    after_title = title_y + max(title_h, 0.62)
    after_sub = after_title
    if data["subtitle"]:
        sfit = L.fit_text(
            data["subtitle"], width_in=7.6, height_in=0.70, max_pt=18.0, min_pt=13.0, line_spacing=1.35, max_lines=2
        )
        if not sfit.fits:
            ctx.warn(data["page"], "结束页副标题过长，已使用最小字号。")
        sub_y = after_title + 0.30
        _box, tf = _textbox(slide, x, sub_y, 7.6, 0.74, anchor=MSO_ANCHOR.TOP)
        _write_paragraph(tf, data["subtitle"], font=body, size_pt=sfit.size, color=colors["cover_muted"], line_spacing=1.35)
        after_sub = sub_y + sfit.lines * sfit.size * 1.35 / 72.0
    items = data["items"]
    contact = data["contact"]
    pills_y = after_sub + 0.38
    used_h = 0.0
    if items:
        reserve = 0.46 if contact and contact not in items else 0.0
        max_h = max(0.42, 6.60 - pills_y - reserve)
        used_h = _draw_pills(
            slide,
            data,
            ctx,
            items,
            x=x,
            y=pills_y,
            max_w=7.5,
            max_h=max_h,
            base_pt=13.0,
            fill=mix(colors["cover_bg"], colors["cover_ink"], 0.10),
            text_color=colors["cover_muted"],
            line=mix(colors["cover_bg"], colors["cover_ink"], 0.24),
        )
    if contact and contact not in items:
        contact_y = pills_y + used_h + 0.18 if items else after_sub + 0.36
        _box, tf = _textbox(slide, x, contact_y, 7.6, 0.34, anchor=MSO_ANCHOR.MIDDLE)
        _write_paragraph(tf, contact, font=body, size_pt=12.5, color=colors["cover_muted"])


_RENDERERS = {
    "cover": _render_cover,
    "agenda": _render_agenda,
    "section": _render_section,
    "bullets": _render_bullets,
    "two_col": _render_two_col,
    "chart": _render_chart,
    "table": _render_table,
    "stats": _render_stats,
    "quote": _render_quote,
    "closing": _render_closing,
}


def _render_slide(slide: Any, data: dict[str, Any], ctx: _Ctx) -> None:
    theme = ctx.theme
    layout = data["layout"]
    if layout in ("cover", "section", "closing"):
        _set_bg(slide, theme["colors"]["cover_bg"])
    elif layout == "quote":
        _set_bg(slide, theme["colors"]["surface"])
    else:
        _set_bg(slide, theme["colors"]["bg"])
    renderer = _RENDERERS.get(layout, _render_bullets)
    renderer(slide, data, ctx)
    notes = data["notes"]
    if notes:
        slide.notes_slide.notes_text_frame.text = notes


def render_pptx(deck: dict, theme: dict, out_path: str | Path, *, skill: dict | None = None) -> dict:
    """Render ``deck`` with ``theme`` to a themed 16:9 ``.pptx`` at ``out_path``.

    Returns ``{"slides": int, "bytes": int, "warnings": [str]}``.  Raises
    :class:`RenderError` when the output file cannot be written.
    """
    try:
        plan = L.prepare_deck(deck)
        normalized = normalize_theme(theme if isinstance(theme, dict) else None)
        warnings: list[str] = list(plan["warnings"])
        total = len(plan["slides"])
        label = L.footer_label(plan["title"], skill)
        ctx = _Ctx(theme=normalized, total=total, label=label, warnings=warnings)

        path = Path(out_path)
        if path.exists() and path.is_dir():
            raise RenderError(f"输出路径是一个目录，无法写入 PPTX：{path}")
        if not str(out_path).strip():
            raise RenderError("输出路径为空，无法写入 PPTX。")

        prs = Presentation()
        prs.slide_width = Inches(L.SLIDE_W)
        prs.slide_height = Inches(L.SLIDE_H)
        blank_layout = prs.slide_layouts[6]
        for data in plan["slides"]:
            slide = prs.slides.add_slide(blank_layout)
            _render_slide(slide, data, ctx)

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            prs.save(str(path))
        except RenderError:
            raise
        except OSError as exc:
            raise RenderError(f"无法写入 PPTX 文件 {path}：{exc}") from exc
        if not path.exists() or path.stat().st_size == 0:
            raise RenderError(f"PPTX 文件写入失败：{path}")
        return {"slides": total, "bytes": path.stat().st_size, "warnings": warnings}
    except RenderError:
        raise
    except Exception as exc:  # noqa: BLE001 - wrap any renderer failure
        raise RenderError(f"PPTX 渲染失败：{exc}") from exc
