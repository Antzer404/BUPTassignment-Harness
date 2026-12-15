"""Plan normalisation + deterministic fallbacks for the LLM planner.

The LLM planner output is treated as a *proposal*: this module validates tool
names and arguments, enforces the mandatory final pipeline
(``render_pptx → render_preview → validate_deck``), bounds step counts and
fills in safe defaults.  If the LLM planner is unavailable or returns garbage
we fall back to a deterministic plan so a task can still be delivered.
"""

from __future__ import annotations

import json
from typing import Any

from ..schema import DEFAULT_SKILL_ID, MAX_PLAN_STEPS, MAX_SLIDES, MIN_SLIDES, TOOL_NAMES

TAIL_TOOLS: tuple[str, ...] = ("render_pptx", "render_preview", "validate_deck")
DATA_EXTS: tuple[str, ...] = (".csv", ".xlsx", ".xls")
TEXT_EXTS: tuple[str, ...] = (".md", ".txt", ".json")
CONTENT_TOOLS: tuple[str, ...] = ("generate_outline", "draft_slides", "revise_deck")
TEXT_FILE_EXTS: tuple[str, ...] = (".md", ".txt", ".json")

TOOL_TITLES: dict[str, str] = {
    "list_files": "检查素材文件",
    "read_file": "读取素材文本",
    "analyze_data": "分析数据文件",
    "generate_outline": "生成页面大纲",
    "draft_slides": "撰写幻灯片内容",
    "revise_deck": "修订幻灯片",
    "review_deck": "内容审校",
    "render_pptx": "渲染 PPTX 成品",
    "render_preview": "生成网页预览",
    "validate_deck": "校验并回读成品",
    "write_file": "写入交付文件",
    "delete_file": "删除文件",
}


def _ext(name: str) -> str:
    lowered = str(name or "").lower()
    for ext in (".xlsx", ".xls", ".csv", ".md", ".txt", ".json", ".html"):
        if lowered.endswith(ext):
            return ext
    return ""


def _basename(path: str) -> str:
    return str(path or "").replace("\\", "/").split("/")[-1]


def _data_files(files: list[dict[str, Any]]) -> list[str]:
    return [f["name"] for f in files if _ext(f.get("name", "")) in DATA_EXTS]


def _text_files(files: list[dict[str, Any]]) -> list[str]:
    return [f["name"] for f in files if _ext(f.get("name", "")) in TEXT_EXTS]


def _clamp_count(value: Any, default: int = 10) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = default
    return max(MIN_SLIDES, min(MAX_SLIDES, count))


def _default_step_args(tool: str, *, files: list[dict[str, Any]], slide_count: int, revision_instruction: str, instruction: str) -> dict[str, Any]:
    if tool == "analyze_data":
        data = _data_files(files)
        return {"path": f"inputs/{data[0]}"} if data else {}
    if tool == "read_file":
        texts = _text_files(files)
        return {"path": f"inputs/{texts[0]}"} if texts else {}
    if tool == "generate_outline":
        return {"slide_count": slide_count}
    if tool == "revise_deck":
        return {"instruction": (revision_instruction or instruction or "").strip(), "mode": "user"}
    return {}


def _step(step_id: str, tool: str, args: dict[str, Any], *, title: str | None = None, purpose: str = "") -> dict[str, Any]:
    return {
        "id": step_id,
        "title": title or TOOL_TITLES.get(tool, tool),
        "tool": tool,
        "args": args,
        "purpose": purpose or f"执行 {TOOL_TITLES.get(tool, tool)}",
    }


def _public_step(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": step.get("id"),
        "title": step.get("title"),
        "tool": step.get("tool"),
        "args": step.get("args") or {},
        "purpose": step.get("purpose") or "",
    }


def public_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_public_step(s) for s in steps]


# ---------------------------------------------------------------------------
# Normalisation of planner output
# ---------------------------------------------------------------------------
def _normalize_steps(
    raw_steps: Any,
    *,
    files: list[dict[str, Any]],
    slide_count: int,
    revision_instruction: str,
    instruction: str,
    enable_review: bool,
    start_index: int = 1,
    ensure_content: bool,
    intent: str,
    ensure_tail: bool,
    prefix: str = "st",
) -> list[dict[str, Any]]:
    data_names = _data_files(files)
    text_names = _text_files(files)
    valid_inputs = {f"inputs/{name}" for name in data_names + text_names}

    body_raw: list[dict[str, Any]] = []
    tail_seen: dict[str, dict[str, Any]] = {}
    tail_started = False
    for item in raw_steps if isinstance(raw_steps, list) else []:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip()
        if tool not in TOOL_NAMES:
            continue
        args = item.get("args")
        args = dict(args) if isinstance(args, dict) else {}
        title = str(item.get("title") or "").strip() or None
        purpose = str(item.get("purpose") or "").strip()
        if tool in TAIL_TOOLS:
            tail_started = True
            if tool not in tail_seen:
                tail_seen[tool] = _step("", tool, {}, title=title, purpose=purpose)
            continue
        if tail_started:
            continue  # steps after the render pipeline are dropped
        # sanitise args
        if tool == "analyze_data":
            path = str(args.get("path") or "").strip()
            if not path:
                if not data_names:
                    continue
                path = f"inputs/{data_names[0]}"
            elif path not in valid_inputs and not any(path.endswith(n) for n in data_names):
                if not data_names:
                    continue
                path = f"inputs/{data_names[0]}"
            elif not path.startswith("inputs/"):
                path = f"inputs/{path}"
            args = {"path": path}
            if args.get("sheet") is not None:
                args["sheet"] = str(args["sheet"])
        elif tool == "read_file":
            path = str(args.get("path") or "").strip()
            if not path:
                if not text_names:
                    continue
                path = f"inputs/{text_names[0]}"
            elif path not in valid_inputs and not any(path.endswith(n) for n in text_names):
                if not text_names:
                    continue
                path = f"inputs/{text_names[0]}"
            elif not path.startswith("inputs/"):
                path = f"inputs/{path}"
            args = {"path": path}
        elif tool == "generate_outline":
            args = {"slide_count": _clamp_count(args.get("slide_count"), slide_count)}
        elif tool == "draft_slides":
            args = {}
        elif tool == "revise_deck":
            args = {
                "instruction": str(args.get("instruction") or revision_instruction or instruction or "").strip(),
                "mode": "user",
            }
        elif tool == "review_deck":
            args = {}
        elif tool == "write_file":
            path = str(args.get("path") or "").strip()
            content = args.get("content")
            if not path or not isinstance(content, str) or not content.strip():
                continue
            args = {"path": path, "content": content, "overwrite": bool(args.get("overwrite"))}
        elif tool == "delete_file":
            path = str(args.get("path") or "").strip()
            if not path:
                continue
            args = {"path": path}
        elif tool == "list_files":
            args = {}
        body_raw.append({"tool": tool, "args": args, "title": title, "purpose": purpose})

    # drop duplicates (same tool + same args; content tools only once)
    deduped: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    content_seen: set[str] = set()
    for item in body_raw:
        tool = item["tool"]
        if tool in CONTENT_TOOLS or tool == "review_deck":
            if tool in content_seen:
                continue
            content_seen.add(tool)
            key = tool
        else:
            key = tool + "::" + json.dumps(item["args"], ensure_ascii=False, sort_keys=True)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(item)

    body = list(deduped)
    if not enable_review:
        body = [s for s in body if s["tool"] != "review_deck"]

    # ---- content sanity ----------------------------------------------------
    if ensure_content:
        body_tools = [s["tool"] for s in body]
        if intent == "revise":
            if "revise_deck" not in body_tools and "draft_slides" not in body_tools and "generate_outline" not in body_tools:
                body.insert(0, {"tool": "revise_deck", "args": {"instruction": (revision_instruction or instruction or "").strip(), "mode": "user"}, "title": None, "purpose": "按用户要求修订现有幻灯片"})
        else:
            if "draft_slides" in body_tools:
                if "generate_outline" not in body_tools:
                    idx = body_tools.index("draft_slides")
                    body.insert(idx, {"tool": "generate_outline", "args": {"slide_count": slide_count}, "title": None, "purpose": "生成页面级大纲"})
            else:
                body.append({"tool": "generate_outline", "args": {"slide_count": slide_count}, "title": None, "purpose": "生成页面级大纲"})
                body.append({"tool": "draft_slides", "args": {}, "title": None, "purpose": "撰写完整幻灯片内容"})

    # cap body so body + tail <= MAX_PLAN_STEPS
    tail: list[dict[str, Any]] = []
    canonical_tail = list(TAIL_TOOLS) if ensure_tail else [t for t in TAIL_TOOLS if t in tail_seen]
    max_body = max(1, MAX_PLAN_STEPS - len(canonical_tail))
    body = body[:max_body]
    for tool in canonical_tail:
        existing = tail_seen.get(tool)
        if existing is not None:
            tail.append(existing)
        else:
            tail.append({"tool": tool, "args": {}, "title": None, "purpose": ""})

    steps: list[dict[str, Any]] = []
    for item in body + tail:
        tool = item["tool"]
        args = item["args"]
        title = item.get("title") or TOOL_TITLES.get(tool, tool)
        if tool in ("analyze_data", "read_file") and args.get("path"):
            title = f"{TOOL_TITLES[tool]} {_basename(args['path'])}"
        steps.append(_step(f"{prefix}{start_index + len(steps)}", tool, args, title=title, purpose=item.get("purpose") or ""))
    return steps


def fallback_plan(
    instruction: str,
    *,
    files: list[dict[str, Any]],
    has_deck: bool,
    default_skill: str = DEFAULT_SKILL_ID,
    slide_count: int | None = None,
    intent: str | None = None,
    enable_review: bool = True,
) -> dict[str, Any]:
    """Deterministic plan used when the LLM planner output is unusable."""
    if intent not in ("create", "revise"):
        intent = "revise" if has_deck else "create"
    count = _clamp_count(slide_count if slide_count is not None else (8 if "精简" in instruction else 12 if any(k in instruction for k in ("详细", "完整", "全面")) else 10))
    revision_instruction = instruction.strip() if intent == "revise" else ""
    raw_steps: list[dict[str, Any]] = []
    if intent == "revise" and has_deck:
        raw_steps.append({"tool": "revise_deck", "args": {"instruction": revision_instruction, "mode": "user"}, "purpose": "按用户要求修订幻灯片"})
        if enable_review:
            raw_steps.append({"tool": "review_deck", "args": {}, "purpose": "审校修订结果"})
    else:
        data = _data_files(files)
        texts = _text_files(files)
        if data:
            raw_steps.append({"tool": "analyze_data", "args": {"path": f"inputs/{data[0]}"}, "purpose": "提取统计洞察与图表数据"})
        if texts:
            raw_steps.append({"tool": "read_file", "args": {"path": f"inputs/{texts[0]}"}, "purpose": "读取文字素材要点"})
        raw_steps.extend(
            [
                {"tool": "generate_outline", "args": {"slide_count": count}, "purpose": "规划页面级大纲"},
                {"tool": "draft_slides", "args": {}, "purpose": "撰写完整幻灯片内容"},
            ]
        )
        if enable_review:
            raw_steps.append({"tool": "review_deck", "args": {}, "purpose": "审校内容质量"})
    steps = _normalize_steps(
        raw_steps,
        files=files,
        slide_count=count,
        revision_instruction=revision_instruction,
        instruction=instruction,
        enable_review=enable_review,
        ensure_content=True,
        intent=intent,
        ensure_tail=True,
    )
    return {
        "intent": intent,
        "title": instruction.strip()[:20] or "演示文稿",
        "topic": instruction.strip()[:60],
        "audience": "",
        "skill_id": default_skill,
        "slide_count": count,
        "language": "zh-CN",
        "summary": "自动生成的默认计划",
        "revision_instruction": revision_instruction,
        "steps": steps,
        "source": "fallback",
    }


def normalize_plan(
    raw: Any,
    *,
    instruction: str,
    skill_ids: list[str],
    files: list[dict[str, Any]],
    has_deck: bool,
    default_skill: str = DEFAULT_SKILL_ID,
    enable_review: bool = True,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return fallback_plan(instruction, files=files, has_deck=has_deck, default_skill=default_skill, enable_review=enable_review)
    fallback = fallback_plan(instruction, files=files, has_deck=has_deck, default_skill=default_skill, enable_review=enable_review)
    intent = raw.get("intent")
    if intent not in ("create", "revise"):
        intent = "revise" if has_deck else "create"
    skill_id = str(raw.get("skill_id") or "").strip()
    if skill_id not in skill_ids:
        skill_id = default_skill
    count = _clamp_count(raw.get("slide_count"), fallback["slide_count"])
    revision_instruction = str(raw.get("revision_instruction") or "").strip()
    if intent == "revise" and not revision_instruction:
        revision_instruction = instruction.strip()
    steps_raw = raw.get("steps")
    steps = _normalize_steps(
        steps_raw,
        files=files,
        slide_count=count,
        revision_instruction=revision_instruction,
        instruction=instruction,
        enable_review=enable_review,
        ensure_content=True,
        intent=intent,
        ensure_tail=True,
    )
    # keep the planned step count consistent with the outline step, if any
    for step in steps:
        if step["tool"] == "generate_outline":
            count = _clamp_count(step["args"].get("slide_count"), count)
            step["args"]["slide_count"] = count
    title = str(raw.get("title") or "").strip() or fallback["title"]
    return {
        "intent": intent,
        "title": title[:60],
        "topic": str(raw.get("topic") or "").strip()[:120] or title,
        "audience": str(raw.get("audience") or "").strip()[:60],
        "skill_id": skill_id,
        "slide_count": count,
        "language": "zh-CN",
        "summary": str(raw.get("summary") or "").strip()[:200],
        "revision_instruction": revision_instruction[:500],
        "steps": steps,
        "source": "llm",
    }


# ---------------------------------------------------------------------------
# Replanning
# ---------------------------------------------------------------------------
def fallback_replan(
    *,
    instruction: str,
    failed_step: dict[str, Any],
    files: list[dict[str, Any]],
    has_deck: bool,
    has_outline: bool,
    default_skill: str = DEFAULT_SKILL_ID,
    enable_review: bool = True,
) -> dict[str, Any]:
    """Deterministic adjustment of the remaining plan after a step failure."""
    tool = str(failed_step.get("tool") or "")
    raw_steps: list[dict[str, Any]] = []

    def tail_from(start: str) -> list[dict[str, Any]]:
        order = list(TAIL_TOOLS)
        return [{"tool": t, "args": {}, "purpose": ""} for t in order[order.index(start) :]] if start in order else []

    if has_deck:
        if tool == "render_pptx" or tool == "render_preview" or tool == "validate_deck":
            raw_steps = tail_from(tool)
        elif tool == "review_deck":
            raw_steps = [{"tool": "render_pptx", "args": {}, "purpose": ""}, {"tool": "render_preview", "args": {}, "purpose": ""}, {"tool": "validate_deck", "args": {}, "purpose": ""}]
        elif tool == "revise_deck":
            # retry revision once; if it fails again the next replan falls back to delivering the current deck
            raw_steps = [
                {"tool": "revise_deck", "args": {"instruction": instruction.strip(), "mode": "user"}, "purpose": "重试修订"},
                {"tool": "render_pptx", "args": {}, "purpose": ""},
                {"tool": "render_preview", "args": {}, "purpose": ""},
                {"tool": "validate_deck", "args": {}, "purpose": ""},
            ]
        else:
            raw_steps = [{"tool": "revise_deck", "args": {"instruction": instruction.strip(), "mode": "user"}, "purpose": "重试修订"}]
            raw_steps += [{"tool": "render_pptx", "args": {}, "purpose": ""}, {"tool": "render_preview", "args": {}, "purpose": ""}, {"tool": "validate_deck", "args": {}, "purpose": ""}]
    else:
        if not has_outline:
            raw_steps.append({"tool": "generate_outline", "args": {"slide_count": 10}, "purpose": "重新生成大纲"})
        raw_steps.append({"tool": "draft_slides", "args": {}, "purpose": "重新撰写幻灯片内容"})
        if enable_review:
            raw_steps.append({"tool": "review_deck", "args": {}, "purpose": ""})
        raw_steps += [{"tool": "render_pptx", "args": {}, "purpose": ""}, {"tool": "render_preview", "args": {}, "purpose": ""}, {"tool": "validate_deck", "args": {}, "purpose": ""}]

    steps = _normalize_steps(
        raw_steps,
        files=files,
        slide_count=10,
        revision_instruction=instruction.strip(),
        instruction=instruction,
        enable_review=enable_review,
        start_index=1,
        ensure_content=False,
        intent="revise" if has_deck else "create",
        ensure_tail=False,
        prefix="r",
    )
    ids = string_ids(steps, prefix="r")
    return {
        "action": "replace",
        "reason": f"「{failed_step.get('title') or tool}」失败，自动调整后续步骤（{len(ids)} 步）",
        "steps": steps,
    }


def string_ids(steps: list[dict[str, Any]], *, prefix: str = "r") -> list[str]:
    for i, step in enumerate(steps, 1):
        step["id"] = f"{prefix}{i}"
    return [step["id"] for step in steps]


def normalize_replan(
    raw: Any,
    *,
    instruction: str,
    files: list[dict[str, Any]],
    enable_review: bool,
    start_index: int = 1,
) -> dict[str, Any] | None:
    """Normalise LLM replan output; returns ``None`` when unusable."""
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "replace").strip().lower()
    if action not in ("replace", "abort"):
        action = "replace"
    reason = str(raw.get("reason") or "").strip()[:200]
    if action == "abort":
        return {"action": "abort", "reason": reason or "无法继续执行剩余步骤", "steps": []}
    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        return None
    steps = _normalize_steps(
        steps_raw,
        files=files,
        slide_count=10,
        revision_instruction=instruction.strip(),
        instruction=instruction,
        enable_review=enable_review,
        start_index=1,
        ensure_content=False,
        intent="create",
        ensure_tail=False,
        prefix="r",
    )
    if not steps:
        return None
    string_ids(steps, prefix="r")
    return {"action": "replace", "reason": reason or f"调整剩余步骤（{len(steps)} 步）", "steps": steps}
