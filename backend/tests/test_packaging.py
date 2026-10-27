import importlib.util
from pathlib import Path

import launcher

ROOT = Path(__file__).resolve().parents[2]


def load_build_script():
    spec = importlib.util.spec_from_file_location("build_backend", ROOT / "tools" / "build_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_self_check_loads_native_modules_without_a_runtime_endpoint(monkeypatch):
    monkeypatch.delenv("ACCOUNTING_BIND_HOST", raising=False)
    monkeypatch.delenv("ACCOUNTING_BIND_PORT", raising=False)
    assert launcher.main(["--self-check"]) is None


def test_build_includes_conda_native_library_directory(tmp_path):
    library_bin = tmp_path / "Library" / "bin"
    library_bin.mkdir(parents=True)
    assert load_build_script().native_library_dirs(tmp_path) == [library_bin]


def test_build_adds_no_directory_for_standard_python_layout(tmp_path):
    assert load_build_script().native_library_dirs(tmp_path) == []
