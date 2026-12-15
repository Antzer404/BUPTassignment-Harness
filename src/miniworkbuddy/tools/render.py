"""Output tools: render_pptx / render_preview / validate_deck.

These wrap the pure rendering layer (``miniworkbuddy.render``) and the static
validators (``miniworkbuddy.core.validation``); they write artifacts under the
session's ``outputs/`` directory and register them so the executor can persist
and announce each one.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from ..core.context import ToolContext
from ..core.errors import ToolError
from ..core.sandbox import SandboxError, resolve_in
from ..core.validation import validate_deck as validate_deck_content
from ..core.validation import validate_pptx as validate_pptx_file
from ..core.validation import validate_preview as validate_preview_file
from ..render import RenderError, build_notes_md, build_outline_md
from ..render import render_pptx as render_pptx_file
from ..render import render_preview as render_preview_file
from .base import ok


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _current_deck(ctx: ToolContext) -> dict[str, Any]:
    deck = ctx.state.get("deck")
    if isinstance(deck, dict) and isinstance(deck.get("slides"), list):
        return deck
    mirror = ctx.outputs_dir / "deck.json"
    if mirror.is_file():
        try:
            loaded = json.loads(mirror.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("slides"), list):
                return loaded
        except Exception:  # pragma: no cover - corrupt mirror
            pass
    raise ToolError("当前没有可渲染的幻灯片内容（缺少 outputs/deck.json）", retryable=False)


def _theme(ctx: ToolContext) -> dict[str, Any]:
    theme = ctx.skill.theme
    return dict(theme) if isinstance(theme, dict) else {}


def _skill_info(ctx: ToolContext) -> dict[str, Any]:
    return {"id": ctx.skill.id, "name": ctx.skill.name, "default_slide_count": ctx.skill.default_slide_count}


def _version(ctx: ToolContext) -> int:
    try:
        return int(ctx.state.get("version") or ctx.version)
    except (TypeError, ValueError):
        return int(ctx.version)


async def render_pptx(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    deck = _current_deck(ctx)
    version = _version(ctx)
    filename = str(args.get("filename") or "").strip() or f"deck_v{version}.pptx"
    if not filename.lower().endswith(".pptx"):
        raise ToolError("render_pptx 的输出文件名必须以 .pptx 结尾")
    try:
        rel, out_path = resolve_in(ctx.session_dir, f"outputs/{filename}", allow=("outputs",), default_dir="outputs")
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc
    theme = _theme(ctx)
    skill = _skill_info(ctx)
    try:
        info = await asyncio.to_thread(render_pptx_file, deck, theme, str(out_path), skill=skill)
    except RenderError as exc:
        raise ToolError(f"PPTX 渲染失败：{exc}", retryable=True) from exc
    except Exception as exc:  # pragma: no cover - unexpected render bug
        raise ToolError(f"PPTX 渲染异常：{exc}", retryable=True) from exc
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise ToolError(f"PPTX 渲染失败：未生成有效文件 {rel}", retryable=True)

    # Companion text artifacts: outline / notes / deck json (plus deck.json mirror).
    outline_text = build_outline_md(deck, theme)
    notes_text = build_notes_md(deck, theme)
    outline_name, notes_name = f"outline_v{version}.md", f"notes_v{version}.md"
    deck_name = f"deck_v{version}.json"
    (ctx.outputs_dir / outline_name).write_text(outline_text, encoding="utf-8")
    (ctx.outputs_dir / notes_name).write_text(notes_text, encoding="utf-8")
    deck_payload = json.dumps(deck, ensure_ascii=False, indent=2)
    (ctx.outputs_dir / deck_name).write_text(deck_payload, encoding="utf-8")
    (ctx.outputs_dir / "deck.json").write_text(deck_payload, encoding="utf-8")

    pptx_rel = rel
    deck_rel, outline_rel, notes_rel = f"outputs/{deck_name}", f"outputs/{outline_name}", f"outputs/{notes_name}"
    artifacts = [
        ctx.add_artifact("pptx", "PPT 成品", out_path.name, pptx_rel, size=out_path.stat().st_size, version=version),
        ctx.add_artifact("deck", "幻灯片数据（JSON）", deck_name, deck_rel, size=(ctx.outputs_dir / deck_name).stat().st_size, version=version),
        ctx.add_artifact("outline", "内容大纲", outline_name, outline_rel, size=(ctx.outputs_dir / outline_name).stat().st_size, version=version),
        ctx.add_artifact("notes", "演讲者讲稿", notes_name, notes_rel, size=(ctx.outputs_dir / notes_name).stat().st_size, version=version),
    ]
    ctx.state["deck"] = deck
    ctx.state["pptx_path"] = pptx_rel
    ctx.state["deck_json_path"] = deck_rel
    ctx.state["outline_path"] = outline_rel
    ctx.state["notes_path"] = notes_rel
    ctx.state["version"] = version
    warnings = [str(w) for w in (info.get("warnings") or []) if str(w).strip()][:6]
    slides = int(info.get("slides") or len(deck.get("slides") or []))
    summary = f"已渲染 PPTX：{out_path.name}（{slides} 页，{_format_size(out_path.stat().st_size)}），并生成大纲、讲稿与 JSON"
    return ok(
        summary,
        {"path": pptx_rel, "filename": out_path.name, "slides": slides, "bytes": out_path.stat().st_size, "version": version,
         "outline_path": outline_rel, "notes_path": notes_rel, "deck_path": deck_rel},
        artifacts=artifacts,
        warnings=warnings or None,
    )


async def render_preview(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    deck = _current_deck(ctx)
    version = _version(ctx)
    filename = str(args.get("filename") or "").strip() or f"preview_v{version}.html"
    if not filename.lower().endswith(".html"):
        raise ToolError("render_preview 的输出文件名必须以 .html 结尾")
    try:
        rel, out_path = resolve_in(ctx.session_dir, f"outputs/{filename}", allow=("outputs",), default_dir="outputs")
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc
    theme = _theme(ctx)
    skill = _skill_info(ctx)
    try:
        info = await asyncio.to_thread(render_preview_file, deck, theme, str(out_path), skill=skill)
    except RenderError as exc:
        raise ToolError(f"网页预览渲染失败：{exc}", retryable=True) from exc
    except Exception as exc:  # pragma: no cover - unexpected render bug
        raise ToolError(f"网页预览渲染异常：{exc}", retryable=True) from exc
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise ToolError(f"网页预览渲染失败：未生成有效文件 {rel}", retryable=True)
    artifact = ctx.add_artifact("preview", "网页预览（HTML）", out_path.name, rel, size=out_path.stat().st_size, version=version)
    ctx.state["preview_path"] = rel
    ctx.state["version"] = version
    slides = int(info.get("slides") or len(deck.get("slides") or []))
    warnings = [str(w) for w in (info.get("warnings") or []) if str(w).strip()][:6]
    return ok(
        f"已生成网页预览：{out_path.name}（{slides} 页，{_format_size(out_path.stat().st_size)}）",
        {"path": rel, "filename": out_path.name, "slides": slides, "bytes": out_path.stat().st_size, "version": version},
        artifacts=[artifact],
        warnings=warnings or None,
    )


async def validate_deck(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    deck = _current_deck(ctx)
    version = _version(ctx)
    issues: list[dict[str, Any]] = []
    content_report = validate_deck_content(deck)
    issues.extend(content_report.get("issues") or [])

    pptx_rel = str(ctx.state.get("pptx_path") or f"outputs/deck_v{version}.pptx")
    pptx_abs = ctx.session_dir / pptx_rel
    issues.extend(validate_pptx_file(pptx_abs, expected_slides=len(deck.get("slides") or [])))

    preview_rel = str(ctx.state.get("preview_path") or f"outputs/preview_v{version}.html")
    preview_abs = ctx.session_dir / preview_rel
    if preview_abs.is_file():
        issues.extend(validate_preview_file(preview_abs, expected_slides=len(deck.get("slides") or [])))
    else:
        issues.append({"level": "warning", "slide": "preview", "code": "preview_missing", "message": f"网页预览尚未生成：{preview_rel}"})

    errors = [i for i in issues if i.get("level") == "error"]
    warnings = [i for i in issues if i.get("level") == "warning"]
    report = {"ok": len(errors) == 0, "errors": len(errors), "warnings": len(warnings), "issues": issues, "checked_pptx": pptx_rel, "checked_preview": preview_rel}
    ctx.state["validation"] = report
    if report["ok"]:
        summary = f"校验通过：0 错误、{len(warnings)} 项提示（已复核 deck、PPTX 与预览）"
    else:
        summary = f"校验发现 {len(errors)} 个错误、{len(warnings)} 个警告：{'；'.join(str(i.get('message', '')) for i in errors[:3])}"
    return ok(summary, report, warnings=[str(i.get("message", "")) for i in warnings][:8] or None)
