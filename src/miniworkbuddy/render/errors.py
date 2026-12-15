"""Errors raised by the render layer."""

from __future__ import annotations


class RenderError(Exception):
    """Raised when a deck cannot be rendered to PPTX or HTML."""
