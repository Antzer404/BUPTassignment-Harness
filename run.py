"""一键启动入口：``python run.py [--fake] [--check] [--port 9000] ...``。

等价于 ``PYTHONPATH=src python -m miniworkbuddy``，不需要先安装本包；
同时也支持 ``pip install -e .`` 后的 ``miniworkbuddy`` 命令。

用法::

    python run.py              # 在线模式（读取 .env / 环境变量里的 LLM_API_KEY）
    python run.py --fake       # 离线演示模式：FakeLLM，无需 API Key
    python run.py --check      # 只做环境检查，不启动服务器
    python run.py --port 9000 --no-browser
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from miniworkbuddy.cli import main  # noqa: E402  （先补 sys.path 再导入）

if __name__ == "__main__":
    raise SystemExit(main())
