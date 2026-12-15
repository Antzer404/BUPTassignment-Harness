"""Error hierarchy shared by tools, executor, manager and the HTTP layer."""

from __future__ import annotations


class ToolError(Exception):
    """A tool failed. ``retryable`` decides whether the executor retries."""

    def __init__(self, message: str, *, retryable: bool = False, code: str = "tool_error"):
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.code = code


class ToolDenied(Exception):
    """The user denied / timed out a confirmation-protected tool call.

    The executor records the step as ``skipped`` and keeps going.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class TaskFailed(Exception):
    """The task can not be completed (raised by the executor)."""

    def __init__(self, message: str, *, code: str = "task_failed"):
        super().__init__(message)
        self.message = message
        self.code = code


class TaskCancelled(Exception):
    """The user cancelled the task."""


class ServiceError(Exception):
    """Error carrying an HTTP status code (mapped by the FastAPI layer)."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class BadRequest(ServiceError):
    def __init__(self, message: str, *, code: str = "bad_request"):
        super().__init__(400, code, message)


class NotFound(ServiceError):
    def __init__(self, message: str = "资源不存在"):
        super().__init__(404, "not_found", message)


class Conflict(ServiceError):
    def __init__(self, message: str = "状态冲突"):
        super().__init__(409, "conflict", message)


class TooLarge(ServiceError):
    def __init__(self, message: str = "文件过大"):
        super().__init__(413, "too_large", message)
