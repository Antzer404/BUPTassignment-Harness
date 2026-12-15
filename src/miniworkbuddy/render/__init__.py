"""Rendering layer: theme-aware PPTX, self-contained HTML preview and Markdown.

Public API (stable — imported by ``miniworkbuddy.tools.render_tools``)::

    render_pptx(deck, theme, out_path, *, skill=None) -> {"slides", "bytes", "warnings"}
    render_preview(deck, theme, out_path, *, skill=None) -> {"slides", "bytes", "warnings"}
    build_outline_md(deck, theme) -> str
    build_notes_md(deck, theme) -> str
    RenderError
    normalize_theme
"""

from .errors import RenderError
from .markdown import build_notes_md, build_outline_md
from .pptx import render_pptx
from .preview import render_preview
from .theme import normalize_theme

__all__ = [
    "RenderError",
    "build_notes_md",
    "build_outline_md",
    "normalize_theme",
    "render_pptx",
    "render_preview",
]
