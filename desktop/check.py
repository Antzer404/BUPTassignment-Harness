"""Verify the frozen engine inside the staged application, without external API calls."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

pattern = "*.app/Contents/Resources/engine/engine" if sys.platform == "darwin" else "resources/engine/engine.exe"
exe = next(Path("release").rglob(pattern)).resolve()
with tempfile.TemporaryDirectory() as tmp:
    child = subprocess.Popen([str(exe)], cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        token = secrets.token_hex()
        child.stdin.write((json.dumps({"token": token, "runs": tmp}) + "\n").encode())
        child.stdin.flush()
        line = child.stdout.readline().decode().strip()
        assert line.startswith("PORT="), line
        url = "http://127.0.0.1:" + line.split("=")[1]
        with httpx.Client(base_url=url, trust_env=False) as client:
            for _ in range(100):
                try:
                    assert client.get("/").status_code == 403
                    break
                except httpx.ConnectError:
                    time.sleep(0.2)
            client.headers["x-yeming"] = token
            assert "页鸣" in client.get("/").text
            assert client.get("/api/health").json()["skills_count"] >= 5
            task = client.post("/api/tasks", json={"instruction": "校园生活，6页"}).json()["task"]
            for _ in range(120):
                result = client.get("/api/tasks/" + task["id"]).json()["task"]
                if result["status"] in ("completed", "failed"):
                    break
                time.sleep(0.5)
            assert result["status"] == "completed", result.get("error")
            art = next(a for a in result["artifacts"] if a["kind"] == "pptx")
            assert client.get("/api/artifacts/" + art["id"] + "/download").content.startswith(b"PK")
            print("Packaged engine: PPTX generation and download passed")
    finally:
        child.stdin.close()
        child.wait(timeout=20)

# Exercise Electron itself in CI, including the webRequest authentication hook.
if os.environ.get("CI") == "true":
    ui = exe.parents[2] / "MacOS/Yeming" if sys.platform == "darwin" else exe.parents[2] / "Yeming.exe"
    marker = Path("release/window-ready").resolve()
    marker.unlink(missing_ok=True)
    proc = subprocess.run([str(ui), "--yeming-smoke"], env={**os.environ, "YEMING_READY": str(marker)}, timeout=120)
    assert proc.returncode == 0 and marker.read_text() == "ready"
    print("Electron window loaded and authenticated")
