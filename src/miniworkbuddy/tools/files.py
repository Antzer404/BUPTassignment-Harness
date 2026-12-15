"""File tools: list_files / read_file / write_file / delete_file."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..core.context import ToolContext
from ..core.errors import ToolDenied, ToolError
from ..core.sandbox import SandboxError, resolve_in
from .base import ok

TEXT_EXTS = {".md", ".txt", ".json", ".csv", ".tsv", ".html"}
WRITE_EXTS = {".md", ".txt", ".json", ".csv", ".html"}

READ_DEFAULT_CHARS = 12_000
READ_MAX_CHARS = 30_000
PREVIEW_CHARS = 300
PREVIEW_PROMPT_CHARS = 1800


def path_kind(name: str) -> str:
    """The ``kind`` used in session files / listing: lowercase extension."""
    suffix = Path(name).suffix.lower().lstrip(".")
    return suffix or "file"


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _listing(directory: Path, top: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not directory.is_dir():
        return out
    for p in sorted(directory.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file() or p.name.startswith("."):
            continue
        out.append({"name": p.name, "path": f"{top}/{p.name}", "size": p.stat().st_size, "kind": path_kind(p.name)})
    return out


def _decode_text(data: bytes) -> str:
    """Decode a text file (UTF-8 first, then GBK as a fallback for Windows CSV)."""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _unique_path(outputs_dir: Path, target: Path) -> Path:
    """``notes.md`` -> ``notes_v2.md`` -> ``notes_v3.md`` when the target exists."""
    stem, suffix = target.stem, target.suffix
    n = 2
    while True:
        candidate = outputs_dir / f"{stem}_v{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1
        if n > 999:  # pragma: no cover - defensive
            raise ToolError("无法生成不重名的输出文件名")


async def list_files(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    inputs = _listing(ctx.inputs_dir, "inputs")
    outputs = _listing(ctx.outputs_dir, "outputs")
    return ok(
        f"发现 {len(inputs)} 个输入文件、{len(outputs)} 个输出文件",
        {"inputs": inputs, "outputs": outputs},
    )


async def read_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw = str(args.get("path") or "").strip()
    if not raw:
        raise ToolError("read_file 需要 path 参数")
    try:
        rel, path = resolve_in(ctx.session_dir, raw, allow=("inputs", "outputs"), default_dir="inputs")
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc
    if not path.is_file():
        raise ToolError(f"文件不存在：{rel}", retryable=True)
    if path.suffix.lower() not in TEXT_EXTS:
        raise ToolError(f"read_file 只支持文本文件（md/txt/json/csv/html）：{rel}；表格请用 analyze_data")
    try:
        max_chars = int(args.get("max_chars") or READ_DEFAULT_CHARS)
    except (TypeError, ValueError):
        max_chars = READ_DEFAULT_CHARS
    max_chars = max(500, min(READ_MAX_CHARS, max_chars))
    size = path.stat().st_size
    text = _decode_text(path.read_bytes())
    truncated = len(text) > max_chars
    content = text[:max_chars]
    preview = re.sub(r"\s+", " ", content).strip()[:PREVIEW_CHARS]
    # Only user-provided material (inputs/) is fed back to the model as
    # "已读取的文本素材"; reading outputs/ is inspection only.
    if rel.startswith("inputs/"):
        ctx.state.setdefault("read_files", {})[rel] = {
            "name": path.name,
            "path": rel,
            "size": size,
            "kind": path_kind(path.name),
            "preview": preview[:PREVIEW_PROMPT_CHARS],
            "content": content,
        }
    return ok(
        f"已读取 {rel}（{_format_size(size)}，约 {len(text)} 字{'，已截断' if truncated else ''}）",
        {"path": rel, "size": size, "preview": preview, "truncated": truncated, "chars": len(content)},
        warnings=[f"文件内容超过 {max_chars} 字，已截断，仅读取前 {max_chars} 字"] if truncated else None,
    )


async def write_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw = str(args.get("path") or "").strip()
    if not raw:
        raise ToolError("write_file 需要 path 参数")
    content = args.get("content")
    if not isinstance(content, str):
        raise ToolError("write_file 需要 content 字符串参数")
    try:
        rel, path = resolve_in(ctx.session_dir, raw, allow=("outputs",), default_dir="outputs")
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc
    if path.suffix.lower() not in WRITE_EXTS:
        raise ToolError("write_file 只支持 .md/.txt/.json/.csv/.html 文件")
    overwrite = bool(args.get("overwrite", False))
    renamed_from: str | None = None
    if path.exists():
        if overwrite:
            approved, reason = await ctx.confirm("write_file", {"path": rel, "overwrite": True, "content": content})
            if not approved:
                raise ToolDenied(f"用户未批准覆盖 {rel}（{reason}）")
        else:
            new_path = _unique_path(ctx.outputs_dir, path)
            renamed_from = rel
            path = new_path
            rel = f"outputs/{path.name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    size = path.stat().st_size
    artifact = ctx.add_artifact("file", f"文件：{path.name}", path.name, rel, size=size)
    warnings = [f"目标文件 {renamed_from} 已存在，已自动另存为 {rel}"] if renamed_from else None
    return ok(
        f"已写入 {rel}（{_format_size(size)}）",
        {"path": rel, "size": size, "overwritten": bool(overwrite and renamed_from is None), "renamed_from": renamed_from},
        artifacts=[artifact],
        warnings=warnings,
    )


async def delete_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw = str(args.get("path") or "").strip()
    if not raw:
        raise ToolError("delete_file 需要 path 参数")
    try:
        rel, path = resolve_in(ctx.session_dir, raw, allow=("inputs", "outputs"), default_dir="outputs")
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc
    if not path.is_file():
        raise ToolError(f"文件不存在：{rel}", retryable=True)
    approved, reason = await ctx.confirm("delete_file", {"path": rel})
    if not approved:
        raise ToolDenied(f"用户未批准删除 {rel}（{reason}）")
    path.unlink()
    removed = ctx.remove_artifact(rel)
    ctx.state.get("read_files", {}).pop(rel, None)
    return ok(f"已删除 {rel}（同时移除 {removed} 个产物记录）", {"path": rel, "removed_artifacts": removed})
