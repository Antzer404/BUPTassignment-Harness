"""FastAPI 应用工厂与 HTTP 路由。

契约来源：``docs/contracts/api.md``（HTTP API）与 ``docs/contracts/events.md``（SSE 事件流）。
服务层只做三件事：参数校验与错误映射、把业务操作转交给 :class:`TaskManager`、把结果按契约
序列化。任务执行逻辑全部在 :mod:`miniworkbuddy.core.executor` 中，由 manager 调度。
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import __version__
from ..config import Settings
from ..core.clock import now_iso
from ..core.editor import rewrite_slide
from ..core.errors import BadRequest, NotFound, ServiceError
from ..core.events import TERMINAL_EVENTS, format_sse
from ..core.manager import TERMINAL_STATUSES, TaskManager
from ..skills.loader import SkillError

logger = logging.getLogger(__name__)

#: 默认实例化 manager 时使用的模式（"live" 调用真实大模型；"fake" 使用离线 FakeLLM）
DEFAULT_MODE = "live"

_STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "too_large",
    415: "unsupported_media_type",
    422: "bad_request",
    429: "too_many_requests",
    500: "internal_error",
    502: "llm_error",
    503: "service_unavailable",
}

_HTTP_MESSAGES: dict[int, str] = {
    400: "请求不合法",
    401: "未授权",
    403: "禁止访问",
    404: "接口不存在",
    405: "请求方法不允许",
    409: "请求与当前状态冲突",
    413: "请求体过大",
    500: "服务器内部错误",
    502: "大模型调用失败",
    503: "服务暂不可用",
}

# 产物 kind → Content-Type（api.md「产物」一节，逐字对齐）
_ARTIFACT_KIND_MIME: dict[str, str] = {
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "preview": "text/html; charset=utf-8",
    "outline": "text/markdown; charset=utf-8",
    "notes": "text/markdown; charset=utf-8",
    "deck": "application/json",
}

# kind == "file" 时按扩展名决定 Content-Type（api.md 第 166 行）
_ARTIFACT_EXT_MIME: dict[str, str] = {
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html",
    ".htm": "text/html",
    ".json": "application/json",
    ".csv": "text/csv; charset=utf-8",
}

# /static/* 的常见类型（显式表优先于 mimetypes，避免不同平台注册表差异）
_STATIC_MIME: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".wasm": "application/wasm",
}


def _charset_mime(value: str) -> str:
    """为可读文本类 MIME 补上 ``charset=utf-8``。"""
    base = value.strip()
    if not base or "charset=" in base.lower():
        return base
    lowered = base.lower()
    if lowered.startswith("text/") or lowered in (
        "application/javascript",
        "application/json",
        "image/svg+xml",
        "application/xml",
    ):
        return f"{base}; charset=utf-8"
    return base


class UTF8JSONResponse(JSONResponse):
    """所有 JSON 响应统一为 ``application/json; charset=utf-8``（api.md 第 3 行）。"""

    media_type = "application/json; charset=utf-8"


# --------------------------------------------------------------------------- 小工具
def _error_response(
    status_code: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
) -> UTF8JSONResponse:
    return UTF8JSONResponse(
        {"error": {"code": code, "message": message}},
        status_code=status_code,
        headers=dict(headers) if headers else None,
    )


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _display_path(path: Path, root: Path) -> str:
    """仓库内路径显示为相对 POSIX 路径（如 ``runs``），仓库外保持绝对路径。"""
    try:
        rel = Path(path).resolve().relative_to(Path(root).resolve())
        return rel.as_posix() or "."
    except (ValueError, OSError):
        return str(path)


def _is_json_content_type(content_type: str | None) -> bool:
    if not content_type:
        return True  # 缺省 Content-Type 交给 JSON 解析判定（坏 JSON 仍会 400）
    base = content_type.split(";", 1)[0].strip().lower()
    return base == "application/json" or base.endswith("+json")


async def _read_json(request: Request, *, what: str = "请求体", allow_empty: bool = False) -> Any:
    """读取并解析 JSON 请求体；非 JSON Content-Type / 坏 JSON / 空 body 一律映射为 400。"""
    content_type = request.headers.get("content-type")
    if not _is_json_content_type(content_type):
        raise BadRequest(f"{what}必须为 JSON（Content-Type 应为 application/json）")
    raw = await request.body()
    if not raw or not raw.strip():
        if allow_empty:
            return {}
        raise BadRequest(f"{what}不能为空")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BadRequest(f"{what}不是合法的 UTF-8 文本") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise BadRequest(f"{what}不是合法的 JSON") from exc


def _api_key_configured(settings: Settings, *, fake: bool) -> bool:
    return not fake and bool(settings.llm_api_key)


def _session_upload_items(form: Any) -> list[Any]:
    """取出 multipart 表单里所有字段名为 ``file`` 的文件项（保持提交顺序）。"""
    try:
        items = list(form.getlist("file"))
    except Exception:  # noqa: BLE001 - 极端表单对象兜底
        items = []
    if not items:
        return []
    return items


def _safe_web_file(web_dir: Path, rel: str) -> Path | None:
    """把 URL 中的相对路径解析到 web 目录内的真实文件；越界/不存在返回 None。"""
    try:
        base = Path(web_dir).resolve()
        candidate = (base / rel).resolve()
        candidate.relative_to(base)
    except (ValueError, OSError):
        return None
    if candidate == base or not candidate.is_file():
        return None
    return candidate


def _static_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _STATIC_MIME:
        return _STATIC_MIME[ext]
    guessed, _encoding = mimetypes.guess_type(str(path))
    if guessed:
        return _charset_mime(guessed)
    return "application/octet-stream"


def _artifact_mime(kind: str | None, filename: str) -> str:
    key = str(kind or "").strip().lower()
    if key in _ARTIFACT_KIND_MIME:
        return _ARTIFACT_KIND_MIME[key]
    ext = Path(str(filename or "")).suffix.lower()
    return _ARTIFACT_EXT_MIME.get(ext, "application/octet-stream")


def _artifact_filename(filename: str, fallback: str) -> str:
    """产物下载文件名：去掉路径分隔符与控制字符。"""
    raw = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in raw if ord(ch) >= 32 and ch not in '\x7f"')
    cleaned = cleaned.strip()
    return cleaned or fallback


def _content_disposition(filename: str, *, download: bool) -> str:
    """raw 用 ``inline``；download 用 RFC 5987 ``filename*`` + ASCII 回退文件名。"""
    if not download:
        return "inline"
    clean = _artifact_filename(filename, "artifact")
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\;%' else "_" for ch in clean).strip()
    if not ascii_name.strip("_."):
        ext = Path(clean).suffix.lower()
        if not (ext.isascii() and ext.startswith(".") and len(ext) <= 12):
            ext = ""
        ascii_name = "download" + ext
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(clean, safe='')}"


# --------------------------------------------------------------------------- 应用工厂
def create_app(
    settings: Settings | None = None,
    *,
    manager: TaskManager | None = None,
    mode: str = DEFAULT_MODE,
) -> FastAPI:
    """构建 FastAPI 应用。

    * ``settings`` 缺省时用 ``Settings.load()``；
    * ``manager`` 缺省时按 ``mode`` 新建 ``TaskManager``（``mode="fake"`` 使用离线 FakeLLM）；
    * 构建时同步执行一次 ``manager.recover()``（启动恢复），随后才对外提供路由。
    """
    settings = settings if settings is not None else Settings.load()
    mode = "fake" if str(mode or "").strip().lower() == "fake" else "live"
    if manager is None:
        manager = TaskManager(settings, mode=mode)

    # 启动恢复：把上次进程遗留的 queued/running 任务标记为 failed(interrupted)。
    try:
        recovered = manager.recover()
    except Exception:  # noqa: BLE001 - 恢复失败不应阻止服务启动
        logger.exception("启动恢复（recover）失败，跳过")
        recovered = 0
    if recovered:
        logger.info("启动恢复：处理了 %d 个中断任务", recovered)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        try:
            await manager.shutdown()
        except Exception:  # noqa: BLE001 - 退出阶段不再抛错
            logger.exception("关闭 TaskManager 时发生错误")

    app = FastAPI(
        title="页鸣 (MiniWorkBuddy)",
        description="一句话生成 PPT 的本地智能助手（Plan-Execute-Replan）",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        default_response_class=UTF8JSONResponse,
    )
    app.state.manager = manager
    app.state.bus = manager.bus
    app.state.start_time = time.time()
    app.state.mode = "fake" if manager.mode == "fake" else "live"
    app.state.recovered = recovered

    store = manager.store
    bus = manager.bus
    web_dir = Path(settings.web_dir)

    # ------------------------------------------------------------------ 异常处理
    @app.exception_handler(ServiceError)
    async def _handle_service_error(_request: Request, exc: ServiceError) -> UTF8JSONResponse:
        return _error_response(int(exc.status_code), str(exc.code), str(exc.message))

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_request: Request, exc: RequestValidationError) -> UTF8JSONResponse:
        detail = "请求参数不合法"
        try:
            errors = exc.errors()
        except Exception:  # noqa: BLE001
            errors = []
        if errors:
            first = errors[0] or {}
            loc = [str(part) for part in (first.get("loc") or ()) if part not in ("body", "query", "path", "header")]
            where = ".".join(loc)
            msg = str(first.get("msg") or "").strip()
            if where and msg:
                detail = f"请求参数不合法：{where}（{msg}）"
            elif where:
                detail = f"请求参数不合法：{where}"
            elif msg:
                detail = f"请求参数不合法：{msg}"
        return _error_response(400, "bad_request", detail)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(_request: Request, exc: StarletteHTTPException) -> UTF8JSONResponse:
        status = int(exc.status_code)
        code = _STATUS_CODES.get(status, f"http_{status}")
        raw_detail = getattr(exc, "detail", None)
        if isinstance(raw_detail, str) and _contains_cjk(raw_detail):
            message = raw_detail
        else:
            message = _HTTP_MESSAGES.get(status, f"请求失败（HTTP {status}）")
        return _error_response(status, code, message, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _handle_unexpected(_request: Request, exc: Exception) -> UTF8JSONResponse:
        logger.exception("未处理的服务器内部错误：%s", exc)
        return _error_response(500, "internal_error", "服务器内部错误，请查看服务端日志")

    # ------------------------------------------------------------------ 静态资源
    @app.get("/", include_in_schema=False)
    async def index_page() -> Response:
        index = Path(web_dir) / "index.html"
        if not index.is_file():
            return _error_response(
                503,
                "frontend_missing",
                "前端页面尚未就绪：未找到 web/index.html（请确认 web 目录完整或重新安装依赖）",
            )
        return FileResponse(
            index,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/static/{path:path}", include_in_schema=False)
    async def static_file(path: str) -> Response:
        candidate = _safe_web_file(web_dir, path)
        if candidate is None:
            raise NotFound("静态资源不存在")
        return FileResponse(candidate, media_type=_static_mime(candidate), headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------ 健康检查与元信息
    @app.get("/api/health")
    async def api_health() -> dict[str, Any]:
        fake = manager.mode == "fake"
        if fake:
            llm_configured = False
            model = str(getattr(manager.llm, "model", "") or "fake-miniworkbuddy")
        else:
            llm_configured = bool(settings.llm_configured)
            model = settings.llm_model
        started = float(getattr(app.state, "start_time", time.time()))
        uptime = round(max(0.0, time.time() - started), 1)
        return {
            "status": "ok",
            "version": __version__,
            "mode": manager.mode,
            "model": model,
            "llm_configured": llm_configured,
            "api_key_configured": _api_key_configured(settings, fake=fake),
            "base_url": settings.llm_base_url,
            "skills_count": len(manager.get_skills()),
            "runs_dir": _display_path(settings.runs_dir, settings.repo_root),
            "preview_default": True,
            "uptime_seconds": uptime,
            "time": now_iso(),
        }

    @app.post("/api/skills", status_code=201)
    async def install_skill(request: Request) -> dict[str, Any]:
        data = await _read_json(request)
        try:
            return manager.skills.install(data).public()
        except (SkillError, TypeError, ValueError, OverflowError) as exc:
            raise BadRequest(f"技能格式错误：{exc}") from exc

    @app.get("/api/skills/{sid}")
    async def export_skill(sid: str) -> dict[str, Any]:
        skill = manager.skills.get(sid)
        if not skill:
            raise NotFound("技能不存在")
        return {**skill.public(), "content_guide": skill.content_guide}

    @app.delete("/api/skills/{sid}")
    async def remove_skill(sid: str) -> dict[str, bool]:
        try:
            manager.skills.remove(sid)
        except SkillError as exc:
            raise BadRequest(str(exc)) from exc
        return {"ok": True}

    @app.get("/api/skills")
    async def api_skills() -> dict[str, Any]:
        return {"default_skill_id": manager.default_skill_id, "skills": manager.get_skills()}

    @app.get("/api/samples")
    async def api_samples() -> dict[str, Any]:
        return {"samples": manager.get_samples()}

    # ------------------------------------------------------------------ 会话
    @app.get("/api/sessions")
    async def api_list_sessions() -> dict[str, Any]:
        return {"sessions": manager.list_sessions()}

    @app.post("/api/sessions", status_code=201)
    async def api_create_session(request: Request) -> UTF8JSONResponse:
        data = await _read_json(request, what="请求体", allow_empty=True)
        if data is None or data == {}:
            data = {}
        if not isinstance(data, dict):
            raise BadRequest("请求体必须是 JSON 对象")
        title = data.get("title")
        if title is not None and not isinstance(title, str):
            raise BadRequest("title 必须是字符串")
        if isinstance(title, str) and len(title.strip()) > 100:
            raise BadRequest("title 过长（最多 100 字）")
        session = await manager.create_session(title if isinstance(title, str) else None)
        return UTF8JSONResponse({"session": session}, status_code=201)

    @app.patch("/api/sessions/{sid}")
    async def move_session(sid: str, request: Request) -> dict[str, bool]:
        data = await _read_json(request)
        if not isinstance(data, dict) or data.get("folder") == "purge":
            raise BadRequest("分类无效")
        manager.move_session(sid, data.get("folder"))
        return {"ok": True}

    @app.delete("/api/sessions/{sid}")
    async def purge_session(sid: str, request: Request) -> dict[str, bool]:
        if request.headers.get("X-Confirm-Delete") != sid:
            raise BadRequest("需要确认删除")
        manager.move_session(sid, "purge")
        return {"ok": True}

    @app.get("/api/sessions/{sid}")
    async def api_get_session(sid: str) -> dict[str, Any]:
        session = manager.get_session_detail(sid)
        if session is None:
            raise NotFound("会话不存在")
        return {"session": session}

    @app.post("/api/sessions/{sid}/files", status_code=201)
    async def api_upload_files(sid: str, request: Request) -> UTF8JSONResponse:
        if manager.get_session_detail(sid) is None:
            raise NotFound("会话不存在")
        try:
            form = await request.form()
        except Exception as exc:  # noqa: BLE001 - multipart 解析失败统一 400
            logger.info("解析上传表单失败：%s", exc)
            raise BadRequest("上传请求格式不正确（需 multipart/form-data，字段名 file）") from exc
        raw_items = _session_upload_items(form)
        uploads: list[tuple[str, bytes]] = []
        for item in raw_items:
            if not isinstance(item, StarletteUploadFile):
                raise BadRequest("上传字段 file 必须是文件")
            name = item.filename or ""
            try:
                data = await item.read()
            except Exception as exc:  # noqa: BLE001
                raise BadRequest(f"读取上传文件失败：{name or '未知文件'}") from exc
            finally:
                try:
                    await item.close()
                except Exception:  # noqa: BLE001 - 忽略关闭异常
                    pass
            uploads.append((name, data))
        if not uploads:
            raise BadRequest("未收到上传文件（字段名应为 file，可重复多个）")
        files = await manager.add_files(sid, uploads)
        return UTF8JSONResponse({"files": files}, status_code=201)

    # ------------------------------------------------------------------ 任务
    @app.post("/api/tasks", status_code=202)
    async def api_create_task(request: Request) -> UTF8JSONResponse:
        data = await _read_json(request, what="请求体")
        if not isinstance(data, dict):
            raise BadRequest("请求体必须是 JSON 对象")
        instruction = data.get("instruction")
        session_id = data.get("session_id")
        skill_id = data.get("skill_id")
        sample_ids = data.get("sample_ids")
        if instruction is None:
            raise BadRequest("缺少必填字段 instruction")
        if isinstance(sample_ids, str):
            raise BadRequest("sample_ids 必须是字符串数组")
        task = await manager.create_task(
            instruction=instruction,
            session_id=session_id,
            skill_id=skill_id,
            sample_ids=sample_ids,
            edit=data.get("edit"),
        )
        return UTF8JSONResponse({"task": task}, status_code=202)

    @app.post("/api/editor/rewrite")
    async def api_rewrite(request: Request) -> dict[str, Any]:
        body = await _read_json(request)
        proposal = await asyncio.to_thread(rewrite_slide, manager, body)
        return {"proposal": proposal, "offline": manager.mode == "fake"}

    @app.get("/api/tasks/{tid}")
    async def api_get_task(tid: str) -> dict[str, Any]:
        task = manager.get_task(tid)
        if task is None:
            raise NotFound("任务不存在")
        return {"task": task}

    @app.get("/api/tasks/{tid}/record")
    async def task_record(tid: str) -> Response:
        task = manager.get_task(tid)
        if not task:
            raise NotFound("任务不存在")
        keys = ("id", "title", "status", "mode", "skill_id", "duration_ms", "slide_count", "replans",
                "repair_rounds", "validation", "created_at", "finished_at")
        record = {key: task.get(key) for key in keys}
        fields = ("id", "tool", "title", "purpose", "status", "duration_ms", "attempts", "summary")
        record["steps"] = [{field: step.get(field) for field in fields} for step in task.get("steps", [])]
        record["files"] = [a["filename"] for a in task.get("artifacts", [])]
        return Response(json.dumps(record, ensure_ascii=False, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{task["id"]}-record.json"'})

    @app.get("/api/tasks/{tid}/events")
    async def api_task_events(tid: str, request: Request) -> Response:
        raw_after = request.query_params.get("after", "0")
        raw_after = (raw_after or "0").strip() or "0"
        try:
            after = int(raw_after)
        except ValueError as exc:
            raise BadRequest("after 参数必须是非负整数") from exc
        if after < 0:
            raise BadRequest("after 参数必须是非负整数")

        found = store.find_task(tid)
        if found is None:
            raise NotFound("任务不存在")
        session, task_snapshot, _task_dir = found
        session_id = str(task_snapshot.get("session_id") or session.get("id") or "")
        snapshot_terminal = task_snapshot.get("status") in TERMINAL_STATUSES
        disk_last_seq = int(task_snapshot.get("last_seq") or 0)
        if snapshot_terminal and after >= disk_last_seq:
            # 任务已终态且客户端已收到全部事件：用 204 告诉前端停止重连。
            return Response(status_code=204)

        async def event_stream() -> AsyncIterator[str]:
            # 先订阅再回放：回放期间产生的事件会进队列，回放后用 seq 去重，保证不丢事件。
            queue = bus.subscribe(tid)
            last_seq = after
            terminal = False
            try:
                for event in store.read_events(session_id, tid, after):
                    seq = int(event.get("seq") or 0)
                    if seq <= last_seq:
                        continue
                    last_seq = seq
                    yield format_sse(event)
                    if event.get("type") in TERMINAL_EVENTS:
                        terminal = True
                        break
                if not terminal and snapshot_terminal:
                    # 任务已终态但 backlog 中没有终态事件（数据异常）：直接结束，避免流悬挂。
                    terminal = True
                while not terminal:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except TimeoutError:
                        yield ": ping\n\n"
                        current = store.read_task(session_id, tid)
                        if current is not None and current.get("status") in TERMINAL_STATUSES:
                            if int(current.get("last_seq") or 0) <= last_seq:
                                break
                        continue
                    if event is None:
                        break
                    seq = int(event.get("seq") or 0)
                    if seq <= last_seq:
                        continue
                    last_seq = seq
                    yield format_sse(event)
                    if event.get("type") in TERMINAL_EVENTS:
                        break
            finally:
                bus.unsubscribe(tid, queue)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.post("/api/tasks/{tid}/confirm")
    async def api_confirm_task(tid: str, request: Request) -> dict[str, Any]:
        data = await _read_json(request, what="请求体")
        if not isinstance(data, dict):
            raise BadRequest("请求体必须是 JSON 对象")
        confirm_id = data.get("confirm_id")
        if not isinstance(confirm_id, str) or not confirm_id.strip():
            raise BadRequest("缺少必填字段 confirm_id")
        if "approve" in data:
            approve: Any = data.get("approve")
        else:
            approve = data.get("approved")
        if not isinstance(approve, bool):
            raise BadRequest("缺少必填字段 approve（布尔值 true/false）")
        result = await manager.confirm(tid, confirm_id.strip(), approve)
        return result

    @app.post("/api/tasks/{tid}/cancel", status_code=202)
    async def api_cancel_task(tid: str) -> UTF8JSONResponse:
        result = await manager.cancel(tid)
        return UTF8JSONResponse(result, status_code=202)

    # ------------------------------------------------------------------ 产物
    def _locate_artifact(aid: str) -> tuple[str, dict[str, Any]] | None:
        # 1) 会话级产物索引（任务完成后 executor 会把产物并入 session["artifacts"]）
        for session in store.list_sessions():
            sid = str(session.get("id") or "")
            for artifact in session.get("artifacts") or []:
                if isinstance(artifact, dict) and artifact.get("id") == aid:
                    return sid, artifact
        # 2) 运行中任务的产物（已落盘 task.artifacts，但尚未并入 session.artifacts）
        for session, task, _task_dir in store.iter_tasks():
            for artifact in task.get("artifacts") or []:
                if isinstance(artifact, dict) and artifact.get("id") == aid:
                    sid = str(task.get("session_id") or session.get("id") or "")
                    return sid, artifact
        return None

    def _artifact_bytes(aid: str) -> tuple[dict[str, Any], str, bytes]:
        located = _locate_artifact(aid)
        if located is None:
            raise NotFound("产物不存在")
        sid, artifact = located
        rel = artifact.get("path")
        if not isinstance(rel, str) or not rel.strip():
            raise NotFound("产物不存在")
        try:
            path = store.artifact_file(sid, rel)
        except (ValueError, OSError):
            # 路径越界（path traversal）或非法路径：按「不存在」处理，绝不泄露会话目录外文件。
            raise NotFound("产物不存在") from None
        try:
            if not path.is_file():
                raise NotFound("产物文件不存在")
            data = path.read_bytes()
        except NotFound:
            raise
        except OSError as exc:
            logger.warning("读取产物文件失败（%s）：%s", path, exc)
            raise NotFound("产物文件不存在") from None
        return artifact, str(path.name), data

    def _artifact_response(aid: str, *, download: bool) -> Response:
        artifact, path_name, data = _artifact_bytes(aid)
        filename = _artifact_filename(str(artifact.get("filename") or path_name), path_name or "artifact")
        mime = _artifact_mime(artifact.get("kind"), filename)
        headers = {
            "Content-Type": mime,
            "Content-Disposition": _content_disposition(filename, download=download),
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        }
        return Response(content=data, status_code=200, headers=headers)

    @app.get("/api/artifacts/{aid}/raw")
    async def api_artifact_raw(aid: str) -> Response:
        return _artifact_response(aid, download=False)

    @app.get("/api/artifacts/{aid}/download")
    async def api_artifact_download(aid: str) -> Response:
        return _artifact_response(aid, download=True)

    return app


__all__ = ["create_app", "UTF8JSONResponse", "DEFAULT_MODE"]
