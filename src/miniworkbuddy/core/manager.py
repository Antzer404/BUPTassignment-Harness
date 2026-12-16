"""TaskManager：会话/任务/文件/产物相关的服务层编排。

职责边界（与 ``docs/contracts/api.md``、``docs/contracts/events.md`` 对齐）：

* 管理会话（创建、上传文件、样例复制）与任务生命周期（创建、确认、取消、启动恢复、关闭）；
* 在创建任务时追加 user 消息、更新会话摘要，并**由 manager 自己发出** ``task.created`` 事件；
* 任务执行本身交给 :class:`~miniworkbuddy.core.executor.TaskExecutor`；executor 负责
  ``plan.*`` / ``step.*`` / ``confirm.*`` / ``artifact.created`` / ``session.updated`` 以及
  恰好一条终态事件（``task.completed`` / ``task.failed`` / ``task.cancelled``）；
* ``bus.close(tid)`` 在任务 runner 返回后由 manager 调用。

本模块中的落盘操作全部是同步的（与 ``SessionStore`` 一致）；``create_task`` 内**不出现
``await``**，因此「检查同会话活跃任务 → 登记 ``_active`` → 发 ``task.created`` → 调度
runner」在事件循环视角下是原子的，不会出现两个并发请求同时通过冲突检查的情况。
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Settings
from ..schema import DEFAULT_SKILL_ID
from ..skills.loader import Skill, SkillRegistry
from .clock import new_id, now_iso
from .editor import edit_deck
from .errors import BadRequest, Conflict, NotFound, TooLarge
from .events import TERMINAL_EVENTS, EventBus
from .executor import TaskExecutor
from .runtime import TaskRuntime
from .sandbox import SandboxError, sanitize_upload_name
from .store import SessionStore

logger = logging.getLogger(__name__)

#: 任务终态（与 events.md 的终态事件一一对应）
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "failed", "cancelled"})

MAX_INSTRUCTION_LENGTH = 2000
MAX_UPLOAD_FILES = 8
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
ALLOWED_UPLOAD_EXTS: frozenset[str] = frozenset({".csv", ".xlsx", ".xls", ".json", ".md", ".txt"})


# --------------------------------------------------------------------------- helpers
def _kind_from_name(name: str) -> str:
    """``session["files"][].kind``：扩展名小写（csv/xlsx/xls/json/md/txt）。"""
    suffix = Path(str(name or "")).suffix.lower().lstrip(".")
    return suffix or "file"


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _duration_ms(started_at: Any, finished_at: Any = None) -> int:
    """根据 started_at/finished_at 计算耗时（毫秒）；缺失时返回 0。"""
    start = _parse_iso(started_at)
    if start is None:
        return 0
    end = _parse_iso(finished_at) or datetime.now().astimezone()
    try:
        delta = (end - start).total_seconds() * 1000.0
    except TypeError:
        return 0
    return max(0, int(round(delta)))


def _upsert_file_entry(session: dict[str, Any], entry: dict[str, Any]) -> None:
    """同名（或同路径）覆盖，否则追加（保持首次出现顺序）。"""
    files = session.setdefault("files", [])
    for index, existing in enumerate(files):
        if isinstance(existing, dict) and (
            existing.get("name") == entry["name"] or existing.get("path") == entry["path"]
        ):
            files[index] = entry
            return
    files.append(entry)


def _upsert_item(items: list[dict[str, Any]], entry: dict[str, Any]) -> None:
    for index, existing in enumerate(items):
        if existing.get("name") == entry["name"]:
            items[index] = entry
            return
    items.append(entry)


def _session_updated_payload(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": session["id"],
        "title": session.get("title"),
        "deck_title": session.get("deck_title"),
        "version": int(session.get("version") or 0),
        "artifact_count": len(session.get("artifacts") or []),
        "latest_task_id": session.get("latest_task_id"),
    }


class TaskManager:
    """会话与任务的编排器；一个进程内单例（挂在 ``app.state.manager``）。"""

    def __init__(
        self,
        settings: Settings,
        *,
        store: SessionStore | None = None,
        bus: EventBus | None = None,
        llm: Any = None,
        skills: SkillRegistry | None = None,
        mode: str = "live",
    ) -> None:
        self.settings = settings
        self.mode = str(mode or "live")
        self.store = store if store is not None else SessionStore(settings)
        self.bus = bus if bus is not None else EventBus()
        self.skills = skills if skills is not None else SkillRegistry(settings.skills_dir, Path(settings.runs_dir) / "user-skills")
        self.llm = llm if llm is not None else self._make_llm()
        self.executor = TaskExecutor(
            settings=settings,
            store=self.store,
            bus=self.bus,
            llm=self.llm,
            skills=self.skills,
        )
        self.samples: list[dict[str, Any]] = self._load_samples()
        # tid -> {"runtime": TaskRuntime, "runner": asyncio.Task | None, "session_id": str}
        self._active: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ 构造辅助
    def _make_llm(self) -> Any:
        if self.mode == "fake":
            from ..llm.fake import FakeLLM

            return FakeLLM()
        from ..llm.client import LLMClient

        return LLMClient(self.settings)

    def _load_samples(self) -> list[dict[str, Any]]:
        manifest = Path(self.settings.samples_dir) / "manifest.json"
        if not manifest.is_file():
            logger.info("未找到样例清单（%s），/api/samples 将返回空列表", manifest)
            return []
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("样例清单解析失败（%s）：%s", manifest, exc)
            return []
        items: Any = raw.get("samples") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            logger.warning("样例清单格式不正确（缺少 samples 数组）：%s", manifest)
            return []
        samples: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            sample_id = str(item.get("id") or "").strip()
            file_name = str(item.get("file") or "").strip()
            if not sample_id or not file_name:
                continue
            entry = dict(item)
            entry["id"] = sample_id
            entry["file"] = file_name
            entry["file_path"] = str((Path(self.settings.samples_dir) / file_name).resolve())
            samples.append(entry)
        return samples

    # ------------------------------------------------------------------ 只读接口
    @property
    def default_skill_id(self) -> str:
        try:
            skill = self.skills.default()
            if skill is not None and getattr(skill, "id", None):
                return str(skill.id)
        except Exception:  # noqa: BLE001 - 技能加载异常时退回内置默认值
            logger.warning("获取默认技能失败，退回内置默认技能 %s", DEFAULT_SKILL_ID, exc_info=True)
        return DEFAULT_SKILL_ID

    def get_samples(self) -> list[dict[str, Any]]:
        """样例清单（去掉内部字段 file_path，字段与 api.md 一致）。"""
        return [{key: value for key, value in sample.items() if key != "file_path"} for sample in self.samples]

    def get_skills(self) -> list[dict[str, Any]]:
        return [skill.public() for skill in self.skills.list()]

    def list_sessions(self) -> list[dict[str, Any]]:
        summaries = []
        for session in self.store.list_sessions():
            summary = self.store.session_summary(session)
            mode = session.get("last_mode")
            if not mode and session.get("latest_task_id"):
                # Legacy 1.0 sessions stored the mode on the task only.
                last = self.store.read_task(session["id"], session["latest_task_id"])
                mode = (last or {}).get("mode")
            summaries.append({**summary, "last_mode": mode})
        return summaries

    def move_session(self, sid: str, folder: str) -> None:
        if not re.fullmatch(r"ses_[a-f0-9]{12}", sid):
            raise NotFound("会话不存在")
        session = self.store.get_session(sid)
        path = self.store.session_dir(sid)
        if not session or session["id"] != sid or path.resolve().parent != self.store.sessions_dir.resolve():
            raise NotFound("会话不存在")
        if self._has_active_for_session(sid):
            raise Conflict("请先结束当前任务")
        if folder == "purge":
            if session.get("folder") != "trash":
                raise Conflict("请先移入回收站")
            shutil.rmtree(path)
            return
        if folder not in ("active", "archived", "trash"):
            raise BadRequest("未知会话分类")
        session["folder"] = folder
        self.store.save_session(session)

    def get_session_detail(self, sid: str) -> dict[str, Any] | None:
        return self.store.get_session(sid)

    def get_task(self, tid: str) -> dict[str, Any] | None:
        """返回 store 中的最新 task（executor 每次落盘 task.json，因此轮询总是最新）。"""
        found = self.store.find_task(tid)
        if found is None:
            return None
        return found[1]

    # ------------------------------------------------------------------ 会话/文件
    async def create_session(self, title: str | None = None) -> dict[str, Any]:
        if title is not None and not isinstance(title, str):
            raise BadRequest("标题必须是文本")
        return self.store.new_session(title)

    async def add_files(self, sid: str, uploads: list[tuple[str, bytes]]) -> list[dict[str, Any]]:
        """校验并保存上传文件到 ``inputs/``；返回本次新增/更新的 files 条目。"""
        session = self.store.get_session(sid)
        if session is None:
            raise NotFound("会话不存在")

        if session.get("folder") == "trash":
            raise Conflict("请先恢复会话")
        if self._has_active_for_session(sid):
            raise Conflict("任务运行中，请稍后上传")
        items = list(uploads or [])
        if not items:
            raise BadRequest("未收到上传文件")
        if len(items) > MAX_UPLOAD_FILES:
            raise BadRequest(f"一次最多上传 {MAX_UPLOAD_FILES} 个文件")

        # 先整体校验，再统一落盘，避免第 N 个文件非法时留下半套文件。
        prepared: list[tuple[str, bytes]] = []
        for raw_name, raw_data in items:
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise BadRequest("上传文件缺少文件名")
            if isinstance(raw_data, (bytes, bytearray, memoryview)):
                data = bytes(raw_data)
            else:
                raise BadRequest(f"上传文件内容不合法：{raw_name}")
            try:
                name = sanitize_upload_name(raw_name)
            except SandboxError as exc:
                raise BadRequest(f"文件名不合法：{raw_name}") from exc
            ext = Path(name).suffix.lower()
            if ext not in ALLOWED_UPLOAD_EXTS:
                raise BadRequest(f"不支持的文件类型：{name}（仅允许 .csv .xlsx .xls .json .md .txt）")
            if len(data) > MAX_UPLOAD_BYTES:
                raise TooLarge(f"文件过大：{name}（单个文件最大 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB）")
            prepared.append((name, data))

        now = now_iso()
        uploaded: list[dict[str, Any]] = []
        for name, data in prepared:
            entry = self._write_input(session, name, data, uploaded_at=now)
            _upsert_item(uploaded, entry)
        session["updated_at"] = now
        self.store.save_session(session)
        return uploaded

    def _write_input(
        self,
        session: dict[str, Any],
        name: str,
        data: bytes,
        *,
        uploaded_at: str | None = None,
    ) -> dict[str, Any]:
        inputs_dir = self.store.inputs_dir(session["id"])
        inputs_dir.mkdir(parents=True, exist_ok=True)
        (inputs_dir / name).write_bytes(data)
        entry = {
            "name": name,
            "path": f"inputs/{name}",
            "size": len(data),
            "kind": _kind_from_name(name),
            "uploaded_at": uploaded_at or now_iso(),
        }
        _upsert_file_entry(session, entry)
        return entry

    # ------------------------------------------------------------------ 创建任务
    def _has_active_for_session(self, sid: str) -> bool:
        """同一会话是否已有任务在执行（已落盘进入终态、正在收尾的 runner 不算）。"""
        for tid, entry in self._active.items():
            if entry.get("session_id") != sid:
                continue
            found = self.store.find_task(tid)
            if found is not None and found[1].get("status") in TERMINAL_STATUSES:
                continue
            return True
        return False

    def _resolve_samples(self, sample_ids: Any) -> list[tuple[dict[str, Any], str, bytes]]:
        """校验 sample_ids 并读取样例文件内容（在创建会话/任务之前完成，失败不留脏数据）。"""
        if sample_ids is None:
            return []
        if not isinstance(sample_ids, (list, tuple)):
            raise BadRequest("sample_ids 必须是字符串数组")
        if not sample_ids:
            return []
        lookup = {str(sample.get("id")): sample for sample in self.samples}
        seen: set[str] = set()
        resolved: list[tuple[dict[str, Any], str, bytes]] = []
        for raw in sample_ids:
            if not isinstance(raw, str) or not raw.strip():
                raise BadRequest("sample_ids 必须是字符串数组")
            key = raw.strip()
            if key in seen:
                continue
            seen.add(key)
            sample = lookup.get(key)
            if sample is None:
                raise BadRequest(f"未知样例：{key}")
            source = Path(sample["file_path"])
            if not source.is_file():
                raise BadRequest(f"样例文件缺失：{sample.get('file') or key}")
            file_name = Path(str(sample.get("file") or source.name)).name
            if not file_name:
                raise BadRequest(f"样例文件不合法：{key}")
            try:
                data = source.read_bytes()
            except OSError as exc:
                raise BadRequest(f"样例文件无法读取：{file_name}（{exc}）") from exc
            resolved.append((sample, file_name, data))
        return resolved

    def _pick_skill(self, skill_id: Any, samples: list[tuple[dict[str, Any], str, bytes]]) -> str:
        if skill_id is not None and not isinstance(skill_id, str):
            raise BadRequest("skill_id 不合法")
        if isinstance(skill_id, str) and skill_id.strip():
            candidate = skill_id.strip()
            if not self.skills.has(candidate):
                raise BadRequest(f"未知技能：{candidate}")
            return candidate
        for sample, _name, _data in samples:
            suggested = sample.get("suggested_skill")
            if isinstance(suggested, str) and suggested.strip() and self.skills.has(suggested.strip()):
                return suggested.strip()
        return self.default_skill_id

    async def create_task(
        self,
        *,
        instruction: str,
        session_id: str | None = None,
        skill_id: str | None = None,
        sample_ids: list[str] | None = None,
        edit: dict | None = None,
    ) -> dict[str, Any]:
        """创建任务并异步启动执行。

        关键约束：本函数从「检查同会话活跃任务」到「登记 ``_active`` 并 ``create_task``」之间
        **没有任何 await**，因此并发请求不可能同时通过冲突检查。
        """
        if not isinstance(instruction, str):
            raise BadRequest("指令不能为空")
        text = instruction.strip()
        if not text:
            raise BadRequest("指令不能为空")
        if len(text) > MAX_INSTRUCTION_LENGTH:
            raise BadRequest(f"指令过长（最多 {MAX_INSTRUCTION_LENGTH} 字）")

        session: dict[str, Any] | None = None
        if session_id is not None:
            if not isinstance(session_id, str) or not session_id.strip():
                raise BadRequest("session_id 不合法")
            session = self.store.get_session(session_id.strip())
            if session is None:
                raise NotFound("会话不存在")
            if session.get("folder") == "trash":
                raise Conflict("请先恢复会话")
            if self._has_active_for_session(session["id"]):
                raise Conflict("该会话已有任务在执行")

        edited = edit_deck(self.store, session, edit) if edit is not None else None
        chosen_samples = self._resolve_samples(sample_ids)
        chosen_skill = self._pick_skill(skill_id, chosen_samples)
        skill = self.skills.get(chosen_skill)
        if skill is None:
            # 理论上不可达（默认技能有内置兜底）；兜底为默认技能，避免任务创建后崩在 executor。
            logger.warning("技能 %s 无法加载，退回默认技能", chosen_skill)
            chosen_skill = self.default_skill_id
            skill = self.skills.get(chosen_skill)
            if skill is None:
                raise BadRequest(f"未知技能：{chosen_skill}")

        # ---- 以下全部为同步操作（文件 IO 也是同步的），直到 return 前不会让出事件循环 ----
        if session is None:
            session = self.store.new_session(text[:24])
        sid = session["id"]
        now = now_iso()
        tid = new_id("task")
        session["last_mode"] = self.mode
        revision = int(session.get("version") or 0)

        # 样例文件复制到会话 inputs/（同名覆盖），并更新 session["files"]。
        for _sample, file_name, data in chosen_samples:
            self._write_input(session, file_name, data, uploaded_at=now)

        task: dict[str, Any] = {
            "id": tid,
            "session_id": sid,
            "instruction": text,
            **({"edited_deck": edited} if edited else {}),
            "status": "queued",
            "skill_id": chosen_skill,
            "explicit_skill": bool(skill_id),
            "created_at": now,
            "started_at": None,
            "finished_at": None,
            "plan": None,
            "steps": [],
            "artifacts": [],
            "summary": "",
            "error": None,
            "error_code": None,
            "validation": None,
            "review": None,
            "revision": revision,
            "replans": 0,
            "repair_rounds": 0,
            "confirm": None,
            "last_seq": 0,
            "mode": self.mode,
            "duration_ms": 0,
        }

        session["messages"] = list(session.get("messages") or []) + [
            {"role": "user", "content": text, "at": now, "task_id": tid}
        ]
        session["latest_task_id"] = tid
        session["updated_at"] = now
        self.store.sync_task_summary(session, task)

        runtime = TaskRuntime(tid, confirm_timeout_seconds=float(self.settings.confirm_timeout_seconds))
        # 先登记 _active，再 emit/调度：保证并发的第二个 create_task 立即看到活跃任务。
        self._active[tid] = {"runtime": runtime, "runner": None, "session_id": sid}
        try:
            self.store.save_task(task)
            self.store.save_session(session)
            self._emit(
                task,
                "task.created",
                {
                    "instruction": text,
                    "skill_id": chosen_skill,
                    "session_id": sid,
                    "revision": revision,
                },
            )
            runner = asyncio.create_task(
                self._run_task(task, session, skill, runtime),
                name=f"miniworkbuddy-task-{tid}",
            )
            self._active[tid]["runner"] = runner
        except BaseException:
            self._active.pop(tid, None)
            raise
        # 返回副本：runner 在下一个事件循环让出点之后就会开始改 task；避免响应序列化读到中间状态。
        return copy.deepcopy(task)

    # ------------------------------------------------------------------ 确认/取消
    async def confirm(self, tid: str, confirm_id: str, approved: bool) -> dict[str, Any]:
        found = self.store.find_task(tid)
        if found is None:
            raise NotFound("任务不存在")
        _session, task, _task_dir = found
        if task.get("status") in TERMINAL_STATUSES:
            raise Conflict("任务已结束")
        active = self._active.get(tid)
        runtime = active.get("runtime") if active else None
        if runtime is None or runtime.pending_confirm_id != confirm_id:
            raise Conflict("确认请求不存在或已过期")
        if not runtime.resolve_confirm(confirm_id, bool(approved)):
            raise Conflict("确认请求不存在或已过期")
        return {"ok": True, "confirm_id": confirm_id, "approved": bool(approved)}

    async def cancel(self, tid: str) -> dict[str, Any]:
        found = self.store.find_task(tid)
        if found is None:
            raise NotFound("任务不存在")
        session, task, _task_dir = found
        if task.get("status") in TERMINAL_STATUSES:
            raise Conflict("任务已结束，无法取消")
        active = self._active.get(tid)
        if active is not None:
            runtime = active.get("runtime")
            if runtime is not None:
                runtime.cancel()
                return {"ok": True, "task_id": tid, "status": "cancelling"}
        # 异常残留：磁盘上还是 queued/running，但进程内已没有对应的 runtime（例如上一次崩溃）。
        now = now_iso()
        task["status"] = "cancelled"
        task["finished_at"] = now
        task["duration_ms"] = _duration_ms(task.get("started_at"), now)
        task["error"] = None
        task["error_code"] = None
        task["confirm"] = None
        session["updated_at"] = now
        session["latest_task_id"] = tid
        self.store.sync_task_summary(session, task)
        self.store.save_session(session)
        self.store.save_task(task)
        self._emit(
            task,
            "task.cancelled",
            {
                "status": "cancelled",
                "artifacts": list(task.get("artifacts") or []),
                "replans": int(task.get("replans") or 0),
                "duration_ms": int(task.get("duration_ms") or 0),
            },
        )
        self.bus.close(tid)
        return {"ok": True, "task_id": tid, "status": "cancelling"}

    # ------------------------------------------------------------------ 任务执行
    async def _run_task(self, task: dict[str, Any], session: dict[str, Any], skill: Skill, runtime: TaskRuntime) -> None:
        """executor 的 runner 外壳：只兜底「内部错误 / runner 被取消 / 未产生终态」三种异常情况。"""
        sid, tid = task["session_id"], task["id"]
        try:
            await self.executor.run(task=task, session=session, skill=skill, runtime=runtime)
            current = self.store.read_task(sid, tid)
            if current is None or current.get("status") not in TERMINAL_STATUSES:
                logger.error("任务 %s 的 executor 返回时未写入终态，补发 task.failed", tid)
                self._finalize_failure(
                    task,
                    session,
                    error="内部错误：任务未产生终态",
                    error_code="internal_error",
                    emit_session_updated=True,
                )
        except asyncio.CancelledError:
            logger.info("任务 %s 的执行被中断（runner 取消）", tid)
            self._finalize_failure(
                task,
                session,
                error="任务被中断",
                error_code="cancelled",
                emit_session_updated=False,
            )
            raise
        except Exception as exc:  # noqa: BLE001 - runner 必须吞掉内部错误并落一条终态事件
            logger.exception("任务 %s 执行时发生内部错误", tid)
            self._finalize_failure(
                task,
                session,
                error=f"内部错误：{exc}",
                error_code="internal_error",
                emit_session_updated=True,
            )
        finally:
            self.bus.close(tid)
            self._active.pop(tid, None)

    def _finalize_failure(
        self,
        task: dict[str, Any],
        session: dict[str, Any],
        *,
        error: str,
        error_code: str,
        emit_session_updated: bool = False,
    ) -> bool:
        """把尚未终态的任务补成 ``failed``；已终态（executor 已处理）则什么都不做。"""
        sid, tid = task["session_id"], task["id"]
        current = self.store.read_task(sid, tid)
        if current is not None and current.get("status") in TERMINAL_STATUSES:
            return False
        record = current if current is not None else task
        now = now_iso()
        record["status"] = "failed"
        record["error"] = error
        record["error_code"] = error_code
        record["finished_at"] = now
        record["duration_ms"] = _duration_ms(record.get("started_at"), now)
        record["confirm"] = None

        fresh = self.store.get_session(sid)
        sess = fresh if fresh is not None else session
        sess["updated_at"] = now
        self.store.sync_task_summary(sess, record)
        self.store.save_session(sess)

        if emit_session_updated:
            self._emit(record, "session.updated", _session_updated_payload(sess))
        self._emit(
            record,
            "task.failed",
            {
                "status": "failed",
                "error": error,
                "error_code": error_code,
                "artifacts": list(record.get("artifacts") or []),
                "replans": int(record.get("replans") or 0),
                "duration_ms": int(record.get("duration_ms") or 0),
            },
        )
        return True

    # ------------------------------------------------------------------ 启动恢复
    def recover(self) -> int:
        """启动恢复：把上次进程遗留的 queued/running 任务标记为 failed(interrupted)。

        返回处理的任务数量。同时把 ``session["latest_task_id"]`` 指向该任务并同步摘要，
        追加一条 ``task.failed`` 事件（若崩溃前终态事件其实已写入 events.jsonl，则只补齐任务
        状态、不重复发终态事件，保证「每个任务恰好一条终态事件」）。
        """
        now = now_iso()
        handled = 0
        for session, task, _task_dir in self.store.iter_tasks():
            if task.get("status") not in ("queued", "running"):
                continue
            tid = task.get("id")
            if not tid or tid in self._active:
                continue
            sid = task.get("session_id") or session["id"]
            events = self.store.read_events(sid, tid, 0)
            last_terminal = next((ev for ev in reversed(events) if ev.get("type") in TERMINAL_EVENTS), None)

            if last_terminal is not None:
                # 崩溃窗口：终态事件已落盘但 task.json 还停在 running/queued。以事件为准补齐状态。
                data = last_terminal.get("data") or {}
                etype = str(last_terminal.get("type"))
                if etype == "task.completed":
                    task["status"] = "completed"
                    task["error"] = None
                    task["error_code"] = None
                    if data.get("summary"):
                        task["summary"] = data.get("summary")
                elif etype == "task.cancelled":
                    task["status"] = "cancelled"
                    task["error"] = None
                    task["error_code"] = None
                else:
                    task["status"] = "failed"
                    task["error"] = data.get("error") or "服务重启，任务已中断，请重新发送指令"
                    task["error_code"] = data.get("error_code") or "interrupted"
                task["finished_at"] = data.get("finished_at") or last_terminal.get("ts") or now
                task["duration_ms"] = int(
                    data.get("duration_ms")
                    if data.get("duration_ms") is not None
                    else _duration_ms(task.get("started_at"), task["finished_at"])
                )
                task["confirm"] = None
                task["last_seq"] = max(
                    int(task.get("last_seq") or 0),
                    int(last_terminal.get("seq") or 0),
                    *(int(ev.get("seq") or 0) for ev in events),
                )
                session["latest_task_id"] = tid
                session["updated_at"] = now
                self.store.sync_task_summary(session, task)
                self.store.save_session(session)
                self.store.save_task(task)
                self.bus.close(tid)
                handled += 1
                continue

            task["status"] = "failed"
            task["error"] = "服务重启，任务已中断，请重新发送指令"
            task["error_code"] = "interrupted"
            task["finished_at"] = now
            task["duration_ms"] = _duration_ms(task.get("started_at"), now)
            task["confirm"] = None
            session["latest_task_id"] = tid
            session["updated_at"] = now
            self.store.sync_task_summary(session, task)
            self.store.save_session(session)
            self._emit(
                task,
                "task.failed",
                {
                    "status": "failed",
                    "error": task["error"],
                    "error_code": "interrupted",
                    "artifacts": list(task.get("artifacts") or []),
                    "replans": int(task.get("replans") or 0),
                    "duration_ms": int(task.get("duration_ms") or 0),
                },
            )
            self.bus.close(tid)
            handled += 1
        if handled:
            logger.warning("启动恢复：已将 %d 个中断任务标记为 failed(interrupted)", handled)
        return handled

    # ------------------------------------------------------------------ 关闭
    async def shutdown(self) -> None:
        """取消所有活跃 runner，等待收尾，并关闭 LLM 客户端。"""
        runners: list[asyncio.Task[Any]] = []
        for active in list(self._active.values()):
            runner = active.get("runner")
            if runner is not None and not runner.done():
                runner.cancel()
                runners.append(runner)
        if runners:
            await asyncio.gather(*runners, return_exceptions=True)
        self._active.clear()
        close = getattr(self.llm, "close", None)
        if callable(close):
            try:
                result = close()
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - 关闭失败不影响退出
                logger.warning("关闭 LLM 客户端失败", exc_info=True)

    # ------------------------------------------------------------------ 事件
    def _emit(self, task: dict[str, Any], etype: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """追加事件 + 发布 + 落盘 task：seq = last_seq + 1，信封字段与 events.md 一致。"""
        event: dict[str, Any] = {
            "seq": int(task.get("last_seq") or 0) + 1,
            "type": etype,
            "task_id": task["id"],
            "session_id": task["session_id"],
            "ts": now_iso(),
            "data": data or {},
        }
        task["last_seq"] = event["seq"]
        self.store.append_event(task["session_id"], task["id"], event)
        self.bus.publish(task["id"], event)
        self.store.save_task(task)
        return event


__all__ = ["TaskManager", "TERMINAL_STATUSES"]
