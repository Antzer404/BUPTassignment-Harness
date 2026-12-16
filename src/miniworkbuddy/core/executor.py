"""Task executor: the deterministic agent loop with an LLM planner.

The executor is deliberately self-contained: the HTTP layer and the manager
only create tasks, route confirmations/cancellation and stream events, while
everything that "runs" a task lives here.

Flow (see ``docs/contracts/events.md``)::

    plan (LLM proposal -> normalise / deterministic fallback)
      -> execute steps one by one (retries, confirmations, artifacts)
      -> on failure: replan (LLM -> normalise / fallback, max 2)
      -> repair rounds (review findings / validation errors, max 2)
      -> finalize: session/artifacts/summary + terminal event

The executor never lets an expected failure escape to the manager: it always
leaves the task in a terminal status (completed / failed / cancelled) and
emits exactly one terminal event.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from datetime import datetime, timedelta
from typing import Any

from ..llm.client import LLMClient
from ..llm.prompts import plan_messages, replan_messages, summary_messages
from ..schema import (
    DEFAULT_SLIDE_COUNT,
    MAX_REPAIR_ROUNDS,
    MAX_REPLANS,
    MAX_STEP_RETRIES,
)
from ..skills.loader import Skill, SkillRegistry
from ..tools.registry import execute_tool
from .clock import new_id, now_iso
from .context import ToolContext
from .errors import TaskCancelled, TaskFailed, ToolDenied, ToolError
from .events import EventBus
from .planner import (
    fallback_plan,
    fallback_replan,
    normalize_plan,
    normalize_replan,
    public_steps,
)
from .policy import build_confirmation
from .runtime import TaskRuntime
from .store import SessionStore
from .trace import Trace, TracedLLM
from .validation import build_repair_instruction, review_findings, validation_errors

logger = logging.getLogger(__name__)

DEFAULT_STEP_RETRY_DELAY_SECONDS = 1.0
#: artifact kinds that only ever have one current version per session
SINGLETON_ARTIFACT_KINDS = frozenset({"pptx", "preview", "deck", "outline", "notes"})


class TaskExecutor:
    """Runs one task at a time inside the manager's event loop."""

    def __init__(
        self,
        settings: Any,
        *,
        store: SessionStore | None = None,
        bus: EventBus | None = None,
        llm: Any | None = None,
        skills: SkillRegistry | None = None,
    ):
        self.settings = settings
        self.store = store if store is not None else SessionStore(settings)
        self.bus = bus if bus is not None else EventBus()
        self.llm = llm if llm is not None else LLMClient(settings)
        self.skills = skills if skills is not None else SkillRegistry(settings.skills_dir)

    async def run(
        self,
        *,
        task: dict[str, Any],
        session: dict[str, Any],
        skill: Skill,
        runtime: TaskRuntime,
    ) -> None:
        """Execute the task to a terminal state.  Never raises for task failures."""
        run = _TaskRun(self, task=task, session=session, skill=skill, runtime=runtime)
        await run.execute()


class _TaskRun:
    """All per-task state; a fresh instance is created for every task."""

    def __init__(
        self,
        executor: TaskExecutor,
        *,
        task: dict[str, Any],
        session: dict[str, Any],
        skill: Skill,
        runtime: TaskRuntime,
    ):
        self.ex = executor
        self.settings = executor.settings
        self.store = executor.store
        self.bus = executor.bus
        self.skill: Skill = skill
        self.runtime: TaskRuntime = runtime
        self.task = task
        self.session = session
        self.tid = str(task["id"])
        self.sid = str(task["session_id"])
        self.instruction = str(task.get("instruction") or "")
        self.session_dir = self.store.session_dir(self.sid)
        self.task_dir = self.store.task_dir(self.sid, self.tid)
        self.revision = int(task.get("revision") or 0)
        self.version = self.revision + 1
        self.max_replans = self._int_setting("max_replans", MAX_REPLANS)
        self.max_step_retries = self._int_setting("max_step_retries", MAX_STEP_RETRIES)
        self.max_repair_rounds = self._int_setting("max_repair_rounds", MAX_REPAIR_ROUNDS)
        self.state: dict[str, Any] = {}
        self.trace: Trace | None = None
        self.llm: TracedLLM | None = None
        self.ctx: ToolContext | None = None
        self.pending: list[dict[str, Any]] = []
        self.repairs: list[dict[str, Any]] = []
        self.plan: dict[str, Any] = {}

    # ------------------------------------------------------------------ entry
    def _int_setting(self, name: str, default: int) -> int:
        raw = getattr(self.settings, name, default)
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return default

    async def execute(self) -> None:
        self.store.ensure_session_dirs(self.sid)
        self.store.ensure_task_dirs(self.sid, self.tid)
        self._init_state()
        self.trace = Trace(self.task_dir / "trace.jsonl")
        self.llm = TracedLLM(self.ex.llm, self.trace, self.state)
        self.ctx = self._make_ctx()
        self.task["status"] = "running"
        self.task["started_at"] = now_iso()
        self.task["error"] = None
        self.task["error_code"] = None
        self.task["confirm"] = None
        self.task["artifacts"] = self._task_artifacts()
        self.task["replans"] = int(self.task.get("replans") or 0)
        self.task["repair_rounds"] = int(self.task.get("repair_rounds") or 0)
        self.trace.record(
            "run.start",
            task_id=self.tid,
            session_id=self.sid,
            skill=self.skill.id,
            instruction=self.instruction,
            mode=self.task.get("mode"),
            revision=self.revision,
        )
        self._save_state()
        try:
            self.runtime.check_cancelled()
            if self.task.get("edited_deck"):
                await self._render_edit(self.task.pop("edited_deck"))
            else:
                await self._make_plan()
                await self._run_plan()
                await self._repair_loop()
            self._ensure_deliverable()
            await self._finalize_completed()
        except TaskCancelled:
            await self._finalize_cancelled()
        except TaskFailed as exc:
            await self._finalize_failed(str(exc), code=exc.code or "task_failed")
        except ToolDenied as exc:
            await self._finalize_failed(f"操作未获批准：{exc}", code="denied")
        except ToolError as exc:
            await self._finalize_failed(str(exc), code=exc.code or "tool_error")
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("任务 %s 执行时发生内部错误", self.tid)
            await self._finalize_failed(f"内部错误：{exc}", code="internal_error")
        finally:
            self._finish_trace()
            self._save_state()

    # ------------------------------------------------------------------ state
    def _empty_usage(self) -> dict[str, Any]:
        return {
            "calls": 0,
            "failed_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
            "duration_ms": 0,
            "by_purpose": {},
        }

    def _init_state(self) -> None:
        history = [
            {"role": "user", "content": str(m.get("content") or "")}
            for m in (self.session.get("messages") or [])
            if m.get("role") == "user"
            and m.get("task_id") != self.tid
            and str(m.get("content") or "").strip()
        ]
        files = []
        for f in self.session.get("files") or []:
            name = str(f.get("name") or "")
            if not name:
                continue
            lowered = name.lower()
            if lowered.endswith((".csv", ".tsv", ".xlsx", ".xls")):
                kind = "data"
            elif lowered.endswith((".md", ".txt", ".json", ".html")):
                kind = "text"
            else:
                kind = str(f.get("kind") or "file")
            files.append({"name": name, "kind": kind, "size": int(f.get("size") or 0)})
        artifacts = copy.deepcopy(list(self.session.get("artifacts") or []))
        self.state = {
            "instruction": self.instruction,
            "skill_id": self.skill.id,
            "history": history[-8:],
            "files": files,
            "intent": "",
            "title": str(self.session.get("deck_title") or ""),
            "revision_instruction": "",
            "slide_count": int(self.skill.default_slide_count or DEFAULT_SLIDE_COUNT),
            "read_files": {},
            "analysis": None,
            "outline": None,
            "deck": None,
            "review": None,
            "validation": None,
            "pptx_path": None,
            "preview_path": None,
            "deck_json_path": None,
            "outline_path": None,
            "notes_path": None,
            "version": self.version,
            "artifacts": artifacts,
            "created_artifacts": [],
            "llm_usage": self._empty_usage(),
        }

    def _make_ctx(self) -> ToolContext:
        return ToolContext(
            settings=self.settings,
            store=self.store,
            llm=self.llm,
            task_id=self.tid,
            session_id=self.sid,
            session_dir=self.session_dir,
            task_dir=self.task_dir,
            skill=self.skill,
            state=self.state,
            version=self.version,
            trace=self.trace,
            emit_fn=self._emit,
            confirm_fn=self._confirm,
            cancel_check=self.runtime.check_cancelled,
            add_artifact_fn=self._add_artifact,
            remove_artifact_fn=self._remove_artifact,
        )

    # ------------------------------------------------------------------ events
    def _emit(self, etype: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Append one event to the session log, publish it and persist the task."""
        event: dict[str, Any] = {
            "seq": int(self.task.get("last_seq") or 0) + 1,
            "type": etype,
            "task_id": self.tid,
            "session_id": self.sid,
            "ts": now_iso(),
            "data": data or {},
        }
        self.task["last_seq"] = event["seq"]
        self.store.append_event(self.sid, self.tid, event)
        self.bus.publish(self.tid, event)
        self.store.save_task(self.task)
        return event

    def _save_state(self) -> None:
        snapshot = {
            "saved_at": now_iso(),
            "task_id": self.tid,
            "session_id": self.sid,
            "status": self.task.get("status"),
            "plan": self.task.get("plan"),
            "steps": self.task.get("steps"),
            "artifacts": self.task.get("artifacts"),
            "validation": self.task.get("validation"),
            "review": self.task.get("review"),
            "deck_title": self.state.get("title"),
            "revision": self.revision,
            "version": self.state.get("version"),
            "replans": self.task.get("replans"),
            "repair_rounds": self.task.get("repair_rounds"),
            "llm_usage": self.state.get("llm_usage"),
        }
        try:
            self.store.save_state(self.sid, self.tid, snapshot)
        except Exception:  # pragma: no cover - state snapshot is best effort
            logger.warning("保存任务状态快照失败", exc_info=True)

    # ------------------------------------------------------------------ artifacts
    def _task_artifacts(self) -> list[dict[str, Any]]:
        return [a for a in (self.state.get("artifacts") or []) if a.get("task_id") == self.tid]

    def _step_artifacts(self, ids_before: set[str]) -> list[dict[str, Any]]:
        return [
            {
                "id": a.get("id"),
                "kind": a.get("kind"),
                "label": a.get("label"),
                "filename": a.get("filename"),
                "path": a.get("path"),
                "size": a.get("size"),
                "version": a.get("version"),
            }
            for a in (self.state.get("artifacts") or [])
            if a.get("id") not in ids_before
        ]

    def _add_artifact(
        self,
        *,
        kind: str,
        label: str,
        filename: str,
        rel_path: str,
        size: int | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        """Register (or replace) an artifact, publish ``artifact.created`` and return it."""
        rel = str(rel_path)
        file_path = self.session_dir / rel
        if size is None:
            try:
                size = file_path.stat().st_size if file_path.is_file() else 0
            except OSError:  # pragma: no cover
                size = 0
        entry: dict[str, Any] = {
            "id": new_id("art"),
            "kind": kind,
            "label": label,
            "filename": filename,
            "path": rel,
            "size": int(size or 0),
            "version": int(version) if version is not None else self.version,
            "task_id": self.tid,
            "created_at": now_iso(),
        }
        artifacts: list[dict[str, Any]] = self.state["artifacts"]
        if kind in SINGLETON_ARTIFACT_KINDS:
            artifacts[:] = [a for a in artifacts if a.get("kind") != kind]
        else:
            artifacts[:] = [a for a in artifacts if a.get("path") != rel]
        artifacts.append(entry)
        self.state["created_artifacts"].append(entry["id"])
        self.task["artifacts"] = self._task_artifacts()
        self._emit("artifact.created", {"artifact": entry})
        return entry

    def _remove_artifact(self, rel_path: str) -> int:
        rel = str(rel_path)
        artifacts: list[dict[str, Any]] = self.state["artifacts"]
        before = len(artifacts)
        artifacts[:] = [a for a in artifacts if a.get("path") != rel]
        removed = before - len(artifacts)
        if removed:
            self.task["artifacts"] = self._task_artifacts()
        return removed

    # ------------------------------------------------------------------ confirm
    async def _confirm(self, tool: str, args: dict[str, Any]) -> tuple[bool, str]:
        """Gate a dangerous tool call behind the confirmation protocol."""
        self.runtime.check_cancelled()
        desc = build_confirmation(tool, args, session_dir=self.session_dir)
        if desc is None:
            return True, "user"
        confirm_id = new_id("cfm")
        timeout = float(getattr(self.settings, "confirm_timeout_seconds", 300.0) or 300.0)
        expires_at = (datetime.now().astimezone() + timedelta(seconds=timeout)).isoformat(timespec="milliseconds")
        confirm_obj = {
            "confirm_id": confirm_id,
            "tool": tool,
            "title": desc.get("title") or "确认操作",
            "message": desc.get("message") or "是否允许执行该操作？",
            "detail": desc.get("detail") or "",
            "expires_at": expires_at,
        }
        self.task["confirm"] = confirm_obj
        self.store.save_task(self.task)
        self._emit(
            "confirm.required",
            {
                "confirm_id": confirm_id,
                "tool": tool,
                "title": confirm_obj["title"],
                "message": confirm_obj["message"],
                "detail": confirm_obj["detail"],
                "default": "deny",
                "timeout_seconds": timeout,
                "expires_at": expires_at,
            },
        )
        self.trace.record("confirm.required", confirm_id=confirm_id, tool=tool, detail=confirm_obj["detail"])
        approved, reason = await self.runtime.wait_confirm(confirm_id)
        self.task["confirm"] = None
        self._emit(
            "confirm.resolved",
            {"confirm_id": confirm_id, "tool": tool, "approved": bool(approved), "reason": reason},
        )
        self.trace.record("confirm.resolved", confirm_id=confirm_id, tool=tool, approved=bool(approved), reason=reason)
        if reason == "cancelled":
            raise TaskCancelled()
        return bool(approved), reason

    # ------------------------------------------------------------------ planning
    async def _make_plan(self) -> None:
        skills_public = [
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "tags": list(s.tags),
                "default_slide_count": s.default_slide_count,
            }
            for s in self.ex.skills.list()
        ]
        if not skills_public:
            skills_public = [
                {
                    "id": self.skill.id,
                    "name": self.skill.name,
                    "description": self.skill.description,
                    "tags": list(self.skill.tags),
                    "default_slide_count": self.skill.default_slide_count,
                }
            ]
        skill_ids = [str(s["id"]) for s in skills_public]
        has_deck = int(self.session.get("version") or 0) > 0 or any(
            a.get("kind") == "pptx" for a in (self.state.get("artifacts") or [])
        )
        enable_review = bool(getattr(self.settings, "enable_review", True))
        messages = plan_messages(
            self.instruction,
            skills=skills_public,
            has_deck=has_deck,
            deck_title=self.session.get("deck_title"),
            version=int(self.session.get("version") or 0),
            history=self.state["history"],
            files=self.state["files"],
            default_skill=self.skill.id,
        )
        self.trace.record("plan.start", has_deck=has_deck, version=int(self.session.get("version") or 0), files=[f["name"] for f in self.state["files"]])
        plan: dict[str, Any] | None = None
        source = "llm"
        try:
            raw, _result = await self.llm.chat_json(messages, temperature=0.2, max_tokens=2048, purpose="plan")
            plan = normalize_plan(
                raw,
                instruction=self.instruction,
                skill_ids=skill_ids,
                files=self.state["files"],
                has_deck=has_deck,
                default_skill=self.skill.id,
                enable_review=enable_review,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            self.runtime.check_cancelled()
            self.trace.record("plan.failed", error=str(exc))
        if not isinstance(plan, dict) or not plan.get("steps"):
            plan = fallback_plan(
                self.instruction,
                files=self.state["files"],
                has_deck=has_deck,
                default_skill=self.skill.id,
                enable_review=enable_review,
            )
            source = "fallback"

        # Explicit selections take precedence over the planner's suggestion.
        if self.task.get("explicit_skill"):
            plan["skill_id"] = self.skill.id
        chosen = self.ex.skills.get(str(plan.get("skill_id") or ""))
        if chosen is not None:
            self.skill = chosen
            if self.ctx is not None:
                self.ctx.skill = chosen
            self.task["skill_id"] = chosen.id

        self._publish_plan(plan, source)

    async def _render_edit(self, deck):
        self.state["deck"] = deck
        steps = [
            {"id": f"edit{i}", "tool": tool, "title": title, "args": {}, "purpose": title}
            for i, (tool, title) in enumerate([
                ("render_pptx", "按编辑大纲生成 PPTX"),
                ("render_preview", "刷新网页预览"),
                ("validate_deck", "校验编辑版本"),
            ], 1)
        ]
        self._publish_plan({"intent": "revise", "title": deck["title"], "steps": steps,
                            "slide_count": len(deck["slides"]), "summary": "保存手动编辑版本"}, "editor")
        while self.pending:
            self.runtime.check_cancelled()
            outcome = await self._run_step(self.pending.pop(0))
            if outcome["status"] != "done":
                raise TaskFailed(outcome.get("error") or "编辑版本生成失败", code="edit_failed")

    def _publish_plan(self, plan, source):
        self.plan = plan
        public = public_steps(plan.get("steps") or [])
        self.task["plan"] = {
            "intent": plan.get("intent"),
            "title": plan.get("title"),
            "topic": plan.get("topic"),
            "audience": plan.get("audience") or "",
            "skill_id": plan.get("skill_id") or self.skill.id,
            "slide_count": int(plan.get("slide_count") or DEFAULT_SLIDE_COUNT),
            "language": plan.get("language") or "zh-CN",
            "summary": plan.get("summary") or "",
            "revision_instruction": plan.get("revision_instruction") or "",
            "steps": public,
            "source": plan.get("source") or source,
        }
        self.task["title"] = str(plan.get("title") or self.task.get("title") or "")
        self.state["intent"] = str(plan.get("intent") or "create")
        self.state["skill_id"] = self.skill.id
        self.state["title"] = str(plan.get("title") or self.state.get("title") or "")
        self.state["revision_instruction"] = str(plan.get("revision_instruction") or "")
        self.state["slide_count"] = int(plan.get("slide_count") or self.state.get("slide_count") or DEFAULT_SLIDE_COUNT)
        self.pending = list(plan.get("steps") or [])
        self.trace.record(
            "plan.created",
            intent=self.state["intent"],
            skill_id=self.skill.id,
            slide_count=self.state["slide_count"],
            steps=[s.get("id") for s in public],
            source=self.task["plan"].get("source"),
        )
        self._emit(
            "plan.created",
            {
                "intent": self.state["intent"],
                "title": str(plan.get("title") or ""),
                "topic": str(plan.get("topic") or ""),
                "summary": str(plan.get("summary") or ""),
                "skill_id": self.skill.id,
                "slide_count": self.state["slide_count"],
                "steps": public,
            },
        )
        self._save_state()

    # ------------------------------------------------------------------ step loop
    async def _run_plan(self) -> None:
        while self.pending:
            self.runtime.check_cancelled()
            step = self.pending.pop(0)
            outcome = await self._run_step(step, repair=False)
            if outcome["status"] in ("done", "skipped"):
                continue
            # failed after retries -> replan the remaining work
            await self._handle_step_failure(step, str(outcome.get("error") or "未知错误"))

    async def _handle_step_failure(self, step: dict[str, Any], error: str) -> None:
        replans_used = int(self.task.get("replans") or 0)
        if replans_used >= self.max_replans:
            raise TaskFailed(
                f"任务失败：「{step.get('title') or step.get('tool')}」多次失败，且重规划次数已用尽（{error}）",
                code="replan_exhausted",
            )
        replans_used += 1
        self.task["replans"] = replans_used
        enable_review = bool(getattr(self.settings, "enable_review", True))
        completed = [
            f"{r.get('id')} {r.get('title')}"
            for r in (self.task.get("steps") or [])
            if r.get("status") == "done"
        ]
        artifacts = [{"file": a.get("filename"), "kind": a.get("kind")} for a in (self.state.get("artifacts") or [])]
        has_deck = bool(self.state.get("deck") or self.state.get("pptx_path"))
        has_outline = bool(self.state.get("outline"))
        messages = replan_messages(
            self.instruction,
            plan=self.task.get("plan") or {},
            failed_step=step,
            error=error,
            completed=completed,
            remaining=public_steps(self.pending),
            artifacts=artifacts,
            files=self.state["files"],
        )
        self.trace.record("replan.start", failed_step_id=step.get("id"), failed_tool=step.get("tool"), error=error, replans=replans_used)
        new_plan: dict[str, Any] | None = None
        source = "llm"
        try:
            raw, _result = await self.llm.chat_json(messages, temperature=0.2, max_tokens=2048, purpose="replan")
            new_plan = normalize_replan(
                raw,
                instruction=self.instruction,
                files=self.state["files"],
                enable_review=enable_review,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            self.runtime.check_cancelled()
            self.trace.record("replan.failed", error=str(exc))
        if not isinstance(new_plan, dict):
            new_plan = fallback_replan(
                instruction=self.instruction,
                failed_step=step,
                files=self.state["files"],
                has_deck=has_deck,
                has_outline=has_outline,
                default_skill=self.skill.id,
                enable_review=enable_review,
            )
            source = "fallback"
        action = str(new_plan.get("action") or "replace")
        reason = str(new_plan.get("reason") or "步骤失败，自动调整剩余计划")
        if action == "abort":
            raise TaskFailed(f"任务失败：{reason}", code="replan_abort")
        new_steps = list(new_plan.get("steps") or [])
        if not new_steps:
            raise TaskFailed("任务失败：重规划没有得到可执行的步骤", code="replan_empty")
        if replans_used > 1:
            # second replan: avoid reusing the "r1..rN" ids of the first replan
            for i, item in enumerate(new_steps, 1):
                item["id"] = f"r{replans_used}_{i}"
        self.pending = new_steps
        self.trace.record(
            "plan.replanned",
            round=None,
            failed_step_id=step.get("id"),
            reason=reason,
            steps=[s.get("id") for s in new_steps],
            source=source,
        )
        self._emit(
            "plan.replanned",
            {
                "reason": reason,
                "failed_step_id": step.get("id"),
                "round": None,
                "steps": public_steps(new_steps),
            },
        )
        self._save_state()

    # ------------------------------------------------------------------ one step
    async def _run_step(self, step: dict[str, Any], *, repair: bool = False) -> dict[str, Any]:
        tool = str(step.get("tool") or "")
        title = str(step.get("title") or tool)
        args = dict(step.get("args") or {})
        purpose = str(step.get("purpose") or "")
        record: dict[str, Any] = {
            "id": step.get("id"),
            "title": title,
            "tool": tool,
            "args": args,
            "purpose": purpose,
            "status": "running",
            "summary": "",
            "duration_ms": 0,
            "attempts": 0,
            "repair": bool(repair),
            "error": None,
            "artifacts": [],
        }
        self.task.setdefault("steps", []).append(record)
        started = time.perf_counter()
        max_attempts = 1 + self.max_step_retries
        retry_delay = float(getattr(self.settings, "step_retry_delay_seconds", DEFAULT_STEP_RETRY_DELAY_SECONDS) or 0.0)
        attempt = 0
        while True:
            attempt += 1
            self.runtime.check_cancelled()
            record["attempts"] = attempt
            record["status"] = "running"
            self._emit(
                "step.started",
                {
                    "step_id": step.get("id"),
                    "title": title,
                    "tool": tool,
                    "purpose": purpose,
                    "args": args,
                    "repair": bool(repair),
                    "attempt": attempt,
                },
            )
            ids_before = {a.get("id") for a in (self.state.get("artifacts") or [])}
            try:
                result = await execute_tool(tool, args, self.ctx)
            except TaskCancelled:
                record["status"] = "cancelled"
                record["duration_ms"] = int((time.perf_counter() - started) * 1000)
                record["error"] = "任务已取消"
                self.task["artifacts"] = self._task_artifacts()
                self.store.save_task(self.task)
                raise
            except ToolDenied as exc:
                err = str(getattr(exc, "message", "") or exc)
                duration_ms = int((time.perf_counter() - started) * 1000)
                record["status"] = "skipped"
                record["summary"] = err
                record["error"] = None
                record["duration_ms"] = duration_ms
                record["artifacts"] = self._step_artifacts(ids_before)
                self.task["artifacts"] = self._task_artifacts()
                self.trace.record("tool", step_id=step.get("id"), tool=tool, ok=False, skipped=True, duration_ms=duration_ms, attempts=attempt, repair=bool(repair))
                self._emit(
                    "step.finished",
                    {
                        "step_id": step.get("id"),
                        "title": title,
                        "tool": tool,
                        "status": "skipped",
                        "summary": err,
                        "duration_ms": duration_ms,
                        "attempts": attempt,
                        "repair": bool(repair),
                        "artifacts": record["artifacts"],
                    },
                )
                self._save_state()
                return {"status": "skipped", "error": None}
            except ToolError as exc:
                err = str(exc)
                retryable = bool(getattr(exc, "retryable", False))
                if retryable and attempt < max_attempts:
                    delay = retry_delay * attempt  # 1s, 2s, ...
                    delay_ms = int(delay * 1000)
                    self.trace.record("step.retry", step_id=step.get("id"), tool=tool, attempt=attempt + 1, error=err, delay_ms=delay_ms)
                    self._emit(
                        "step.retry",
                        {
                            "step_id": step.get("id"),
                            "tool": tool,
                            "attempt": attempt + 1,
                            "error": err,
                            "delay_ms": delay_ms,
                        },
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                return self._fail_step(record, step, title, tool, err, attempt, repair, started, ids_before)
            except Exception as exc:
                err = f"工具 {tool} 内部错误：{exc}"
                return self._fail_step(record, step, title, tool, err, attempt, repair, started, ids_before, internal=True)

            # ---- success ----
            duration_ms = int((time.perf_counter() - started) * 1000)
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            warnings = [str(w) for w in (result.get("warnings") or []) if str(w).strip()]
            record["status"] = "done"
            record["summary"] = str(result.get("summary") or "")
            record["duration_ms"] = duration_ms
            record["error"] = None
            record["artifacts"] = self._step_artifacts(ids_before)
            self.task["artifacts"] = self._task_artifacts()
            payload: dict[str, Any] = {
                "step_id": step.get("id"),
                "title": title,
                "tool": tool,
                "status": "done",
                "summary": record["summary"],
                "duration_ms": duration_ms,
                "attempts": attempt,
                "repair": bool(repair),
                "artifacts": record["artifacts"],
            }
            slim = self._slim_result(tool, data)
            if slim:
                payload["result"] = slim
            if warnings:
                payload["warnings"] = warnings
            self.trace.record("tool", step_id=step.get("id"), tool=tool, ok=True, duration_ms=duration_ms, attempts=attempt, repair=bool(repair), artifacts=[a.get("id") for a in record["artifacts"]])
            self._emit("step.finished", payload)
            self._save_state()
            return {"status": "done", "error": None}

    def _fail_step(
        self,
        record: dict[str, Any],
        step: dict[str, Any],
        title: str,
        tool: str,
        error: str,
        attempt: int,
        repair: bool,
        started: float,
        ids_before: set[str],
        *,
        internal: bool = False,
    ) -> dict[str, Any]:
        duration_ms = int((time.perf_counter() - started) * 1000)
        record["status"] = "failed"
        record["summary"] = error
        record["duration_ms"] = duration_ms
        record["error"] = error
        record["artifacts"] = self._step_artifacts(ids_before)
        self.task["artifacts"] = self._task_artifacts()
        self.trace.record("tool", step_id=step.get("id"), tool=tool, ok=False, duration_ms=duration_ms, attempts=attempt, error=error, repair=bool(repair), internal=internal)
        self._emit(
            "step.finished",
            {
                "step_id": step.get("id"),
                "title": title,
                "tool": tool,
                "status": "failed",
                "summary": error,
                "duration_ms": duration_ms,
                "attempts": attempt,
                "repair": bool(repair),
                "error": error,
                "artifacts": record["artifacts"],
            },
        )
        self._save_state()
        return {"status": "failed", "error": error}

    @staticmethod
    def _slim_result(tool: str, data: dict[str, Any]) -> dict[str, Any]:
        """A compact, frontend-friendly summary of a tool result (event ``result``)."""
        if not data:
            return {}
        try:
            if tool == "analyze_data":
                tables = data.get("tables")
                return {
                    "file": data.get("file"),
                    "rows": data.get("rows"),
                    "sheets": data.get("sheets"),
                    "tables": list(tables.keys()) if isinstance(tables, dict) else tables,
                    "charts": len(data.get("charts") or []),
                    "highlights": len(data.get("highlights") or []),
                }
            if tool == "read_file":
                return {
                    "path": data.get("path"),
                    "size": data.get("size"),
                    "chars": data.get("chars"),
                    "truncated": data.get("truncated"),
                }
            if tool == "list_files":
                return {"inputs": len(data.get("inputs") or []), "outputs": len(data.get("outputs") or [])}
            if tool == "generate_outline":
                return {"title": data.get("title"), "slide_count": data.get("slide_count")}
            if tool in ("draft_slides", "revise_deck"):
                return {"title": data.get("title"), "slide_count": data.get("slide_count"), "mode": data.get("mode")}
            if tool == "review_deck":
                return {"verdict": data.get("verdict"), "score": data.get("score"), "issues": len(data.get("issues") or [])}
            if tool == "validate_deck":
                return {"ok": data.get("ok"), "errors": data.get("errors"), "warnings": data.get("warnings")}
            if tool in ("render_pptx", "render_preview", "write_file", "delete_file"):
                return dict(data)
        except Exception:  # pragma: no cover - defensive only
            return {}
        return {}

    # ------------------------------------------------------------------ repair
    async def _repair_loop(self) -> None:
        max_rounds = self.max_repair_rounds
        pending_review = review_findings(self.state.get("review"))
        round_no = 0
        while round_no < max_rounds:
            self.runtime.check_cancelled()
            val_errors = validation_errors(self.state.get("validation"))
            review_now = pending_review if round_no == 0 else []
            if not val_errors and not review_now:
                break
            round_no += 1
            before = len(review_now) + len(val_errors)
            instruction = build_repair_instruction(validation_issues=val_errors, review_issues=review_now) or "修复幻灯片中存在的问题"
            steps = self._repair_steps(round_no, instruction)
            self.task["repair_rounds"] = round_no
            self.trace.record("repair.start", round=round_no, issues_before=before, review_issues=len(review_now), validation_errors=len(val_errors))
            self._emit(
                "plan.replanned",
                {
                    "reason": f"校验/审校发现问题，开始自动修复（第 {round_no} 轮）",
                    "failed_step_id": None,
                    "round": round_no,
                    "steps": public_steps(steps),
                },
            )
            failed_round = False
            for step in steps:
                self.runtime.check_cancelled()
                outcome = await self._run_step(step, repair=True)
                if outcome["status"] == "failed":
                    failed_round = True
                    break
            after = len(validation_errors(self.state.get("validation")))
            self.repairs.append({"round": round_no, "issues_before": before, "issues_after": after})
            self.trace.record("repair.finish", round=round_no, issues_before=before, issues_after=after, failed=failed_round)
            pending_review = []
            if failed_round:
                break
        self._save_state()

    @staticmethod
    def _repair_steps(round_no: int, instruction: str) -> list[dict[str, Any]]:
        return [
            {
                "id": f"rp{round_no}_1",
                "title": "按审校与校验意见修订幻灯片",
                "tool": "revise_deck",
                "args": {"instruction": instruction, "mode": "repair"},
                "purpose": "根据审校/校验发现的问题自动修复内容",
            },
            {
                "id": f"rp{round_no}_2",
                "title": "重新渲染 PPTX 成品",
                "tool": "render_pptx",
                "args": {},
                "purpose": "生成修复后的 PPTX 成品",
            },
            {
                "id": f"rp{round_no}_3",
                "title": "重新生成网页预览",
                "tool": "render_preview",
                "args": {},
                "purpose": "刷新修复后的网页预览",
            },
            {
                "id": f"rp{round_no}_4",
                "title": "复检修复结果",
                "tool": "validate_deck",
                "args": {},
                "purpose": "校验修复后的成品",
            },
        ]

    def _ensure_deliverable(self) -> None:
        """The task only counts as completed when a PPTX deliverable exists."""
        rel = self.state.get("pptx_path")
        if not rel:
            for a in self.state.get("artifacts") or []:
                if a.get("kind") == "pptx" and a.get("task_id") == self.tid:
                    rel = a.get("path")
                    break
        if not rel or not (self.session_dir / str(rel)).is_file():
            raise TaskFailed("任务失败：未生成 PPT 成品", code="no_deliverable")

    # ------------------------------------------------------------------ finalize
    def _duration_ms(self, finished_at: str) -> int:
        started = self.task.get("started_at")
        if not started:
            return 0
        try:
            t0 = datetime.fromisoformat(str(started))
            t1 = datetime.fromisoformat(str(finished_at))
            return max(0, int((t1 - t0).total_seconds() * 1000))
        except Exception:  # pragma: no cover
            return 0

    def _session_payload(self) -> dict[str, Any]:
        return {
            "session_id": self.session["id"],
            "title": self.session.get("title"),
            "deck_title": self.session.get("deck_title"),
            "version": int(self.session.get("version") or 0),
            "artifact_count": len(self.session.get("artifacts") or []),
            "latest_task_id": self.session.get("latest_task_id"),
        }

    def _apply_validation_review(self) -> None:
        validation = self.state.get("validation") if isinstance(self.state.get("validation"), dict) else None
        if validation is not None:
            self.task["validation"] = {
                "ok": bool(validation.get("ok")),
                "issues": list(validation.get("issues") or []),
                "repairs": list(self.repairs),
            }
        else:
            self.task["validation"] = None
        review = self.state.get("review") if isinstance(self.state.get("review"), dict) else None
        if review is not None:
            self.task["review"] = {
                "verdict": review.get("verdict") or "pass",
                "score": int(review.get("score") or 0),
                "issues": list(review.get("issues") or []),
            }
        else:
            self.task["review"] = None

    def _fallback_summary(self, deck_title: str, slide_count: int, files: list[str], payload: dict[str, Any]) -> str:
        file_text = "、".join(files[:4]) if files else "成品已生成"
        extra = ""
        if payload.get("repair_rounds"):
            extra += f"自动修复 {payload['repair_rounds']} 轮；"
        if payload.get("replans"):
            extra += f"计划调整 {payload['replans']} 次；"
        return (
            f"《{deck_title}》已完成（{slide_count} 页 · {self.skill.name} 风格），成品：{file_text}。"
            f"{extra}共调用大模型 {payload.get('llm_calls', 0)} 次。如需调整标题、页数或任意页面，继续发送修改指令即可。"
        )

    async def _finalize_completed(self) -> None:
        now = now_iso()
        deck = self.state.get("deck") if isinstance(self.state.get("deck"), dict) else None
        deck_title = str(
            (deck or {}).get("title") or self.state.get("title") or self.task.get("title") or "未命名演示"
        )
        raw_slides = (deck or {}).get("slides")
        slide_count = len(raw_slides) if isinstance(raw_slides, list) and raw_slides else int(self.state.get("slide_count") or 0)
        steps = list(self.task.get("steps") or [])
        payload = {
            "status": "completed",
            "deck_title": deck_title,
            "title": str(self.task.get("title") or deck_title),
            "slides": slide_count,
            "skill_name": self.skill.name or self.skill.id,
            "files": [str(a.get("filename") or "") for a in (self.state.get("artifacts") or []) if a.get("task_id") == self.tid and a.get("kind") in ("pptx", "preview", "outline", "notes", "file")],
            "replans": int(self.task.get("replans") or 0),
            "repair_rounds": len(self.repairs),
            "llm_calls": int((self.state.get("llm_usage") or {}).get("calls") or 0),
            "steps_total": len(steps),
            "steps_done": sum(1 for s in steps if s.get("status") == "done"),
            "error": "",
        }
        summary = ""
        if self.task["plan"].get("source") == "editor":
            summary = f"已保存 {slide_count} 页编辑稿，并更新预览、讲稿和 PPTX。"
        else:
            try:
                text, _result = await self.llm.chat_text(
                    summary_messages(payload), temperature=0.5, max_tokens=512, purpose="summary"
                )
                summary = " ".join(str(text or "").split())
            except TaskCancelled:
                raise
            except Exception as exc:
                self.trace.record("summary.failed", error=str(exc))
        if not summary:
            summary = self._fallback_summary(deck_title, slide_count, payload["files"], payload)

        self._apply_validation_review()
        validation = self.task.get("validation") or {"ok": True, "issues": [], "repairs": list(self.repairs)}
        review = self.task.get("review")
        new_version = max(self.revision + 1, int(self.state.get("version") or self.version))
        artifacts = self._task_artifacts()
        task = self.task
        task["status"] = "completed"
        task["title"] = deck_title
        task["summary"] = summary
        task["error"] = None
        task["error_code"] = None
        task["finished_at"] = now
        task["duration_ms"] = self._duration_ms(now)
        task["confirm"] = None
        task["artifacts"] = artifacts
        task["validation"] = validation
        task["review"] = review
        task["slide_count"] = slide_count
        task["repair_rounds"] = len(self.repairs)
        task["replans"] = int(task.get("replans") or 0)
        task["mode"] = task.get("mode") or getattr(self.settings, "mode", "live")

        self.session["version"] = new_version
        self.session["deck_title"] = deck_title
        self.session["artifacts"] = copy.deepcopy(self.state.get("artifacts") or [])
        self.session["latest_task_id"] = self.tid
        self.session["updated_at"] = now
        self.session["messages"] = list(self.session.get("messages") or []) + [
            {"role": "assistant", "content": summary, "at": now, "task_id": self.tid}
        ]
        self.store.sync_task_summary(self.session, task)
        self.store.save_session(self.session)
        self.store.save_task(task)
        self._save_state()
        self.trace.record(
            "run.completed",
            summary=summary,
            slide_count=slide_count,
            version=new_version,
            artifacts=[a.get("id") for a in artifacts],
            repairs=len(self.repairs),
            replans=int(task.get("replans") or 0),
        )
        self._emit("session.updated", self._session_payload())
        self._emit(
            "task.completed",
            {
                "status": "completed",
                "summary": summary,
                "artifacts": artifacts,
                "validation": validation,
                "review": review,
                "repairs": len(self.repairs),
                "repair_rounds": len(self.repairs),
                "replans": int(task.get("replans") or 0),
                "slide_count": slide_count,
                "duration_ms": int(task.get("duration_ms") or 0),
            },
        )

    async def _finalize_failed(self, error: str, *, code: str = "task_failed") -> None:
        now = now_iso()
        task = self.task
        artifacts = self._task_artifacts()
        task["status"] = "failed"
        task["error"] = error
        task["error_code"] = code
        task["finished_at"] = now
        task["duration_ms"] = self._duration_ms(now)
        task["confirm"] = None
        task["artifacts"] = artifacts
        task["repair_rounds"] = len(self.repairs)
        task["replans"] = int(task.get("replans") or 0)
        self._apply_validation_review()
        self.session["updated_at"] = now
        self.session["latest_task_id"] = self.tid
        self.session["artifacts"] = copy.deepcopy(self.state.get("artifacts") or [])
        self.store.sync_task_summary(self.session, task)
        self.store.save_session(self.session)
        self.store.save_task(task)
        self._save_state()
        self.trace.record("run.failed", error=error, error_code=code)
        self._emit("session.updated", self._session_payload())
        self._emit(
            "task.failed",
            {
                "status": "failed",
                "error": error,
                "error_code": code,
                "artifacts": artifacts,
                "replans": int(task.get("replans") or 0),
                "duration_ms": int(task.get("duration_ms") or 0),
            },
        )

    async def _finalize_cancelled(self) -> None:
        now = now_iso()
        task = self.task
        artifacts = self._task_artifacts()
        task["status"] = "cancelled"
        task["error"] = None
        task["error_code"] = None
        task["finished_at"] = now
        task["duration_ms"] = self._duration_ms(now)
        task["confirm"] = None
        task["artifacts"] = artifacts
        task["repair_rounds"] = len(self.repairs)
        task["replans"] = int(task.get("replans") or 0)
        self._apply_validation_review()
        self.session["updated_at"] = now
        self.session["latest_task_id"] = self.tid
        self.session["artifacts"] = copy.deepcopy(self.state.get("artifacts") or [])
        self.store.sync_task_summary(self.session, task)
        self.store.save_session(self.session)
        self.store.save_task(task)
        self._save_state()
        self.trace.record("run.cancelled")
        self._emit("session.updated", self._session_payload())
        self._emit(
            "task.cancelled",
            {
                "status": "cancelled",
                "artifacts": artifacts,
                "replans": int(task.get("replans") or 0),
                "duration_ms": int(task.get("duration_ms") or 0),
            },
        )

    def _finish_trace(self) -> None:
        if self.trace is None:
            return
        try:
            self.trace.record(
                "run.finish",
                status=self.task.get("status"),
                duration_ms=int(self.task.get("duration_ms") or 0),
                replans=int(self.task.get("replans") or 0),
                repair_rounds=int(self.task.get("repair_rounds") or 0),
            )
        finally:
            self.trace.close()


__all__ = ["TaskExecutor", "DEFAULT_STEP_RETRY_DELAY_SECONDS"]
