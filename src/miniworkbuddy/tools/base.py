"""Tool specification + result helpers.

Every tool is an ``async def handler(args, ctx) -> dict``.  The returned dict
always has the shape::

    {"ok": True, "summary": "...", "data": {...}, "artifacts": [...], "warnings": [...]}

Failures are signalled by raising :class:`~miniworkbuddy.core.errors.ToolError`
(or :class:`~miniworkbuddy.core.errors.ToolDenied` when the user rejects a
confirmation).  The executor turns exceptions into failed steps / repair rounds.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ..core.errors import ToolError

ToolHandler = Callable[[dict[str, Any], Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolSpec:
    """Static description of one tool (name, human title, schema, handler)."""

    name: str
    title: str
    description: str
    args: dict[str, Any] = field(default_factory=dict)
    execute: ToolHandler | None = None

    def public(self) -> dict[str, Any]:
        """JSON-serialisable view for ``GET /api/tools`` and the tech report."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "args": self.args,
        }


def ok(
    summary: str,
    data: dict[str, Any] | None = None,
    *,
    warnings: list[str] | None = None,
    artifacts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a successful tool result."""
    return {
        "ok": True,
        "summary": summary,
        "data": data or {},
        "artifacts": artifacts or [],
        "warnings": warnings or [],
    }


def fail(message: str, *, retryable: bool = False, code: str = "tool_error") -> ToolError:
    """Convenience constructor for a :class:`ToolError`."""
    return ToolError(message, retryable=retryable, code=code)
