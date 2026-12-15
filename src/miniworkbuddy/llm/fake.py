"""Offline fake LLM used by the ``--fake`` demo mode and the test-suite.

It implements the same synchronous API as :class:`miniworkbuddy.llm.client.LLMClient`
(``chat`` / ``chat_json`` / ``chat_text`` / ``close``) but never touches the
network: every prompt stage is answered by a deterministic, schema-valid default.
Tests can override any stage through ``script`` or make stages fail through
``fail_stages``.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from .client import LLMError, extract_json
from .prompts import MARKERS  # noqa: F401  (documents the prompt-stage contract)

FAKE_MODEL = "fake-miniworkbuddy"

_MARKER_RE = re.compile(r"\[MiniWorkBuddy\]\[(\w+)\]")
_LAYOUTS = ("cover", "agenda", "section", "bullets", "two_col", "chart", "table", "stats", "quote", "closing")
_DEFAULT_SKILLS = ["business-blue", "academic-ink", "minimal-ink", "tech-night", "vibrant-orange"]


class FakeLLMError(LLMError):
    """Raised when the fake model is scripted to fail or gets an unknown stage."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message, retryable=retryable)


# ---------------------------------------------------------------------------
# Small parsing / text helpers
# ---------------------------------------------------------------------------
def _stage_of(messages: list[dict[str, Any]]) -> str:
    if not messages:
        return ""
    match = _MARKER_RE.search(str(messages[0].get("content") or ""))
    return match.group(1) if match else ""


def _user_text(messages: list[dict[str, Any]]) -> str:
    return "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")


def _first_value(text: str, label: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(label):
            return stripped[len(label):].strip()
    return ""


def _extract_json_after(text: str, label: str) -> Any:
    """Return the first JSON object that appears after ``label`` (brace matched)."""
    idx = text.find(label)
    if idx < 0:
        return None
    start = text.find("{", idx + len(label))
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for pos in range(start, len(text)):
        ch = text[pos]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:pos + 1])
                    except ValueError:
                        return None
    return None


def _fit(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    if limit <= 1:
        return value[:limit]
    return value if len(value) <= limit else value[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# FakeLLM
# ---------------------------------------------------------------------------
class FakeLLM:
    """Deterministic stand-in for :class:`LLMClient` (no network, no API key).

    ``script`` maps a prompt stage (``plan`` / ``replan`` / ``outline`` /
    ``draft`` / ``revise`` / ``review`` / ``summary``) to:

    * a plain value (dict for JSON stages, str for ``summary``);
    * an exception instance, which is raised as-is;
    * a callable ``(messages) -> value``;
    * a list of the above, consumed one entry per call.

    ``fail_stages`` makes any named stage raise :class:`FakeLLMError`.
    ``calls`` records every invocation as ``{"stage": ...}`` for assertions.
    """

    def __init__(
        self,
        *,
        model: str = FAKE_MODEL,
        script: dict[str, Any] | None = None,
        fail_stages: set[str] | list[str] | None = None,
        latency: float = 0.0,
    ) -> None:
        self.model = model
        self.script: dict[str, Any] = {}
        for key, value in (script or {}).items():
            self.script[key] = list(value) if isinstance(value, list) else value
        self.fail_stages = set(fail_stages or [])
        self.latency = float(latency or 0.0)
        self.calls: list[dict[str, Any]] = []

    # -- LLMClient-compatible surface ----------------------------------------
    def close(self) -> None:  # pragma: no cover - nothing to release
        return None

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int = 4096,
        response_format: str | None = "json",
        purpose: str = "",
    ) -> dict[str, Any]:
        stage = _stage_of(messages)
        value = self._resolve(stage, messages)
        content = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return self._result(content)

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int = 4096,
        purpose: str = "",
    ) -> tuple[Any, dict[str, Any]]:
        stage = _stage_of(messages)
        value = self._resolve(stage, messages)
        if isinstance(value, str):
            try:
                value = extract_json(value)
            except ValueError as exc:
                raise FakeLLMError(f"FakeLLM 脚本注入的 {stage} 不是合法 JSON：{exc}") from exc
        return value, self._result(json.dumps(value, ensure_ascii=False))

    def chat_text(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int = 2048,
        purpose: str = "",
    ) -> tuple[str, dict[str, Any]]:
        stage = _stage_of(messages)
        value = self._resolve(stage, messages)
        text = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).strip()
        if not text:
            raise FakeLLMError("FakeLLM 返回空文本")
        return text, self._result(text)

    # -- internals ------------------------------------------------------------
    @staticmethod
    def _result(content: str) -> dict[str, Any]:
        return {
            "content": content,
            "reasoning": "",
            "model": FAKE_MODEL,
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "reasoning_tokens": 0},
            "duration_ms": 0,
            "endpoint": "fake://miniworkbuddy",
        }

    def _resolve(self, stage: str, messages: list[dict[str, str]]) -> Any:
        self.calls.append({"stage": stage})
        if self.latency > 0:
            time.sleep(self.latency)
        if stage in self.script:
            entry = self.script[stage]
            if isinstance(entry, list):
                if not entry:
                    raise FakeLLMError(f"FakeLLM 脚本 stage={stage} 已耗尽")
                entry = entry.pop(0)
            if isinstance(entry, BaseException):
                raise entry
            if callable(entry):
                return entry(messages)
            return entry
        if stage in self.fail_stages:
            raise FakeLLMError(f"FakeLLM 模拟失败：stage={stage}")
        handlers: dict[str, Callable[[list[dict[str, str]]], Any]] = {
            "plan": self._plan,
            "replan": self._replan,
            "outline": self._outline,
            "draft": self._draft,
            "revise": self._revise,
            "review": self._review,
            "summary": self._summary,
        }
        handler = handlers.get(stage)
        if handler is None:
            raise FakeLLMError(f"FakeLLM 无法识别提示阶段：{stage or '（缺少 [MiniWorkBuddy][stage] 标记）'}")
        return handler(messages)

    # -- parsing helpers ------------------------------------------------------
    @staticmethod
    def _clean_topic(instruction: str) -> str:
        text = str(instruction or "").strip()
        text = re.split(r"[。！？!?；;\n]", text)[0].strip()
        text = re.sub(r"^(请|帮我|帮忙|麻烦|给我)?(帮我|帮忙)?(做|制作|生成|写|准备|整理|输出|来)(一份|一个|一套)?\s*", "", text).strip()
        text = re.sub(r"^\d+\s*页(的)?\s*", "", text).strip()
        text = re.sub(r"的?(主题分享|主题演讲|分享|汇报|演示)$", "", text).strip()
        text = re.sub(r"(的)?(PPT|ppt|演示文稿|幻灯片|汇报材料|课件)$", "", text).strip()
        text = re.split(r"[，,]", text)[0].strip()
        text = text.strip("《》「」『』\"'“”‘’ ")
        return _fit(text or "演示文稿", 40)

    @staticmethod
    def _slide_count(instruction: str) -> int:
        match = re.search(r"(\d+)\s*页", instruction)
        if match:
            count = int(match.group(1))
        elif "精简" in instruction:
            count = 8
        elif "详细" in instruction or "完整" in instruction:
            count = 12
        else:
            count = 10
        return max(3, min(14, count))

    @staticmethod
    def _skill_for(instruction: str, available: list[str]) -> str:
        rules = [
            ("academic-ink", ("学术", "答辩", "论文", "研究", "课程", "调研")),
            ("minimal-ink", ("极简", "简约", "黑白", "简洁", "性冷淡")),
            ("tech-night", ("科技", "深色", "发布会", "未来", "之夜", "赛博")),
            ("vibrant-orange", ("活力", "橙色", "青春", "运动", "热情")),
            ("business-blue", ("商务", "汇报", "工作", "销售", "市场", "季度", "金融", "经营")),
        ]
        for skill_id, keywords in rules:
            if skill_id in available and any(word in instruction for word in keywords):
                return skill_id
        if "business-blue" in available:
            return "business-blue"
        return available[0] if available else "business-blue"

    # -- stage defaults --------------------------------------------------------
    def _outline_slides(self, count: int, deck_title: str) -> list[dict[str, str]]:
        count = max(3, min(14, int(count)))
        header: list[dict[str, str]] = [
            {"title": deck_title, "purpose": "封面：呈现主题、场合与核心信息", "layout": "cover"},
        ]
        if count >= 6:
            header.append({"title": "目录", "purpose": "目录：概览四个部分的内容结构", "layout": "agenda"})
        footer = [{"title": "谢谢聆听", "purpose": "结束页：致谢并邀请交流", "layout": "closing"}]
        pool: list[dict[str, str]] = [
            {"title": "01 背景与现状：关键变化正在发生", "purpose": "章节页：进入背景与现状部分", "layout": "section"},
            {"title": "现状观察：三个变化值得关注", "purpose": "要点页：概括现状层面的关键观察", "layout": "bullets"},
            {"title": "核心数据：整体趋势稳中向好", "purpose": "图表页：用数据支撑趋势判断", "layout": "chart"},
            {"title": "02 洞察与建议：从数据到行动", "purpose": "章节页：进入洞察与建议部分", "layout": "section"},
            {"title": "对比分析：不同方案的关键差异", "purpose": "表格页：对比不同方案或维度表现", "layout": "table"},
            {"title": "机会与挑战：两面看问题", "purpose": "对比页：呈现机会与挑战", "layout": "two_col"},
            {"title": "关键数字：四个值得记住的结论", "purpose": "数字页：突出关键量化结论", "layout": "stats"},
            {"title": "一句话点题", "purpose": "金句页：用一句话强化主题记忆", "layout": "quote"},
            {"title": "行动清单：三步走推进落地", "purpose": "要点页：给出可执行的行动建议", "layout": "bullets"},
            {"title": "风险与应对：提前准备预案", "purpose": "对比页：说明主要风险与应对措施", "layout": "two_col"},
            {"title": "趋势展望：下一阶段的关键指标", "purpose": "图表页：展望下一阶段的数据趋势", "layout": "chart"},
            {"title": "落地路径：从试点到规模化", "purpose": "对比页：说明从试点到规模化的路径", "layout": "two_col"},
            {"title": "数据补充：分区域表现一览", "purpose": "图表页：补充分区域的数据表现", "layout": "chart"},
        ]
        need = count - len(header) - len(footer)
        body = pool[: max(0, need)]
        extra = 0
        while len(body) < need:
            extra += 1
            body.append(
                {"title": _fit(f"延伸观察：值得持续跟踪的线索 {extra}", 28), "purpose": "要点页：补充可延展的观察", "layout": "bullets"}
            )
        return [*header, *body, *footer]

    def _plan(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        user = _user_text(messages)
        instruction = _first_value(user, "用户需求：") or "生成一份演示文稿"
        context = system + "\n" + user
        has_deck = "是否已有 PPT：是" in context
        files = re.findall(r"^- inputs/([^\s（]+)（(\w+)，", context, re.M)
        data_files = [name for name, kind in files if kind == "data"]
        text_files = [name for name, kind in files if kind == "text"]
        redo = any(word in instruction for word in ("重新做", "重做", "重新生成", "新主题", "另做", "再做一份"))
        intent = "revise" if has_deck and not redo else "create"
        available = re.findall(r"^- ([a-z0-9\-]+)（", system, re.M) or list(_DEFAULT_SKILLS)
        skill_id = self._skill_for(instruction, available)
        count = self._slide_count(instruction)
        topic = self._clean_topic(instruction)
        title = _fit(topic, 24)

        steps: list[dict[str, Any]] = []
        read_steps: list[dict[str, Any]] = []
        if intent == "create":
            if data_files:
                read_steps.append({"title": "分析数据文件", "tool": "analyze_data", "args": {"path": f"inputs/{data_files[0]}"}, "purpose": "读取并分析数据文件，提取图表与洞察"})
            if text_files:
                read_steps.append({"title": "读取文本素材", "tool": "read_file", "args": {"path": f"inputs/{text_files[0]}"}, "purpose": "读取文本素材，提取关键观点"})
            for extra_file in data_files[1:]:
                if len(read_steps) >= 2:
                    break
                read_steps.append({"title": "补充分析数据", "tool": "analyze_data", "args": {"path": f"inputs/{extra_file}"}, "purpose": "补充分析另一份数据文件"})
            steps.extend(read_steps[:2])
            steps.extend(
                [
                    {"title": "生成页面大纲", "tool": "generate_outline", "args": {"slide_count": count}, "purpose": "规划页面结构与版式"},
                    {"title": "撰写幻灯片内容", "tool": "draft_slides", "args": {}, "purpose": "按大纲撰写完整页面内容与备注"},
                    {"title": "审校内容质量", "tool": "review_deck", "args": {}, "purpose": "检查内容质量与结构完整性"},
                ]
            )
        else:
            steps.extend(
                [
                    {"title": "修订幻灯片内容", "tool": "revise_deck", "args": {"instruction": instruction, "mode": "revise"}, "purpose": "按本轮修改要求重写幻灯片"},
                    {"title": "审校内容质量", "tool": "review_deck", "args": {}, "purpose": "检查修订后的内容是否可交付"},
                ]
            )
        steps.extend(
            [
                {"title": "渲染 PPTX 成品", "tool": "render_pptx", "args": {}, "purpose": "生成可交付的 PowerPoint 文件"},
                {"title": "生成网页预览", "tool": "render_preview", "args": {}, "purpose": "生成浏览器预览页便于检查"},
                {"title": "校验结构与成品", "tool": "validate_deck", "args": {}, "purpose": "校验结构、排版与成品文件"},
            ]
        )
        for index, step in enumerate(steps, start=1):
            step["id"] = f"st{index}"
        summary = (
            f"{'先读取素材并提炼关键数据，再' if read_steps else ''}生成 {count} 页幻灯片，完成内容审校后渲染 PPTX 与网页预览并自动校验。"
            if intent == "create"
            else "按本轮修改要求重写幻灯片，审校后重新渲染 PPTX 与网页预览并自动校验。"
        )
        return {
            "intent": intent,
            "title": title,
            "topic": topic,
            "audience": "课程听众",
            "skill_id": skill_id,
            "slide_count": count,
            "language": "zh-CN",
            "summary": summary,
            "revision_instruction": instruction if intent == "revise" else "",
            "steps": steps,
        }

    def _outline(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        user = _user_text(messages)
        match = re.search(r"总页数必须恰好为\s*(\d+)\s*页", system)
        count = max(3, min(14, int(match.group(1)))) if match else 10
        instruction = _first_value(user, "用户需求：") or ""
        deck_title = _fit(self._clean_topic(instruction), 28)
        return {
            "title": deck_title,
            "subtitle": "——基于数据的洞察与行动建议",
            "slides": self._outline_slides(count, deck_title),
        }

    def _draft(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        user = _user_text(messages)
        instruction = _first_value(user, "用户需求：") or ""
        outline = _extract_json_after(user, "页面大纲：")
        raw_slides = outline.get("slides") if isinstance(outline, dict) else None
        layouts: list[str] = []
        titles: list[str] = []
        if isinstance(raw_slides, list) and raw_slides:
            for slide in raw_slides:
                if isinstance(slide, dict):
                    layouts.append(str(slide.get("layout") or "bullets"))
                    titles.append(str(slide.get("title") or ""))
        if not layouts:
            count_match = re.search(r"目标页数：\s*(\d+)", user)
            count = max(3, min(14, int(count_match.group(1)))) if count_match else 10
            topic = self._clean_topic(instruction)
            fallback = self._outline_slides(count, _fit(topic, 28))
            layouts = [s["layout"] for s in fallback]
            titles = [s["title"] for s in fallback]
        topic = self._clean_topic(instruction)
        deck_title = _fit(topic or (outline.get("title") if isinstance(outline, dict) else "") or "演示文稿", 28)
        skill_match = re.search(r'"skill_id":\s*"([a-z0-9\-]+)"', system)
        skill_id = skill_match.group(1) if skill_match else "business-blue"
        return self._build_deck(layouts, titles, deck_title, skill_id)

    def _revise(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        user = _user_text(messages)
        instruction = _first_value(user, "用户需求：") or _first_value(user, "原始用户需求：") or ""
        current = _extract_json_after(user, "当前 deck：")
        if not isinstance(current, dict):
            current = {}
        current_slides = current.get("slides") if isinstance(current.get("slides"), list) else []
        count = max(3, min(14, len(current_slides))) if current_slides else 10
        repair = "自动修复" in system
        current_title = _fit(str(current.get("title") or self._clean_topic(instruction) or "演示文稿"), 28)
        skill_match = re.search(r'"skill_id":\s*"([a-z0-9\-]+)"', system)
        skill_id = skill_match.group(1) if skill_match else "business-blue"

        if repair:
            outline = self._outline_slides(count, current_title)
            return self._build_deck([s["layout"] for s in outline], [s["title"] for s in outline], current_title, skill_id)

        new_title = current_title
        title_match = re.search(r"标题[^。；\n]{0,8}?(?:改成|改为|换成|变为)\s*[「“\"']?([^」”\"'，。；\n]+)", instruction)
        if title_match:
            new_title = _fit(title_match.group(1).strip(), 28)
        target = count
        count_match = re.search(r"(?:改成|改为|调整到|精简到|缩减到|压缩到|减少到|增加到|扩充到)\s*(\d+)\s*页", instruction)
        if count_match:
            target = int(count_match.group(1))
        elif any(word in instruction for word in ("加一页", "增加一页", "多一页")):
            target = count + 1
        elif any(word in instruction for word in ("删掉一页", "删一页", "减少一页", "去掉一页", "少一页")):
            target = count - 1
        elif "精简" in instruction:
            target = count - 2
        elif "详细" in instruction or "扩充" in instruction:
            target = count + 2
        target = max(3, min(14, target))
        outline = self._outline_slides(target, new_title)
        deck = self._build_deck([s["layout"] for s in outline], [s["title"] for s in outline], new_title, skill_id)
        deck["subtitle"] = "——基于数据的洞察与行动建议（修订版）"
        return deck

    def _review(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "verdict": "pass",
            "score": 88,
            "strengths": ["结构完整，逻辑递进清晰", "数据与图表、表格相互印证", "备注完整，便于现场讲解"],
            "issues": [],
            "summary": "整体达到可交付标准，未发现需要修改的问题。",
        }

    def _replan(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        user = _user_text(messages)
        instruction = _first_value(user, "原始用户需求：") or ""
        count_match = re.search(r"页数：\s*(\d+)", user)
        count = max(3, min(14, int(count_match.group(1)))) if count_match else 10
        failed_match = re.search(r"tool=([a-z_]+)", user)
        failed_tool = failed_match.group(1) if failed_match else ""
        tail = {
            "render_pptx": ["render_pptx", "render_preview", "validate_deck"],
            "render_preview": ["render_preview", "validate_deck"],
            "validate_deck": ["validate_deck"],
            "review_deck": ["render_pptx", "render_preview", "validate_deck"],
        }
        if failed_tool in tail:
            tools = tail[failed_tool]
        elif failed_tool == "revise_deck":
            tools = ["revise_deck", "render_pptx", "render_preview", "validate_deck"]
        else:
            tools = ["generate_outline", "draft_slides", "review_deck", "render_pptx", "render_preview", "validate_deck"]
        steps: list[dict[str, Any]] = []
        for index, tool in enumerate(tools, start=1):
            step = self._step_for(tool, count, instruction)
            step["id"] = f"r{index}"
            steps.append(step)
        return {
            "action": "replace",
            "reason": "已调整剩余计划：跳过失败的步骤，补齐内容生成与渲染校验流程，确保交付完整 PPT。",
            "steps": steps,
        }

    @staticmethod
    def _step_for(tool: str, count: int, instruction: str) -> dict[str, Any]:
        table: dict[str, dict[str, Any]] = {
            "generate_outline": {"title": "生成页面大纲", "args": {"slide_count": count}, "purpose": "重新规划页面结构与版式"},
            "draft_slides": {"title": "撰写幻灯片内容", "args": {}, "purpose": "按大纲撰写完整页面内容与备注"},
            "revise_deck": {"title": "修订幻灯片内容", "args": {"instruction": instruction, "mode": "revise"}, "purpose": "按修改要求重写幻灯片"},
            "review_deck": {"title": "审校内容质量", "args": {}, "purpose": "检查内容质量与结构完整性"},
            "render_pptx": {"title": "渲染 PPTX 成品", "args": {}, "purpose": "生成可交付的 PowerPoint 文件"},
            "render_preview": {"title": "生成网页预览", "args": {}, "purpose": "生成浏览器预览页便于检查"},
            "validate_deck": {"title": "校验结构与成品", "args": {}, "purpose": "校验结构、排版与成品文件"},
        }
        meta = table.get(tool, {"title": tool, "args": {}, "purpose": ""})
        return {"title": meta["title"], "tool": tool, "args": dict(meta["args"]), "purpose": meta["purpose"]}

    def _summary(self, messages: list[dict[str, str]]) -> str:
        user = _user_text(messages)
        payload = _extract_json_after(user, "任务记录：")
        if not isinstance(payload, dict):
            payload = {}
        status = str(payload.get("status") or "completed")
        title = str(payload.get("deck_title") or payload.get("title") or "演示文稿")
        slides = payload.get("slides") or 0
        skill_name = str(payload.get("skill_name") or "商务蓝")
        files = [str(f) for f in (payload.get("files") or []) if f]
        replans = int(payload.get("replans") or 0)
        repairs = int(payload.get("repair_rounds") or 0)
        calls = int(payload.get("llm_calls") or len(self.calls))
        steps_total = int(payload.get("steps_total") or 0)
        steps_done = int(payload.get("steps_done") or 0)
        error = str(payload.get("error") or "未知错误")
        if status == "failed":
            text = (
                f"任务未能完成：{_fit(error, 60)}。已完成 {steps_done}/{steps_total} 步；"
                f"{('已生成：' + '、'.join(files[:3])) if files else '尚未生成成品文件'}。"
                "建议检查网络与大模型配置后重试，或换一种更简洁的描述重新发送。"
            )
        else:
            file_text = "、".join(files[:4]) if files else "成品已生成"
            extra = ""
            if repairs:
                extra += f"自动修复 {repairs} 轮；"
            if replans:
                extra += f"计划调整 {replans} 次；"
            text = (
                f"《{_fit(title, 24)}》已完成（{slides} 页 · {skill_name} 风格），成品：{file_text}。"
                f"{extra}共调用大模型 {calls} 次。如需调整标题、页数或任意页面，继续发送修改指令即可。"
            )
        text = text.strip()
        if len(text) > 160:
            text = text[:158] + "…"
        while len(text) < 80:
            text += "。"
        return text

    # -- deck builder ----------------------------------------------------------
    def _build_deck(self, layouts: list[str], titles: list[str], deck_title: str, skill_id: str) -> dict[str, Any]:
        slides: list[dict[str, Any]] = []
        section_no = 0
        for index, raw_layout in enumerate(layouts, start=1):
            layout = raw_layout if raw_layout in _LAYOUTS else "bullets"
            raw_title = titles[index - 1] if index - 1 < len(titles) else ""
            title = _fit(raw_title, 28)
            sid = f"s{index}"
            if layout == "cover":
                slide: dict[str, Any] = {
                    "id": sid,
                    "layout": "cover",
                    "kicker": "智能演示 · 自动生成",
                    "title": _fit(deck_title, 28),
                    "subtitle": "——基于数据的洞察与行动建议",
                    "author": "MiniWorkBuddy",
                    "date": "2026 年",
                    "notes": "开场问好，介绍主题与汇报场合；用一句话点明本次分享的核心结论，并提示听众将获得哪些关键信息。",
                }
            elif layout == "agenda":
                slide = {
                    "id": sid,
                    "layout": "agenda",
                    "title": title or "目录",
                    "items": ["背景与现状：关键变化与数据", "核心洞察：从数据到判断", "行动建议：可落地的三步", "风险与展望：下一阶段关注点"],
                    "notes": "简要介绍四个部分的内容安排，帮助听众建立整体预期；每部分用一句话概括重点。",
                }
            elif layout == "section":
                section_no += 1
                num = f"0{section_no}" if section_no < 10 else str(section_no)
                base = title or ["背景与现状", "洞察与建议", "风险与展望"][min(section_no - 1, 2)]
                if not re.match(r"^\d", base):
                    base = f"{num} {base}"
                slide = {
                    "id": sid,
                    "layout": "section",
                    "number": num,
                    "title": _fit(base, 28),
                    "items": ["关键变化", "数据支撑", "核心判断"],
                    "notes": f"进入第 {section_no} 部分：{_fit(base, 20)}。停顿一下再继续，提醒听众接下来要回答的问题。",
                }
            elif layout == "bullets":
                t = title or "关键观察"
                slide = {
                    "id": sid,
                    "layout": "bullets",
                    "title": _fit(t, 28),
                    "bullets": self._bullets_for(t),
                    "notes": f"本页围绕「{_fit(t, 20)}」展开：先给结论，再逐条说明依据；讲解时注意与前后页衔接，控制在 40 秒左右。",
                }
            elif layout == "two_col":
                t = title or "机会与挑战"
                slide = {
                    "id": sid,
                    "layout": "two_col",
                    "title": _fit(t, 28),
                    "left": {"heading": "机会", "items": ["需求持续释放，市场空间扩大", "工具成本下降，试点门槛降低", "政策与生态逐步完善，外部环境向好"]},
                    "right": {"heading": "挑战", "items": ["同质化竞争加剧，差异点难建立", "数据质量与合规要求持续提高", "组织能力与人才储备仍有不足"]},
                    "notes": "先讲左侧机会，再讲右侧挑战，形成对比；最后用一句话说明如何扬长避短。",
                }
            elif layout == "chart":
                t = title or "核心数据"
                slide = {
                    "id": sid,
                    "layout": "chart",
                    "title": _fit(t, 28),
                    "chart": {
                        "type": "bar",
                        "title": _fit(t, 20),
                        "unit": "%",
                        "categories": ["华东", "华北", "华南", "西部", "海外"],
                        "series": [
                            {"name": "2026Q3", "values": [32, 24, 18, 14, 12]},
                            {"name": "2025Q3", "values": [28, 25, 20, 15, 12]},
                        ],
                    },
                    "insights": ["华东与华北合计贡献超过一半份额", "海外业务占比同比提升，成为新增长点"],
                    "source": "示例数据（离线演示）",
                    "notes": "先说明图表口径与时间范围，再指出最重要的一个变化；用数据支撑判断，避免逐项念数字。",
                }
            elif layout == "table":
                t = title or "对比分析"
                slide = {
                    "id": sid,
                    "layout": "table",
                    "title": _fit(t, 28),
                    "headers": ["维度", "当前表现", "改进方向"],
                    "rows": [
                        ["覆盖范围", "重点城市为主", "向二三线延伸"],
                        ["用户口碑", "满意度中等偏上", "强化服务响应"],
                        ["成本结构", "获客成本偏高", "提升复购与转介"],
                        ["数据能力", "基础报表为主", "建设指标看板"],
                    ],
                    "source": "示例数据（离线演示）",
                    "notes": "按行列结构讲解对比结果：先讲当前表现，再讲改进方向；重点强调差异最大的那一行。",
                }
            elif layout == "stats":
                t = title or "关键数字"
                slide = {
                    "id": sid,
                    "layout": "stats",
                    "title": _fit(t, 28),
                    "stats": [
                        {"value": "32%", "label": "华东区域占比", "note": "同比提升 4 个百分点"},
                        {"value": "+18%", "label": "整体同比增长", "note": "连续三个季度上升"},
                        {"value": "5 个", "label": "重点覆盖区域", "note": "含海外市场"},
                        {"value": "1.8 亿", "label": "目标用户规模", "note": "潜在市场空间"},
                    ],
                    "source": "示例数据（离线演示）",
                    "notes": "只突出两到三个关键数字，讲清它们的含义与变化原因；其余数字可留给听众自行阅读。",
                }
            elif layout == "quote":
                slide = {
                    "id": sid,
                    "layout": "quote",
                    "title": title or "一句话点题",
                    "quote": "真正的增长，来自对用户需求的持续理解，而不是一次性的流量投入。",
                    "author": "MiniWorkBuddy",
                    "role": "演示示例",
                    "notes": "放慢语速读出这句话，停顿两秒；用一句话说明它为什么与本次主题相关。",
                }
            else:  # closing
                slide = {
                    "id": sid,
                    "layout": "closing",
                    "title": _fit(title or "谢谢聆听", 28),
                    "subtitle": "欢迎提问与交流",
                    "items": ["MiniWorkBuddy · 智能 PPT 生成助手", "如需调整，可继续发送修改指令"],
                    "notes": "总结核心结论，感谢听众并邀请提问；可补充后续资料获取方式与联系方式。",
                }
            slides.append(slide)
        return {
            "title": _fit(deck_title, 48),
            "subtitle": "——基于数据的洞察与行动建议",
            "slides": slides,
            "meta": {"skill_id": skill_id, "language": "zh-CN"},
        }

    @staticmethod
    def _bullets_for(title: str) -> list[str]:
        if any(word in title for word in ("行动", "建议", "落地", "路径", "方案", "举措")):
            return [
                "明确目标场景，优先做深一个细分人群",
                "用小步试点验证效果，再逐步扩大范围",
                "建立指标看板，按周跟踪关键数据变化",
                "沉淀可复用的模板与流程，降低协作成本",
            ]
        if any(word in title for word in ("风险", "挑战", "问题", "应对")):
            return [
                "同质化竞争加剧，差异点需要尽早建立",
                "数据质量与合规要求提高，需提前排查",
                "组织能力与人才储备不足，需补短板",
                "预算与周期存在不确定性，做好预案",
            ]
        return [
            "行业关注度持续上升，需求正在被验证",
            "头部玩家加速布局，竞争格局尚未固化",
            "用户需求从「能用」转向「好用、可信」",
            "数据与 AI 工具显著降低使用与交付门槛",
        ]
