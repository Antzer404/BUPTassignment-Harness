"""Apply outline edits to a trusted, versioned deck without accepting arbitrary render data."""

import json
from copy import deepcopy

from ..schema import MAX_SLIDES, MIN_SLIDES
from .errors import BadRequest, Conflict


def field(value, limit, required=True):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise BadRequest(f"请检查文本内容和长度（上限 {limit} 字）")
    return value


def lines(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 8:
        raise BadRequest("每页需要 1 至 8 条内容")
    return [field(line, 300) for line in values]


def edit_deck(store, session, edit):
    if not session or not isinstance(edit, dict):
        raise BadRequest("缺少编辑会话或大纲")
    artifact = next(
        (
            a
            for a in session["artifacts"]
            if a["kind"] == "deck" and a["id"] == edit.get("base") and a["version"] == session["version"]
        ),
        None,
    )
    if not artifact:
        raise Conflict("文稿版本已更新，请从最新任务重新编辑")
    path = store.artifact_file(session["id"], artifact["path"])
    if not path.is_file():
        raise BadRequest("原稿文件已丢失")
    deck = json.loads(path.read_text(encoding="utf-8"))
    original = deck["slides"]
    rows = edit.get("slides")
    if not isinstance(rows, list) or not MIN_SLIDES <= len(rows) <= MAX_SLIDES:
        raise BadRequest(f"请保留 {MIN_SLIDES} 至 {MAX_SLIDES} 页")
    slides, used = [], set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BadRequest("页面格式错误")
        source = row.get("source")
        if source is None:
            slide = {"layout": "bullets"}
        elif type(source) is int and 0 <= source < len(original) and source not in used:
            used.add(source)
            slide = deepcopy(original[source])
        else:
            raise BadRequest("原始页码重复或无效")
        if (i == 0) != (source == 0) or (i == len(rows) - 1) != (source == len(original) - 1):
            raise BadRequest("请保留首页和尾页的位置")
        slide.update(id=f"s{i + 1}", title=field(row.get("title"), 160), notes=field(row.get("notes", ""), 4000, False))
        if slide["layout"] in ("bullets", "agenda"):
            key = "bullets" if slide["layout"] == "bullets" else "items"
            slide[key] = lines(row.get(key))
        slides.append(slide)
    deck.update(title=slides[0]["title"], slides=slides)
    return deck


def rewrite_slide(manager, body):
    """Produce a proposal only. Never mutate session state on this route."""
    if not isinstance(body, dict) or not isinstance(body.get("slide"), dict):
        raise BadRequest("请先选择一页")
    request = field(body.get("instruction"), 500)
    slide = body["slide"]
    title = field(slide.get("title"), 160)
    notes = field(slide.get("notes", ""), 4000, False)
    key = (
        {"agenda": "items", "bullets": "bullets"}.get(slide.get("layout"))
        if isinstance(slide.get("layout"), str)
        else None
    )
    current = {"title": title, "notes": notes}
    if key:
        current[key] = lines(slide.get(key))
    if manager.mode == "fake":
        result = {"title": f"{title[:70]} · {request[:18]}", "notes": f"围绕“{request}”展开。{notes}"[:4000]}
        if key:
            result[key] = [f"{request[:18]}：{line}"[:300] for line in current[key]]
        return result
    messages = [
        {
            "role": "system",
            "content": "按要求重写单页，保持原意和数据，不补造事实。仅返回与原稿同字段的 JSON 对象。标题不超过40字，讲稿不超过400字，列表如有则为1至6个短句。",
        },
        {"role": "user", "content": json.dumps({"要求": request, "原稿": current}, ensure_ascii=False)},
    ]
    try:
        raw, _ = manager.llm.chat_json(messages, purpose="rewrite_slide")
    except Exception as exc:
        raise BadRequest("模型未能生成候选页，请检查模型配置后重试") from exc
    if not isinstance(raw, dict):
        raise BadRequest("模型返回格式错误，请重试")
    result = {"title": field(raw.get("title"), 160), "notes": field(raw.get("notes"), 4000)}
    if key:
        result[key] = lines(raw.get(key))
    return result
