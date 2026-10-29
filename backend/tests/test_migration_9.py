import hashlib
import sqlite3

import pytest

import accounting.db as db
from accounting.db import connect, migrate

PERSONAL, BUSINESS = "default-personal", "default-business"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def v8_database(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 8)
    path = tmp_path / "v8.sqlite3"
    connection = connect(path)
    migrate(connection)
    connection.executescript(
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('a','default-personal','Synthetic A','synthetic a','chequing','CAD');"
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('b','default-personal','Synthetic B','synthetic b','savings','CAD');"
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('c','default-business','Synthetic C','synthetic c','chequing','CAD');"
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,withdrawal_hst_minor,deposit_hst_minor) "
        "VALUES ('out','default-personal','a','2026-06-01','Synthetic Out',50000,0);"
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,withdrawal_hst_minor,deposit_hst_minor) "
        "VALUES ('in','default-personal','b','2026-06-02','Synthetic In',0,50000);"
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,withdrawal_hst_minor,deposit_hst_minor) "
        "VALUES ('in2','default-personal','b','2026-06-03','Synthetic In Two',0,50000);"
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,withdrawal_hst_minor,deposit_hst_minor) "
        "VALUES ('biz','default-business','c','2026-06-02','Synthetic Business In',0,50000);")
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    return connection, path


def versions(connection):
    return [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def link(connection, link_id, out_id, in_id, status="confirmed", scope=PERSONAL):
    connection.execute("INSERT INTO transfer_links(id,scope_id,out_transaction_id,in_transaction_id,status) VALUES (?,?,?,?,?)",
                       (link_id, scope, out_id, in_id, status))


def test_fresh_database_reaches_version_9_with_transfer_links():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    assert db.SCHEMA_VERSION >= 9 and versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert {"id", "scope_id", "out_transaction_id", "in_transaction_id", "status", "created_at", "updated_at"} <= {
        r[1] for r in connection.execute("PRAGMA table_info(transfer_links)")}


def test_existing_data_is_preserved_and_nothing_is_linked(tmp_path, monkeypatch):
    connection, _ = v8_database(tmp_path, monkeypatch)
    tables = ("bank_accounts", "transactions", "audit_events")
    columns = {t: [d[0] for d in connection.execute(f"SELECT * FROM {t} LIMIT 0").description] for t in tables}
    before = {t: [tuple(r) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert len(list((tmp_path / "backups").glob(f"*pre-v{db.SCHEMA_VERSION}*.json"))) == 1
    assert {t: [tuple(r[c] for c in columns[t]) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables} == before
    assert connection.execute("SELECT COUNT(*) FROM transfer_links").fetchone()[0] == 0  # no transfer is assumed for history
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_failure_before_commit_leaves_database_byte_identical(tmp_path, monkeypatch):
    connection, path = v8_database(tmp_path, monkeypatch)
    before = sha(path)
    monkeypatch.setattr(db, "_verify_transfer_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, 9))
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='transfer_links'").fetchone()[0] == 0
    connection.close()
    assert sha(path) == before


def test_database_guards_transfer_links(tmp_path, monkeypatch):
    connection, _ = v8_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    link(connection, "l1", "out", "in")
    connection.commit()
    failures = [
        lambda: link(connection, "x1", "out", "biz"),  # the other leg is in another scope
        lambda: link(connection, "x2", "biz", "in", scope=BUSINESS),
        lambda: link(connection, "x3", "out", "out"),  # a transaction cannot be both legs
        lambda: link(connection, "x4", "out", "in2"),  # 'out' is already in a confirmed transfer
        lambda: link(connection, "x5", "out", "in", "dismissed"),  # the pair already has an active decision
        lambda: link(connection, "x6", "out", "in", "withdrawn"),  # links are created confirmed or dismissed
        lambda: link(connection, "x7", "out", "missing"),
        lambda: connection.execute("DELETE FROM transfer_links WHERE id = 'l1'"),
        lambda: connection.execute("UPDATE transfer_links SET in_transaction_id = 'in2' WHERE id = 'l1'"),
        lambda: connection.execute("UPDATE transfer_links SET scope_id = 'default-business' WHERE id = 'l1'"),
        lambda: connection.execute("UPDATE transfer_links SET status = 'dismissed' WHERE id = 'l1'"),
    ]
    for attempt in failures:
        with pytest.raises(sqlite3.IntegrityError):
            attempt()
        connection.rollback()
    connection.execute("UPDATE transfer_links SET status = 'withdrawn' WHERE id = 'l1'")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE transfer_links SET status = 'confirmed' WHERE id = 'l1'")  # withdrawn is final
    connection.rollback()
    connection.execute("UPDATE transfer_links SET status = 'withdrawn' WHERE id = 'l1'")
    link(connection, "l2", "out", "in2")  # once withdrawn, the leg can be confirmed with another partner
    connection.commit()
    assert [tuple(r) for r in connection.execute("SELECT id, status FROM transfer_links ORDER BY rowid")] == [("l1", "withdrawn"), ("l2", "confirmed")]
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
