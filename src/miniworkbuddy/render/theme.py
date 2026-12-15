"""Theme tokens shared by the PPTX renderer and the HTML preview.

A skill pack ships a ``theme`` object; this module normalises it (filling
missing optional colors from a default) and provides the small helpers both
renderers need: hex→RGB, CJK-aware run styling for python-pptx, CSS variables
for the preview.
"""

from __future__ import annotations

from typing import Any

from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.util import Pt

# ---------------------------------------------------------------------------
# Defaults / allowed values
# ---------------------------------------------------------------------------
MOTIFS: tuple[str, ...] = ("corner_bars", "dot_grid", "ring", "line_grid", "blob", "none")

REQUIRED_COLORS: tuple[str, ...] = (
    "bg",
    "ink",
    "muted",
    "primary",
    "on_primary",
    "surface",
    "line",
    "cover_bg",
    "cover_ink",
    "cover_muted",
)

DEFAULT_THEME: dict[str, Any] = {
    "colors": {
        "bg": "#FFFFFF",
        "ink": "#0F172A",
        "muted": "#5B6B82",
        "primary": "#1D4ED8",
        "accent": "#0EA5E9",
        "on_primary": "#FFFFFF",
        "surface": "#F1F5FB",
        "line": "#DCE4F0",
        "cover_bg": "#0B1F3A",
        "cover_ink": "#FFFFFF",
        "cover_muted": "#9DB4D6",
        "chart": ["#1D4ED8", "#0EA5E9", "#22C55E", "#F59E0B", "#EF4444", "#8B5CF6"],
    },
    "fonts": {
        "title": "Microsoft YaHei",
        "body": "Microsoft YaHei",
    },
    "motif": "corner_bars",
    "radius": "md",
}

RADIUS_CSS: dict[str, str] = {"none": "0px", "sm": "6px", "md": "12px", "lg": "20px"}

FONT_FALLBACKS: dict[str, str] = {
    "Microsoft YaHei": '"Microsoft YaHei", "PingFang SC", "Noto Sans SC", "Hiragino Sans GB", sans-serif',
    "SimSun": '"SimSun", "Songti SC", "STSong", "Noto Serif SC", serif',
    "KaiTi": '"KaiTi", "STKaiti", "Kaiti SC", "Noto Serif SC", serif',
    "SimHei": '"SimHei", "Heiti SC", "Noto Sans SC", sans-serif',
    "DengXian": '"DengXian", "PingFang SC", "Noto Sans SC", sans-serif',
}


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------
def _is_hex(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    s = value.strip().lstrip("#")
    if len(s) not in (3, 6):
        return False
    try:
        int(s, 16)
    except ValueError:
        return False
    return True


def normalize_hex(value: Any, fallback: str) -> str:
    """Return a ``#RRGGBB`` string, falling back when the value is unusable."""
    if not _is_hex(value):
        return fallback
    s = str(value).strip().lstrip("#").upper()
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return "#" + s


def normalize_theme(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Merge a skill theme with defaults and sanitise every token."""
    raw = raw if isinstance(raw, dict) else {}
    base = DEFAULT_THEME
    colors_in = raw.get("colors") if isinstance(raw.get("colors"), dict) else {}
    colors: dict[str, Any] = {}
    for key, default in base["colors"].items():
        if key == "chart":
            continue
        colors[key] = normalize_hex(colors_in.get(key), default)
    # accent is optional and defaults to a lightened primary.
    colors["accent"] = normalize_hex(colors_in.get("accent"), colors["primary"])

    chart_in = colors_in.get("chart")
    chart: list[str] = []
    if isinstance(chart_in, list):
        for i, item in enumerate(chart_in):
            if _is_hex(item):
                chart.append(normalize_hex(item, base["colors"]["chart"][i % 6]))
            if len(chart) >= 6:
                break
    for i in range(len(chart), 6):
        chart.append(base["colors"]["chart"][i])
    colors["chart"] = chart

    fonts_in = raw.get("fonts") if isinstance(raw.get("fonts"), dict) else {}
    fonts = {
        "title": str(fonts_in.get("title") or base["fonts"]["title"]),
        "body": str(fonts_in.get("body") or base["fonts"]["body"]),
    }
    motif = raw.get("motif")
    if motif not in MOTIFS:
        motif = base["motif"]
    radius = raw.get("radius")
    if radius not in ("none", "sm", "md", "lg"):
        radius = base["radius"]
    return {"colors": colors, "fonts": fonts, "motif": motif, "radius": radius}


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
def hex_to_rgb(value: str) -> tuple[int, int, int]:
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def to_rgb(value: str) -> RGBColor:
    r, g, b = hex_to_rgb(value)
    return RGBColor(r, g, b)


def mix(hex_a: str, hex_b: str, ratio: float) -> str:
    """Blend two hex colours; ``ratio`` 0 → a, 1 → b."""
    ratio = max(0.0, min(1.0, ratio))
    ar, ag, ab = hex_to_rgb(hex_a)
    br, bg, bb = hex_to_rgb(hex_b)
    r = round(ar + (br - ar) * ratio)
    g = round(ag + (bg - ag) * ratio)
    b = round(ab + (bb - ab) * ratio)
    return f"#{r:02X}{g:02X}{b:02X}"


def is_dark(hex_color: str) -> bool:
    r, g, b = hex_to_rgb(hex_color)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


# ---------------------------------------------------------------------------
# python-pptx run styling (CJK aware)
# ---------------------------------------------------------------------------
def style_run(
    run: Any,
    *,
    font_name: str,
    size_pt: float,
    bold: bool = False,
    color: str | None = None,
    italic: bool = False,
) -> None:
    """Style a python-pptx run including the East-Asian typeface.

    ``run.font.name`` only sets the Latin typeface; PowerPoint picks a random
    fallback for Chinese glyphs unless ``<a:ea typeface=...>`` is present too.
    """
    font = run.font
    font.name = font_name
    font.size = Pt(size_pt)
    font.bold = bold
    font.italic = italic
    if color:
        font.color.rgb = to_rgb(color)
    rpr = run._r.get_or_add_rPr()
    # Mark the run as Simplified Chinese so PowerPoint applies East-Asian line
    # breaking (kinsoku: no "。" / "，" at the start of a wrapped line).
    rpr.set("lang", "zh-CN")
    rpr.set("altLang", "en-US")
    for tag in ("a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr.makeelement(qn(tag), {})
            rpr.append(el)
        el.set("typeface", font_name)


def set_paragraph_spacing(paragraph: Any, *, line: float | None = None, before_pt: float = 0, after_pt: float = 0) -> None:
    """Line spacing / paragraph spacing helper."""
    if line is not None:
        paragraph.line_spacing = line
    paragraph.space_before = Pt(before_pt)
    paragraph.space_after = Pt(after_pt)


# ---------------------------------------------------------------------------
# Preview CSS helpers
# ---------------------------------------------------------------------------
def css_font_stack(name: str) -> str:
    return FONT_FALLBACKS.get(name, f'"{name}", "Microsoft YaHei", "PingFang SC", sans-serif')


def preview_css_vars(theme: dict[str, Any]) -> str:
    """Return a ``:root { ... }`` block with CSS variables for the preview."""
    t = normalize_theme(theme)
    c = t["colors"]
    lines = [":root {"]
    for key in ("bg", "ink", "muted", "primary", "accent", "on_primary", "surface", "line", "cover_bg", "cover_ink", "cover_muted"):
        lines.append(f"  --{key.replace('_', '-')}: {c[key]};")
    for i, color in enumerate(c["chart"]):
        lines.append(f"  --chart-{i + 1}: {color};")
    lines.append(f"  --font-title: {css_font_stack(t['fonts']['title'])};")
    lines.append(f"  --font-body: {css_font_stack(t['fonts']['body'])};")
    lines.append(f"  --motif: {t['motif']};")
    lines.append(f"  --radius: {RADIUS_CSS.get(t['radius'], '12px')};")
    lines.append("}")
    return "\n".join(lines)
