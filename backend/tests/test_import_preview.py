"""Folder import requires a read-only preview and an explicit confirmation bound to that preview."""
import hashlib
import sqlite3
import uuid

import pytest
from test_staged_review import BUSINESS, HEADER, NOT_FOUND, PERSONAL, api  # noqa: F401  (``api`` is a fixture)

import accounting.imports as imports

ROWS = HEADER + "2026-09-01,Synthetic Preview A,TEST-PV,1.00,\n2026-09-02,Synthetic Preview B,TEST-PV,,2.00\n"


def folder(tmp_path, files=None, name=None):
    target = tmp_path / (name or f"preview-{uuid.uuid4().hex[:8]}")
    target.mkdir()
    for file_name, content in (files if files is not None else {"statement.csv": ROWS}).items():
        (target / file_name).write_text(content, encoding="utf-8")
    return target


def preview(client, scope, path):
    return client.post(f"/scopes/{scope}/imports/preview", json={"selected_folder": str(path)})


def scan(client, scope, path, token):
    return client.post(f"/scopes/{scope}/imports/scan", json={"selected_folder": str(path), "preview_token": token})


def state(db_path, tmp_path):
    connection = sqlite3.connect(db_path)
    tables = [r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    data = {t: connection.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall() for t in tables}
    connection.close()
    evidence = tmp_path / "evidence"
    data["evidence_files"] = sorted(p.relative_to(evidence).as_posix() for p in evidence.rglob("*") if p.is_file()) if evidence.exists() else []
    return data


def test_preview_reports_the_real_folder_and_counts_and_writes_nothing(api):
    client, db_path, tmp_path = api
    target = folder(tmp_path, {"statement.csv": ROWS, "notes.txt": "not a statement"})
    before = state(db_path, tmp_path)
    response = preview(client, PERSONAL, target)
    assert response.status_code == 200
    body = response.json()
    assert body["scope_id"] == PERSONAL and body["folder"] == str(target.resolve())
    assert (body["file_count"], body["supported_count"], body["large_folder"]) == (2, 1, False)
    assert body["total_bytes"] == sum(p.stat().st_size for p in target.iterdir()) and len(body["preview_token"]) == 64
    assert state(db_path, tmp_path) == before  # no batch, rows, audit events or evidence: cancelling leaves nothing behind


def test_scan_requires_a_matching_preview_token(api):
    client, db_path, tmp_path = api
    target = folder(tmp_path)
    before = state(db_path, tmp_path)
    assert client.post(f"/scopes/{PERSONAL}/imports/scan", json={"selected_folder": str(target)}).status_code == 422
    refused = scan(client, PERSONAL, target, "0" * 64)
    assert refused.status_code == 409 and "preview" in refused.json()["detail"].lower()
    assert state(db_path, tmp_path) == before


def test_confirmed_preview_imports_exactly_that_folder(api):
    client, db_path, tmp_path = api
    target = folder(tmp_path)
    shown = preview(client, BUSINESS, target).json()
    batch = scan(client, BUSINESS, target, shown["preview_token"])
    assert batch.status_code == 200
    batch = batch.json()
    assert batch["selected_folder"] == shown["folder"] and batch["file_count"] == shown["file_count"]
    processed = client.post(f"/scopes/{BUSINESS}/imports/{batch['id']}/process").json()
    assert processed["record_count"] == 2
    copies = list((tmp_path / "evidence" / BUSINESS).glob("*.evidence"))
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in copies] == [hashlib.sha256((target / "statement.csv").read_bytes()).hexdigest()]


def test_a_different_folder_cannot_use_another_folders_preview(api):
    client, db_path, tmp_path = api
    shown, other = folder(tmp_path), folder(tmp_path)
    token = preview(client, PERSONAL, shown).json()["preview_token"]
    before = state(db_path, tmp_path)
    assert scan(client, PERSONAL, other, token).status_code == 409
    assert state(db_path, tmp_path) == before


@pytest.mark.parametrize("change", ["add", "modify", "remove"])
def test_changed_files_after_preview_require_a_fresh_preview(api, change):
    client, db_path, tmp_path = api
    target = folder(tmp_path, {"statement.csv": ROWS, "second.csv": ROWS.replace("Preview", "Second")})
    token = preview(client, PERSONAL, target).json()["preview_token"]
    if change == "add":
        (target / "third.csv").write_text(ROWS.replace("Preview", "Third"), encoding="utf-8")
    elif change == "modify":
        (target / "second.csv").write_text(ROWS.replace("Preview", "Changed") + "2026-09-03,Synthetic Extra,TEST-PV,3.00,\n", encoding="utf-8")
    else:
        (target / "second.csv").unlink()
    before = state(db_path, tmp_path)
    refused = scan(client, PERSONAL, target, token)
    assert refused.status_code == 409 and refused.json()["detail"] == "The folder changed after it was previewed. Review it again before importing."
    assert state(db_path, tmp_path) == before
    fresh = preview(client, PERSONAL, target).json()
    assert scan(client, PERSONAL, target, fresh["preview_token"]).status_code == 200


def test_a_preview_is_bound_to_its_scope(api):
    client, db_path, tmp_path = api
    target = folder(tmp_path)
    token = preview(client, PERSONAL, target).json()["preview_token"]
    before = state(db_path, tmp_path)
    assert scan(client, BUSINESS, target, token).status_code == 409
    assert state(db_path, tmp_path) == before


def test_an_empty_folder_previews_as_zero_files(api):
    client, db_path, tmp_path = api
    body = preview(client, PERSONAL, folder(tmp_path, {})).json()
    assert (body["file_count"], body["supported_count"]) == (0, 0)


def test_large_folders_are_flagged_and_oversized_ones_refused_without_writing(api, monkeypatch):
    client, db_path, tmp_path = api
    monkeypatch.setattr(imports, "LARGE_FOLDER_FILES", 3)
    monkeypatch.setattr(imports, "MAX_FILES_PER_SCAN", 5)
    assert preview(client, PERSONAL, folder(tmp_path, {f"s{i}.csv": ROWS for i in range(4)})).json()["large_folder"] is True
    before = state(db_path, tmp_path)
    refused = preview(client, PERSONAL, folder(tmp_path, {f"s{i}.csv": ROWS for i in range(6)}))
    assert refused.status_code == 400 and refused.json()["detail"] == "Folder contains more than 5 files"
    assert state(db_path, tmp_path) == before


def test_junctions_cannot_pull_outside_files_into_a_preview_or_import(api):
    _winapi = pytest.importorskip("_winapi")
    client, db_path, tmp_path = api
    outside = folder(tmp_path, {"outside.csv": ROWS.replace("Preview", "Outside")}, name="outside")
    target = folder(tmp_path)
    _winapi.CreateJunction(str(outside), str(target / "linked"))
    shown = preview(client, PERSONAL, target).json()
    assert shown["file_count"] == 1  # the junction's contents are not counted
    batch = scan(client, PERSONAL, target, shown["preview_token"]).json()
    assert [f["relative_path"] for f in batch["files"]] == ["statement.csv"]


def test_a_selected_junction_previews_as_its_real_location(api):
    _winapi = pytest.importorskip("_winapi")
    client, _, tmp_path = api
    real = folder(tmp_path, name="real-location")
    _winapi.CreateJunction(str(real), str(tmp_path / "shortcut-folder"))
    assert preview(client, PERSONAL, tmp_path / "shortcut-folder").json()["folder"] == str(real.resolve())


def test_duplicate_detection_still_works_through_preview(api):
    client, _, tmp_path = api
    target = folder(tmp_path)
    first = scan(client, PERSONAL, target, preview(client, PERSONAL, target).json()["preview_token"]).json()
    client.post(f"/scopes/{PERSONAL}/imports/{first['id']}/process")
    again = scan(client, PERSONAL, target, preview(client, PERSONAL, target).json()["preview_token"]).json()
    assert [f["status"] for f in again["files"]] == ["duplicate"]


def test_unknown_scope_or_folder_writes_nothing(api):
    client, db_path, tmp_path = api
    before = state(db_path, tmp_path)
    assert (preview(client, "no-such-scope", folder(tmp_path)).status_code, preview(client, "no-such-scope", tmp_path).json()) == (404, NOT_FOUND)
    missing = preview(client, PERSONAL, tmp_path / "missing")
    assert (missing.status_code, missing.json()) == (404, {"detail": "Selected folder was not found"})
    assert state(db_path, tmp_path) == before
