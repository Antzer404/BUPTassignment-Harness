"""HTTP / SSE 接口层测试（TestClient + FakeLLM，不访问网络）。

覆盖：健康检查与静态资源、技能/样例、会话创建、文件上传、创建/修订任务全流程、
SSE 回放与 204、产物 raw/download、人工确认（批准/拒绝/错误 confirm_id）、
取消任务、常见 400/404/409 错误响应。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from miniworkbuddy import __version__
from miniworkbuddy.config import Settings
from miniworkbuddy.core.manager import TaskManager
from miniworkbuddy.llm.fake import FakeLLM
from miniworkbuddy.server.app import create_app

TERMINAL = {"completed", "failed", "cancelled"}
BASE_STEPS = [
    {"tool": "generate_outline", "args": {"slide_count": 6}},
    {"tool": "draft_slides", "args": {}},
    {"tool": "review_deck", "args": {}},
]
TAIL_STEPS = [
    {"tool": "render_pptx", "args": {}},
    {"tool": "render_preview", "args": {}},
    {"tool": "validate_deck", "args": {}},
]


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "runs_dir": tmp_path / "runs",
        "step_retry_delay_seconds": 0.0,
        "auto_open_browser": False,
        "confirm_timeout_seconds": 20.0,
    }
    base.update(overrides)
    return Settings.load(load_env=False, overrides=base)


def _step(tool: str, **args: Any) -> dict[str, Any]:
    return {"tool": tool, "args": dict(args)}


def _plan(
    *,
    steps: list[dict[str, Any]],
    intent: str = "create",
    title: str = "接口测试",
    count: int = 6,
    skill: str = "business-blue",
) -> dict[str, Any]:
    return {
        "intent": intent,
        "title": title,
        "topic": title,
        "audience": "",
        "skill_id": skill,
        "slide_count": count,
        "language": "zh-CN",
        "summary": "",
        "revision_instruction": "",
        "steps": steps,
    }


def _app(tmp_path: Path, *, llm: Any = None, **overrides: Any) -> tuple[Any, TaskManager]:
    settings = _settings(tmp_path, **overrides)
    manager = TaskManager(settings, mode="fake", llm=llm if llm is not None else FakeLLM())
    app = create_app(settings, manager=manager, mode="fake")
    return app, manager


def _wait_task(client: TestClient, tid: str, *, on_confirm: Any = None, timeout: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    handled: set[str] = set()
    while time.monotonic() < deadline:
        resp = client.get(f"/api/tasks/{tid}")
        assert resp.status_code == 200, resp.text
        task = resp.json()["task"]
        confirm = task.get("confirm")
        if confirm and on_confirm is not None and confirm["confirm_id"] not in handled:
            handled.add(confirm["confirm_id"])
            on_confirm(client, task, confirm)
        if task.get("status") in TERMINAL:
            return task
        time.sleep(0.02)
    raise AssertionError(f"任务 {tid} 在 {timeout}s 内未结束")


def _events(client: TestClient, tid: str, after: int = 0) -> tuple[int, list[dict[str, Any]], str]:
    """读取 SSE 回放（任务已终态时响应会自然结束）。返回 (状态码, 事件列表, 原始文本)。"""
    resp = client.get(f"/api/tasks/{tid}/events", params={"after": after})
    if resp.status_code == 204:
        return 204, [], ""
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    events: list[dict[str, Any]] = []
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))
        elif line.strip():
            assert line.startswith(": "), f"非预期 SSE 行：{line!r}"
    return 200, events, resp.text


def test_health_skills_samples_and_static(tmp_path: Path) -> None:
    app, _manager = _app(tmp_path)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        data = health.json()
        assert data["status"] == "ok"
        assert data["version"] == __version__ == "1.0.0"
        assert data["mode"] == "fake"
        assert data["model"] == "fake-miniworkbuddy"
        assert data["llm_configured"] is False
        assert data["api_key_configured"] is False
        assert data["skills_count"] == 7
        assert data["preview_default"] is True

        payload = client.get("/api/skills").json()
        skills = payload["skills"]
        assert len(skills) == 7
        assert payload["default_skill_id"] in {s["id"] for s in skills}
        assert {s["id"] for s in skills} >= {"business-blue", "academic-ink", "minimal-ink"}
        assert all("theme" in s and "content_guide" not in s for s in skills)

        samples = client.get("/api/samples").json()["samples"]
        assert len(samples) == 3
        assert {s["id"] for s in samples} == {"ev_sales_q3", "ai_survey", "ai_notes"}

        index = client.get("/")
        assert index.status_code == 200
        assert "text/html" in index.headers["content-type"]
        assert client.get("/favicon.ico").status_code == 204
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/static/styles.css").status_code == 200
        # 路径穿越 / 不存在静态资源
        assert client.get("/static/..%2F..%2FREADME.md").status_code in (400, 404)
        assert client.get("/static/nope.js").status_code == 404


def test_create_task_full_flow_events_artifacts(tmp_path: Path) -> None:
    app, _manager = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/tasks",
            json={
                "instruction": "帮我做一份 2026 年第三季度新能源汽车市场分析汇报，8 页左右，用商务风。",
                "sample_ids": ["ev_sales_q3"],
            },
        )
        assert resp.status_code == 202, resp.text
        task = resp.json()["task"]
        tid = task["id"]
        sid = task["session_id"]
        assert task["status"] == "queued"
        assert task["revision"] == 0
        assert tid.startswith("task_") and sid.startswith("ses_")

        done = _wait_task(client, tid)
        assert done["status"] == "completed", done.get("error")
        tools = [s["tool"] for s in done["steps"]]
        assert tools[0] == "analyze_data"
        assert {
            "generate_outline",
            "draft_slides",
            "review_deck",
            "render_pptx",
            "render_preview",
            "validate_deck",
        } <= set(tools)
        assert all(s["status"] == "done" for s in done["steps"])

        kinds = [a["kind"] for a in done["artifacts"]]
        assert kinds == ["pptx", "deck", "outline", "notes", "preview"]
        for art in done["artifacts"]:
            assert art["id"].startswith("art_")
            assert art["version"] == 1
            assert art["task_id"] == tid
        assert done["validation"]["ok"] is True
        assert done["review"]["verdict"] == "pass"
        assert done["confirm"] is None

        last_seq = int(done["last_seq"])
        status, events, raw = _events(client, tid, 0)
        assert status == 200
        assert [e["seq"] for e in events] == list(range(1, last_seq + 1))
        assert events[0]["type"] == "task.created"
        assert events[-1]["type"] == "task.completed"
        types = [e["type"] for e in events]
        for needed in ("plan.created", "step.started", "step.finished", "artifact.created", "session.updated"):
            assert needed in types, needed
        assert types.count("task.completed") == 1
        assert types.count("session.updated") == 1
        assert types.count("artifact.created") == 5
        assert "event:" not in raw and "id:" not in raw
        # 已收到全部事件后再次请求 → 204
        assert client.get(f"/api/tasks/{tid}/events", params={"after": last_seq}).status_code == 204

        # 会话详情
        detail = client.get(f"/api/sessions/{sid}").json()["session"]
        assert detail["version"] == 1
        assert detail["deck_title"]
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
        assert detail["tasks"][0]["status"] == "completed"
        assert detail["latest_task_id"] == tid
        assert detail["files"][0]["kind"] == "csv"
        assert {a["id"] for a in detail["artifacts"]} == {a["id"] for a in done["artifacts"]}
        assert len(client.get("/api/sessions").json()["sessions"]) == 1

        # 产物 raw / download
        pptx = next(a for a in done["artifacts"] if a["kind"] == "pptx")
        raw_resp = client.get(f"/api/artifacts/{pptx['id']}/raw")
        assert raw_resp.status_code == 200
        assert (
            raw_resp.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        )
        assert raw_resp.content[:2] == b"PK" and len(raw_resp.content) > 10_000

        dl = client.get(f"/api/artifacts/{pptx['id']}/download")
        assert dl.status_code == 200
        disp = dl.headers["content-disposition"]
        assert disp.startswith("attachment;")
        assert 'filename="deck_v1.pptx"' in disp
        assert "filename*=UTF-8''deck_v1.pptx" in disp

        preview = next(a for a in done["artifacts"] if a["kind"] == "preview")
        html = client.get(f"/api/artifacts/{preview['id']}/raw")
        assert html.status_code == 200 and "text/html" in html.headers["content-type"]
        assert b"<html" in html.content.lower()

        deck = next(a for a in done["artifacts"] if a["kind"] == "deck")
        deck_raw = client.get(f"/api/artifacts/{deck['id']}/raw")
        assert deck_raw.status_code == 200
        assert json.loads(deck_raw.content.decode("utf-8"))["title"]

        assert client.get("/api/artifacts/art_nope/raw").status_code == 404
        assert client.get("/api/artifacts/art_nope/download").status_code == 404


def test_revision_in_same_session(tmp_path: Path) -> None:
    app, _manager = _app(tmp_path)
    with TestClient(app) as client:
        t1 = client.post(
            "/api/tasks",
            json={"instruction": "帮我做一份 6 页的项目复盘演示文稿", "sample_ids": ["ev_sales_q3"]},
        ).json()["task"]
        d1 = _wait_task(client, t1["id"])
        assert d1["status"] == "completed", d1.get("error")
        sid = d1["session_id"]

        resp = client.post(
            "/api/tasks",
            json={"instruction": "把标题改成「智能出行新格局」，并精简要点", "session_id": sid},
        )
        assert resp.status_code == 202, resp.text
        t2 = resp.json()["task"]
        assert t2["session_id"] == sid
        assert t2["revision"] == 1

        d2 = _wait_task(client, t2["id"])
        assert d2["status"] == "completed", d2.get("error")
        tools = [s["tool"] for s in d2["steps"]]
        assert "revise_deck" in tools
        assert d2["artifacts"] and all(a["version"] == 2 for a in d2["artifacts"])
        assert {a["filename"] for a in d2["artifacts"]} >= {"deck_v2.pptx", "preview_v2.html"}

        detail = client.get(f"/api/sessions/{sid}").json()["session"]
        assert detail["version"] == 2
        assert len(detail["artifacts"]) == 5
        assert {a["version"] for a in detail["artifacts"]} == {2}
        assert detail["latest_task_id"] == t2["id"]
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]

        status, events, _raw = _events(client, t2["id"], 0)
        assert status == 200
        assert events[0]["type"] == "task.created"
        assert events[-1]["type"] == "task.completed"


def test_upload_file_and_confirm_approved_flow(tmp_path: Path) -> None:
    notes = "outputs/notes_v1.md"
    plan1 = _plan(
        steps=[_step("read_file", path="inputs/notes.md")] + BASE_STEPS + TAIL_STEPS,
        title="确认流测试",
    )
    plan2 = _plan(
        intent="revise",
        title="确认流测试（修订）",
        steps=[
            _step("revise_deck", instruction="更新备注并重新生成", mode="user"),
            _step("review_deck"),
            _step("write_file", path=notes, content="更新后的备注\n", overwrite=True),
            _step("delete_file", path=notes),
        ]
        + TAIL_STEPS,
    )
    fake = FakeLLM(script={"plan": [plan1, plan2]})
    app, manager = _app(tmp_path, llm=fake)
    with TestClient(app) as client:
        # 1) 新建会话并上传文字素材
        created = client.post("/api/sessions", json={})
        assert created.status_code == 201, created.text
        sid = created.json()["session"]["id"]
        up = client.post(
            f"/api/sessions/{sid}/files",
            files=[
                (
                    "file",
                    (
                        "notes.md",
                        "# 调研笔记\n\n- 要点一：AI 提升效率\n- 要点二：注意核实\n".encode(),
                        "text/markdown",
                    ),
                )
            ],
        )
        assert up.status_code == 201, up.text
        files = up.json()["files"]
        assert len(files) == 1 and files[0]["name"] == "notes.md" and files[0]["kind"] == "md"

        # 2) 第一个任务：使用上传素材生成（无需确认）
        t1 = client.post(
            "/api/tasks",
            json={"instruction": "根据我的笔记做一份 6 页学习分享", "session_id": sid},
        ).json()["task"]
        d1 = _wait_task(client, t1["id"])
        assert d1["status"] == "completed", d1.get("error")
        tools1 = [s["tool"] for s in d1["steps"]]
        assert "read_file" in tools1 and "analyze_data" not in tools1
        assert (manager.store.session_dir(sid) / notes).is_file()

        # 3) 第二个任务：覆盖写 + 删除都需要人工确认（逐一批准）
        resp = client.post("/api/tasks", json={"instruction": "更新备注并重新生成", "session_id": sid})
        assert resp.status_code == 202, resp.text
        t2 = resp.json()["task"]
        assert t2["revision"] == 1
        decisions: list[dict[str, Any]] = []

        def approve(client_: TestClient, task: dict[str, Any], confirm: dict[str, Any]) -> None:
            decisions.append(dict(confirm))
            wrong = client_.post(
                f"/api/tasks/{task['id']}/confirm",
                json={"confirm_id": "cfm_wrong", "approve": True},
            )
            assert wrong.status_code == 409, wrong.text
            ok = client_.post(
                f"/api/tasks/{task['id']}/confirm",
                json={"confirm_id": confirm["confirm_id"], "approve": True},
            )
            assert ok.status_code == 200, ok.text
            assert ok.json() == {"ok": True, "confirm_id": confirm["confirm_id"], "approved": True}

        d2 = _wait_task(client, t2["id"], on_confirm=approve)
        assert d2["status"] == "completed", d2.get("error")
        assert [c["tool"] for c in decisions] == ["write_file", "delete_file"]
        assert [c["title"] for c in decisions] == ["确认覆盖文件", "确认删除文件"]
        assert all(c["detail"] == notes for c in decisions)
        assert all(c["confirm_id"].startswith("cfm_") and c["expires_at"] for c in decisions)
        assert d2["confirm"] is None

        step_map = {s["tool"]: s for s in d2["steps"]}
        assert step_map["write_file"]["status"] == "done"
        assert step_map["delete_file"]["status"] == "done"

        status, events, _raw = _events(client, t2["id"], 0)
        assert status == 200
        types = [e["type"] for e in events]
        assert types.count("confirm.required") == 2
        assert types.count("confirm.resolved") == 2
        reqs = [e for e in events if e["type"] == "confirm.required"]
        assert all(
            r["data"]["default"] == "deny"
            and float(r["data"]["timeout_seconds"]) == 20.0
            and r["data"]["expires_at"]
            for r in reqs
        )
        resolved = [e for e in events if e["type"] == "confirm.resolved"]
        assert all(r["data"]["approved"] is True and r["data"]["reason"] == "user" for r in resolved)

        # 文件先被覆盖再被删除，file 产物被移除；旧 notes 产物不再出现在任务产物中
        assert not (manager.store.session_dir(sid) / notes).exists()
        assert not any(a.get("path") == notes for a in d2["artifacts"])
        assert [a["kind"] for a in d2["artifacts"]] == ["pptx", "deck", "outline", "notes", "preview"]


def test_confirm_denied_skips_step_and_error_responses(tmp_path: Path) -> None:
    notes = "outputs/notes_v1.md"
    plan1 = _plan(steps=BASE_STEPS + TAIL_STEPS, title="拒绝确认")
    plan2 = _plan(
        intent="revise",
        title="拒绝确认（修订）",
        steps=[
            _step("revise_deck", instruction="更新备注", mode="user"),
            _step("review_deck"),
            _step("delete_file", path=notes),
        ]
        + TAIL_STEPS,
    )
    fake = FakeLLM(script={"plan": [plan1, plan2]})
    app, manager = _app(tmp_path, llm=fake)
    with TestClient(app) as client:
        t1 = client.post(
            "/api/tasks",
            json={"instruction": "做一份 6 页测试汇报", "sample_ids": ["ev_sales_q3"]},
        ).json()["task"]
        d1 = _wait_task(client, t1["id"])
        assert d1["status"] == "completed", d1.get("error")
        sid = d1["session_id"]
        assert (manager.store.session_dir(sid) / notes).is_file()

        resp = client.post("/api/tasks", json={"instruction": "删除旧备注并重新生成", "session_id": sid})
        assert resp.status_code == 202, resp.text
        t2 = resp.json()["task"]
        tid = t2["id"]
        decisions: list[dict[str, Any]] = []

        def deny(client_: TestClient, task: dict[str, Any], confirm: dict[str, Any]) -> None:
            decisions.append(dict(confirm))
            bad = client_.post(f"/api/tasks/{tid}/confirm", json={"confirm_id": confirm["confirm_id"]})
            assert bad.status_code == 400, bad.text
            r = client_.post(
                f"/api/tasks/{tid}/confirm",
                json={"confirm_id": confirm["confirm_id"], "approve": False},
            )
            assert r.status_code == 200, r.text
            assert r.json()["approved"] is False

        d2 = _wait_task(client, tid, on_confirm=deny)
        # 拒绝删除 → 步骤 skipped，任务仍正常完成
        assert d2["status"] == "completed", d2.get("error")
        assert d2["error"] is None
        assert [c["tool"] for c in decisions] == ["delete_file"]
        assert [c["title"] for c in decisions] == ["确认删除文件"]
        step = next(s for s in d2["steps"] if s["tool"] == "delete_file")
        assert step["status"] == "skipped"
        assert step["error"] is None
        assert (manager.store.session_dir(sid) / notes).is_file()

        status, events, _raw = _events(client, tid, 0)
        assert status == 200
        resolved = [e for e in events if e["type"] == "confirm.resolved"]
        assert len(resolved) == 1
        assert resolved[0]["data"]["approved"] is False
        assert resolved[0]["data"]["reason"] == "user"
        assert resolved[0]["data"]["confirm_id"] == decisions[0]["confirm_id"]

        # --- 常见 400 / 404 / 409 ---
        assert client.post("/api/tasks", json={}).status_code == 400
        bad = client.post("/api/tasks", json={"instruction": "x", "sample_ids": "ev_sales_q3"})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_request"
        bad_json = client.post("/api/tasks", content="not-json", headers={"Content-Type": "text/plain"})
        assert bad_json.status_code == 400 and bad_json.json()["error"]["code"] == "bad_request"
        assert client.get("/api/tasks/task_nope").status_code == 404
        assert client.get("/api/tasks/task_nope/events").status_code == 404
        assert client.get("/api/sessions/sess_nope").status_code == 404
        assert client.post("/api/sessions/sess_nope/files", files=[("file", ("a.md", b"x", "text/markdown"))]).status_code == 404
        assert (
            client.post("/api/tasks/task_nope/confirm", json={"confirm_id": "cfm_x", "approve": True}).status_code
            == 404
        )
        assert client.post("/api/tasks/task_nope/cancel").status_code == 404
        assert client.get("/api/artifacts/art_nope/raw").status_code == 404

        # 终态后确认 / 取消 → 409
        assert (
            client.post(f"/api/tasks/{tid}/confirm", json={"confirm_id": "cfm_x", "approve": True}).status_code
            == 409
        )
        assert client.post(f"/api/tasks/{tid}/cancel").status_code == 409

        # 非法 after 参数 → 400
        assert client.get(f"/api/tasks/{tid}/events", params={"after": "-1"}).status_code == 400
        assert client.get(f"/api/tasks/{tid}/events", params={"after": "abc"}).status_code == 400


def test_cancel_running_task(tmp_path: Path) -> None:
    fake = FakeLLM(latency=0.12)
    app, _manager = _app(tmp_path, llm=fake)
    with TestClient(app) as client:
        resp = client.post(
            "/api/tasks",
            json={"instruction": "帮我做一个 6 页的演示文稿", "sample_ids": ["ev_sales_q3"]},
        )
        assert resp.status_code == 202, resp.text
        tid = resp.json()["task"]["id"]

        # 等待任务进入运行态（至少一个步骤 running）
        deadline = time.monotonic() + 10.0
        running: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            cur = client.get(f"/api/tasks/{tid}").json()["task"]
            if cur["status"] == "running" and any(s.get("status") == "running" for s in cur.get("steps") or []):
                running = cur
                break
            time.sleep(0.02)
        assert running is not None, "任务未在预期时间内进入运行态"

        cancel = client.post(f"/api/tasks/{tid}/cancel")
        assert cancel.status_code == 202, cancel.text
        body = cancel.json()
        assert body["ok"] is True and body["task_id"] == tid and body["status"] == "cancelling"

        done = _wait_task(client, tid)
        assert done["status"] == "cancelled"
        assert done["error"] is None and done["confirm"] is None

        status, events, _raw = _events(client, tid, 0)
        assert status == 200
        assert events[0]["type"] == "task.created"
        assert events[-1]["type"] == "task.cancelled"
        types = [e["type"] for e in events]
        assert "task.completed" not in types and "task.failed" not in types
        assert done["last_seq"] == len(events)
        assert client.get(f"/api/tasks/{tid}/events", params={"after": done["last_seq"]}).status_code == 204

        detail = client.get(f"/api/sessions/{done['session_id']}").json()["session"]
        assert detail["version"] == 0
        assert [m["role"] for m in detail["messages"]] == ["user"]
        assert detail["tasks"][0]["status"] == "cancelled"


def test_editor_revision(tmp_path: Path) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as client:
        task = client.post("/api/tasks", json={"instruction": "校园生活，6 页"}).json()["task"]
        first = _wait_task(client, task["id"])

        def deck(result):
            art = next(a for a in result["artifacts"] if a["kind"] == "deck")
            return art["id"], client.get(f"/api/artifacts/{art['id']}/raw").json()["slides"]

        base, original = deck(first)
        rows = [dict(s, source=i) for i, s in enumerate(original)]
        rows[0]["title"] = "编辑版"
        rows.pop(2)
        rows.insert(-1, {"title": "补充", "bullets": ["新内容"], "notes": "讲稿"})
        payload = {"instruction": "保存编辑", "session_id": task["session_id"],
                   "edit": {"base": base, "slides": rows}}
        rows[1]["source"] = 0
        assert client.post("/api/tasks", json=payload).status_code == 400
        rows[1]["source"] = 1
        resp = client.post("/api/tasks", json=payload)
        assert resp.status_code == 202, resp.text
        done = _wait_task(client, resp.json()["task"]["id"])
        assert done["status"] == "completed", done["error"]
        _, saved = deck(done)
        record = client.get(f"/api/tasks/{done['id']}/record").json()
        assert [s["tool"] for s in record["steps"]] == ["render_pptx", "render_preview", "validate_deck"]
        assert "args" not in record["steps"][0]
        assert saved[0]["title"] == "编辑版"
        assert saved[-2]["bullets"] == ["新内容"]
        assert saved[1] == original[1]
        assert deck(first)[1] == original
        assert client.post("/api/tasks", json=payload).status_code == 409


def test_rewrite_proposal(tmp_path: Path) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as client:
        slide = {"title": "调研", "layout": "bullets", "bullets": ["样本"], "notes": "介绍"}
        body = {"slide": slide, "instruction": "简洁"}
        result = client.post("/api/editor/rewrite", json=body).json()
        assert result["offline"] and "简洁" in result["proposal"]["bullets"][0]
        slide["layout"] = "chart"
        assert set(client.post("/api/editor/rewrite", json=body).json()["proposal"]) == {"title", "notes"}
        body["instruction"] = " "
        assert client.post("/api/editor/rewrite", json=body).status_code == 400


def test_editor_model_contract(tmp_path: Path) -> None:
    from unittest.mock import Mock

    llm = Mock()
    app, manager = _app(tmp_path, llm=llm)
    manager.mode = "live"
    with TestClient(app) as client:
        body = {"slide": {"layout": "chart", "title": "增长", "notes": "数据", "secret": "omit"},
                "instruction": "简洁"}
        llm.chat_json.return_value = ({"title": "趋势", "notes": "讲稿", "layout": "closing"}, {})
        result = client.post("/api/editor/rewrite", json=body).json()
        assert result == {"offline": False, "proposal": {"title": "趋势", "notes": "讲稿"}}
        assert "omit" not in str(llm.chat_json.call_args)
        llm.chat_json.return_value = ({"title": " "}, {})
        assert client.post("/api/editor/rewrite", json=body).status_code == 400


def test_session_folders(tmp_path: Path) -> None:
    app, manager = _app(tmp_path)
    with TestClient(app) as client:
        sid = client.post("/api/sessions", json={}).json()["session"]["id"]
        url = "/api/sessions/" + sid
        headers = {"X-Confirm-Delete": sid}
        assert client.delete(url, headers=headers).status_code == 409
        for folder in ["archived", "active", "trash", "active", "trash"]:
            assert client.patch(url, json={"folder": folder}).status_code == 200
            assert client.get("/api/sessions").json()["sessions"][0]["folder"] == folder
        assert client.post("/api/tasks", json={"session_id": sid, "instruction": "test"}).status_code == 409
        assert client.delete(url).status_code == 400
        assert client.delete(url, headers=headers).status_code == 200
        assert not manager.store.session_dir(sid).exists()


def test_personal_skill_install_and_reload(tmp_path: Path) -> None:
    app, manager = _app(tmp_path)
    with TestClient(app) as client:
        assert client.post("/api/skills", json={"id": "../bad"}).status_code == 400
        assert client.delete("/api/skills/business-blue").status_code == 400
        data = client.get("/api/skills/business-blue").json()
        data.update(id="../../outside", name="课堂讲解", content_guide="每页一个知识点")
        installed = client.post("/api/skills", json=data)
        assert installed.status_code == 201, installed.text
        sid = installed.json()["id"]
        assert sid.startswith("user-")
        manager.skills.reload()
        assert client.get("/api/skills/" + sid).json()["content_guide"] == "每页一个知识点"
        task = client.post("/api/tasks", json={"instruction": "商务汇报", "skill_id": sid}).json()["task"]
        done = _wait_task(client, task["id"])
        assert done["status"] == "completed" and done["plan"]["skill_id"] == sid
        assert client.delete("/api/skills/" + sid).status_code == 200
        manager.skills.reload()
        assert client.get("/api/skills/" + sid).status_code == 404
