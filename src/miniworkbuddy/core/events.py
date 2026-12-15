"""In-process event bus for SSE subscribers + SSE formatting helpers."""

from __future__ import annotations

import asyncio
import json
from typing import Any

TERMINAL_EVENTS: frozenset[str] = frozenset({"task.completed", "task.failed", "task.cancelled"})


def format_sse(event: dict[str, Any]) -> str:
    """One SSE frame: ``data: <single-line JSON>`` followed by a blank line."""
    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"data: {payload}\n\n"


class EventBus:
    """Fan-out of live events to SSE subscribers, keyed by task id."""

    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue[dict[str, Any] | None]]] = {}

    def subscribe(self, task_id: str) -> asyncio.Queue[dict[str, Any] | None]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._subs.setdefault(task_id, set()).add(queue)
        return queue

    def unsubscribe(self, task_id: str, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        subs = self._subs.get(task_id)
        if subs is None:
            return
        subs.discard(queue)
        if not subs:
            self._subs.pop(task_id, None)

    def publish(self, task_id: str, event: dict[str, Any]) -> None:
        for queue in list(self._subs.get(task_id, ())):
            queue.put_nowait(event)

    def close(self, task_id: str) -> None:
        """Signal every subscriber of ``task_id`` that the stream is finished."""
        subs = self._subs.pop(task_id, set())
        for queue in subs:
            queue.put_nowait(None)

    def subscriber_count(self, task_id: str) -> int:
        return len(self._subs.get(task_id, ()))
