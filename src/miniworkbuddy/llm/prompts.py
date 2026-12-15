"""Prompt builders for every LLM-backed stage of MiniWorkBuddy.

Each builder returns OpenAI-style ``messages``.  The system prompt always
starts with a ``[MiniWorkBuddy][stage]`` marker: it keeps the model oriented
and lets the test-suite's ``FakeLLM`` route responses deterministically.
"""

from __future__ import annotations

import json
from typing import Any

MARKERS: dict[str, str] = {
    "plan": "[MiniWorkBuddy][plan]",
    "replan": "[MiniWorkBuddy][replan]",
    "outline": "[MiniWorkBuddy][outline]",
    "draft": "[MiniWorkBuddy][draft]",
    "revise": "[MiniWorkBuddy][revise]",
    "review": "[MiniWorkBuddy][review]",
    "summary": "[MiniWorkBuddy][summary]",
}

TOOLS_SHORT = """- list_files {}  列出 inputs/ 与 outputs/ 文件
- read_file {"path": "inputs/文件名"}  读取 md/txt/json/csv 文本
- analyze_data {"path": "inputs/文件名", "sheet": "可选"}  用 pandas 分析 csv/xlsx，得到统计洞察与可用图表数据
- generate_outline {"slide_count": 数字}  生成页面级大纲
- draft_slides {}  根据大纲与资料撰写完整幻灯片（10 种版式，含原生图表/表格）
- revise_deck {"instruction": "修改要求"}  基于当前幻灯片重写
- review_deck {}  内容审校（可选）
- render_pptx {}  渲染 16:9 PPTX（同时写大纲/备注/结构 JSON）
- render_preview {}  生成自包含网页预览
- validate_deck {}  校验结构与排版并回读 PPTX
- write_file {"path": "outputs/xxx.md", "content": "..."}  写额外交付文件（可选）
- delete_file {"path": "outputs/xxx.md"}  删除文件（需用户确认；仅在明确要求清理时用）"""

LAYOUT_SPEC = """10 种 layout 及必填字段（所有页可选 id、notes、source、subtitle）：
- cover：title（主标题≤30 字）、kicker（标题上方小字，可选）、subtitle、author、date
- agenda：title、items（2–6 条，每条≤30 字）
- section：title、number（如 "01"）、subtitle、items（可选，≤4 条）
- bullets：title、bullets（1–6 条，每条≤40 字，建议 3–5 条）
- two_col：title、left / right 各 {"heading": "≤16 字", "items": [1–5 条，每条≤40 字]}
- chart：title、chart {"type": "bar"|"line"|"pie", "title": "可选", "unit": "单位如 辆/万元/%", "categories": [1–8 个], "series": [{"name": "≤16 字", "values": [与 categories 等长的数字]}]}、insights（0–3 条，每条≤36 字）、source
- table：title、headers（2–6 列）、rows（1–8 行，每行与 headers 等长；单元格≤16 字）、source
- stats：title、stats（2–4 个 {"value": "大数字≤10 字", "label": "≤16 字", "note": "可选≤24 字"}）、source
- quote：quote（金句≤80 字）、author、role
- closing：title（如 "谢谢聆听"）、subtitle、items（可选）"""


# ---------------------------------------------------------------------------
# Shared blocks
# ---------------------------------------------------------------------------
def _skills_block(skills: list[dict[str, Any]]) -> str:
    lines = []
    for s in skills:
        tags = "/".join(s.get("tags") or [])
        lines.append(
            f"- {s['id']}（{s.get('name', '')}，默认 {s.get('default_slide_count', 10)} 页，{tags}）：{s.get('description', '')}"
        )
    return "\n".join(lines) or "（无可用风格，使用 business-blue）"


def _files_block(files: list[dict[str, Any]]) -> str:
    if not files:
        return "（用户没有附带数据文件）"
    lines = []
    for f in files:
        lines.append(f"- inputs/{f.get('name', '?')}（{f.get('kind', 'file')}，{f.get('size', 0)} 字节）")
    return "\n".join(lines)


def _history_block(history: list[dict[str, Any]], limit: int = 8) -> str:
    items = [h for h in (history or []) if h.get("role") == "user" and h.get("content")]
    if not items:
        return "（无历史指令，本轮是首次对话）"
    lines = []
    for h in items[-limit:]:
        content = str(h["content"]).strip().replace("\n", " ")
        if len(content) > 80:
            content = content[:80] + "…"
        lines.append(f"- {content}")
    return "\n".join(lines)


def summarize_analysis(analysis: dict[str, Any] | None) -> str:
    """Compact, prompt-friendly rendering of ``state['analysis']``."""
    if not analysis:
        return "（未提供数据分析结果）"
    parts: list[str] = []
    parts.append(f"数据文件：{analysis.get('file', '?')}（{analysis.get('rows', '?')} 行；列：{'、'.join(analysis.get('columns') or [])}）")
    highlights = analysis.get("highlights") or []
    if highlights:
        parts.append("确定性统计洞察：\n" + "\n".join(f"- {h}" for h in highlights[:8]))
    tables = analysis.get("tables") or {}
    for name, table in list(tables.items())[:3]:
        headers = table.get("headers") or []
        rows = table.get("rows") or []
        parts.append(f"表格[{name}] 列：{' | '.join(str(h) for h in headers)}")
        for row in rows[:6]:
            parts.append("  " + " | ".join(str(c) for c in row))
        if len(rows) > 6:
            parts.append(f"  ……（共 {len(rows)} 行）")
    charts = analysis.get("charts") or []
    for chart in charts[:2]:
        parts.append(
            "可用图表数据："
            + json.dumps(
                {
                    "type": chart.get("type"),
                    "title": chart.get("title"),
                    "unit": chart.get("unit"),
                    "categories": chart.get("categories"),
                    "series": chart.get("series"),
                },
                ensure_ascii=False,
            )
        )
    return "\n".join(parts)


def _files_preview_block(files_preview: list[dict[str, Any]] | None) -> str:
    if not files_preview:
        return "（没有已读取的文本文件内容）"
    out = []
    for f in files_preview[:2]:
        name = f.get("name") or f.get("path") or "文件"
        preview = str(f.get("preview") or f.get("content") or "")[:1800]
        out.append(f"【{name} 摘要】\n{preview}")
    return "\n\n".join(out)


# ---------------------------------------------------------------------------
# 1) Planner
# ---------------------------------------------------------------------------
def plan_messages(
    instruction: str,
    *,
    skills: list[dict[str, Any]],
    has_deck: bool,
    deck_title: str | None,
    version: int,
    history: list[dict[str, Any]],
    files: list[dict[str, Any]],
    default_skill: str,
) -> list[dict[str, str]]:
    system = f"""{MARKERS['plan']} 你是 PPT 生成智能体的规划器（Planner）。请把用户的一句话需求拆解为一份可执行的步骤计划，并只输出一个 JSON 对象。

## 可用风格技能（skill_id 只能从中选）
{_skills_block(skills)}
未指定时可用默认风格：{default_skill}

## 会话上下文
- 是否已有 PPT：{"是" if has_deck else "否"}；当前版本：v{version}；当前标题：{deck_title or "（无）"}
- 最近的历史用户指令：
{_history_block(history)}
- 用户本轮附带的数据文件（位于会话 inputs/ 目录，只能引用这些路径）：
{_files_block(files)}

## 可用工具（tool 字段必须取以下值之一；args 必须是对象，可为空 {{}}）
{TOOLS_SHORT}

## 规划规则
1. 判断 intent：
   - 若"是否已有 PPT"为「是」，且用户本轮是在修改/补充/调整已有 PPT（如"改标题/加一页数据/换成学术风/精简一点/把第三页重写"）→ intent="revise"，并把修改要求写进 revision_instruction；
   - 若用户提出全新主题或明确要求重做一份 → intent="create"。
2. 选择最合适的 skill_id：用户点名风格时服从用户；否则按主题与场合从上面风格中挑选最贴切的一个。
3. 步骤设计（通常 4–7 步，最多 12 步）：
   - create 且附带数据文件：先 analyze_data（.csv/.xlsx）或 read_file（.md/.txt）读取关键素材（最多分析 2 个文件，xlsx 可用第一个 sheet 或不填 sheet）；然后 generate_outline → draft_slides →（正式汇报可加 review_deck，它只是审校，不会阻塞）→ render_pptx → render_preview → validate_deck。
   - create 且无数据文件：generate_outline → draft_slides →（可选 review_deck）→ render_pptx → render_preview → validate_deck。
   - revise：revise_deck（instruction 写清本轮修改要求）→ render_pptx → render_preview → validate_deck。
   - 用户明确要求额外交付物（讲稿/提纲/说明）时，可在 validate_deck 之前加一步 write_file；否则不要加。
   - 最后三步必须依次是 render_pptx → render_preview → validate_deck。
4. slide_count：用户指定优先；否则按内容合理估计（通常 9–12 页；用户说"精简"用 8 页左右；"详细/完整"用 12 页左右）。
5. 每步包含：id（"st1"…）、title（中文短标题，如"分析销量数据"）、tool、args、purpose（一句话说明为什么做这步）。
6. 只输出 JSON 对象，不要 Markdown 代码块、不要解释。格式：
{{"intent": "create" 或 "revise", "title": "PPT 标题（≤24 字）", "topic": "主题一句话", "audience": "目标听众", "skill_id": "风格 id", "slide_count": 10, "language": "zh-CN", "summary": "一句话说明计划思路", "revision_instruction": "仅 revise 时填写，否则空字符串", "steps": [{{"id": "st1", "title": "…", "tool": "…", "args": {{}}, "purpose": "…"}}]}}"""
    user = f"用户需求：{instruction.strip()}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def replan_messages(
    instruction: str,
    *,
    plan: dict[str, Any],
    failed_step: dict[str, Any],
    error: str,
    completed: list[str],
    remaining: list[dict[str, Any]],
    artifacts: list[dict[str, Any]],
    files: list[dict[str, Any]],
) -> list[dict[str, str]]:
    system = f"""{MARKERS['replan']} 你是 PPT 生成智能体的规划器。现在某一步执行失败，需要你调整剩余计划，使任务仍能交付一份完整的 PPT。请只输出一个 JSON 对象。

## 可用工具
{TOOLS_SHORT}

## 调整规则
- 你可以选择 action="replace"（用新的步骤替换剩余步骤）或 action="abort"（放弃任务）；尽量选择 replace。
- 已成功的步骤不要重复；新步骤 id 用 "r1"、"r2"… 或 "st10" 之后递增。
- 若失败的是数据读取/分析：改用另一份素材，或跳过数据步骤、直接基于用户描述与常识生成大纲；不要虚构文件。
- 若失败的是内容生成（generate_outline/draft_slides/revise_deck）：可重试同一工具（允许再试 1 次），或先用 generate_outline 简化后再 draft_slides。
- 无论怎么调整，最终必须包含 render_pptx → render_preview → validate_deck；若已产出 PPTX，可只补 validate_deck/render_preview。
- 每步字段：id、title、tool、args、purpose。
- 只输出 JSON 对象：
{{"action": "replace" 或 "abort", "reason": "一句中文原因（用户可见）", "steps": [{{"id": "r1", "title": "…", "tool": "…", "args": {{}}, "purpose": "…"}}]}}"""
    user = (
        f"原始用户需求：{instruction.strip()}\n"
        f"计划意图：{plan.get('intent', 'create')}；目标：{plan.get('title', '')}；页数：{plan.get('slide_count', 10)}\n"
        f"已成功完成的步骤：{('；'.join(completed)) or '（无）'}\n"
        f"失败步骤：{failed_step.get('id')} · {failed_step.get('title')}（tool={failed_step.get('tool')}，args={json.dumps(failed_step.get('args') or {}, ensure_ascii=False)}）\n"
        f"失败原因：{error}\n"
        f"原计划中尚未完成的步骤：{json.dumps(remaining, ensure_ascii=False)}\n"
        f"已产出文件：{json.dumps([{'file': a.get('filename'), 'kind': a.get('kind')} for a in artifacts], ensure_ascii=False)}\n"
        f"可用数据文件：{json.dumps([f.get('name') for f in files], ensure_ascii=False)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 2) Outline
# ---------------------------------------------------------------------------
def outline_messages(
    instruction: str,
    *,
    skill: dict[str, Any],
    slide_count: int,
    analysis: dict[str, Any] | None,
    files_preview: list[dict[str, Any]] | None,
    history: list[dict[str, Any]],
    revision_instruction: str = "",
) -> list[dict[str, str]]:
    system = f"""{MARKERS['outline']} 你是资深 PPT 内容策划。请根据用户需求、风格指导与素材，输出一份页面级大纲（只规划每页标题/目的/版式，不写正文），只输出一个 JSON 对象。

## 风格
{skill.get('name', '')}：{skill.get('content_guide', '')}

## 大纲要求
- 总页数必须恰好为 {slide_count} 页。
- 第 1 页 layout="cover"；最后 1 页 layout="closing"；页数 ≥ 6 时第 2 页用 agenda；页数 ≥ 9 时可在内容段之间插入 1–2 页 section 作章节过渡。
- 有数据时至少安排 1 页 chart 或 table 或 stats 来呈现关键数字；对比内容用 two_col；金句/观点可用 quote（最多 1 页）。
- 每页聚焦一个观点，标题写「结论式短句」（≤20 字），不要写空泛的栏目名；purpose 写这一页要传达的信息（≤40 字）。
- layout 只能取：cover、agenda、section、bullets、two_col、chart、table、stats、quote、closing。
- 页面之间逻辑递进（背景/问题 → 分析/发现 → 方案/建议 → 总结/行动），避免重复。
- 大纲是基于用户需求与素材的完整规划；若用户要求修改已有 PPT，请用历史指令与本轮要求来调整标题与页面结构。

## 输出格式
{{"title": "整份 PPT 标题（≤24 字）", "subtitle": "副标题（≤30 字）", "slides": [{{"title": "页标题", "purpose": "本页目的", "layout": "cover"}}, …]}}"""
    user = (
        f"用户需求：{instruction.strip()}\n"
        + (f"本轮修改要求：{revision_instruction.strip()}\n" if revision_instruction else "")
        + f"最近历史指令：\n{_history_block(history)}\n\n"
        + f"数据分析结果：\n{summarize_analysis(analysis)}\n\n"
        + f"已读取的文本素材：\n{_files_preview_block(files_preview)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 3) Draft slides
# ---------------------------------------------------------------------------
def draft_messages(
    instruction: str,
    *,
    skill: dict[str, Any],
    outline: dict[str, Any] | None,
    slide_count: int,
    analysis: dict[str, Any] | None,
    files_preview: list[dict[str, Any]] | None,
    history: list[dict[str, Any]],
) -> list[dict[str, str]]:
    system = f"""{MARKERS['draft']} 你是资深 PPT 内容撰写者。请根据大纲、素材与风格指导，撰写完整、可交付的幻灯片内容，只输出一个符合规范的 JSON 对象。

## 风格指导
{skill.get('name', '')}：{skill.get('content_guide', '')}

## deck 结构
顶层：{{"title": "…", "subtitle": "…", "slides": [页面…], "meta": {{"skill_id": "{skill.get('id', '')}", "language": "zh-CN"}}}}
共 {slide_count} 页；每页必须有 "layout"，及对应的字段。可选字段：id（s1、s2…）、notes、source、subtitle。

{LAYOUT_SPEC}

## 写作质量要求
1. 严格按大纲的页面顺序与 layout 写；若大纲缺少某页或字段不全，可补全，但页数与结构基本保持不变。
2. 标题用结论式短句（≤20 字），不要"市场分析""数据展示"这类空标题；要点 3–5 条、每条≤35 字，尽量具体（数字、动作、对象）。
3. 每个要点最好带具体信息：数字、时间、对象、动作；避免"提升效率""加强管理"这类空话。
4. 数据使用：优先使用「数据分析结果」与「文本素材」中的真实数字，图表页的 categories/series 可参考其"可用图表数据"；不得编造与素材矛盾的数字；无素材时可用合理示例，并在 source 写"示例数据"。
5. 每页 notes 写 1–2 句讲稿要点或数据口径。
6. chart 页：categories 1–8 个、series 1–4 组、values 为数字且与 categories 等长；pie 只用 1 组 series；数值不要出现 NaN 或字符串。
7. table 页：headers 2–6 列、rows 1–8 行、每行与表头等长；单元格尽量短（数字、短语）。
8. stats 页：2–4 个亮点数字，value 用带单位的短字符串（如 "87,753 辆"、"42%"）；不要与图表页重复同一组数字。
9. 全篇中文（专有名词、单位可保留英文）；不要出现"待补充""XXX"等占位符。
10. 只输出 JSON 对象（不要 Markdown 代码块、不要解释）。

## 输出格式
{{"title": "…", "subtitle": "…", "slides": [{{"id": "s1", "layout": "cover", "title": "…", "kicker": "…", "subtitle": "…"}}, …], "meta": {{"skill_id": "{skill.get('id', '')}", "language": "zh-CN"}}}}"""
    user = (
        f"用户需求：{instruction.strip()}\n"
        f"目标页数：{slide_count}\n"
        f"最近历史指令：\n{_history_block(history)}\n\n"
        f"页面大纲：\n{json.dumps(outline or {'slides': []}, ensure_ascii=False)}\n\n"
        f"数据分析结果：\n{summarize_analysis(analysis)}\n\n"
        f"已读取的文本素材：\n{_files_preview_block(files_preview)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 4) Revise / repair
# ---------------------------------------------------------------------------
def revise_messages(
    instruction: str,
    *,
    skill: dict[str, Any],
    current_deck: dict[str, Any],
    mode: str,
    revision_instruction: str = "",
    analysis: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    if mode == "repair":
        task_line = (
            "本轮是「自动修复」：请只修复下面列出的校验/审校问题，尽量保持其它页面与文案不变；"
            "修复后仍须输出完整 deck（不是 diff），且页数、版式结构保持稳定。"
        )
        target = f"需要修复的问题：\n{instruction.strip()}"
    else:
        task_line = (
            "本轮是「用户修订」：请基于当前 deck 与修改要求重写。保留用户未要求改动的页面内容与顺序；"
            "若用户要求增删/调整结构（如「加一页数据」「删掉目录」「改成 8 页」），按用户要求调整页数与结构。"
            "输出完整的新 deck（不是 diff）。"
        )
        target = f"用户本轮修改要求：{instruction.strip()}"
        if revision_instruction and revision_instruction.strip() and revision_instruction.strip() != instruction.strip():
            target += f"\n（补充说明：{revision_instruction.strip()}）"

    system = f"""{MARKERS['revise']} 你是 PPT 修订者。请根据修改要求对当前幻灯片做修订，并只输出一个完整、合法的 deck JSON 对象。

## 风格指导
{skill.get('name', '')}：{skill.get('content_guide', '')}

{task_line}

## deck 结构（必须完整保留并合法）
顶层：{{"title": "…", "subtitle": "…", "slides": [页面…], "meta": {{"skill_id": "{skill.get('id', '')}", "language": "zh-CN"}}}}
每页必须有 "layout" 及对应字段。可选：id、notes、source、subtitle。

{LAYOUT_SPEC}

## 修订质量要求
1. 不要在未要求修改的页面上做无意义的改写；改动要精准、有信息量。
2. 校验/审校问题必须逐条落实（如：标题过长→精简；要点过多→合并；图表数据与分类不等长→改正；缺 notes→补上；空泛文案→具体化）。
3. 保持标题结论式、要点具体、数据自洽；每页 notes 完整。
4. 只输出 JSON 对象，不要 Markdown 代码块、不要解释。"""
    user = (
        f"原始用户需求：{instruction.strip()}\n"
        f"{target}\n\n"
        f"最近历史指令：\n{_history_block(history or [])}\n\n"
        f"当前 deck：\n{json.dumps(current_deck, ensure_ascii=False)}\n\n"
        f"数据分析结果：\n{summarize_analysis(analysis)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 5) Review
# ---------------------------------------------------------------------------
def review_messages(
    instruction: str,
    *,
    skill: dict[str, Any],
    deck: dict[str, Any],
) -> list[dict[str, str]]:
    system = f"""{MARKERS['review']} 你是严格的 PPT 内容审校（Reviewer）。请评审下面这份幻灯片，判断它是否达到可交付标准，只输出一个 JSON 对象。

## 评审维度
1. 结构与逻辑：封面/目录/结束是否齐全；页面是否按"背景→分析→方案→总结"递进；有没有重复或跑题页。
2. 内容质量：标题是否结论式、具体；要点是否空泛、是否堆砌；数字/事实是否自洽；有没有错别字、明显病句。
3. 素材使用：是否用上了提供的数据与素材（如有）；图表/表格数据是否与素材一致、量级合理。
4. 版式匹配：图表/表格/对比/金句是否用了合适的 layout；有没有明显该用图表却纯文字的页面。
5. 演讲可用性：notes 是否能帮助现场讲解；是否缺少关键页（结论/行动建议）。

## 判定标准
- 存在 high 或 medium 级别且值得修改的问题 → verdict="revise"；否则 verdict="pass"。
- 只报告真正值得修的问题（最多 5 条），不要吹毛求疵；每条必须指出 slide_id（页面 id 或"第 N 页"）与具体建议。
- score 为 0–100 的整数（85+ 可交付；75–84 有小问题；<75 需要大改）。
- 风格指导参考：{skill.get('name', '')}：{skill.get('content_guide', '')}

## 输出格式
{{"verdict": "pass" 或 "revise", "score": 86, "strengths": ["≤3 条"], "issues": [{{"slide_id": "s3", "severity": "high"|"medium"|"low", "problem": "问题", "suggestion": "修改建议"}}], "summary": "一句总评"}}"""
    user = f"用户需求：{instruction.strip()}\n\n待评审幻灯片（deck）：\n{json.dumps(deck, ensure_ascii=False)}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 6) Summary
# ---------------------------------------------------------------------------
def summary_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    system = f"""{MARKERS['summary']} 你是任务总结助手。请根据任务执行记录，写一段 80–160 字的中文完成总结，直接给用户看。

要求：
- 说明：做了什么、成品是什么（文件名、页数、风格）、用到了哪些数据/素材、过程是否顺利（重试/重规划/自动修复情况）、以及一句后续可修改提示（如"如需调整可继续发送修改指令"）。
- 语气自然、信息密度高，不要空话；不要用 Markdown 标题、不要分点编号、不要寒暄。
- 只输出这段纯文本，不要其它内容。
- 若任务失败：说明失败原因与已完成的部分，给出一句可行的下一步建议。"""
    user = "任务记录：\n" + json.dumps(payload, ensure_ascii=False)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
