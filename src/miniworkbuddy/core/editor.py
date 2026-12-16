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
