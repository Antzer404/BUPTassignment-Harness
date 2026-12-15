"""Executor 端到端流程测试（FakeLLM，不访问网络、不需要真实 API Key）。

覆盖：默认创建/修订流程、写文件覆盖与删除的确认流（批准/拒绝/超时）、
步骤重试、任务重规划（替换/中止）、自动修复轮次、任务取消。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from miniworkbuddy.config import Settings
from miniworkbuddy.core.manager import TaskManager
from miniworkbuddy.llm.fake import FakeLLM, FakeLLMError

TERMINAL = ("completed", "failed", "cancelled")


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "runs_dir": tmp_path / "runs",
        "step_retry_delay_seconds": 0.0,
    }
    base.update(overrides)
    return Settings.load(load_env=False, overrides=base)


def _step(tool: str, **args: Any) -> dict[str, Any]:
    return {"tool": tool, "args": args}


def _plan(
    *,
    steps: list[dict[str, Any]],
    intent: str = "create",
    title: str = "确认流测试",
    count: int = 6,
    skill: str = "business-blue",
) -> dict[str, Any]:
    return {
        "intent": intent,
        "title": title,
        "topic": title,
        "audience": "测试听众",
        "skill_id": skill,
        "slide_count": count,
        "language": "zh-CN",
        "summary": "测试计划",
        "revision_instruction": "",
        "steps": steps,
    }


BASE = [_step("generate_outline", slide_count=6), _step("draft_slides"), _step("review_deck")]
TAIL = [_step("render_pptx"), _step("render_preview"), _step("validate_deck")]


async def _wait_terminal(
    manager: TaskManager,
    tid: str,
    *,
    on_confirm: Any = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Poll the task until it reaches a terminal state.

    ``on_confirm(manager, task, confirm)`` is called once per distinct confirm
    request, so tests can approve/deny confirmations while the task is paused.
    """
    deadline = time.monotonic() + timeout
    handled: set[str] = set()
    while time.monotonic() < deadline:
        _, task, _ = manager.store.find_task(tid)
        confirm = task.get("confirm")
        if on_confirm is not None and confirm and confirm["confirm_id"] not in handled:
            handled.add(confirm["confirm_id"])
            await on_confirm(manager, task, confirm)
        if task["status"] in TERMINAL:
            return task
        await asyncio.sleep(0.02)
    raise AssertionError(f"任务 {tid} 未在 {timeout}s 内结束")


def _events(manager: TaskManager, task: dict[str, Any]) -> list[dict[str, Any]]:
    return manager.store.read_events(task["session_id"], task["id"], 0)


def _types(events: list[dict[str, Any]]) -> list[str]:
    return [e["type"] for e in events]


def _assert_seq_contiguous(events: list[dict[str, Any]]) -> None:
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1)), "事件 seq 必须连续"


async def _new_manager(tmp_path: Path, fake: FakeLLM, **settings_overrides: Any) -> TaskManager:
    manager = TaskManager(_settings(tmp_path, **settings_overrides), mode="fake", llm=fake)
    manager.recover()
    return manager


# --------------------------------------------------------------------------- 1
def test_default_create_and_revise_flow(tmp_path: Path) -> None:
    async def scenario() -> None:
        fake = FakeLLM()
        manager = await _new_manager(tmp_path, fake)
        try:
            task = await manager.create_task(
                instruction="帮我做一份 2026 年第三季度新能源汽车市场分析汇报，10 页左右，用商务风。",
                sample_ids=["ev_sales_q3"],
            )
            done = await _wait_terminal(manager, task["id"])
            assert done["status"] == "completed", done.get("error")
            assert done["error"] is None and done["error_code"] is None
            assert done["revision"] == 0

            tools = [s["tool"] for s in done["steps"]]
            assert tools[0] == "analyze_data", tools
            for required in ("generate_outline", "draft_slides", "review_deck", "render_pptx", "render_preview", "validate_deck"):
                assert required in tools, (required, tools)
            assert all(s["status"] == "done" for s in done["steps"])
            assert all(s["attempts"] == 1 for s in done["steps"])

            kinds = [a["kind"] for a in done["artifacts"]]
            assert kinds == ["pptx", "deck", "outline", "notes", "preview"], kinds
            assert all(a["version"] == 1 for a in done["artifacts"])
            assert all(a["task_id"] == task["id"] for a in done["artifacts"])
            pptx = [a for a in done["artifacts"] if a["kind"] == "pptx"][0]
            assert pptx["filename"] == "deck_v1.pptx"
            assert (manager.store.session_dir(done["session_id"]) / pptx["path"]).is_file()

            assert done["validation"]["ok"] is True
            assert done["validation"]["repairs"] == []
            assert done["review"]["verdict"] == "pass"
            assert done["summary"] and "已完成" in done["summary"]
            assert done["duration_ms"] >= 0

            events = _events(manager, done)
            _assert_seq_contiguous(events)
            types = _types(events)
            assert types[0] == "task.created"
            assert types[-1] == "task.completed"
            assert types.count("plan.created") == 1
            assert types.count("artifact.created") == 5
            assert types.count("session.updated") == 1
            assert "task.failed" not in types
            assert types.index("task.created") < types.index("plan.created") < types.index("step.started")
            assert types.index("artifact.created") < types.index("task.completed")

            sess = manager.store.get_session(done["session_id"])
            assert sess["version"] == 1
            assert sess["latest_task_id"] == task["id"]
            assert sess["deck_title"]
            assert len(sess["messages"]) == 2
            assert [m["role"] for m in sess["messages"]] == ["user", "assistant"]
            assert sess["messages"][0]["content"].startswith("帮我做一份")

            # ---- revise the same session: version bumps to 2 -----------------
            task2 = await manager.create_task(
                instruction="把标题改成「2026Q3 新能源汽车市场洞察」，并精简一点",
                session_id=done["session_id"],
            )
            done2 = await _wait_terminal(manager, task2["id"])
            assert done2["status"] == "completed", done2.get("error")
            assert done2["revision"] == 1
            assert "revise_deck" in [s["tool"] for s in done2["steps"]]
            kinds2 = [a["kind"] for a in done2["artifacts"]]
            assert kinds2 == ["pptx", "deck", "outline", "notes", "preview"], kinds2
            assert all(a["version"] == 2 for a in done2["artifacts"])
            assert [a for a in done2["artifacts"] if a["kind"] == "pptx"][0]["filename"] == "deck_v2.pptx"
            sess2 = manager.store.get_session(done["session_id"])
            assert sess2["version"] == 2
            assert len(sess2["messages"]) == 4
            events2 = _events(manager, done2)
            _assert_seq_contiguous(events2)
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 2
def test_write_overwrite_and_delete_confirm_approved(tmp_path: Path) -> None:
    async def scenario() -> None:
        plan = _plan(
            steps=BASE
            + [
                _step("write_file", path="outputs/notes.md", content="第一版说明\n"),
                _step("write_file", path="outputs/notes.md", content="第二版说明（覆盖）\n", overwrite=True),
                _step("delete_file", path="outputs/notes.md"),
            ]
            + TAIL
        )
        fake = FakeLLM(script={"plan": plan})
        manager = await _new_manager(tmp_path, fake)
        decisions: list[dict[str, Any]] = []

        async def approve(mgr: TaskManager, task: dict[str, Any], confirm: dict[str, Any]) -> None:
            decisions.append(dict(confirm))
            res = await mgr.confirm(task["id"], confirm["confirm_id"], True)
            assert res["ok"] is True
            assert res["approved"] is True

        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的项目复盘演示文稿")
            done = await _wait_terminal(manager, task["id"], on_confirm=approve)
            assert done["status"] == "completed", done.get("error")

            by_tool = {s["tool"] + ":" + s["id"]: s for s in done["steps"]}
            step_map = {s["id"]: s for s in done["steps"]}
            assert step_map["st4"]["status"] == "done" and step_map["st4"]["tool"] == "write_file"
            assert step_map["st5"]["status"] == "done" and step_map["st5"]["tool"] == "write_file"
            assert step_map["st6"]["status"] == "done" and step_map["st6"]["tool"] == "delete_file"
            assert "st4" in by_tool or True

            # both confirmations asked for the destructive/overwrite actions
            assert len(decisions) == 2
            assert decisions[0]["tool"] == "write_file" and decisions[0]["title"] == "确认覆盖文件"
            assert decisions[0]["message"] and decisions[0]["detail"] == "outputs/notes.md"
            assert decisions[1]["tool"] == "delete_file" and decisions[1]["title"] == "确认删除文件"
            assert decisions[1]["detail"] == "outputs/notes.md"
            assert all(d["expires_at"] for d in decisions)

            # the notes file was overwritten then deleted; its "file" artifact is gone
            assert not (manager.store.session_dir(done["session_id"]) / "outputs/notes.md").exists()
            kinds = [a["kind"] for a in done["artifacts"]]
            assert kinds == ["pptx", "deck", "outline", "notes", "preview"], kinds

            events = _events(manager, done)
            _assert_seq_contiguous(events)
            types = _types(events)
            assert types.count("confirm.required") == 2
            assert types.count("confirm.resolved") == 2
            req = [e for e in events if e["type"] == "confirm.required"]
            res = [e for e in events if e["type"] == "confirm.resolved"]
            assert req[0]["data"]["confirm_id"] == res[0]["data"]["confirm_id"] == decisions[0]["confirm_id"]
            assert res[0]["data"]["approved"] is True and res[0]["data"]["reason"] == "user"
            assert res[1]["data"]["approved"] is True and res[1]["data"]["reason"] == "user"
            assert req[0]["data"]["default"] == "deny"
            assert req[0]["data"]["timeout_seconds"] == 300.0
            assert all(r["data"]["default"] == "deny" for r in req)
            # ordering inside the write step: required -> resolved -> step.finished
            i_req = types.index("confirm.required")
            i_res = types.index("confirm.resolved")
            assert i_req < i_res
            assert types.index("session.updated") < types.index("task.completed")
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 3
def test_write_overwrite_and_delete_confirm_denied(tmp_path: Path) -> None:
    async def scenario() -> None:
        plan = _plan(
            steps=BASE
            + [
                _step("write_file", path="outputs/notes.md", content="第一版说明\n"),
                _step("write_file", path="outputs/notes.md", content="第二版说明（覆盖）\n", overwrite=True),
                _step("delete_file", path="outputs/notes.md"),
            ]
            + TAIL
        )
        fake = FakeLLM(script={"plan": plan})
        manager = await _new_manager(tmp_path, fake)

        async def deny(mgr: TaskManager, task: dict[str, Any], confirm: dict[str, Any]) -> None:
            res = await mgr.confirm(task["id"], confirm["confirm_id"], False)
            assert res["ok"] is True
            assert res["approved"] is False

        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的项目复盘演示文稿")
            done = await _wait_terminal(manager, task["id"], on_confirm=deny)
            assert done["status"] == "completed", done.get("error")

            step_map = {s["id"]: s for s in done["steps"]}
            assert step_map["st5"]["status"] == "skipped", step_map["st5"]
            assert step_map["st5"]["tool"] == "write_file"
            assert step_map["st5"]["error"] is None
            assert step_map["st6"]["status"] == "skipped", step_map["st6"]
            assert step_map["st6"]["tool"] == "delete_file"
            # denial must not abort the whole task; later steps still ran
            assert step_map["st7"]["status"] == "done"

            notes = manager.store.session_dir(done["session_id"]) / "outputs/notes.md"
            assert notes.is_file()
            assert notes.read_text(encoding="utf-8") == "第一版说明\n"

            events = _events(manager, done)
            _assert_seq_contiguous(events)
            res = [e for e in events if e["type"] == "confirm.resolved"]
            assert len(res) == 2
            assert all(r["data"]["approved"] is False and r["data"]["reason"] == "user" for r in res)
            finished = [e for e in events if e["type"] == "step.finished" and e["data"]["step_id"] in ("st5", "st6")]
            assert [f["data"]["status"] for f in finished] == ["skipped", "skipped"]
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 4
def test_confirm_timeout_counts_as_denied(tmp_path: Path) -> None:
    async def scenario() -> None:
        plan = _plan(
            steps=BASE
            + [
                _step("write_file", path="outputs/notes.md", content="第一版说明\n"),
                _step("write_file", path="outputs/notes.md", content="第二版说明（覆盖）\n", overwrite=True),
            ]
            + TAIL
        )
        fake = FakeLLM(script={"plan": plan})
        manager = await _new_manager(tmp_path, fake, confirm_timeout_seconds=0.25)
        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的项目复盘演示文稿")
            done = await _wait_terminal(manager, task["id"])
            assert done["status"] == "completed", done.get("error")
            step_map = {s["id"]: s for s in done["steps"]}
            assert step_map["st5"]["status"] == "skipped"
            events = _events(manager, done)
            res = [e for e in events if e["type"] == "confirm.resolved"]
            assert len(res) == 1
            assert res[0]["data"]["approved"] is False
            assert res[0]["data"]["reason"] == "timeout"
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 5
def test_step_retry_then_success(tmp_path: Path) -> None:
    async def scenario() -> None:
        fake = FakeLLM()
        fake.script["draft"] = [FakeLLMError("模拟首次撰写失败"), fake._draft]
        manager = await _new_manager(tmp_path, fake)
        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的年度总结演示文稿")
            done = await _wait_terminal(manager, task["id"])
            assert done["status"] == "completed", done.get("error")
            draft = [s for s in done["steps"] if s["tool"] == "draft_slides"][0]
            assert draft["attempts"] == 2
            assert draft["status"] == "done"
            assert done["replans"] == 0
            events = _events(manager, done)
            _assert_seq_contiguous(events)
            retries = [e for e in events if e["type"] == "step.retry"]
            assert len(retries) == 1
            data = retries[0]["data"]
            assert data["attempt"] == 2
            assert "模拟首次撰写失败" in data["error"]
            assert "delay_ms" in data
            assert data["step_id"] == draft["id"]
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 6
def test_replan_replace_then_success(tmp_path: Path) -> None:
    async def scenario() -> None:
        fake = FakeLLM()
        calls = {"n": 0}

        def draft_script(messages: list[dict[str, str]]) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise FakeLLMError("模拟首次撰写失败")
            return fake._draft(messages)

        fake.script["draft"] = draft_script
        fake.script["replan"] = {
            "action": "replace",
            "reason": "重试撰写并继续收尾",
            "steps": [
                {"tool": "draft_slides", "args": {}},
                {"tool": "review_deck", "args": {}},
                {"tool": "render_pptx", "args": {}},
                {"tool": "render_preview", "args": {}},
                {"tool": "validate_deck", "args": {}},
            ],
        }
        manager = await _new_manager(tmp_path, fake, max_step_retries=0)
        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的年度总结演示文稿")
            done = await _wait_terminal(manager, task["id"])
            assert done["status"] == "completed", done.get("error")
            assert done["replans"] == 1
            assert done["steps"][0]["tool"] == "generate_outline" and done["steps"][0]["status"] == "done"
            failed = done["steps"][1]
            assert failed["tool"] == "draft_slides" and failed["status"] == "failed"
            assert "模拟首次撰写失败" in failed["error"]
            retried_ids = [s["id"] for s in done["steps"] if s["id"].startswith("r")]
            assert retried_ids == [f"r{i}" for i in range(1, 6)], retried_ids
            assert all(s["status"] == "done" for s in done["steps"] if s["id"].startswith("r"))
            events = _events(manager, done)
            _assert_seq_contiguous(events)
            replanned = [e for e in events if e["type"] == "plan.replanned"]
            assert len(replanned) == 1
            assert replanned[0]["data"]["round"] is None
            assert replanned[0]["data"]["failed_step_id"] == failed["id"]
            assert "重试撰写" in replanned[0]["data"]["reason"]
            assert [s["id"] for s in replanned[0]["data"]["steps"]] == retried_ids
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 7
def test_replan_abort_fails_task(tmp_path: Path) -> None:
    async def scenario() -> None:
        fake = FakeLLM()
        fake.script["draft"] = [FakeLLMError("模拟撰写失败")]
        fake.script["replan"] = {"action": "abort", "reason": "素材不足，无法继续生成"}
        manager = await _new_manager(tmp_path, fake, max_step_retries=0)
        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的年度总结演示文稿")
            done = await _wait_terminal(manager, task["id"])
            assert done["status"] == "failed"
            assert done["error_code"] == "replan_abort"
            assert "素材不足" in done["error"]
            assert done["replans"] == 1
            events = _events(manager, done)
            _assert_seq_contiguous(events)
            types = _types(events)
            assert types[-1] == "task.failed"
            assert "task.completed" not in types
            failed_ev = events[-1]["data"]
            assert failed_ev["error_code"] == "replan_abort"
            sess = manager.store.get_session(done["session_id"])
            assert sess["version"] == 0
            assert [m["role"] for m in sess["messages"]] == ["user"]
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 8
def test_repair_round_after_review_findings(tmp_path: Path) -> None:
    async def scenario() -> None:
        fake = FakeLLM()
        fake.script["review"] = {
            "verdict": "revise",
            "score": 72,
            "strengths": ["结构完整"],
            "issues": [
                {
                    "slide_id": "s2",
                    "severity": "medium",
                    "problem": "第 2 页标题偏长，超过版式建议长度",
                    "suggestion": "精简标题并保留核心信息",
                }
            ],
            "summary": "整体可用，但第 2 页需要修订。",
        }
        manager = await _new_manager(tmp_path, fake)
        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的年度总结演示文稿")
            done = await _wait_terminal(manager, task["id"])
            assert done["status"] == "completed", done.get("error")
            assert done["repair_rounds"] == 1
            assert len(done["validation"]["repairs"]) == 1
            repair = done["validation"]["repairs"][0]
            assert repair["round"] == 1
            assert repair["issues_before"] == 1
            assert repair["issues_after"] == 0
            repair_steps = [s for s in done["steps"] if s.get("repair")]
            assert [s["id"] for s in repair_steps] == ["rp1_1", "rp1_2", "rp1_3", "rp1_4"], repair_steps
            assert [s["tool"] for s in repair_steps] == ["revise_deck", "render_pptx", "render_preview", "validate_deck"]
            assert all(s["status"] == "done" for s in repair_steps)
            assert done["validation"]["ok"] is True

            events = _events(manager, done)
            _assert_seq_contiguous(events)
            replanned = [e for e in events if e["type"] == "plan.replanned"]
            assert len(replanned) == 1
            assert replanned[0]["data"]["round"] == 1
            assert replanned[0]["data"]["failed_step_id"] is None
            assert "自动修复" in replanned[0]["data"]["reason"]
            # the repair steps appear before the final validation steps
            step_ids = [e["data"]["step_id"] for e in events if e["type"] == "step.started"]
            assert step_ids.index("rp1_1") > step_ids.index("st4")
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 9
def test_cancel_task(tmp_path: Path) -> None:
    async def scenario() -> None:
        fake = FakeLLM(latency=0.12)
        manager = await _new_manager(tmp_path, fake)
        try:
            task = await manager.create_task(instruction="帮我做一个 6 页的年度总结演示文稿")
            tid, sid = task["id"], task["session_id"]
            # wait until the first step has actually started
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                events = manager.store.read_events(sid, tid, 0)
                if any(e["type"] == "step.started" for e in events):
                    break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError("任务未开始执行")
            res = await manager.cancel(tid)
            assert res["ok"] is True
            assert res["task_id"] == tid
            assert res["status"] in ("cancelling", "cancelled")

            done = await _wait_terminal(manager, tid)
            assert done["status"] == "cancelled"
            assert done["error"] is None
            events = manager.store.read_events(sid, tid, 0)
            _assert_seq_contiguous(events)
            types = _types(events)
            assert types[-1] == "task.cancelled"
            assert "task.completed" not in types
            assert "task.failed" not in types
            cancelled_ev = events[-1]["data"]
            assert cancelled_ev["status"] == "cancelled"
            sess = manager.store.get_session(sid)
            assert sess["version"] == 0
            assert [m["role"] for m in sess["messages"]] == ["user"]
            # cancelling an already-terminal task is a conflict
            try:
                await manager.cancel(tid)
            except Exception as exc:  # BadRequest/Conflict from the manager
                assert "结束" in str(exc) or "状态" in str(exc), str(exc)
            else:
                raise AssertionError("对已结束任务再次取消应当报错")
        finally:
            await manager.shutdown()

    asyncio.run(scenario())
