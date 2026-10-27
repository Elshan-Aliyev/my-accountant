import pytest


@pytest.fixture(autouse=True)
def disposable_storage(tmp_path, monkeypatch):
    """Every test writes evidence and backups under its own temporary directory, never real app data."""
    monkeypatch.setenv("ACCOUNTING_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("ACCOUNTING_BACKUP_DIR", str(tmp_path / "backups"))
