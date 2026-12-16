"""Run from the repository root on the target OS."""

import os
import shutil
import subprocess
import sys

args = [
    sys.executable,
    "-m",
    "PyInstaller",
    "--noconfirm",
    "--onedir",
    "--name",
    "engine",
    "--paths",
    "src",
    "--collect-all",
    "uvicorn",
    "--collect-all",
    "pptx",
    "--collect-all",
    "python_multipart",
    "--hidden-import",
    "openpyxl",
]
for path in ["web", "skills", "data/samples"]:
    args.extend(["--add-data", path + os.pathsep + path])
subprocess.run([*args, "desktop/engine.py"], check=True)
if sys.platform == "darwin":
    subprocess.run(["sips", "-z", "512", "512", "web/yeming.png", "--out", "desktop/icon.png"], check=True)
subprocess.run([shutil.which("npx"), "electron-builder", "--publish", "never"], check=True)
