"""Tool execution context.

A :class:`ToolContext` is handed to every tool call.  Tools only mutate
``ctx.state`` and register artifacts through ``ctx.add_artifact``; the executor
owns persistence (task.json / session.json) and event emission.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..skills.loader import Skill
from .trace import Trace


def skill_prompt_dict(skill: Skill) -> dict[str, Any]:
    """The richer skill view the prompt builders expect (includes content_guide)."""
    return {
        "id": skill.id,
        "name": skill.name,
        "description": skill.description,
        "tags": list(skill.tags),
        "example_prompt": skill.example_prompt,
        "default_slide_count": skill.default_slide_count,
        "theme": skill.theme,
        "content_guide": skill.content_guide,
        "default_structure": list(skill.default_structure),
    }


@dataclass
class ToolContext:
    settings: Any
    store: Any
    llm: Any  # async TracedLLM facade: chat / chat_json / chat_text
    task_id: str
    session_id: str
    session_dir: Path
    task_dir: Path
    skill: Skill
    state: dict[str, Any]
    version: int
    trace: Trace
    emit_fn: Callable[[str, dict[str, Any]], None]
    confirm_fn: Callable[[str, dict[str, Any]], Awaitable[tuple[bool, str]]]
    cancel_check: Callable[[], None]
    add_artifact_fn: Callable[..., dict[str, Any]]
    remove_artifact_fn: Callable[[str], int] | None = None
    _extra: dict[str, Any] = field(default_factory=dict)

    # -- paths ---------------------------------------------------------------
    @property
    def inputs_dir(self) -> Path:
        return self.session_dir / "inputs"

    @property
    def outputs_dir(self) -> Path:
        return self.session_dir / "outputs"

    # -- skill / files / history --------------------------------------------
    @property
    def skill_prompt(self) -> dict[str, Any]:
        return skill_prompt_dict(self.skill)

    @property
    def instruction(self) -> str:
        return str(self.state.get("instruction") or "")

    @property
    def files(self) -> list[dict[str, Any]]:
        """Files attached to this task as ``[{name, kind, size}]``."""
        return list(self.state.get("files") or [])

    @property
    def history(self) -> list[dict[str, Any]]:
        return list(self.state.get("history") or [])

    @property
    def revision_instruction(self) -> str:
        return str(self.state.get("revision_instruction") or "")

    # -- events / artifacts / confirmation -----------------------------------
    def emit(self, event_type: str, data: dict[str, Any]) -> None:
        self.emit_fn(event_type, data)

    def add_artifact(self, kind: str, label: str, filename: str, rel_path: str, *, size: int | None = None, version: int | None = None) -> dict[str, Any]:
        return self.add_artifact_fn(kind=kind, label=label, filename=filename, rel_path=rel_path, size=size, version=version)

    def remove_artifact(self, rel_path: str) -> int:
        """Drop artifacts pointing at ``rel_path`` (used after deleting a file)."""
        if self.remove_artifact_fn is None:
            return 0
        return int(self.remove_artifact_fn(rel_path) or 0)

    async def confirm(self, tool: str, args: dict[str, Any]) -> tuple[bool, str]:
        """Ask the user to approve a dangerous tool call.

        Returns ``(approved, reason)`` where ``reason`` is one of
        ``"user"`` / ``"timeout"`` / ``"cancelled"``.
        """
        return await self.confirm_fn(tool, args)

    def check_cancel(self) -> None:
        self.cancel_check()
