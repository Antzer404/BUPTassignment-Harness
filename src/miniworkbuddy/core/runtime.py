"""Per-task runtime control: cancellation flag + pending confirmation waiter."""

from __future__ import annotations

import asyncio

from .errors import TaskCancelled


class TaskRuntime:
    """In-memory control object for one running task.

    The manager creates one per task and keeps it to route ``confirm`` /
    ``cancel`` API calls; the executor awaits :meth:`wait_confirm` and checks
    :meth:`check_cancelled` between steps.
    """

    def __init__(self, task_id: str, confirm_timeout_seconds: float = 300.0):
        self.task_id = task_id
        self.confirm_timeout = float(confirm_timeout_seconds)
        self.cancel_event = asyncio.Event()
        self._confirm_future: asyncio.Future[tuple[bool, str]] | None = None
        self._confirm_id: str | None = None

    # -- cancellation --------------------------------------------------------
    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()
        self._resolve_pending(False, "cancelled")

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise TaskCancelled()

    # -- confirmation --------------------------------------------------------
    @property
    def pending_confirm_id(self) -> str | None:
        return self._confirm_id

    async def wait_confirm(self, confirm_id: str) -> tuple[bool, str]:
        """Block until the user decides, the timeout fires, or the task is cancelled.

        Returns ``(approved, reason)`` with reason in ``user|timeout|cancelled``.
        """
        if self.cancel_event.is_set():
            return False, "cancelled"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[tuple[bool, str]] = loop.create_future()
        self._confirm_future = future
        self._confirm_id = confirm_id
        cancel_wait = asyncio.ensure_future(self.cancel_event.wait())
        try:
            done, _ = await asyncio.wait(
                {future, cancel_wait},
                timeout=self.confirm_timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if future in done:
                approved, reason = future.result()
                return bool(approved), reason
            if cancel_wait in done:
                return False, "cancelled"
            return False, "timeout"
        finally:
            cancel_wait.cancel()
            self._confirm_future = None
            self._confirm_id = None

    def resolve_confirm(self, confirm_id: str, approved: bool) -> bool:
        """Resolve the pending confirmation; returns False when nothing matches."""
        if self._confirm_id != confirm_id or self._confirm_future is None or self._confirm_future.done():
            return False
        self._confirm_future.set_result((bool(approved), "user"))
        return True

    def _resolve_pending(self, approved: bool, reason: str) -> None:
        future = self._confirm_future
        if future is not None and not future.done():
            future.set_result((approved, reason))
