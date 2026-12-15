"""真实大模型 API 端到端冒烟脚本（需要 .env 中配置 LLM_API_KEY）。

不启动 Web 服务器，直接驱动 ``TaskManager`` 完成一次真实任务：
分析样例数据 → 生成大纲 → 撰写幻灯片 → 模型自审 → 渲染 PPTX/预览 → 校验
（如模型给出 high/medium 审校问题或校验错误，会自动进入修复轮）。

用法（在仓库根目录）::

    .venv\\Scripts\\python.exe scripts\\live_smoke.py
    .venv\\Scripts\\python.exe scripts\\live_smoke.py --sample ai_survey --instruction "帮我做一份大学生 AI 工具使用调研的课程答辩 PPT，12 页，学术风格。"
    .venv\\Scripts\\python.exe scripts\\live_smoke.py --runs-dir runs_live_smoke --timeout 420

脚本默认自动拒绝所有二次确认请求（避免无人值守时阻塞）；
运行产物写入 ``--runs-dir``（默认 ``runs_live_smoke``，已被 .gitignore 忽略）。
退出码：0=任务成功，1=任务失败/超时/未配置 API Key。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from miniworkbuddy import __version__  # noqa: E402
from miniworkbuddy.config import Settings  # noqa: E402
from miniworkbuddy.core.manager import TaskManager  # noqa: E402

TERMINAL = ("completed", "failed", "cancelled")

DEFAULT_INSTRUCTION = "帮我做一份 2026 年第三季度新能源汽车市场分析汇报，10 页左右，用商务风。"


async def _wait_terminal(manager: TaskManager, tid: str, timeout: float) -> dict[str, Any]:
    """轮询任务直到终态；期间自动拒绝确认请求（无人值守场景）。"""
    deadline = time.monotonic() + timeout
    denied: set[str] = set()
    while time.monotonic() < deadline:
        found = manager.store.find_task(tid)
        if found is None:
            raise RuntimeError(f"任务不存在：{tid}")
        _session, task, _task_dir = found
        confirm = task.get("confirm")
        if confirm and confirm.get("confirm_id") not in denied:
            denied.add(confirm["confirm_id"])
            try:
                await manager.confirm(tid, confirm["confirm_id"], approved=False)
                print(f"  [确认请求] {confirm.get('title')} → 已自动拒绝（无人值守）")
            except Exception as exc:  # pragma: no cover - 竞态兜底
                print(f"  [确认请求] 处理失败：{exc}")
        if task["status"] in TERMINAL:
            return task
        await asyncio.sleep(0.25)
    raise TimeoutError(f"任务未在 {timeout:.0f}s 内结束")


async def _run(args: argparse.Namespace) -> int:
    settings = Settings.load(overrides={"runs_dir": args.runs_dir})
    if not settings.llm_configured:
        print("[失败] 未配置 LLM_API_KEY：请先按 .env.example 创建 .env 并填入真实 API Key。")
        return 1

    print(f"MiniWorkBuddy v{__version__} · 真实 API 冒烟")
    print(f"  模型：{settings.llm_model}  接口：{settings.llm_base_url}")
    print(f"  样例：{args.sample}  运行目录：{args.runs_dir}")
    print(f"  指令：{args.instruction}")

    manager = TaskManager(settings, mode="live")
    manager.recover()
    started = time.monotonic()
    task = await manager.create_task(instruction=args.instruction, sample_ids=[args.sample])
    tid, sid = task["id"], task["session_id"]
    print(f"\n任务已创建：{tid}（会话 {sid}），等待执行…")

    try:
        done = await _wait_terminal(manager, tid, args.timeout)
    except TimeoutError as exc:
        print(f"\n[失败] {exc}")
        return 1
    elapsed = time.monotonic() - started

    events = manager.store.read_events(sid, tid, 0)
    print(f"\n状态：{done['status']}（{elapsed:.1f}s，{len(events)} 个事件）")
    if done.get("error"):
        print(f"错误：{done['error']}（code={done.get('error_code')}）")

    print("\n步骤：")
    for step in done.get("steps", []):
        mark = "✓" if step["status"] == "done" else ("↷" if step["status"] == "skipped" else "✗")
        extra = f"（共尝试 {step['attempts']} 次）" if step.get("attempts", 1) > 1 else ""
        repair = "（修复轮）" if step.get("repair") else ""
        print(f"  {mark} {step['id']:<6} {step['tool']:<16} {step['status']:<7} {step.get('summary', '')}{extra}{repair}")

    print("\n产物（点击可查看/下载）：")
    for art in done.get("artifacts", []):
        print(f"  - {art['kind']:<8} {art['label']}  →  {art['path']}  ({art.get('size', 0)} 字节, v{art.get('version')})")

    validation = done.get("validation") or {}
    review = done.get("review") or {}
    print(f"\n校验：ok={validation.get('ok')}  问题 {len(validation.get('issues', []))} 个  修复轮次={len(validation.get('repairs', []))}")
    print(f"审校：verdict={review.get('verdict')}  score={review.get('score')}  问题 {len(review.get('issues', []))} 个")
    print(f"计划重规划：{done.get('replans', 0)} 次   修复轮：{done.get('repair_rounds', 0)} 轮   时长：{done.get('duration_ms')} ms")
    session_dir = manager.store.session_dir(sid)
    print(f"会话目录：{session_dir}")
    print(f"会话产物：{session_dir / 'outputs'}")

    if done["status"] != "completed":
        print("\n[失败] 任务未成功完成")
        return 1
    print("\n[通过] 真实 API 全链路冒烟成功")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MiniWorkBuddy 真实 API 端到端冒烟")
    parser.add_argument("--sample", default="ev_sales_q3", help="样例 id（manifest.json 中的 id；传空字符串表示不带样例）")
    parser.add_argument("--instruction", default=DEFAULT_INSTRUCTION, help="一句话需求")
    parser.add_argument("--runs-dir", default="runs_live_smoke", help="运行目录（会话/任务/产物写入位置）")
    parser.add_argument("--timeout", type=float, default=420.0, help="等待任务完成的超时秒数")
    args = parser.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
