"""tools/updater_manifest.py writes latest.json, the file the app's "Check for updates" reads from GitHub."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_tool():
    spec = importlib.util.spec_from_file_location("updater_manifest", ROOT / "tools" / "updater_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def installer(tmp_path, name="Accounting-Intelligence_0.5.1_x64_en-US.msi", signature="dW50cnVzdGVk\n"):
    msi = tmp_path / name
    msi.write_bytes(b"msi")
    (tmp_path / f"{name}.sig").write_text(signature, encoding="utf-8")
    return msi


def test_the_manifest_points_at_the_tagged_release_asset_and_carries_the_signature(tmp_path):
    tool = load_tool()
    manifest = tool.manifest("0.5.1", installer(tmp_path), "owner/repo", "- Fix: dates", "2026-11-25T10:00:00Z")
    assert manifest == {
        "version": "0.5.1",
        "notes": "- Fix: dates",
        "pub_date": "2026-11-25T10:00:00Z",
        "platforms": {"windows-x86_64": {
            "signature": "dW50cnVzdGVk",
            "url": "https://github.com/owner/repo/releases/download/v0.5.1/Accounting-Intelligence_0.5.1_x64_en-US.msi",
        }},
    }


def test_an_installer_without_a_signature_is_refused(tmp_path):
    tool = load_tool()
    msi = installer(tmp_path)
    (tmp_path / f"{msi.name}.sig").unlink()
    with pytest.raises(SystemExit, match="signature"):
        tool.manifest("0.5.1", msi, "owner/repo", "", "2026-11-25T10:00:00Z")


def test_a_file_name_github_would_rename_is_refused(tmp_path):
    # GitHub turns spaces in asset names into dots, so the URL in the manifest would not exist.
    tool = load_tool()
    with pytest.raises(SystemExit, match="space"):
        tool.manifest("0.5.1", installer(tmp_path, name="Accounting Intelligence_0.5.1_x64_en-US.msi"), "owner/repo", "", "2026-11-25T10:00:00Z")


def test_the_version_must_match_the_installer_name(tmp_path):
    tool = load_tool()
    with pytest.raises(SystemExit, match="0.5.2"):
        tool.manifest("0.5.2", installer(tmp_path), "owner/repo", "", "2026-11-25T10:00:00Z")


def test_the_command_writes_json(tmp_path):
    tool = load_tool()
    msi = installer(tmp_path)
    notes = tmp_path / "notes.md"
    notes.write_text("- Fix: dates\n", encoding="utf-8")
    out = tmp_path / "latest.json"
    assert tool.main(["--version", "0.5.1", "--msi", str(msi), "--repo", "owner/repo", "--notes-file", str(notes), "--out", str(out)]) == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["version"] == "0.5.1" and written["notes"] == "- Fix: dates"
    assert written["pub_date"].endswith("Z")
