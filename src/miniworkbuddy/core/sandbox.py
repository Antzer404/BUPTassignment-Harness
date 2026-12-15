"""Path sandboxing for file tools and uploads.

Every file tool resolves its ``path`` argument through here, so a plan produced
by the LLM (or a malicious instruction) can only ever touch the session's
``inputs/`` and ``outputs/`` directories — never the repository, ``.env``,
``runs/`` metadata or anything outside the session directory.
"""

from __future__ import annotations

import re
from pathlib import Path

_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f]')
_ALLOWED_DIRS = ("inputs", "outputs")


class SandboxError(ValueError):
    """Raised when a path is illegal or escapes the session directory."""


def normalize_rel(raw: str, *, default_dir: str = "inputs") -> str:
    """Normalise a relative path into ``inputs/...`` or ``outputs/...``.

    Accepts both ``inputs/a.csv`` and a bare ``a.csv`` (which is interpreted
    relative to ``default_dir``).  Backslashes, drive letters, absolute paths,
    ``..`` segments and hidden files are rejected.
    """
    text = str(raw or "").strip()
    if not text:
        raise SandboxError("路径不能为空")
    if "\\" in text or "\x00" in text or ":" in text:
        raise SandboxError(f"非法路径（不允许反斜杠/盘符/冒号）：{raw}")
    if text.startswith("/") or text.startswith("~"):
        raise SandboxError(f"只允许会话目录内的相对路径：{raw}")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts:
        raise SandboxError(f"非法路径：{raw}")
    if parts[0] in _ALLOWED_DIRS:
        top, rest = parts[0], parts[1:]
    else:
        top, rest = default_dir, parts
    if top not in _ALLOWED_DIRS:
        raise SandboxError(f"只允许访问 inputs/ 或 outputs/：{raw}")
    if not rest:
        raise SandboxError(f"路径缺少文件名：{raw}")
    for seg in rest:
        if seg in (".", "..") or seg.startswith("."):
            raise SandboxError(f"路径片段非法：{seg}")
        if _ILLEGAL.search(seg) or seg != seg.strip():
            raise SandboxError(f"路径片段包含非法字符：{seg}")
        if len(seg) > 100:
            raise SandboxError("文件名过长")
    rel = "/".join([top, *rest])
    if len(rel) > 160:
        raise SandboxError("路径过长")
    return rel


def resolve_in(session_dir: str | Path, raw: str, *, allow: tuple[str, ...] = _ALLOWED_DIRS, default_dir: str = "inputs") -> tuple[str, Path]:
    """Return ``(normalised_relative_path, absolute_path)`` inside the session dir."""
    rel = normalize_rel(raw, default_dir=default_dir)
    top = rel.split("/", 1)[0]
    if top not in allow:
        raise SandboxError(f"该操作只允许访问 {' / '.join(allow)} 目录：{raw}")
    root = Path(session_dir).resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to((root / top).resolve())
    except ValueError as exc:  # pragma: no cover - normalise_rel already blocks traversal
        raise SandboxError(f"路径越界：{raw}") from exc
    return rel, target


def sanitize_upload_name(name: str) -> str:
    """Strip directories and illegal characters from an uploaded filename."""
    text = str(name or "").replace("\\", "/").split("/")[-1].strip()
    text = _ILLEGAL.sub("_", text).strip(" .")
    if not text or text in (".", ".."):
        raise SandboxError("非法文件名")
    if text.startswith("."):
        text = "_" + text.lstrip(".")
    if len(text) > 100:
        stem, dot, ext = text.rpartition(".")
        if dot and len(ext) <= 10:
            text = stem[: 100 - len(ext) - 1] + "." + ext
        else:
            text = text[:100]
    return text


def safe_basename(name: str, *, fallback: str = "file", max_len: int = 80) -> str:
    """Make a filesystem-safe basename while keeping CJK characters."""
    text = str(name or "").replace("\\", "/").split("/")[-1].strip()
    text = _ILLEGAL.sub("_", text).strip(" .")
    if not text or text in (".", ".."):
        text = fallback
    if text.startswith("."):
        text = "_" + text.lstrip(".")
    if len(text) > max_len:
        stem, dot, ext = text.rpartition(".")
        if dot and len(ext) <= 10:
            text = stem[: max_len - len(ext) - 1] + "." + ext
        else:
            text = text[:max_len]
    return text
