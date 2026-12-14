#!/usr/bin/env python3
"""Start the Local Voice Chat backend in a detached process group (macOS-safe)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PID_FILE = Path("/tmp/lvc-backend.pid")
LOG_FILE = Path("/tmp/lvc-backend.log")


def main() -> int:
    subprocess.run(["pkill", "-f", "uvicorn app.main:app"], check=False)
    time.sleep(0.8)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    python = BACKEND / ".venv/bin/python"
    if not python.exists():
        print("Missing backend/.venv — create it first", file=sys.stderr)
        return 1

    log = open(LOG_FILE, "a", buffering=1)
    log.write(f"\n===== start-backend {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
    proc = subprocess.Popen(
        [
            str(python),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8787",
        ],
        cwd=str(BACKEND),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    PID_FILE.write_text(str(proc.pid))
    print(f"started pid={proc.pid}")

    for i in range(40):
        time.sleep(0.5)
        if proc.poll() is not None:
            print("backend exited early; see /tmp/lvc-backend.log", file=sys.stderr)
            return 1
        try:
            with urllib.request.urlopen("http://127.0.0.1:8787/health", timeout=2) as r:
                print(r.read().decode()[:240])
                return 0
        except Exception:
            continue
    print("timeout waiting for /health", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
