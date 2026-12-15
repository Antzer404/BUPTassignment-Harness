"""Self-contained HTML preview renderer.

The preview is a single static HTML file: inline CSS, inline SVG charts and no
scripts or external resources at all, so it can be shown inside an iframe with
``sandbox=""`` (scripts disabled) and still look like a presentable web deck.

Every slide is a 16:9 card driven by container query units (``cqw``): all
geometry, type and decorations scale with the card width, which keeps the
layout intact from a 900px iframe up to a 1440px window. Font sizes come from
the same text-fitting helpers as the PPTX renderer (:mod:`layouts`), so the two
outputs stay semantically aligned.
"""

from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Any

from . import layouts as L
from .errors import RenderError
from .theme import normalize_theme, preview_css_vars

# ---------------------------------------------------------------------------
# Unit helpers: the 16:9 stage is 13.333in x 7.5in = 960pt; 1cqw = 1% of the
# card width, so 1pt of the PPTX design = 100/960 cqw and 1in = 7.5cqw.
# ---------------------------------------------------------------------------
_CQW_PER_PT = 100.0 / 960.0
_CQW_PER_IN = 7.5

_RADIUS_CQW = {"none": "0cqw", "sm": "0.7cqw", "md": "1.3cqw", "lg": "2.0cqw"}


def _pt(size_pt: float) -> str:
    """Font size in ``cqw`` units for a PPTX point size."""
    return f"{size_pt * _CQW_PER_PT:.2f}cqw"


def _in(inches: float) -> str:
    """Length in ``cqw`` units for an inch value."""
    return f"{inches * _CQW_PER_IN:.2f}cqw"


def _esc(value: Any) -> str:
    """HTML-escape any value (quotes included) for text or attributes."""
    return html.escape(str(value), quote=True)


# ---------------------------------------------------------------------------
# Chart helpers (pure inline SVG)
# ---------------------------------------------------------------------------
def _fmt_pct(value: float) -> str:
    text = f"{value:.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return f"{text}%"


def _nice_ticks(lo: float, hi: float, target: int = 4) -> tuple[float, float, list[float]]:
    """Return a nice ``(low, high, ticks)`` axis domain covering ``[lo, hi]``."""
    span = hi - lo
    if span <= 0:
        return 0.0, 1.0, [0.0, 1.0]
    raw = span / max(target, 1)
    magnitude = 10.0 ** math.floor(math.log10(raw))
    norm = raw / magnitude
    if norm <= 1:
        step = magnitude
    elif norm <= 2:
        step = 2.0 * magnitude
    elif norm <= 2.5:
        step = 2.5 * magnitude
    elif norm <= 5:
        step = 5.0 * magnitude
    else:
        step = 10.0 * magnitude
    low = math.floor(lo / step + 1e-9) * step
    high = math.ceil(hi / step - 1e-9) * step
    if high <= low:
        high = low + step
    count = max(1, int(round((high - low) / step)))
    high = low + count * step
    ticks = [round(low + i * step, 6) for i in range(count + 1)]
    return low, high, ticks


def _clean_chart_data(categories: Any, series: Any) -> tuple[list[str], list[tuple[str, list[float]]]]:
    """Defensive normalisation of chart categories / series for SVG drawing."""
    cats: list[str] = []
    if isinstance(categories, (list, tuple)):
        for item in categories:
            text = L.clean_text(item)
            if text:
                cats.append(text)
    clean: list[tuple[str, list[float]]] = []
    if isinstance(series, (list, tuple)):
        for index, item in enumerate(series):
            if not isinstance(item, dict):
                continue
            name = L.clean_text(item.get("name")) or f"系列 {index + 1}"
            raw_values = item.get("values")
            vals = [L.safe_number(v) for v in raw_values] if isinstance(raw_values, (list, tuple)) else []
            clean.append((name, vals))
    if not clean:
        clean = [(L.PLACEHOLDER_CHART_SERIES, [])]
    if not cats:
        longest = max((len(vals) for _, vals in clean), default=0)
        cats = [f"类别 {i + 1}" for i in range(min(8, max(longest, 3)))]
    target = len(cats)
    fixed = [(name, (vals + [0.0] * target)[:target]) for name, vals in clean]
    return cats, fixed


def _axis_setup(values: list[float]) -> tuple[float, float, list[float], bool]:
    """Axis domain for a set of values; the flag tells whether everything is 0."""
    if not values or all(abs(v) < 1e-12 for v in values):
        return 0.0, 1.0, [0.0, 1.0], True
    high_data = max([0.0] + values)
    low_data = min([0.0] + values)
    low, high, ticks = _nice_ticks(low_data, high_data)
    return low, high, ticks, False


def _svg_open(width: int, height: int, label: str) -> str:
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{_esc(label)}" '
        'preserveAspectRatio="xMidYMid meet" xmlns="http://www.w3.org/2000/svg">'
    )


def _svg_text(
    x: float,
    y: float,
    text: str,
    *,
    size: float = 12.5,
    fill: str = "var(--muted)",
    anchor: str = "middle",
    weight: str = "400",
) -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}" '
        f'style="fill:{fill}">{_esc(text)}</text>'
    )


def _x_labels(cats: list[str], *, x0: float, group_w: float, y: float) -> str:
    """Category labels under the plot; long names wrap onto two lines / elide."""
    max_chars = max(3, int((group_w - 4) / 12.5))
    out: list[str] = []
    for i, cat in enumerate(cats):
        short, _ = L.elide(cat, max_chars * 2)
        if len(short) <= max_chars:
            lines = [short]
        else:
            half = (len(short) + 1) // 2
            lines = [short[:half], short[half:]]
        cx = x0 + (i + 0.5) * group_w
        for k, line in enumerate(lines):
            out.append(
                f'<text x="{cx:.1f}" y="{y + k * 14:.1f}" text-anchor="middle" font-size="12.5" '
                f'style="fill:var(--ink)">{_esc(line)}</text>'
            )
    return "".join(out)


def _series_legend(data: list[tuple[str, list[float]]]) -> str:
    items = "".join(
        f'<li><i style="background:var(--chart-{j % 6 + 1})" aria-hidden="true"></i><span>{_esc(name)}</span></li>'
        for j, (name, _) in enumerate(data)
    )
    return f'<ul class="legend">{items}</ul>'


def _axis_layer(
    *,
    left: float,
    right: float,
    top: float,
    plot_w: float,
    plot_h: float,
    w: int,
    ticks: list[float],
    y_of: Any,
    zero_y: float,
) -> list[str]:
    """Grid lines, y tick labels and the zero baseline shared by bar/line charts."""
    out: list[str] = []
    for tick in ticks:
        ty = y_of(tick)
        if abs(tick) > 1e-9:
            out.append(
                f'<line x1="{left}" y1="{ty:.1f}" x2="{w - right:.1f}" y2="{ty:.1f}" '
                'style="stroke:var(--line)" stroke-width="1"/>'
            )
        out.append(_svg_text(left - 8, ty + 4.5, L.format_number(tick), anchor="end", size=12))
    out.append(
        f'<line x1="{left}" y1="{zero_y:.1f}" x2="{w - right:.1f}" y2="{zero_y:.1f}" '
        'style="stroke:var(--muted);stroke-opacity:0.5" stroke-width="1.2"/>'
    )
    return out


def _bar_svg(title: str, cats: list[str], data: list[tuple[str, list[float]]]) -> str:
    values = [v for _, vals in data for v in vals]
    low, high, ticks, all_zero = _axis_setup(values)
    w, h = 760, 360
    left, right, top, bottom = 58, 14, 14, 48
    plot_w, plot_h = w - left - right, h - top - bottom
    n_cats = len(cats)
    n_series = len(data)
    group_w = plot_w / n_cats
    bar_w = max(2.5, min(46.0, group_w * 0.68 / n_series))

    def y_of(value: float) -> float:
        return top + (high - value) / (high - low) * plot_h

    zero_y = y_of(0.0)
    out = [_svg_open(w, h, f"柱状图：{title}")]
    out.extend(
        _axis_layer(
            left=left, right=right, top=top, plot_w=plot_w, plot_h=plot_h, w=w, ticks=ticks, y_of=y_of, zero_y=zero_y
        )
    )
    for i, cat in enumerate(cats):
        gx = left + i * group_w
        start = gx + (group_w - bar_w * n_series) / 2
        for j, (name, vals) in enumerate(data):
            value = vals[i]
            yv = y_of(value)
            height = abs(yv - zero_y)
            if height > 0.8:
                radius = min(3.0, bar_w / 2, height / 2)
                out.append(
                    f'<rect x="{start + j * bar_w:.1f}" y="{min(yv, zero_y):.1f}" width="{bar_w:.1f}" '
                    f'height="{height:.1f}" rx="{radius:.1f}" style="fill:var(--chart-{j % 6 + 1})">'
                    f'<title>{_esc(name)} · {_esc(cat)}：{_esc(L.format_number(value))}</title></rect>'
                )
    out.append(_x_labels(cats, x0=left, group_w=group_w, y=top + plot_h + 19))
    if all_zero:
        out.append(
            f'<text x="{left + plot_w / 2:.1f}" y="{top + plot_h / 2 + 5:.1f}" text-anchor="middle" '
            'font-size="16" style="fill:var(--muted);opacity:0.8">暂无数据（数值均为 0）</text>'
        )
    out.append("</svg>")
    return "".join(out)


def _line_svg(title: str, cats: list[str], data: list[tuple[str, list[float]]]) -> str:
    values = [v for _, vals in data for v in vals]
    low, high, ticks, all_zero = _axis_setup(values)
    w, h = 760, 360
    left, right, top, bottom = 58, 14, 14, 48
    plot_w, plot_h = w - left - right, h - top - bottom
    n_cats = len(cats)
    group_w = plot_w / n_cats

    def y_of(value: float) -> float:
        return top + (high - value) / (high - low) * plot_h

    def x_of(index: int) -> float:
        return left + (index + 0.5) * group_w

    zero_y = y_of(0.0)
    out = [_svg_open(w, h, f"折线图：{title}")]
    out.extend(
        _axis_layer(
            left=left, right=right, top=top, plot_w=plot_w, plot_h=plot_h, w=w, ticks=ticks, y_of=y_of, zero_y=zero_y
        )
    )
    for j, (name, vals) in enumerate(data):
        color = f"var(--chart-{j % 6 + 1})"
        if n_cats > 1:
            points = " ".join(f"{x_of(i):.1f},{y_of(vals[i]):.1f}" for i in range(n_cats))
            out.append(
                f'<polyline points="{points}" style="fill:none;stroke:{color};stroke-width:3;'
                'stroke-linejoin:round;stroke-linecap:round"/>'
            )
        for i in range(n_cats):
            out.append(
                f'<circle cx="{x_of(i):.1f}" cy="{y_of(vals[i]):.1f}" r="4.6" '
                f'style="fill:{color};stroke:var(--bg);stroke-width:2">'
                f'<title>{_esc(name)} · {_esc(cats[i])}：{_esc(L.format_number(vals[i]))}</title></circle>'
            )
    out.append(_x_labels(cats, x0=left, group_w=group_w, y=top + plot_h + 19))
    if all_zero:
        out.append(
            f'<text x="{left + plot_w / 2:.1f}" y="{top + plot_h / 2 + 5:.1f}" text-anchor="middle" '
            'font-size="16" style="fill:var(--muted);opacity:0.8">暂无数据（数值均为 0）</text>'
        )
    out.append("</svg>")
    return "".join(out)


def _pie_svg(title: str, cats: list[str], data: list[tuple[str, list[float]]]) -> tuple[str, str]:
    """Return ``(svg, legend_html)`` for a pie chart (first series only)."""
    _, vals = data[0]
    pos = [max(0.0, v) for v in vals]
    total = sum(pos)
    w, h = 360, 340
    cx, cy, radius = 180, 164, 126
    out = [_svg_open(w, h, f"饼图：{title}")]
    if total <= 0:
        out.append(
            f'<circle cx="{cx}" cy="{cy}" r="{radius}" style="fill:var(--surface);stroke:var(--line)" stroke-width="2"/>'
        )
        out.append(_svg_text(cx, cy + 6, "暂无数据", size=15))
    else:
        angle = -math.pi / 2
        for i, cat in enumerate(cats):
            value = pos[i]
            frac = value / total
            color = f"var(--chart-{i % 6 + 1})"
            pct = _fmt_pct(frac * 100.0)
            tip = f"<title>{_esc(cat)}：{_esc(L.format_number(value))}（{pct}）</title>"
            if frac <= 0:
                continue
            end = angle + frac * math.tau
            if frac >= 0.99999:
                out.append(
                    f'<circle cx="{cx}" cy="{cy}" r="{radius}" style="fill:{color};stroke:var(--bg)" '
                    f'stroke-width="2">{tip}</circle>'
                )
            else:
                x0 = cx + radius * math.cos(angle)
                y0 = cy + radius * math.sin(angle)
                x1 = cx + radius * math.cos(end)
                y1 = cy + radius * math.sin(end)
                large = 1 if frac > 0.5 else 0
                out.append(
                    f'<path d="M {cx} {cy} L {x0:.2f} {y0:.2f} A {radius} {radius} 0 {large} 1 {x1:.2f} {y1:.2f} Z" '
                    f'style="fill:{color};stroke:var(--bg)" stroke-width="2">{tip}</path>'
                )
            angle = end
    out.append("</svg>")

    legend: list[str] = []
    # When the values already sum to ~100 they are percentage points; showing
    # "58 · 58%" would be redundant, so the raw value is only kept for counts.
    show_raw = total > 0 and abs(total - 100.0) >= 0.5
    for i, cat in enumerate(cats):
        value = pos[i]
        pct = _fmt_pct(100.0 * value / total) if total > 0 else "0%"
        label = f"{L.format_number(value)} · {pct}" if show_raw else pct
        legend.append(
            f'<li><i style="background:var(--chart-{i % 6 + 1})" aria-hidden="true"></i>'
            f'<span class="pl-name">{_esc(cat)}</span>'
            f'<span class="pl-val">{_esc(label)}</span></li>'
        )
    return "".join(out), "".join(legend)


# ---------------------------------------------------------------------------
# Decorative motifs (pure CSS shapes, no images)
# ---------------------------------------------------------------------------
_MOTIF_BODIES: dict[str, str] = {
    "corner_bars": '<i class="c1"></i><i class="c2"></i><i class="c3"></i>',
    "dot_grid": '<i class="d1"></i><i class="d2"></i>',
    "ring": '<i class="r1"></i><i class="r2"></i><i class="r3"></i>',
    "line_grid": '<i class="l1"></i><i class="l2"></i>',
    "blob": '<i class="b1"></i><i class="b2"></i><i class="b3"></i>',
}


def _art_html(motif: str, *, hero: bool) -> str:
    body = _MOTIF_BODIES.get(motif)
    if not body:
        return ""
    variant = "hero" if hero else "content"
    return f'<div class="art art--{variant} m-{motif}" aria-hidden="true">{body}</div>'


# ---------------------------------------------------------------------------
# Static CSS. Theme tokens come from :func:`theme.preview_css_vars`; every
# length inside a slide is expressed in cqw so the card scales as one piece.
# ---------------------------------------------------------------------------
_BASE_CSS = r"""
*, *::before, *::after { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--ink); font-family: var(--font-body); line-height: 1.4; }
.toolbar { position: sticky; top: 0; z-index: 20; display: flex; align-items: center; justify-content: space-between; gap: 10px 20px; flex-wrap: wrap; padding: 10px clamp(14px, 3vw, 34px); background: var(--surface); border-bottom: 1px solid var(--line); color: var(--ink); }
.tb-brand { display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1 1 auto; }
.tb-mark { flex: none; width: 9px; height: 22px; border-radius: 3px; background: linear-gradient(180deg, var(--primary), var(--accent)); }
.tb-title { margin: 0; font-family: var(--font-title); font-size: clamp(14px, 1.4vw, 18px); font-weight: 700; line-height: 1.3; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 46vw; }
.tb-sub { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 26vw; }
.tb-meta { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 12px; color: var(--muted); white-space: nowrap; }
.tb-skill { padding: 3px 10px; border-radius: 999px; background: var(--bg); border: 1px solid var(--line); color: var(--ink); font-weight: 600; }
.tb-count { font-variant-numeric: tabular-nums; }
.deck { max-width: 1280px; margin: 0 auto; padding: clamp(14px, 2.4vw, 30px) clamp(10px, 2.6vw, 32px) 30px; display: flex; flex-direction: column; gap: clamp(14px, 2vw, 26px); }
.deck-end { max-width: 1280px; margin: 0 auto; padding: 0 16px 34px; text-align: center; font-size: 12px; color: var(--muted); letter-spacing: .02em; }
@media (max-width: 720px) { .tb-sub, .tb-hint { display: none; } }

/* ---------- slide card ---------- */
.slide { --r: 1.3cqw; position: relative; width: 100%; aspect-ratio: 16 / 9; container-type: inline-size; overflow: hidden; background: var(--bg); color: var(--ink); border: 1px solid var(--line); border-radius: 14px; box-shadow: 0 14px 36px rgba(6, 12, 24, .14); font-family: var(--font-body); line-height: 1.4; }
.slide[data-layout="cover"], .slide[data-layout="section"], .slide[data-layout="closing"] { background: var(--cover-bg); color: var(--cover-ink); border-color: transparent; }
.slide[data-layout="quote"] { background: var(--surface); }
.slide h2, .slide h3, .slide p, .slide ul, .slide ol, .slide blockquote { margin: 0; padding: 0; }
.slide ul, .slide ol { list-style: none; }
.slide svg { display: block; }
.slide svg text { font-family: var(--font-body); }
.slide[data-layout="closing"] .art { opacity: .42; }

/* ---------- decorative motifs ---------- */
.art { position: absolute; inset: 0; z-index: 0; overflow: hidden; pointer-events: none; }
.art i { position: absolute; display: block; }
.m-corner_bars .c1 { background: var(--accent); }
.m-corner_bars .c2 { background: var(--accent); opacity: .3; }
.m-corner_bars .c3 { background: var(--accent); opacity: .75; border-radius: 999px; }
.art--hero.m-corner_bars .c1 { right: 3.0cqw; top: 8.6cqw; width: 1.15cqw; height: 29cqw; border-radius: 0.6cqw; }
.art--hero.m-corner_bars .c2 { right: 6.4cqw; top: 13.2cqw; width: 8.6cqw; height: 20cqw; border-radius: 1.3cqw; }
.art--hero.m-corner_bars .c3 { right: 8.0cqw; bottom: 8.4cqw; width: 2.3cqw; height: 2.3cqw; }
.art--content.m-corner_bars .c1 { right: 0; top: 0; width: 17cqw; height: 0.9cqw; border-radius: 0 0 0 0.5cqw; opacity: 1; }
.art--content.m-corner_bars .c2 { right: 0; top: 0; width: 0.9cqw; height: 17cqw; border-radius: 0 0 0 0.5cqw; opacity: 1; }
.art--content.m-corner_bars .c3 { right: 2.3cqw; top: 2.5cqw; width: 0.9cqw; height: 0.9cqw; opacity: 1; }

.m-dot_grid .d1, .m-dot_grid .d2 { background-image: radial-gradient(circle, var(--accent) 0.14cqw, transparent 0.18cqw); background-size: 1.8cqw 1.8cqw; }
.art--hero.m-dot_grid .d1 { right: 3.6cqw; top: 9.6cqw; width: 27cqw; height: 31cqw; opacity: .62; }
.art--hero.m-dot_grid .d2 { right: 9.0cqw; bottom: 6.4cqw; width: 12cqw; height: 11cqw; opacity: .3; background-size: 1.6cqw 1.6cqw; }
.art--content.m-dot_grid .d1 { right: 2.2cqw; top: 2.0cqw; width: 12.5cqw; height: 6.4cqw; opacity: .38; background-size: 1.5cqw 1.5cqw; }
.art--content.m-dot_grid .d2 { display: none; }

.art--hero.m-ring .r1 { right: 2.4cqw; top: 50%; width: 29cqw; height: 29cqw; margin-top: -14.5cqw; border-radius: 50%; border: 0.55cqw solid var(--accent); opacity: .82; }
.art--hero.m-ring .r2 { right: 7.2cqw; top: 50%; width: 20cqw; height: 20cqw; margin-top: -10cqw; border-radius: 50%; border: 0.5cqw solid var(--cover-muted); opacity: .5; }
.art--hero.m-ring .r3 { right: 11.9cqw; top: 50%; width: 10.4cqw; height: 10.4cqw; margin-top: -5.2cqw; border-radius: 50%; background: var(--accent); opacity: .22; }
.art--content.m-ring .r1 { right: -8.2cqw; top: -10.4cqw; width: 25cqw; height: 25cqw; border-radius: 50%; border: 0.5cqw solid var(--primary); opacity: .16; }
.art--content.m-ring .r2 { right: -3.8cqw; top: -6.0cqw; width: 16cqw; height: 16cqw; border-radius: 50%; border: 0.5cqw solid var(--accent); opacity: .3; }
.art--content.m-ring .r3 { right: 0; top: -2.2cqw; width: 8cqw; height: 8cqw; border-radius: 50%; background: var(--accent); opacity: .16; }

.art--hero.m-line_grid .l1 { right: 3.8cqw; top: 7.4cqw; width: 24cqw; height: 35cqw; background-image: linear-gradient(var(--accent) 0.09cqw, transparent 0.09cqw), linear-gradient(90deg, var(--accent) 0.09cqw, transparent 0.09cqw); background-size: 2.9cqw 2.9cqw; opacity: .3; }
.art--hero.m-line_grid .l2 { right: 3.8cqw; top: 7.4cqw; width: 24cqw; height: 35cqw; border: 0.34cqw solid var(--accent); opacity: .55; }
.art--content.m-line_grid .l1 { right: 0; top: 0; width: 20cqw; height: 11cqw; background-image: linear-gradient(var(--primary) 0.08cqw, transparent 0.08cqw), linear-gradient(90deg, var(--primary) 0.08cqw, transparent 0.08cqw); background-size: 2.5cqw 2.5cqw; opacity: .22; }
.art--content.m-line_grid .l2 { right: 0; top: 0; width: 8.4cqw; height: 0.9cqw; background: var(--accent); opacity: .85; }

.m-blob .b1 { border-radius: 50%; background: var(--accent); }
.m-blob .b2 { border-radius: 50%; background: var(--cover-muted); }
.m-blob .b3 { background: var(--accent); }
.art--hero.m-blob .b1 { right: 3.6cqw; top: 8.6cqw; width: 27cqw; height: 27cqw; opacity: .3; }
.art--hero.m-blob .b2 { right: 9.6cqw; top: 21cqw; width: 18cqw; height: 18cqw; opacity: .22; }
.art--hero.m-blob .b3 { right: 13.4cqw; top: 12.6cqw; width: 8.2cqw; height: 8.2cqw; border-radius: 2.0cqw; opacity: .72; transform: rotate(12deg); }
.art--content.m-blob .b1 { right: -7cqw; bottom: -9cqw; width: 25cqw; height: 25cqw; opacity: .14; }
.art--content.m-blob .b2 { right: 9cqw; bottom: -11cqw; width: 16cqw; height: 16cqw; opacity: .1; }
.art--content.m-blob .b3 { display: none; }

/* ---------- stage & shared slide chrome ---------- */
.stage { position: absolute; inset: 0; z-index: 2; display: flex; flex-direction: column; padding: 4.4cqw 5.6cqw 2.8cqw; }
.s-body { flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column; justify-content: center; padding-top: 1.4cqw; overflow: hidden; }
.s-body--fill { justify-content: stretch; }
.s-head { display: flex; align-items: flex-start; gap: 2.1cqw; flex: none; }
.s-head-bar { flex: none; width: 0.9cqw; align-self: stretch; min-height: 4.4cqw; border-radius: 0.5cqw; background: linear-gradient(180deg, var(--primary), var(--accent)); }
.s-head-txt { flex: 1 1 auto; min-width: 0; }
.s-title { font-family: var(--font-title); font-weight: 700; color: var(--ink); line-height: 1.18; letter-spacing: .01em; overflow-wrap: anywhere; }
.s-sub { color: var(--muted); line-height: 1.35; margin-top: 0.7cqw; overflow-wrap: anywhere; }
.s-foot { flex: none; display: flex; justify-content: space-between; align-items: baseline; gap: 2cqw; border-top: 0.1cqw solid var(--line); padding-top: 1.0cqw; margin-top: 1.2cqw; font-size: 1.04cqw; color: var(--muted); letter-spacing: .02em; }
.s-foot .foot-r { font-variant-numeric: tabular-nums; white-space: nowrap; }
.s-foot--plain { border-top-color: transparent; padding-top: 0; margin-top: 0.4cqw; }
.s-foot--dim { color: var(--cover-muted); }
.s-source { flex: none; text-align: right; font-size: 0.98cqw; color: var(--muted); margin-top: 0.9cqw; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.s-source--dim { color: var(--cover-muted); }

/* ---------- cover ---------- */
.stage--cover { padding: 6.2cqw 6.8cqw 3.0cqw; }
.stage--cover .cv-wrap { width: 62cqw; max-width: 100%; }
.cv-kicker { font-size: 1.38cqw; font-weight: 700; letter-spacing: .16em; color: var(--accent); margin-bottom: 2.2cqw; }
.cv-title { font-family: var(--font-title); font-weight: 700; color: var(--cover-ink); line-height: 1.16; letter-spacing: .01em; overflow-wrap: anywhere; }
.cv-rule { width: 5.2cqw; height: 0.55cqw; border-radius: 999px; background: var(--accent); margin: 2.4cqw 0 2.0cqw; }
.cv-sub { color: var(--cover-muted); line-height: 1.5; max-width: 54cqw; overflow-wrap: anywhere; }
.cv-meta { margin-top: 3.0cqw; display: flex; align-items: center; gap: 1.5cqw; font-size: 1.18cqw; color: var(--cover-muted); letter-spacing: .03em; }
.cv-meta-dot { flex: none; width: 0.42cqw; height: 0.42cqw; border-radius: 50%; background: var(--accent); }

/* ---------- agenda ---------- */
.ag-list { display: flex; flex-direction: column; }
.ag-row { display: flex; align-items: center; gap: 2.0cqw; }
.ag-badge { flex: none; width: 3.5cqw; height: 3.5cqw; border-radius: 50%; background: var(--primary); color: var(--on-primary); display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 1.32cqw; font-variant-numeric: tabular-nums; letter-spacing: .02em; }
.ag-txt { color: var(--ink); line-height: 1.32; overflow-wrap: anywhere; flex: 1 1 auto; min-width: 0; }

/* ---------- section ---------- */
.stage--section { padding: 5.6cqw 6.8cqw 3.0cqw; }
.stage--section .sec-wrap { width: 62cqw; max-width: 100%; }
.sec-num { font-family: var(--font-title); font-weight: 800; color: var(--accent); line-height: 0.94; letter-spacing: .02em; opacity: .95; }
.sec-title { font-family: var(--font-title); color: var(--cover-ink); font-weight: 700; line-height: 1.16; margin-top: 1.4cqw; overflow-wrap: anywhere; }
.sec-rule { width: 4.8cqw; height: 0.52cqw; border-radius: 999px; background: var(--accent); margin: 2.2cqw 0 1.8cqw; }
.sec-sub { color: var(--cover-muted); line-height: 1.48; overflow-wrap: anywhere; }
.sec-items { display: flex; flex-direction: column; margin-top: 2.8cqw; }
.sec-item { display: flex; align-items: flex-start; gap: 1.2cqw; color: var(--cover-muted); line-height: 1.38; overflow-wrap: anywhere; }
.sec-dot { flex: none; width: 0.58cqw; height: 0.58cqw; border-radius: 50%; background: var(--accent); margin-top: 0.58cqw; }

/* ---------- bullets ---------- */
.bl-list { display: flex; flex-direction: column; }
.bl-row { display: flex; align-items: flex-start; gap: 1.5cqw; }
.bl-dot { flex: none; width: 0.74cqw; height: 0.74cqw; border-radius: 50%; background: var(--accent); }
.bl-txt { flex: 1 1 auto; min-width: 0; color: var(--ink); line-height: 1.34; overflow-wrap: anywhere; text-wrap: balance; }

/* ---------- two_col ---------- */
.cards { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 3.2cqw; flex: 1 1 auto; min-height: 0; }
.card { background: var(--surface); border: 0.09cqw solid var(--line); border-radius: var(--r); padding: 2.9cqw 3.0cqw; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
.card-head { display: flex; align-items: center; gap: 1.2cqw; flex: none; margin-bottom: 1.9cqw; }
.card-bar { flex: none; width: 0.5cqw; height: 2.5cqw; border-radius: 999px; background: var(--accent); }
.card-title { font-family: var(--font-title); font-weight: 700; color: var(--primary); line-height: 1.22; overflow-wrap: anywhere; }
.card-list { display: flex; flex-direction: column; }
.card-row { display: flex; align-items: flex-start; gap: 1.15cqw; }
.c-dot { flex: none; width: 0.56cqw; height: 0.56cqw; border-radius: 50%; background: var(--accent); }
.card-txt { flex: 1 1 auto; min-width: 0; color: var(--ink); line-height: 1.34; overflow-wrap: anywhere; text-wrap: balance; }

/* ---------- chart ---------- */
.chart-grid { display: grid; grid-template-columns: minmax(0, 1.62fr) minmax(0, 1fr); gap: 2.8cqw; flex: 1 1 auto; min-height: 0; align-items: stretch; }
.chart-grid--full { grid-template-columns: minmax(0, 1fr); }
.chart-main { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.chart-head { flex: none; display: flex; align-items: baseline; gap: 1.2cqw; flex-wrap: wrap; margin-bottom: 0.4cqw; }
.chart-title { font-family: var(--font-title); font-weight: 700; color: var(--ink); line-height: 1.2; overflow-wrap: anywhere; }
.chart-unit { font-size: 1.05cqw; color: var(--muted); white-space: nowrap; }
.chart-canvas { flex: 1 1 auto; min-height: 0; display: flex; align-items: center; justify-content: center; }
.chart-canvas svg { width: 100%; height: 100%; }
.legend { flex: none; display: flex; flex-wrap: wrap; gap: 0.6cqw 2.2cqw; padding-top: 0.5cqw; }
.legend li { display: flex; align-items: center; gap: 0.7cqw; font-size: 1.08cqw; color: var(--muted); min-width: 0; }
.legend i { flex: none; width: 0.95cqw; height: 0.95cqw; border-radius: 0.25cqw; }
.legend span { overflow-wrap: anywhere; }
.insights { background: var(--surface); border: 0.09cqw solid var(--line); border-radius: var(--r); padding: 2.6cqw 2.7cqw; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
.ins-head { flex: none; display: flex; align-items: center; gap: 1.1cqw; margin-bottom: 1.7cqw; }
.ins-bar { flex: none; width: 0.5cqw; height: 2.2cqw; border-radius: 999px; background: var(--accent); }
.ins-title { font-family: var(--font-title); font-weight: 700; font-size: 1.45cqw; color: var(--primary); }
.ins-list { display: flex; flex-direction: column; }
.ins-row { display: flex; align-items: flex-start; gap: 1.1cqw; }
.ins-dot { flex: none; width: 0.56cqw; height: 0.56cqw; border-radius: 50%; background: var(--accent); }
.ins-txt { flex: 1 1 auto; min-width: 0; color: var(--ink); line-height: 1.36; overflow-wrap: anywhere; text-wrap: balance; }
.pie-wrap { flex: 1 1 auto; min-height: 0; display: flex; align-items: center; gap: 2.2cqw; width: 100%; }
.pie-fig { flex: 0 0 44%; min-width: 0; height: 100%; display: flex; align-items: center; justify-content: center; }
.pie-fig svg { width: 100%; height: 100%; max-height: 100%; }
.pie-legend { flex: 1 1 56%; min-width: 0; display: flex; flex-direction: column; gap: 0.9cqw; max-height: 100%; overflow: hidden; }
.pie-legend li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 0.9cqw; font-size: 1.06cqw; color: var(--ink); }
.pie-legend i { flex: none; width: 0.9cqw; height: 0.9cqw; border-radius: 0.24cqw; }
.pie-legend .pl-name { color: var(--ink); line-height: 1.3; overflow-wrap: anywhere; }
.pie-legend .pl-val { color: var(--muted); white-space: nowrap; font-variant-numeric: tabular-nums; font-size: 0.98cqw; }

/* ---------- table ---------- */
.tbl-box { flex: 1 1 auto; min-height: 0; display: flex; align-items: center; justify-content: center; }
.tbl-wrap { width: 100%; border: 0.09cqw solid var(--line); border-radius: var(--r); overflow: hidden; background: var(--bg); }
.tbl { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; line-height: 1.3; }
.tbl th { background: var(--primary); color: var(--on-primary); font-weight: 700; text-align: left; vertical-align: middle; padding: 0.48cqw 0.95cqw; overflow-wrap: anywhere; }
.tbl td { color: var(--ink); vertical-align: middle; padding: 0.48cqw 0.95cqw; border-bottom: 0.07cqw solid var(--line); overflow-wrap: anywhere; }
.tbl tbody tr:nth-child(even) { background: var(--surface); }
.tbl tbody tr:last-child td { border-bottom: 0; }

/* ---------- stats ---------- */
.stats-grid { display: flex; gap: 2.2cqw; flex: 1 1 auto; min-height: 0; align-items: stretch; }
.stat-card { flex: 1 1 0; min-width: 0; background: var(--surface); border: 0.09cqw solid var(--line); border-radius: var(--r); padding: 3.0cqw 2.7cqw; display: flex; flex-direction: column; justify-content: center; overflow: hidden; }
.stat-bar { flex: none; width: 3.4cqw; height: 0.5cqw; border-radius: 999px; background: var(--accent); margin-bottom: 2.4cqw; }
.stat-val { font-family: var(--font-title); font-weight: 700; color: var(--primary); line-height: 1.08; letter-spacing: .01em; overflow-wrap: anywhere; }
.stat-lab { color: var(--ink); font-weight: 700; line-height: 1.28; margin-top: 1.0cqw; overflow-wrap: anywhere; text-wrap: balance; }
.stat-note { color: var(--muted); line-height: 1.35; margin-top: 0.8cqw; overflow-wrap: anywhere; text-wrap: balance; }

/* ---------- quote ---------- */
.stage--quote { padding: 4.4cqw 5.6cqw 2.8cqw; }
.stage--quote .q-wrap { width: 80cqw; max-width: 100%; margin: 0 auto; }
.q-eyebrow { display: flex; align-items: center; gap: 1.1cqw; flex: none; color: var(--primary); font-size: 1.32cqw; font-weight: 700; letter-spacing: .06em; margin-bottom: 2.6cqw; }
.q-eyebrow i { flex: none; width: 0.5cqw; height: 2.0cqw; border-radius: 999px; background: var(--accent); }
.q-eyebrow .q-sub { font-style: normal; font-weight: 400; color: var(--muted); letter-spacing: .02em; font-size: 1.15cqw; }
.q-mark { font-family: Georgia, "Times New Roman", "SimSun", serif; font-size: 13cqw; line-height: 0.6; height: 5.4cqw; color: var(--accent); opacity: .55; }
.q-text { font-family: var(--font-title); color: var(--ink); line-height: 1.36; letter-spacing: .01em; overflow-wrap: anywhere; }
.q-by { display: flex; align-items: center; gap: 1.1cqw; margin-top: 2.4cqw; }
.q-by i { flex: none; width: 2.8cqw; height: 0.16cqw; border-radius: 999px; background: var(--accent); }
.q-by b { color: var(--ink); font-size: 1.44cqw; font-weight: 700; }
.q-by span { color: var(--muted); font-size: 1.24cqw; }

/* ---------- closing ---------- */
.stage--closing { padding: 5.6cqw 7.0cqw 3.0cqw; align-items: center; text-align: center; }
.stage--closing .s-body { align-items: center; width: 100%; }
.stage--closing .cl-wrap { width: 74cqw; max-width: 100%; margin: 0 auto; }
.stage--closing .s-foot { align-self: stretch; }
.cl-title { font-family: var(--font-title); font-weight: 700; color: var(--cover-ink); line-height: 1.14; letter-spacing: .02em; overflow-wrap: anywhere; }
.cl-rule { width: 4.8cqw; height: 0.55cqw; border-radius: 999px; background: var(--accent); margin: 2.4cqw auto 2.0cqw; }
.cl-sub { color: var(--cover-muted); line-height: 1.5; max-width: 58cqw; margin: 0 auto; overflow-wrap: anywhere; }
.cl-items { display: flex; flex-wrap: wrap; justify-content: center; gap: 1.0cqw 2.6cqw; margin-top: 2.6cqw; color: var(--cover-muted); font-size: 1.25cqw; }
.cl-items li { display: flex; align-items: center; gap: 0.8cqw; }
.cl-items i { flex: none; width: 0.55cqw; height: 0.55cqw; border-radius: 50%; background: var(--accent); }
.cl-contact { margin-top: 1.8cqw; color: var(--accent); font-size: 1.25cqw; font-weight: 600; overflow-wrap: anywhere; }

/* ---------- print ---------- */
@media print {
  @page { size: 13.333in 7.5in; margin: 0; }
  html, body { background: #ffffff; }
  .toolbar, .deck-end { display: none !important; }
  .deck { display: block; max-width: none; margin: 0; padding: 0; }
  .slide { width: 13.333in; height: 7.5in; aspect-ratio: auto; border: 0; border-radius: 0; box-shadow: none; page-break-after: always; break-after: page; page-break-inside: avoid; break-inside: avoid; }
  .slide:last-child { page-break-after: auto; break-after: auto; }
}
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
}
"""


# ---------------------------------------------------------------------------
# HTML builder
# ---------------------------------------------------------------------------
class _Builder:
    """Turn a normalised deck plan into the preview HTML document."""

    def __init__(self, plan: dict[str, Any], theme: dict[str, Any], skill: dict[str, Any] | None = None) -> None:
        self.plan = plan
        self.theme = theme
        self.skill = skill if isinstance(skill, dict) else None
        self.slides: list[dict[str, Any]] = list(plan.get("slides") or [])
        self.total = len(self.slides)
        self.warnings: list[str] = list(plan.get("warnings") or [])
        self.footer = L.footer_label(plan.get("title") or "", self.skill)
        self.plain_label = L.skill_name(self.skill) or "MiniWorkBuddy"
        self.radius = _RADIUS_CQW.get(theme.get("radius", "md"), "1.3cqw")

    # -- shared chrome -----------------------------------------------------
    def _warn(self, slide: dict[str, Any], message: str) -> None:
        page = slide.get("page") or 0
        self.warnings.append(f"第 {page} 页：{message}")

    def _fit_warn(self, slide: dict[str, Any], result: Any, label: str) -> None:
        if not getattr(result, "fits", True):
            self._warn(slide, f"{label}内容较多，预览已压缩到最小字号，建议精简文字。")

    def _footer(self, slide: dict[str, Any], *, plain: bool = False, dim: bool = False) -> str:
        if plain:
            return (
                f'<div class="s-foot s-foot--plain s-foot--dim">'
                f'<span class="foot-l">{_esc(self.plain_label)}</span></div>'
            )
        page = int(slide.get("page") or 1)
        cls = "s-foot s-foot--dim" if dim else "s-foot"
        return (
            f'<div class="{cls}"><span class="foot-l">{_esc(self.footer)}</span>'
            f'<span class="foot-r">{page:02d} / {self.total:02d}</span></div>'
        )

    def _stage(
        self,
        slide: dict[str, Any],
        body: str,
        *,
        stage_cls: str = "",
        head: str = "",
        dim: bool = False,
        plain: bool = False,
    ) -> str:
        parts: list[str] = []
        if head:
            parts.append(head)
        parts.append(body)
        source = L.source_text(slide.get("source"))
        if source:
            src_cls = "s-source s-source--dim" if dim else "s-source"
            parts.append(f'<div class="{src_cls}">{_esc(source)}</div>')
        parts.append(self._footer(slide, plain=plain, dim=dim))
        cls = f"stage {stage_cls}".strip()
        return f'<div class="{cls}">{"".join(parts)}</div>'

    def _head(self, slide: dict[str, Any]) -> str:
        title = slide.get("title") or ""
        subtitle = slide.get("subtitle") or ""
        if not title and not subtitle:
            return ""
        parts = ['<div class="s-head"><span class="s-head-bar" aria-hidden="true"></span><div class="s-head-txt">']
        if title:
            fit = L.fit_text(
                title, width_in=11.3, height_in=1.34, max_pt=30, min_pt=17, line_spacing=1.18, bold=True, max_lines=2
            )
            self._fit_warn(slide, fit, "标题")
            parts.append(f'<h2 class="s-title" style="font-size:{_pt(fit.size)}">{_esc(title)}</h2>')
        if subtitle:
            fit = L.fit_text(
                subtitle, width_in=11.3, height_in=0.72, max_pt=14, min_pt=10.5, line_spacing=1.32, max_lines=2
            )
            self._fit_warn(slide, fit, "副标题")
            parts.append(f'<p class="s-sub" style="font-size:{_pt(fit.size)}">{_esc(subtitle)}</p>')
        parts.append("</div></div>")
        return "".join(parts)

    # -- layouts -----------------------------------------------------------
    def _cover(self, slide: dict[str, Any]) -> str:
        title = slide.get("title") or self.plan.get("title") or L.DEFAULT_DECK_TITLE
        parts: list[str] = []
        if slide.get("kicker"):
            parts.append(f'<div class="cv-kicker">{_esc(slide["kicker"])}</div>')
        fit = L.fit_text(title, width_in=7.8, height_in=2.6, max_pt=42, min_pt=26, line_spacing=1.16, bold=True, max_lines=3)
        self._fit_warn(slide, fit, "封面标题")
        parts.append(f'<h2 class="cv-title" style="font-size:{_pt(fit.size)}">{_esc(title)}</h2>')
        parts.append('<div class="cv-rule" aria-hidden="true"></div>')
        if slide.get("subtitle"):
            sub_fit = L.fit_text(
                slide["subtitle"], width_in=7.4, height_in=1.1, max_pt=16, min_pt=11, line_spacing=1.45, max_lines=2
            )
            self._fit_warn(slide, sub_fit, "封面副标题")
            parts.append(f'<p class="cv-sub" style="font-size:{_pt(sub_fit.size)}">{_esc(slide["subtitle"])}</p>')
        meta = " · ".join(part for part in (slide.get("author"), slide.get("date")) if part)
        if meta:
            parts.append(
                f'<div class="cv-meta"><span class="cv-meta-dot" aria-hidden="true"></span><span>{_esc(meta)}</span></div>'
            )
        body = f'<div class="s-body"><div class="cv-wrap">{"".join(parts)}</div></div>'
        return self._stage(slide, body, stage_cls="stage--cover", dim=True, plain=True)

    def _agenda(self, slide: dict[str, Any]) -> str:
        head = self._head(slide)
        items = list(slide.get("items") or [L.PLACEHOLDER_AGENDA])
        plan = L.plan_rows(
            items, width_in=10.2, height_in=4.05, max_pt=22, min_pt=13, line_spacing=1.32, gap_ratio=0.86, extra_gap_ratio=0.9
        )
        self._fit_warn(slide, plan, "议程")
        rows = "".join(
            f'<li class="ag-row"><span class="ag-badge" aria-hidden="true">{index:02d}</span>'
            f'<span class="ag-txt" style="font-size:{_pt(plan.size)}">{_esc(item)}</span></li>'
            for index, item in enumerate(items, 1)
        )
        body = f'<div class="s-body"><ol class="ag-list" style="gap:{_in(plan.gap)}">{rows}</ol></div>'
        return self._stage(slide, body, head=head)

    def _section(self, slide: dict[str, Any]) -> str:
        title = slide.get("title") or L.SECTION_TITLE
        number = slide.get("number") or f"{int(slide.get('page') or 1):02d}"
        num_cqw = 8.6 if len(number) <= 2 else (6.6 if len(number) == 3 else 4.8)
        parts = [f'<div class="sec-num" aria-hidden="true" style="font-size:{num_cqw:.2f}cqw">{_esc(number)}</div>']
        fit = L.fit_text(title, width_in=8.0, height_in=2.0, max_pt=40, min_pt=25, line_spacing=1.16, bold=True, max_lines=2)
        self._fit_warn(slide, fit, "章节标题")
        parts.append(f'<h2 class="sec-title" style="font-size:{_pt(fit.size)}">{_esc(title)}</h2>')
        parts.append('<div class="sec-rule" aria-hidden="true"></div>')
        if slide.get("subtitle"):
            sub_fit = L.fit_text(
                slide["subtitle"], width_in=8.0, height_in=1.0, max_pt=16, min_pt=11, line_spacing=1.45, max_lines=2
            )
            self._fit_warn(slide, sub_fit, "章节副标题")
            parts.append(f'<p class="sec-sub" style="font-size:{_pt(sub_fit.size)}">{_esc(slide["subtitle"])}</p>')
        items = list(slide.get("items") or [])
        if items:
            plan = L.plan_rows(
                items, width_in=7.8, height_in=2.2, max_pt=15, min_pt=11, line_spacing=1.36, gap_ratio=0.6, extra_gap_ratio=0.45
            )
            self._fit_warn(slide, plan, "章节要点")
            rows = "".join(
                f'<li class="sec-item"><span class="sec-dot" aria-hidden="true"></span>'
                f'<span style="font-size:{_pt(plan.size)}">{_esc(item)}</span></li>'
                for item in items
            )
            parts.append(f'<ul class="sec-items" style="gap:{_in(plan.gap)}">{rows}</ul>')
        body = f'<div class="s-body"><div class="sec-wrap">{"".join(parts)}</div></div>'
        return self._stage(slide, body, stage_cls="stage--section", dim=True)

    def _bullets(self, slide: dict[str, Any]) -> str:
        head = self._head(slide)
        items = list(slide.get("bullets") or [L.PLACEHOLDER_BULLET])
        plan = L.plan_rows(
            items, width_in=10.7, height_in=4.05, max_pt=22, min_pt=13, line_spacing=1.34, gap_ratio=0.78, extra_gap_ratio=0.55
        )
        self._fit_warn(slide, plan, "要点")
        rows: list[str] = []
        for item in items:
            dot_top = max(0.2, 0.0698 * plan.size - 0.37)
            rows.append(
                f'<li class="bl-row"><span class="bl-dot" style="margin-top:{dot_top:.2f}cqw" aria-hidden="true"></span>'
                f'<span class="bl-txt" style="font-size:{_pt(plan.size)}">{_esc(item)}</span></li>'
            )
        body = f'<div class="s-body"><ul class="bl-list" style="gap:{_in(plan.gap)}">{"".join(rows)}</ul></div>'
        return self._stage(slide, body, head=head)

    def _two_col(self, slide: dict[str, Any]) -> str:
        head = self._head(slide)
        columns = [
            slide.get("left") if isinstance(slide.get("left"), dict) else {},
            slide.get("right") if isinstance(slide.get("right"), dict) else {},
        ]
        cards: list[str] = []
        for col in columns:
            heading = col.get("heading") or "要点"
            items = list(col.get("items") or [L.PLACEHOLDER_COLUMN])
            heading_fit = L.fit_text(
                heading, width_in=4.5, height_in=0.95, max_pt=19, min_pt=13, line_spacing=1.22, bold=True, max_lines=2
            )
            self._fit_warn(slide, heading_fit, "分栏标题")
            plan = L.plan_rows(
                items, width_in=4.45, height_in=2.85, max_pt=16, min_pt=10.5, line_spacing=1.34, gap_ratio=0.64, extra_gap_ratio=0.5
            )
            self._fit_warn(slide, plan, "分栏要点")
            rows: list[str] = []
            for item in items:
                dot_top = max(0.2, 0.0698 * plan.size - 0.28)
                rows.append(
                    f'<li class="card-row"><span class="c-dot" style="margin-top:{dot_top:.2f}cqw" aria-hidden="true"></span>'
                    f'<span class="card-txt" style="font-size:{_pt(plan.size)}">{_esc(item)}</span></li>'
                )
            cards.append(
                '<div class="card"><div class="card-head"><span class="card-bar" aria-hidden="true"></span>'
                f'<h3 class="card-title" style="font-size:{_pt(heading_fit.size)}">{_esc(heading)}</h3></div>'
                f'<ul class="card-list" style="gap:{_in(plan.gap)}">{"".join(rows)}</ul></div>'
            )
        body = f'<div class="s-body s-body--fill"><div class="cards">{"".join(cards)}</div></div>'
        return self._stage(slide, body, head=head)

    def _chart(self, slide: dict[str, Any]) -> str:
        head = self._head(slide)
        chart = slide.get("chart") if isinstance(slide.get("chart"), dict) else {}
        cats, data = _clean_chart_data(chart.get("categories"), chart.get("series"))
        ctype = chart.get("type") if chart.get("type") in ("bar", "line", "pie") else "bar"
        title = L.clean_text(chart.get("title")) or "图表"
        unit = L.clean_text(chart.get("unit"))
        insights = list(slide.get("insights") or [])

        title_fit = L.fit_text(
            title, width_in=6.3 if insights else 10.6, height_in=0.92, max_pt=18, min_pt=12.5,
            line_spacing=1.22, bold=True, max_lines=2,
        )
        self._fit_warn(slide, title_fit, "图表标题")
        unit_html = f'<span class="chart-unit">单位：{_esc(unit)}</span>' if unit else ""
        chart_head = (
            f'<div class="chart-head"><h3 class="chart-title" style="font-size:{_pt(title_fit.size)}">{_esc(title)}</h3>'
            f"{unit_html}</div>"
        )

        if ctype == "pie":
            svg, legend = _pie_svg(title, cats, data)
            figure = f'<div class="pie-wrap"><div class="pie-fig">{svg}</div><ul class="pie-legend">{legend}</ul></div>'
        elif ctype == "line":
            figure = f'<div class="chart-canvas">{_line_svg(title, cats, data)}</div>{_series_legend(data)}'
        else:
            figure = f'<div class="chart-canvas">{_bar_svg(title, cats, data)}</div>{_series_legend(data)}'
        main = f'<div class="chart-main">{chart_head}{figure}</div>'

        side = ""
        if insights:
            plan = L.plan_rows(
                insights, width_in=3.25, height_in=3.35, max_pt=15.5, min_pt=11, line_spacing=1.36, gap_ratio=0.7, extra_gap_ratio=0.5
            )
            self._fit_warn(slide, plan, "图表洞察")
            rows: list[str] = []
            for item in insights:
                dot_top = max(0.2, 0.0698 * plan.size - 0.28)
                rows.append(
                    f'<li class="ins-row"><span class="ins-dot" style="margin-top:{dot_top:.2f}cqw" aria-hidden="true"></span>'
                    f'<span class="ins-txt" style="font-size:{_pt(plan.size)}">{_esc(item)}</span></li>'
                )
            side = (
                '<aside class="insights" aria-label="关键洞察"><div class="ins-head">'
                '<span class="ins-bar" aria-hidden="true"></span><h3 class="ins-title">关键洞察</h3></div>'
                f'<ul class="ins-list" style="gap:{_in(plan.gap)}">{"".join(rows)}</ul></aside>'
            )
        grid_cls = "chart-grid" if insights else "chart-grid chart-grid--full"
        body = f'<div class="s-body s-body--fill"><div class="{grid_cls}">{main}{side}</div></div>'
        return self._stage(slide, body, head=head)

    def _table(self, slide: dict[str, Any]) -> str:
        head = self._head(slide)
        table = slide.get("table") if isinstance(slide.get("table"), dict) else {}
        headers = [L.clean_text(h) for h in (table.get("headers") or [])]
        headers = [h for h in headers if h] or ["项目", "内容"]
        rows: list[list[str]] = []
        for raw_row in table.get("rows") or []:
            if isinstance(raw_row, (list, tuple)):
                cells = [L.clean_text(cell) for cell in raw_row]
                cells = (cells + [""] * len(headers))[: len(headers)]
                rows.append(cells)
        if not rows:
            rows = [[L.PLACEHOLDER_TABLE] + ["—"] * (len(headers) - 1)]

        plan = L.plan_table(
            headers, rows, width_in=L.CONTENT_W, height_in=4.05, max_pt=15, min_pt=10,
            pad_x=0.13, pad_y=0.06, line_spacing=1.3, min_row_h=0.42, header_min_h=0.46,
        )
        if not plan.fits:
            self._warn(slide, "表格内容较多，预览已压缩到最小字号，建议精简文字。")
        col_total = sum(plan.col_widths) or 1.0
        cols = "".join(f'<col style="width:{width / col_total * 100:.2f}%">' for width in plan.col_widths)
        ths = "".join(f'<th scope="col">{_esc(h)}</th>' for h in headers)
        trs = "".join("<tr>" + "".join(f"<td>{_esc(cell)}</td>" for cell in row) + "</tr>" for row in rows)
        tbl = (
            f'<div class="tbl-wrap"><table class="tbl" style="font-size:{_pt(plan.size)}"><colgroup>{cols}</colgroup>'
            f"<thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table></div>"
        )
        body = f'<div class="s-body"><div class="tbl-box">{tbl}</div></div>'
        return self._stage(slide, body, head=head)

    def _stats(self, slide: dict[str, Any]) -> str:
        head = self._head(slide)
        stats = [st for st in (slide.get("stats") or []) if isinstance(st, dict)] or [
            {"value": "—", "label": L.PLACEHOLDER_STAT_LABEL, "note": ""}
        ]
        count = len(stats)
        gap_in = 0.3
        card_w = (L.CONTENT_W - gap_in * (count - 1)) / count
        inner_w = max(0.6, card_w - 2 * 0.36)
        cards: list[str] = []
        for st in stats:
            value = L.clean_text(st.get("value")) or L.PLACEHOLDER_STAT_VALUE
            label = L.clean_text(st.get("label"))
            note = L.clean_text(st.get("note"))
            value_fit = L.fit_value(
                value, width_in=inner_w, height_in=1.5, max_pt=46, single_min_pt=24, min_pt=15, line_spacing=1.08
            )
            label_fit = L.fit_text(
                label, width_in=inner_w, height_in=0.95, max_pt=16, min_pt=10.5, line_spacing=1.28, bold=True, max_lines=2
            )
            self._fit_warn(slide, value_fit, "统计数值")
            self._fit_warn(slide, label_fit, "统计标签")
            note_html = ""
            if note:
                note_fit = L.fit_text(
                    note, width_in=inner_w - 0.06, height_in=0.85, max_pt=11.0, min_pt=9.5, line_spacing=1.32, max_lines=2
                )
                self._fit_warn(slide, note_fit, "统计说明")
                note_html = f'<div class="stat-note" style="font-size:{_pt(note_fit.size)}">{_esc(note)}</div>'
            cards.append(
                '<div class="stat-card"><span class="stat-bar" aria-hidden="true"></span>'
                f'<div class="stat-val" style="font-size:{_pt(value_fit.size)}">{_esc(value)}</div>'
                f'<div class="stat-lab" style="font-size:{_pt(label_fit.size)}">{_esc(label)}</div>{note_html}</div>'
            )
        body = (
            f'<div class="s-body s-body--fill"><div class="stats-grid" style="gap:{_in(gap_in)}">'
            f'{"".join(cards)}</div></div>'
        )
        return self._stage(slide, body, head=head)

    def _quote(self, slide: dict[str, Any]) -> str:
        quote = slide.get("quote") or L.PLACEHOLDER_QUOTE
        author = slide.get("author") or ""
        role = slide.get("role") or ""
        fit = L.fit_text(quote, width_in=9.6, height_in=2.9, max_pt=30, min_pt=16, line_spacing=1.36, max_lines=6)
        self._fit_warn(slide, fit, "引用")
        parts: list[str] = []
        if slide.get("title") or slide.get("subtitle"):
            eyebrow = ['<div class="q-eyebrow"><i aria-hidden="true"></i>']
            if slide.get("title"):
                eyebrow.append(f"<span>{_esc(slide['title'])}</span>")
            if slide.get("subtitle"):
                eyebrow.append(f'<em class="q-sub">{_esc(slide["subtitle"])}</em>')
            eyebrow.append("</div>")
            parts.append("".join(eyebrow))
        parts.append('<div class="q-mark" aria-hidden="true">“</div>')
        parts.append(f'<blockquote class="q-text" style="font-size:{_pt(fit.size)}">{_esc(quote)}</blockquote>')
        if author or role:
            by = ['<div class="q-by"><i aria-hidden="true"></i>']
            if author:
                by.append(f"<b>{_esc(author)}</b>")
            if role:
                by.append(f"<span>{_esc(role)}</span>")
            by.append("</div>")
            parts.append("".join(by))
        body = f'<div class="s-body"><div class="q-wrap">{"".join(parts)}</div></div>'
        return self._stage(slide, body, stage_cls="stage--quote")

    def _closing(self, slide: dict[str, Any]) -> str:
        title = slide.get("title") or L.CLOSING_TITLE
        items = list(slide.get("items") or [])
        contact = slide.get("contact") or ""
        parts: list[str] = []
        fit = L.fit_text(title, width_in=9.8, height_in=1.8, max_pt=46, min_pt=28, line_spacing=1.14, bold=True, max_lines=2)
        self._fit_warn(slide, fit, "结束页标题")
        parts.append(f'<h2 class="cl-title" style="font-size:{_pt(fit.size)}">{_esc(title)}</h2>')
        parts.append('<div class="cl-rule" aria-hidden="true"></div>')
        if slide.get("subtitle"):
            sub_fit = L.fit_text(
                slide["subtitle"], width_in=8.8, height_in=1.1, max_pt=17, min_pt=11.5, line_spacing=1.45, max_lines=2
            )
            self._fit_warn(slide, sub_fit, "结束页副标题")
            parts.append(f'<p class="cl-sub" style="font-size:{_pt(sub_fit.size)}">{_esc(slide["subtitle"])}</p>')
        if items:
            lis = "".join(f'<li><i aria-hidden="true"></i><span>{_esc(item)}</span></li>' for item in items)
            parts.append(f'<ul class="cl-items">{lis}</ul>')
        if contact and contact not in items:
            parts.append(f'<div class="cl-contact">{_esc(contact)}</div>')
        body = f'<div class="s-body"><div class="cl-wrap">{"".join(parts)}</div></div>'
        return self._stage(slide, body, stage_cls="stage--closing", dim=True, plain=True)

    # -- slide assembly ----------------------------------------------------
    def _slide(self, slide: dict[str, Any]) -> str:
        layout = slide.get("layout") or "bullets"
        renderers = {
            "cover": self._cover,
            "agenda": self._agenda,
            "section": self._section,
            "bullets": self._bullets,
            "two_col": self._two_col,
            "chart": self._chart,
            "table": self._table,
            "stats": self._stats,
            "quote": self._quote,
            "closing": self._closing,
        }
        renderer = renderers.get(layout, self._bullets)
        if layout not in renderers:
            layout = "bullets"
        page = int(slide.get("page") or 1)
        title = slide.get("title") or ""
        aria = f"第 {page} 页：{title}" if title else f"第 {page} 页"
        hero = layout in ("cover", "section", "closing")
        art = _art_html(self.theme.get("motif", "corner_bars"), hero=hero)
        return (
            f'<section class="slide" data-slide="{page}" data-layout="{layout}" '
            f'aria-label="{_esc(aria)}" style="--r:{self.radius}">{art}{renderer(slide)}</section>'
        )

    def build(self) -> str:
        plan = self.plan
        title = plan.get("title") or L.DEFAULT_DECK_TITLE
        subtitle = plan.get("subtitle") or ""
        skill_label = L.skill_name(self.skill)
        slides_html = "\n".join(self._slide(slide) for slide in self.slides)
        hint = f"可滚动查看全部 {self.total} 页"
        skill_html = f'<span class="tb-skill">{_esc(skill_label)}</span>' if skill_label else ""
        sub_html = f'<span class="tb-sub">{_esc(subtitle)}</span>' if subtitle else ""
        css = preview_css_vars(self.theme) + "\n" + _BASE_CSS
        # Never let a theme font name close the <style> element.
        css = css.replace("</", "<\\/")
        return (
            "<!DOCTYPE html>\n"
            '<html lang="zh-CN">\n'
            "<head>\n"
            '<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<meta name="generator" content="MiniWorkBuddy">\n'
            f"<title>{_esc(title)} · 网页预览</title>\n"
            "<style>\n"
            f"{css}\n"
            "</style>\n"
            "</head>\n"
            "<body>\n"
            '<header class="toolbar">\n'
            f'  <div class="tb-brand"><span class="tb-mark" aria-hidden="true"></span><h1 class="tb-title">{_esc(title)}</h1>{sub_html}</div>\n'
            f'  <div class="tb-meta">{skill_html}<span class="tb-count">共 {self.total} 页</span>'
            f'<span class="tb-hint">{_esc(hint)}</span></div>\n'
            "</header>\n"
            '<main class="deck" id="deck" aria-label="幻灯片列表">\n'
            f"{slides_html}\n"
            "</main>\n"
            f'<footer class="deck-end">{_esc(hint)} · 纯静态 HTML 预览，无脚本、无外部资源</footer>\n'
            "</body>\n"
            "</html>\n"
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def render_preview(deck: dict, theme: dict, out_path: str | Path, *, skill: dict | None = None) -> dict:
    """Render ``deck`` as a self-contained HTML preview and write it to ``out_path``.

    Returns ``{"slides": int, "bytes": int, "warnings": [str]}``. Malformed deck
    fields never raise: they are replaced with placeholders and reported in
    ``warnings``. Only an unwritable output path raises :class:`RenderError`.
    """
    try:
        plan = L.prepare_deck(deck)
        norm_theme = normalize_theme(theme if isinstance(theme, dict) else None)
        builder = _Builder(plan, norm_theme, skill)
        html_text = builder.build()
    except RenderError:
        raise
    except Exception as exc:  # noqa: BLE001 - wrap any renderer failure
        raise RenderError(f"渲染预览失败：{exc}") from exc
    try:
        path = Path(out_path)
        if not str(out_path).strip():
            raise RenderError("输出路径为空，无法写入预览文件。")
        if path.exists() and path.is_dir():
            raise RenderError(f"输出路径是一个目录，无法写入预览文件：{path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        # newline="\n": keep the file byte-for-byte identical to ``bytes`` below
        # and avoid CRLF translation on Windows.
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(html_text)
    except RenderError:
        raise
    except (OSError, TypeError, ValueError) as exc:
        raise RenderError(f"无法写入预览文件：{exc}") from exc
    return {
        "slides": len(plan["slides"]),
        "bytes": len(html_text.encode("utf-8")),
        "warnings": builder.warnings,
    }
