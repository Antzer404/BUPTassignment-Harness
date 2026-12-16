"""服务启动入口：``python -m miniworkbuddy`` / ``miniworkbuddy``。

用法::

    python -m miniworkbuddy              # 在线模式（读取 .env / 环境变量里的 LLM_API_KEY）
    python -m miniworkbuddy --fake       # 离线演示模式：FakeLLM，无需 API Key
    python -m miniworkbuddy --check      # 只做环境检查，不启动服务器
    python -m miniworkbuddy --port 9000 --no-browser
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import socket
import sys
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .config import Settings

#: pyproject.toml 的 ``requires-python = ">=3.11"``
MIN_PYTHON: tuple[int, int] = (3, 11)

#: (展示名, 可接受的顶层模块名) —— python-multipart 在新版本里导入名为 python_multipart
REQUIRED_DEPENDENCIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fastapi", ("fastapi",)),
    ("uvicorn", ("uvicorn",)),
    ("httpx", ("httpx",)),
    ("python-pptx", ("pptx",)),
    ("pandas", ("pandas",)),
    ("openpyxl", ("openpyxl",)),
    ("python-dotenv", ("dotenv",)),
    ("python-multipart", ("multipart", "python_multipart")),
)

FAIL_MARK = "[失败]"
WARN_MARK = "[警告]"
OK_MARK = "[通过]"


# --------------------------------------------------------------------------- 环境探测
def _module_available(names: Sequence[str]) -> bool:
    for name in names:
        try:
            if importlib.util.find_spec(name) is not None:
                return True
        except (ImportError, ValueError):
            continue
    return False


def _detect_missing_dependencies() -> list[str]:
    return [label for label, names in REQUIRED_DEPENDENCIES if not _module_available(names)]


def _port_available(host: str, port: int) -> bool:
    """尝试在 ``host:port`` 上 bind 一次，判断端口是否可用（不依赖 connect 探测）。"""
    probe_host = host
    if host in ("", "0.0.0.0", "::", "*"):
        probe_host = "127.0.0.1"
    sock: socket.socket | None = None
    try:
        infos = socket.getaddrinfo(probe_host, port, type=socket.SOCK_STREAM)
    except OSError:
        infos = []
    try:
        if infos:
            family, socktype, proto, _canon, sockaddr = infos[0]
            sock = socket.socket(family, socktype, proto)
            try:
                sock.bind(sockaddr)
            except OSError:
                return False
            return True
        family = socket.AF_INET6 if ":" in probe_host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.bind((probe_host, port))
        except OSError:
            return False
        return True
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _runs_dir_writable(runs_dir: Path) -> tuple[bool, str]:
    """确保 runs 目录存在且可写（写一个探针文件后删除）。"""
    try:
        runs_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建目录：{exc}"
    probe = runs_dir / f".write_check_{os.getpid()}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        try:
            probe.unlink()
        except OSError:
            pass
        return False, f"目录不可写：{exc}"
    return True, "可写"


def _count_samples(settings: Settings) -> tuple[int, str | None]:
    """读取样例清单，返回 (样例数量, 错误说明)。"""
    manifest = Path(settings.samples_dir) / "manifest.json"
    if not manifest.is_file():
        return 0, f"未找到样例清单：{manifest}"
    try:
        import json

        raw = json.loads(manifest.read_text(encoding="utf-8"))
        items = raw.get("samples") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return 0, "样例清单格式不正确（缺少 samples 数组）"
        existing = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            file_name = str(item.get("file") or "")
            if file_name and (Path(settings.samples_dir) / file_name).is_file():
                existing += 1
        return len(items), (None if existing == len(items) else f"{len(items) - existing} 个样例文件缺失")
    except (OSError, ValueError) as exc:
        return 0, f"样例清单解析失败：{exc}"


def _display_path(path: Path, root: Path) -> str:
    try:
        rel = Path(path).resolve().relative_to(Path(root).resolve())
        return rel.as_posix() or "."
    except (ValueError, OSError):
        return str(path)


def _browse_url(host: str, port: int) -> str:
    display_host = host.strip() or "127.0.0.1"
    if display_host in ("0.0.0.0", "::", "*"):
        display_host = "127.0.0.1"
    if ":" in display_host and not display_host.startswith("["):
        display_host = f"[{display_host}]"
    return f"http://{display_host}:{port}"


def _open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - 浏览器打开失败不影响服务
        pass


# --------------------------------------------------------------------------- --check
def check_environment(
    settings: Settings,
    *,
    fake: bool = False,
    host: str | None = None,
    port: int | None = None,
) -> int:
    """打印中文环境检查清单；关键项缺失返回 1，否则返回 0（不启动服务器）。"""
    host = host if host is not None else settings.host
    port = int(port if port is not None else settings.port)
    failures: list[str] = []
    warnings: list[str] = []

    def line(mark: str, title: str, detail: str) -> None:
        print(f"{mark} {title}: {detail}")

    print(f"页鸣 (MiniWorkBuddy) 环境检查（v{__version__}）")
    print("-" * 62)

    # 1) Python 版本
    version_text = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info >= MIN_PYTHON:
        line(OK_MARK, "Python 版本", f"{version_text}（要求 >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}）")
    else:
        message = f"{version_text}（要求 >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}，请升级 Python）"
        line(FAIL_MARK, "Python 版本", message)
        failures.append(f"Python 版本过低：{message}")

    # 2) 依赖
    missing = _detect_missing_dependencies()
    if not missing:
        names = "、".join(label for label, _ in REQUIRED_DEPENDENCIES)
        line(OK_MARK, "依赖", f"全部 {len(REQUIRED_DEPENDENCIES)} 项已安装（{names}）")
    else:
        line(FAIL_MARK, "依赖", f"缺少 {len(missing)} 项：{'、'.join(missing)}；请执行 pip install -e .")
        failures.append(f"缺少依赖：{'、'.join(missing)}")

    # 3) .env 与 LLM_API_KEY（绝不打印 Key 内容）
    env_path = Path(settings.repo_root) / ".env"
    if env_path.is_file():
        line(OK_MARK, ".env 文件", f"已找到（{_display_path(env_path, settings.repo_root)}）")
    else:
        line(WARN_MARK, ".env 文件", "未找到（可复制 .env.example 为 .env，或直接使用环境变量）")
        warnings.append(".env 文件不存在")

    if fake:
        line(OK_MARK, "LLM 配置", "离线演示模式（--fake）：使用 FakeLLM，无需 LLM_API_KEY")
    elif settings.llm_configured:
        line(
            OK_MARK,
            "LLM 配置",
            f"LLM_API_KEY 已配置（不显示内容）；模型 {settings.llm_model}；接口 {settings.llm_base_url}",
        )
    else:
        detail = "未配置 LLM_API_KEY（live 模式无法调用大模型；可改用 --fake 离线演示，或在 .env 中配置 LLM_API_KEY）"
        line(WARN_MARK, "LLM 配置", detail)
        warnings.append("未配置 LLM_API_KEY")

    # 4) 技能与样例
    try:
        from .skills.loader import SkillRegistry

        registry = SkillRegistry(settings.skills_dir)
        skills = registry.list()
        default_skill = registry.default()
        default_id = getattr(default_skill, "id", None) or "business-blue"
        if skills:
            names = "、".join(str(getattr(skill, "id", "?")) for skill in skills)
            line(OK_MARK, "技能", f"{len(skills)} 个（{names}）；默认 {default_id}")
        else:
            line(WARN_MARK, "技能", f"未加载到技能（{settings.skills_dir}）；将使用内置默认技能 {default_id}")
            warnings.append("未加载到技能")
        errors = getattr(registry, "errors", None) or []
        if errors:
            line(WARN_MARK, "技能加载告警", f"{len(errors)} 条：{str(errors[0])[:120]}")
            warnings.append("存在技能加载告警")
    except Exception as exc:  # noqa: BLE001 - 检查阶段不抛异常
        line(WARN_MARK, "技能", f"检查失败：{exc}")
        warnings.append(f"技能检查失败：{exc}")

    sample_count, sample_error = _count_samples(settings)
    if sample_count > 0 and sample_error is None:
        line(OK_MARK, "样例", f"{sample_count} 个（{_display_path(settings.samples_dir, settings.repo_root)}）")
    else:
        line(WARN_MARK, "样例", f"{sample_count} 个；{sample_error or '样例清单为空'}")
        warnings.append("样例不可用或为空")

    # 5) web 目录
    index_file = Path(settings.web_dir) / "index.html"
    if index_file.is_file():
        assets = [p.name for p in Path(settings.web_dir).iterdir() if p.is_file()]
        line(OK_MARK, "Web 目录", f"已找到 web/index.html（{len(assets)} 个文件：{'、'.join(sorted(assets))}）")
    else:
        line(WARN_MARK, "Web 目录", f"未找到 {index_file}；前端页面不可用，API 仍可用")
        warnings.append("web/index.html 不存在")

    # 6) runs 目录
    ok, detail = _runs_dir_writable(Path(settings.runs_dir))
    if ok:
        line(OK_MARK, "Runs 目录", f"{_display_path(Path(settings.runs_dir), settings.repo_root)}（{detail}）")
    else:
        line(FAIL_MARK, "Runs 目录", f"{settings.runs_dir}：{detail}")
        failures.append(f"Runs 目录不可用：{detail}")

    # 7) 端口占用
    if _port_available(host, port):
        line(OK_MARK, "端口", f"{host}:{port} 可用")
    else:
        line(WARN_MARK, "端口", f"{host}:{port} 已被占用；启动时可用 --port 指定其他端口")
        warnings.append(f"端口 {port} 已被占用")

    # 8) 运行模式提示
    print("-" * 62)
    if fake:
        print("运行模式: 离线演示（--fake），无需 API Key")
    elif settings.llm_configured:
        print("运行模式: 在线（真实大模型）")
    else:
        print("运行模式: 在线（未配置 LLM_API_KEY，实际调用会失败；建议改用 --fake 演示）")

    if failures:
        print(f"检查未通过：{len(failures)} 项关键问题")
        for item in failures:
            print(f"  - {item}")
        if warnings:
            print(f"另有 {len(warnings)} 项警告（不影响启动）")
        return 1
    if warnings:
        print(f"检查通过（有 {len(warnings)} 项警告，不影响启动）")
        for item in warnings:
            print(f"  - {item}")
    else:
        print("检查通过，全部项目正常")
    route = " --fake" if fake else ""
    print(f"可运行: python -m miniworkbuddy{route}   （加 --check 可再次检查）")
    return 0


# --------------------------------------------------------------------------- argparse
def _port_type(value: str) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(f"端口必须是 1-65535 的整数：{value}") from exc
    if not (1 <= number <= 65535):
        raise argparse.ArgumentTypeError(f"端口必须在 1-65535 之间：{value}")
    return number


def build_parser(settings: Settings) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="miniworkbuddy",
        description="页鸣 (MiniWorkBuddy)：一句话生成 PPT 的本地智能助手（Plan-Execute-Replan）",
        epilog="示例：python -m miniworkbuddy --fake    # 离线演示，无需 API Key",
    )
    parser.add_argument("--host", default=settings.host, help=f"监听地址（默认 {settings.host}，可用 HOST 环境变量覆盖）")
    parser.add_argument(
        "--port",
        type=_port_type,
        default=settings.port,
        help=f"监听端口（默认 {settings.port}，可用 PORT 环境变量覆盖）",
    )
    parser.add_argument("--fake", action="store_true", help="离线演示模式：使用 FakeLLM，无需 API Key")
    parser.add_argument("--check", action="store_true", help="只做环境检查后退出，不启动服务器")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    return parser


# --------------------------------------------------------------------------- main
def main(argv: Sequence[str] | None = None) -> int:
    """命令行主入口；返回进程退出码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - 部分流不支持 reconfigure
            pass

    settings = Settings.load()
    parser = build_parser(settings)
    args = parser.parse_args(list(argv) if argv is not None else None)

    host = str(args.host or settings.host)
    port = int(args.port if args.port is not None else settings.port)

    if args.check:
        return check_environment(settings, fake=bool(args.fake), host=host, port=port)

    mode = "fake" if args.fake else "live"
    try:
        import uvicorn

        from .server.app import create_app
    except Exception as exc:  # noqa: BLE001 - 依赖/代码异常给出可读提示
        print(f"{FAIL_MARK} 无法启动：{exc}", file=sys.stderr)
        print("请先运行 python -m miniworkbuddy --check 检查环境。", file=sys.stderr)
        return 1

    try:
        app = create_app(settings, mode=mode)
    except Exception as exc:  # noqa: BLE001
        print(f"{FAIL_MARK} 初始化应用失败：{exc}", file=sys.stderr)
        return 1

    url = _browse_url(host, port)
    print(f"页鸣 (MiniWorkBuddy) v{__version__}")
    print(f"  运行模式：{'离线演示（FakeLLM，无需 API Key）' if mode == 'fake' else '在线（真实大模型）'}")
    print(f"  访问地址：{url}")
    print("  按 Ctrl+C 停止服务")
    sys.stdout.flush()

    if settings.auto_open_browser and not args.no_browser:
        timer = threading.Timer(0.8, _open_browser, args=[url])
        timer.daemon = True
        timer.start()

    try:
        uvicorn.run(app, host=host, port=port, log_level="info")
    except KeyboardInterrupt:
        print("\n已停止服务。")
        return 0
    except OSError as exc:
        print(f"{FAIL_MARK} 启动失败：无法监听 {host}:{port}（端口可能被占用）：{exc}", file=sys.stderr)
        return 1
    print("已停止服务。")
    return 0


__all__ = ["main", "check_environment", "build_parser", "MIN_PYTHON", "REQUIRED_DEPENDENCIES"]
