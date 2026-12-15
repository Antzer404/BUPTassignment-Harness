"""LLM-backed slide tools: generate_outline / draft_slides / revise_deck / review_deck.

Each tool calls the model through the traced async facade (``ctx.llm``), then
normalises and validates the structured result before storing it in
``ctx.state`` so later steps and the renderer see a predictable shape.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..core.context import ToolContext
from ..core.errors import ToolError
from ..core.validation import validate_deck
from ..llm.client import LLMError
from ..llm.prompts import draft_messages, outline_messages, review_messages, revise_messages
from ..schema import LAYOUTS, MAX_SLIDES, MIN_SLIDES
from .base import ok

OUTLINE_TITLE_MAX = 32
OUTLINE_PURPOSE_MAX = 80
REVIEW_VERDICTS = {"pass", "revise"}
REVIEW_SEVERITIES = {"high", "medium", "low"}


def _now() -> str:
    from ..core.clock import now_iso

    return now_iso()


def _llm_tool_error(stage: str, exc: Exception) -> ToolError:
    retryable = bool(getattr(exc, "retryable", False))
    return ToolError(f"{stage} 模型调用失败：{exc}", retryable=retryable or True)


def _files_preview(ctx: ToolContext) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rel, rec in (ctx.state.get("read_files") or {}).items():
        if not rel.startswith("inputs/"):
            continue
        out.append({"name": rec.get("name") or Path(rel).name, "kind": rec.get("kind") or "", "preview": rec.get("preview") or ""})
    return out


def _clip(text: str, limit: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _deck_meta(ctx: ToolContext) -> dict[str, Any]:
    return {
        "skill_id": ctx.skill.id,
        "language": "zh-CN",
        "version": int(ctx.version),
        "created_at": _now(),
        "source_files": [f.get("name") for f in ctx.files],
    }


def _normalize_deck(raw: Any, ctx: ToolContext, *, stage: str) -> dict[str, Any]:
    """Coerce the model's JSON into a well-formed deck dict (no semantic edits)."""
    if not isinstance(raw, dict):
        raise ToolError(f"{stage} 输出不是 JSON 对象", retryable=True)
    deck = dict(raw)
    deck["title"] = _clip(str(deck.get("title") or ctx.state.get("title") or "未命名演示"), 60)
    if not isinstance(deck.get("slides"), list) or not deck["slides"]:
        raise ToolError(f"{stage} 输出的 slides 为空或不是数组", retryable=True)
    slides: list[dict[str, Any]] = []
    for i, slide in enumerate(deck["slides"]):
        if not isinstance(slide, dict):
            raise ToolError(f"{stage} 输出第 {i + 1} 页不是对象", retryable=True)
        s = dict(slide)
        s.setdefault("id", f"s{i + 1}")
        if not isinstance(s.get("id"), str) or not s.get("id"):
            s["id"] = f"s{i + 1}"
        slides.append(s)
    deck["slides"] = slides
    meta = deck.get("meta") if isinstance(deck.get("meta"), dict) else {}
    merged = _deck_meta(ctx)
    merged.update({k: v for k, v in meta.items() if v is not None})
    merged["skill_id"] = ctx.skill.id if not str(merged.get("skill_id") or "").strip() else merged["skill_id"]
    merged["language"] = str(merged.get("language") or "zh-CN")
    merged["version"] = int(ctx.version)
    merged["created_at"] = str(merged.get("created_at") or _now())
    merged["source_files"] = [f.get("name") for f in ctx.files]
    deck["meta"] = merged
    if not isinstance(deck.get("subtitle"), str):
        deck.pop("subtitle", None)
    return deck


def _check_deck(deck: dict[str, Any], *, stage: str) -> dict[str, Any]:
    report = validate_deck(deck)
    if not report["ok"]:
        details = "；".join(f"{i.get('slide', '')} {i.get('message', '')}".strip() for i in report["issues"] if i.get("level") == "error")[:400]
        raise ToolError(f"{stage} 内容未通过校验：{details}", retryable=True)
    return report


def _write_deck_mirror(ctx: ToolContext, deck: dict[str, Any]) -> None:
    """Persist the working deck at ``outputs/deck.json`` (mirror, not an artifact)."""
    target = ctx.outputs_dir / "deck.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_current_deck(ctx: ToolContext) -> dict[str, Any] | None:
    current = ctx.state.get("deck")
    if isinstance(current, dict) and isinstance(current.get("slides"), list):
        return current
    mirror = ctx.outputs_dir / "deck.json"
    if mirror.is_file():
        try:
            loaded = json.loads(mirror.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("slides"), list):
                return loaded
        except Exception:  # pragma: no cover - corrupt mirror falls through
            pass
    return None


async def generate_outline(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from ..schema import DEFAULT_SLIDE_COUNT

    try:
        slide_count = int(args.get("slide_count") or ctx.state.get("slide_count") or ctx.skill.default_slide_count or DEFAULT_SLIDE_COUNT)
    except (TypeError, ValueError):
        slide_count = ctx.skill.default_slide_count or DEFAULT_SLIDE_COUNT
    slide_count = max(MIN_SLIDES, min(MAX_SLIDES, slide_count))
    messages = outline_messages(
        ctx.instruction,
        skill=ctx.skill_prompt,
        slide_count=slide_count,
        analysis=ctx.state.get("analysis"),
        files_preview=_files_preview(ctx),
        history=ctx.history,
        revision_instruction=ctx.revision_instruction,
    )
    try:
        raw, _result = await ctx.llm.chat_json(messages, purpose="outline", temperature=None)
    except LLMError as exc:
        raise _llm_tool_error("大纲生成", exc) from exc
    except Exception as exc:
        raise _llm_tool_error("大纲生成", exc) from exc
    if not isinstance(raw, dict):
        raise ToolError("大纲输出不是 JSON 对象", retryable=True)
    title = _clip(str(raw.get("title") or ctx.state.get("title") or "未命名演示"), 60)
    subtitle = _clip(str(raw.get("subtitle") or ""), 80)
    raw_slides = raw.get("slides") if isinstance(raw.get("slides"), list) else []
    slides: list[dict[str, Any]] = []
    warnings: list[str] = []
    for i, item in enumerate(raw_slides):
        if not isinstance(item, dict):
            continue
        layout = str(item.get("layout") or "bullets").strip()
        if layout not in LAYOUTS:
            layout = "bullets"
        slides.append(
            {
                "title": _clip(str(item.get("title") or f"第 {i + 1} 页"), OUTLINE_TITLE_MAX),
                "purpose": _clip(str(item.get("purpose") or ""), OUTLINE_PURPOSE_MAX),
                "layout": layout,
            }
        )
    if len(slides) != slide_count:
        warnings.append(f"大纲页数与目标不一致（目标 {slide_count} 页，模型给出 {len(slides)} 页），已自动调整")
        if len(slides) > slide_count:
            slides = slides[:slide_count]
        while len(slides) < slide_count:
            slides.append({"title": f"补充内容 {len(slides) + 1}", "purpose": "补充说明", "layout": "bullets"})
    outline = {"title": title, "subtitle": subtitle, "slides": slides}
    ctx.state["outline"] = outline
    ctx.state["title"] = title
    ctx.state["slide_count"] = len(slides)
    return ok(
        f"已生成 {len(slides)} 页大纲：{title}",
        {"title": title, "subtitle": subtitle, "slide_count": len(slides), "slides": slides},
        warnings=warnings or None,
    )


async def draft_slides(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from ..schema import DEFAULT_SLIDE_COUNT

    try:
        slide_count = int(ctx.state.get("slide_count") or ctx.skill.default_slide_count or DEFAULT_SLIDE_COUNT)
    except (TypeError, ValueError):
        slide_count = DEFAULT_SLIDE_COUNT
    messages = draft_messages(
        ctx.instruction,
        skill=ctx.skill_prompt,
        outline=ctx.state.get("outline"),
        slide_count=slide_count,
        analysis=ctx.state.get("analysis"),
        files_preview=_files_preview(ctx),
        history=ctx.history,
    )
    try:
        raw, _result = await ctx.llm.chat_json(messages, purpose="draft", temperature=None)
    except LLMError as exc:
        raise _llm_tool_error("幻灯片生成", exc) from exc
    except Exception as exc:
        raise _llm_tool_error("幻灯片生成", exc) from exc
    deck = _normalize_deck(raw, ctx, stage="幻灯片生成")
    report = _check_deck(deck, stage="幻灯片生成")
    ctx.state["deck"] = deck
    ctx.state["title"] = deck["title"]
    ctx.state["slide_count"] = len(deck["slides"])
    _write_deck_mirror(ctx, deck)
    warnings = [f"{i.get('slide', '')} {i.get('message', '')}".strip() for i in report["issues"] if i.get("level") == "warning"]
    return ok(
        f"已生成 {len(deck['slides'])} 页幻灯片内容：{deck['title']}",
        {"title": deck["title"], "slide_count": len(deck["slides"]), "layouts": [s.get("layout") for s in deck["slides"]]},
        warnings=[w for w in warnings if w][:8] or None,
    )


async def revise_deck(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    current = _load_current_deck(ctx)
    if current is None:
        raise ToolError("当前没有可修订的幻灯片内容（缺少 outputs/deck.json）", retryable=False)
    instruction = str(args.get("instruction") or "").strip()
    mode = str(args.get("mode") or "revise").strip()
    if mode not in ("revise", "repair"):
        mode = "revise"
    if not instruction:
        if mode == "repair":
            raise ToolError("revise_deck(repair) 需要 instruction 描述待修复问题")
        instruction = ctx.revision_instruction or ctx.instruction
    messages = revise_messages(
        ctx.instruction,
        skill=ctx.skill_prompt,
        current_deck=current,
        mode=mode,
        revision_instruction=instruction,
        analysis=ctx.state.get("analysis"),
        history=ctx.history,
    )
    try:
        raw, _result = await ctx.llm.chat_json(messages, purpose="revise", temperature=None)
    except LLMError as exc:
        raise _llm_tool_error("幻灯片修订", exc) from exc
    except Exception as exc:
        raise _llm_tool_error("幻灯片修订", exc) from exc
    deck = _normalize_deck(raw, ctx, stage="幻灯片修订")
    report = _check_deck(deck, stage="幻灯片修订")
    ctx.state["deck"] = deck
    ctx.state["title"] = deck["title"]
    ctx.state["slide_count"] = len(deck["slides"])
    _write_deck_mirror(ctx, deck)
    warnings = [f"{i.get('slide', '')} {i.get('message', '')}".strip() for i in report["issues"] if i.get("level") == "warning"]
    label = "自动修复" if mode == "repair" else "用户修订"
    return ok(
        f"已完成幻灯片{label}：{len(deck['slides'])} 页，标题《{deck['title']}》",
        {"title": deck["title"], "slide_count": len(deck["slides"]), "mode": mode},
        warnings=[w for w in warnings if w][:8] or None,
    )


def _normalize_review(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    verdict = str(raw.get("verdict") or "pass").strip().lower()
    if verdict not in REVIEW_VERDICTS:
        verdict = "pass"
    try:
        score = int(float(raw.get("score") or 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))
    strengths = [str(s).strip() for s in (raw.get("strengths") or []) if str(s).strip()][:6]
    issues: list[dict[str, Any]] = []
    for item in raw.get("issues") or []:
        if len(issues) >= 12:
            break
        if not isinstance(item, dict):
            continue
        problem = str(item.get("problem") or "").strip()
        if not problem:
            continue
        severity = str(item.get("severity") or "low").strip().lower()
        if severity not in REVIEW_SEVERITIES:
            severity = "low"
        issues.append(
            {
                "slide_id": str(item.get("slide_id") or "").strip(),
                "severity": severity,
                "problem": problem[:200],
                "suggestion": str(item.get("suggestion") or "").strip()[:200],
            }
        )
    if any(i["severity"] in ("high", "medium") for i in issues):
        verdict = "revise"
    summary = str(raw.get("summary") or "").strip()[:300]
    return {"verdict": verdict, "score": score, "strengths": strengths, "issues": issues, "summary": summary}


async def review_deck(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    deck = _load_current_deck(ctx)
    if deck is None:
        raise ToolError("当前没有可审校的幻灯片内容（缺少 outputs/deck.json）", retryable=False)
    messages = review_messages(ctx.instruction, skill=ctx.skill_prompt, deck=deck)
    warnings: list[str] = []
    try:
        raw, _result = await ctx.llm.chat_json(messages, purpose="review", temperature=None)
        review = _normalize_review(raw)
    except Exception as exc:
        # Review is advisory: never block the task on a reviewer failure.
        review = {
            "verdict": "pass",
            "score": 0,
            "strengths": [],
            "issues": [],
            "summary": "审校模型调用失败，已跳过审校",
        }
        warnings.append(f"审校模型调用失败，已降级为通过：{exc}")
    ctx.state["review"] = review
    findings = [i for i in review["issues"] if i["severity"] in ("high", "medium")]
    verdict_text = "通过" if review["verdict"] == "pass" else "需修改"
    return ok(
        f"审校完成：评分 {review['score']}，结论「{verdict_text}」，发现 {len(findings)} 个需关注问题",
        {"verdict": review["verdict"], "score": review["score"], "issues": review["issues"], "strengths": review["strengths"], "summary": review["summary"]},
        warnings=warnings or None,
    )
