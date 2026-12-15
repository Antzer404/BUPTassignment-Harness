"""Execution trace (JSONL) + async wrapper that records every LLM call.

The trace lives at ``runs/sessions/<sid>/tasks/<tid>/trace.jsonl`` and is the
evidence for the process-visibility / observability requirement: every LLM
call (purpose, model, token usage, duration, error) and every tool execution
is appended as one JSON line.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from .clock import now_iso


class Trace:
    """Append-only JSONL writer (synchronous, one line per record)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")

    def record(self, kind: str, **fields: Any) -> None:
        record = {"ts": now_iso(), "kind": kind, **fields}
        try:
            self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._fh.flush()
        except Exception:  # pragma: no cover - tracing must never break the task
            pass

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:  # pragma: no cover
            pass


class TracedLLM:
    """Async facade over a synchronous LLM client.

    Runs the blocking HTTP call in a worker thread so the event loop (SSE,
    cancellation, heartbeats) stays responsive, and records token usage.
    """

    def __init__(self, inner: Any, trace: Trace, state: dict[str, Any]):
        self.inner = inner
        self.trace = trace
        self.state = state

    # -- accounting ----------------------------------------------------------
    def _record(self, purpose: str, result: dict[str, Any] | None, elapsed: float, error: str | None = None) -> None:
        usage = (result or {}).get("usage") or {}
        model = (result or {}).get("model") or getattr(self.inner, "model", None) or ""
        self.trace.record(
            "llm",
            purpose=purpose,
            ok=error is None,
            duration_ms=int(elapsed * 1000),
            model=model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            error=error,
        )
        acc = self.state.setdefault(
            "llm_usage",
            {"calls": 0, "failed_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0, "duration_ms": 0, "by_purpose": {}},
        )
        acc["calls"] = int(acc.get("calls", 0)) + 1
        if error is not None:
            acc["failed_calls"] = int(acc.get("failed_calls", 0)) + 1
        for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "total_tokens"):
            acc[key] = int(acc.get(key, 0)) + int(usage.get(key) or 0)
        acc["duration_ms"] = int(acc.get("duration_ms", 0)) + int(elapsed * 1000)
        per = acc.setdefault("by_purpose", {}).setdefault(purpose or "other", {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0})
        per["calls"] += 1
        per["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        per["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        per["duration_ms"] += int(elapsed * 1000)

    # -- LLM calls -----------------------------------------------------------
    async def chat(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None, response_format: str | None = "json", purpose: str = "") -> dict[str, Any]:
        start = time.perf_counter()
        try:
            result = await asyncio.to_thread(
                self.inner.chat,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                purpose=purpose,
            )
        except Exception as exc:
            self._record(purpose, None, time.perf_counter() - start, error=str(exc) or exc.__class__.__name__)
            raise
        self._record(purpose, result, time.perf_counter() - start)
        return result

    async def chat_json(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None, response_format: str | None = "json", purpose: str = "") -> tuple[Any, dict[str, Any]]:
        start = time.perf_counter()
        try:
            obj, result = await asyncio.to_thread(
                self.inner.chat_json,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                purpose=purpose,
            )
        except Exception as exc:
            self._record(purpose, None, time.perf_counter() - start, error=str(exc) or exc.__class__.__name__)
            raise
        self._record(purpose, result, time.perf_counter() - start)
        return obj, result

    async def chat_text(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None, purpose: str = "") -> tuple[str, dict[str, Any]]:
        start = time.perf_counter()
        try:
            text, result = await asyncio.to_thread(
                self.inner.chat_text,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                purpose=purpose,
            )
        except Exception as exc:
            self._record(purpose, None, time.perf_counter() - start, error=str(exc) or exc.__class__.__name__)
            raise
        self._record(purpose, result, time.perf_counter() - start)
        return text, result
