"""Filesystem persistence for sessions and tasks (JSON + JSONL, no database).

Layout (relative to ``settings.runs_dir``)::

    runs/
      sessions/<sid>/
        session.json                 session metadata, messages, files, artifacts
        inputs/                      uploaded / sample / copied data files
        outputs/                     generated PPTX / preview HTML / outline / user files
        tasks/<tid>/
          task.json                  task record (status, plan, steps, artifacts, ...)
          state.json                 executor state (deck, outline, analysis, ...)
          events.jsonl               append-only event log (replay source for SSE)
          trace.jsonl                LLM + tool execution trace

Session artifacts are addressed by their path relative to the session dir
(``outputs/deck_v1.pptx``), which keeps the artifact API simple and safe.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .clock import new_id, now_iso


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _append_jsonl(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


class SessionStore:
    def __init__(self, settings: Any):
        self.settings = settings
        self.runs_dir = Path(settings.runs_dir)
        self.sessions_dir = self.runs_dir / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self._artifact_index: dict[str, tuple[str, dict[str, Any]]] | None = None

    # ------------------------------------------------------------------ paths
    def session_dir(self, sid: str) -> Path:
        return self.sessions_dir / sid

    def task_dir(self, sid: str, tid: str) -> Path:
        return self.session_dir(sid) / "tasks" / tid

    def inputs_dir(self, sid: str) -> Path:
        return self.session_dir(sid) / "inputs"

    def outputs_dir(self, sid: str) -> Path:
        return self.session_dir(sid) / "outputs"

    def ensure_session_dirs(self, sid: str) -> None:
        self.inputs_dir(sid).mkdir(parents=True, exist_ok=True)
        self.outputs_dir(sid).mkdir(parents=True, exist_ok=True)

    def ensure_task_dirs(self, sid: str, tid: str) -> None:
        self.ensure_session_dirs(sid)
        self.task_dir(sid, tid).mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- sessions
    def new_session(self, title: str | None = None) -> dict[str, Any]:
        now = now_iso()
        sid = new_id("ses")
        session = {
            "id": sid,
            "title": (title or "").strip() or "新会话",
            "created_at": now,
            "updated_at": now,
            "version": 0,
            "deck_title": None,
            "messages": [],
            "files": [],
            "artifacts": [],
            "latest_task_id": None,
            "tasks": [],
        }
        self.ensure_session_dirs(sid)
        self.save_session(session)
        return session

    def get_session(self, sid: str) -> dict[str, Any] | None:
        if not sid or "/" in sid or "\\" in sid or ".." in sid:
            return None
        data = _read_json(self.session_dir(sid) / "session.json")
        if not isinstance(data, dict):
            return None
        data.setdefault("title", "新会话")
        data.setdefault("messages", [])
        data.setdefault("files", [])
        data.setdefault("artifacts", [])
        data.setdefault("tasks", [])
        data.setdefault("version", 0)
        data.setdefault("deck_title", None)
        data.setdefault("latest_task_id", None)
        data.setdefault("created_at", now_iso())
        data.setdefault("updated_at", data["created_at"])
        return data

    def save_session(self, session: dict[str, Any]) -> None:
        _write_json_atomic(self.session_dir(session["id"]) / "session.json", session)

    def list_sessions(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for path in self.sessions_dir.glob("*/session.json"):
            data = _read_json(path)
            if isinstance(data, dict) and data.get("id"):
                out.append(data)
        out.sort(key=lambda s: str(s.get("updated_at") or ""), reverse=True)
        return out

    @staticmethod
    def session_summary(session: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": session["id"],
            "title": session.get("title", "新会话"),
            "folder": session.get("folder", "active"),
            "created_at": session.get("created_at"),
            "updated_at": session.get("updated_at"),
            "version": session.get("version", 0),
            "deck_title": session.get("deck_title"),
            "message_count": len(session.get("messages") or []),
            "artifact_count": len(session.get("artifacts") or []),
            "latest_task_id": session.get("latest_task_id"),
        }

    @staticmethod
    def sync_task_summary(session: dict[str, Any], task: dict[str, Any]) -> None:
        entry = {
            "id": task["id"],
            "instruction": task.get("instruction", ""),
            "status": task.get("status", "queued"),
            "created_at": task.get("created_at"),
            "finished_at": task.get("finished_at"),
            "revision": task.get("revision", 0),
            "title": task.get("title"),
            "summary": task.get("summary"),
            "error": task.get("error"),
        }
        tasks = session.setdefault("tasks", [])
        for i, existing in enumerate(tasks):
            if existing.get("id") == task["id"]:
                tasks[i] = entry
                return
        tasks.append(entry)

    # ------------------------------------------------------------------- tasks
    def save_task(self, task: dict[str, Any]) -> None:
        sid, tid = task["session_id"], task["id"]
        self.ensure_task_dirs(sid, tid)
        _write_json_atomic(self.task_dir(sid, tid) / "task.json", task)

    def read_task(self, sid: str, tid: str) -> dict[str, Any] | None:
        if "/" in tid or "\\" in tid or ".." in tid:
            return None
        data = _read_json(self.task_dir(sid, tid) / "task.json")
        return data if isinstance(data, dict) else None

    def find_task(self, tid: str) -> tuple[dict[str, Any], dict[str, Any], Path] | None:
        if not tid or "/" in tid or "\\" in tid or ".." in tid:
            return None
        for path in self.sessions_dir.glob(f"*/tasks/{tid}/task.json"):
            data = _read_json(path)
            if not isinstance(data, dict):
                continue
            sid = path.parents[2].name
            session = self.get_session(sid)
            if session is not None:
                return session, data, path.parent
        return None

    def iter_tasks(self) -> Iterator[tuple[dict[str, Any], dict[str, Any], Path]]:
        for path in sorted(self.sessions_dir.glob("*/tasks/*/task.json")):
            data = _read_json(path)
            if not isinstance(data, dict) or not data.get("id"):
                continue
            sid = path.parents[2].name
            session = self.get_session(sid)
            if session is not None:
                yield session, data, path.parent

    # ------------------------------------------------------------------ events
    def append_event(self, sid: str, tid: str, event: dict[str, Any]) -> None:
        _append_jsonl(self.task_dir(sid, tid) / "events.jsonl", event)

    def read_events(self, sid: str, tid: str, after: int = 0) -> list[dict[str, Any]]:
        path = self.task_dir(sid, tid) / "events.jsonl"
        events: list[dict[str, Any]] = []
        if not path.is_file():
            return events
        try:
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(event, dict) and int(event.get("seq") or 0) > after:
                        events.append(event)
        except OSError:
            return events
        return events

    # ------------------------------------------------------------------- state
    def save_state(self, sid: str, tid: str, state: dict[str, Any]) -> None:
        _write_json_atomic(self.task_dir(sid, tid) / "state.json", state)

    def read_state(self, sid: str, tid: str) -> dict[str, Any] | None:
        data = _read_json(self.task_dir(sid, tid) / "state.json")
        return data if isinstance(data, dict) else None

    # --------------------------------------------------------------- artifacts
    def artifact_file(self, sid: str, rel_path: str) -> Path:
        root = self.session_dir(sid).resolve()
        target = (root / rel_path).resolve()
        target.relative_to(root)  # raises ValueError when escaping the session dir
        return target
