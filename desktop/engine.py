"""Desktop-only sidecar. The parent sends configuration through a private pipe."""

import json
import secrets
import socket
import sys
import threading
from pathlib import Path

import uvicorn
from fastapi.responses import Response

from miniworkbuddy.config import Settings
from miniworkbuddy.server.app import create_app


def main():
    config = json.loads(sys.stdin.buffer.readline())
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    settings = Settings.load(
        load_env=False,
        overrides={
            "repo_root": root,
            "web_dir": root / "web",
            "skills_dir": root / "skills",
            "samples_dir": root / "data/samples",
            "data_dir": root / "data",
            "runs_dir": Path(config["runs"]),
            "llm_timeout_seconds": config.get("timeout", 90),
            "llm_max_retries": config.get("retries", 3),
            "max_repair_rounds": config.get("repairs", 2),
            "max_replans": config.get("replans", 2),
            "enable_review": config.get("review", True),
            "llm_api_key": config.get("key", ""),
            "llm_model": config.get("model") or "deepseek-flash",
            "llm_base_url": config.get("url") or "https://api.deepseek.com",
        },
    )
    app = create_app(settings, mode="live" if settings.llm_api_key else "fake")
    token = config["token"]

    @app.middleware("http")
    async def desktop_only(request, call_next):
        if not secrets.compare_digest(request.headers.get("x-yeming", ""), token):
            return Response(status_code=403)
        return await call_next(request)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))

        def stop_on_eof():
            sys.stdin.buffer.read()
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        print(f"PORT={sock.getsockname()[1]}", flush=True)
        server.run(sockets=[sock])


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    main()
