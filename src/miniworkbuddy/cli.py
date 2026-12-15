"""命令行入口：``miniworkbuddy`` 命令与 ``python -m miniworkbuddy`` 共用。"""

from __future__ import annotations

from collections.abc import Sequence

from .run import main as _run_main


def main(argv: Sequence[str] | None = None) -> int:
    """转发到 :func:`miniworkbuddy.run.main`，返回进程退出码。"""
    return int(_run_main(argv) or 0)


if __name__ == "__main__":  # pragma: no cover - 方便 ``python -m miniworkbuddy.cli``
    raise SystemExit(main())
