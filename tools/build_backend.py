"""Build the Windows FastAPI backend as a single bundled sidecar executable."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"


def native_library_dirs(base_prefix: str | Path) -> list[Path]:
    """Conda keeps OpenSSL and libffi DLLs in Library\\bin, which PyInstaller only finds via PATH."""
    library_bin = Path(base_prefix) / "Library" / "bin"
    return [library_bin] if library_bin.is_dir() else []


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
    extra_dirs = [str(path) for path in native_library_dirs(sys.base_prefix)]
    os.environ["PATH"] = os.pathsep.join([*extra_dirs, os.environ.get("PATH", "")])
    args = [
        "--noconfirm", "--clean", "--onefile", "--noconsole", "--disable-windowed-traceback",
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
    check = subprocess.run([str(executable), "--self-check"], cwd=output, timeout=120)
    if check.returncode != 0:
        raise SystemExit(f"Packaged backend failed its native-module self-check (exit {check.returncode})")
    print(f"Built bundled backend: {executable.name} ({executable.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
