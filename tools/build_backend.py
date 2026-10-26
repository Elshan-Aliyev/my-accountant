"""Build the Windows FastAPI backend as a single bundled sidecar executable."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"


def main() -> None:
    if VENV_PYTHON.is_file() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
        environment = os.environ.copy()
        environment["ACCOUNTING_PYINSTALLER_CHILD"] = "1"
        result = subprocess.run([str(VENV_PYTHON), str(Path(__file__).resolve())], cwd=ROOT, env=environment)
        raise SystemExit(result.returncode)

    try:
        import PyInstaller.__main__
    except ImportError as exc:
        raise SystemExit('Install build dependencies with: python -m pip install -e ".[dev,build]"') from exc

    output = ROOT / "build" / "backend"
    work = ROOT / "build" / "pyinstaller"
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    args = [
        "--noconfirm", "--clean", "--onefile", "--noconsole",
        "--name", "accounting-backend",
        "--distpath", str(output), "--workpath", str(work / "work"),
        "--specpath", str(work), "--paths", str(ROOT / "backend"),
    ]
    for package in ("fastapi", "starlette", "uvicorn", "pypdfium2", "openpyxl", "xlrd", "PIL", "pytesseract"):
        args.extend(["--collect-all", package])
    args.append(str(ROOT / "backend" / "launcher.py"))
    PyInstaller.__main__.run(args)
    executable = output / "accounting-backend.exe"
    if not executable.is_file() or executable.stat().st_size < 1_000_000:
        raise SystemExit("Backend packaging did not produce a complete executable")
    print(f"Built bundled backend: {executable.name} ({executable.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
