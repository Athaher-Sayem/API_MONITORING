#!/usr/bin/env python3
"""Build the React dashboard into apimon/web so the wheel ships with static assets."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
WEB_OUT = ROOT / "apimon" / "web"


def _npm() -> str:
    if os.name == "nt":
        return shutil.which("npm.cmd") or shutil.which("npm") or "npm.cmd"
    return shutil.which("npm") or "npm"


def main() -> int:
    npm = _npm()
    if not (FRONTEND / "node_modules").exists():
        subprocess.run([npm, "ci"], cwd=FRONTEND, check=True)
    subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)
    index = WEB_OUT / "index.html"
    if not index.exists():
        print(f"Frontend build did not produce {index}", file=sys.stderr)
        return 1
    print(f"Frontend built into {WEB_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
