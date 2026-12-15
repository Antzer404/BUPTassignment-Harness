"""Thin, framework-free LLM client for the DeepSeek (OpenAI-compatible) API.

Only the standard library + httpx are used; the agent framework itself is
implemented in :mod:`miniworkbuddy.core`.  JSON mode, retries on transient
errors and JSON extraction/repair are handled here.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from ..config import Settings

log = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when a model call fails (after the transport-level retries)."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable


def chat_completions_url(base_url: str) -> str:
    """Normalise ``LLM_BASE_URL`` into a full chat-completions endpoint.

    Accepts ``https://api.deepseek.com``, ``.../v1``, ``.../v1/chat/completions``
    and arbitrary OpenAI-compatible gateways.
    """
    base = (base_url or "").strip().rstrip("/")
    if not base:
        base = "https://api.deepseek.com"
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


_FENCE_RE = re.compile(r"^```(?:json|JSON)?\s*|\s*```$", re.MULTILINE)


def extract_json(text: str) -> Any:
    """Best-effort JSON extraction from a model response.

    Handles Markdown code fences and leading/trailing chatter.  Raises
    ``ValueError`` when no valid JSON value can be found.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("模型返回为空")
    cleaned = _FENCE_RE.sub("", text).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # Scan for the first parseable object / array in the text.
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch in "{[":
            try:
                value, _end = decoder.raw_decode(cleaned[idx:])
                return value
            except json.JSONDecodeError:
                continue
    raise ValueError("模型输出中未找到合法 JSON")


class LLMClient:
    """Synchronous chat-completions client with retry + JSON helpers."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.endpoint = chat_completions_url(settings.llm_base_url)
        self._httpx = httpx.Client(
            timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=15.0),
            follow_redirects=True,
        )

    # -- low level -----------------------------------------------------------
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: str | None = "json",
        purpose: str = "",
    ) -> dict[str, Any]:
        """Call ``/chat/completions`` and return a normalised result dict."""
        if not self.settings.llm_api_key:
            raise LLMError("未配置 LLM_API_KEY：请在项目根目录 .env 中填写 DeepSeek API Key", retryable=False)
        budget = int(self.settings.llm_max_tokens) if max_tokens is None else int(max_tokens)
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": self.settings.llm_temperature if temperature is None else temperature,
            "max_tokens": budget,
            "stream": False,
        }
        if response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        retries = max(0, int(self.settings.llm_max_retries))
        last_error: LLMError | None = None
        for attempt in range(retries + 1):
            started = time.perf_counter()
            try:
                resp = self._httpx.post(self.endpoint, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                last_error = LLMError(f"大模型请求超时（{self.settings.llm_timeout_seconds:.0f}s）", retryable=True)
                last_error.__cause__ = exc
            except httpx.HTTPError as exc:
                last_error = LLMError(f"无法连接大模型服务：{exc}", retryable=True)
                last_error.__cause__ = exc
            else:
                if resp.status_code == 200:
                    return self._parse_response(resp.json(), purpose=purpose, started=started)
                detail = self._error_detail(resp)
                retryable = resp.status_code in (408, 409, 425, 429, 500, 502, 503, 504)
                last_error = LLMError(
                    f"大模型接口返回 HTTP {resp.status_code}：{detail}",
                    status=resp.status_code,
                    retryable=retryable,
                )
                if not retryable:
                    raise last_error
            if attempt < retries:
                time.sleep(min(1.5 ** attempt, 6.0))
        raise last_error or LLMError("大模型调用失败")

    @staticmethod
    def _error_detail(resp: httpx.Response) -> str:
        try:
            data = resp.json()
        except ValueError:
            return (resp.text or "").strip()[:300] or "无错误详情"
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or str(err)
            return str(msg)[:300]
        return str(err or data)[:300]

    def _parse_response(self, data: dict[str, Any], *, purpose: str, started: float) -> dict[str, Any]:
        try:
            choices = data.get("choices") or []
            message = choices[0].get("message") or {}
            finish_reason = choices[0].get("finish_reason")
        except (IndexError, KeyError, TypeError) as exc:
            raise LLMError("大模型返回格式异常（缺少 choices）", retryable=True) from exc
        content = message.get("content") or ""
        reasoning = message.get("reasoning_content") or ""
        usage_in = data.get("usage") or {}
        details = usage_in.get("completion_tokens_details") or {}
        usage = {
            "prompt_tokens": usage_in.get("prompt_tokens"),
            "completion_tokens": usage_in.get("completion_tokens"),
            "total_tokens": usage_in.get("total_tokens"),
            "reasoning_tokens": details.get("reasoning_tokens"),
        }
        duration_ms = round((time.perf_counter() - started) * 1000)
        result = {
            "content": content,
            "reasoning": reasoning,
            "model": data.get("model") or self.settings.llm_model,
            "finish_reason": finish_reason,
            "usage": usage,
            "duration_ms": duration_ms,
            "endpoint": self.endpoint,
        }
        log.info(
            "LLM[%s] model=%s finish=%s tokens=%s reasoning=%s duration=%dms content=%d chars",
            purpose,
            result["model"],
            finish_reason,
            usage.get("total_tokens"),
            usage.get("reasoning_tokens"),
            duration_ms,
            len(content),
        )
        return result

    # -- JSON / text helpers -------------------------------------------------
    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        purpose: str = "",
    ) -> tuple[Any, dict[str, Any]]:
        """Call the model in JSON mode and parse the content.

        Retries once when the model returns unparseable output, appending a
        short "please output valid JSON only" reminder.
        """
        current = list(messages)
        last_err: Exception | None = None
        for attempt in range(2):
            result = self.chat(current, temperature=temperature, max_tokens=max_tokens, response_format="json", purpose=purpose)
            content = result["content"]
            if not content.strip() and result.get("finish_reason") == "length":
                last_err = ValueError("模型输出被截断且无正文（思考过程耗尽了 max_tokens），请增大 max_tokens 或精简输入")
            else:
                try:
                    parsed = extract_json(content)
                    return parsed, result
                except ValueError as exc:
                    last_err = exc
            if attempt == 0:
                hint = "你上一次的输出不是合法 JSON。请只输出一个合法 JSON 对象，不要 Markdown 代码块、不要解释文字。"
                current = [*messages, {"role": "user", "content": hint}]
        raise LLMError(f"大模型未返回合法 JSON：{last_err}", retryable=True)

    def chat_text(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        purpose: str = "",
    ) -> tuple[str, dict[str, Any]]:
        """Call the model for plain text output."""
        result = self.chat(messages, temperature=temperature, max_tokens=max_tokens, response_format=None, purpose=purpose)
        text = (result["content"] or "").strip()
        if not text:
            if result.get("finish_reason") == "length":
                raise LLMError("模型输出被截断且无正文（思考过程耗尽了 max_tokens）", retryable=True)
            raise LLMError("模型返回为空", retryable=True)
        return text, result

    def close(self) -> None:
        try:
            self._httpx.close()
        except Exception:  # pragma: no cover - defensive
            pass
