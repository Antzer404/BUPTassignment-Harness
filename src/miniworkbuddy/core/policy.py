"""Confirmation policy: which tool calls need the user's explicit approval."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .sandbox import SandboxError, normalize_rel


def build_confirmation(tool: str, args: dict[str, Any], *, session_dir: str | Path) -> dict[str, str] | None:
    """Return a confirmation descriptor, or ``None`` when no approval is needed.

    - ``delete_file``: always requires confirmation (irreversible).
    - ``write_file``: only when the target already exists (overwrite).
    Everything else runs without asking.
    """
    if tool == "delete_file":
        detail = str(args.get("path") or "")
        return {
            "title": "确认删除文件",
            "message": "删除后不可恢复，是否确认删除该文件？",
            "detail": detail,
        }
    if tool == "write_file":
        raw = args.get("path")
        if not raw:
            return None
        try:
            rel = normalize_rel(str(raw), default_dir="outputs")
        except SandboxError:
            return None  # let the tool report the bad path as an error
        target = (Path(session_dir) / rel).resolve()
        if target.is_file():
            return {
                "title": "确认覆盖文件",
                "message": "目标文件已存在，是否覆盖？",
                "detail": rel,
            }
    return None
