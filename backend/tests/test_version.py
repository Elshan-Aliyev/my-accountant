"""The version must be the same in every file that carries it (tools/version.py)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_tool():
    spec = importlib.util.spec_from_file_location("version_tool", ROOT / "tools" / "version.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_file_carries_the_same_version():
    tool = load_tool()
    found = tool.versions()
    assert set(found.values()) == {tool.current()}, found


def test_the_api_reports_that_version():
    from accounting.main import app
    assert app.version == load_tool().current()
