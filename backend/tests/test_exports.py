"""Sprint 8: deterministic CSV export of the posted register (12 columns, one currency, exact amounts)."""
import hashlib
import json
import sqlite3

import pytest
from test_reports import post_statement, seed
from test_staged_review import BUSINESS, HEADER, PERSONAL, api, import_csv  # noqa: F401  (``api`` is a fixture)

import accounting.exports as exports

BOM = b"\xef\xbb\xbf"
HEADER_LINE = ("Date,Payment Source,Description,Expense Category,Tax category,Withdrawal (HST),Deposit (HST),"
               "Withdrawal (-HST),Deposit (-HST),HST Amount $,HST,Net Amount")


@pytest.fixture
def out(tmp_path):
    """A destination folder of the user's choosing (not the folder that holds the database)."""
    folder = tmp_path / "exports"
    folder.mkdir()
    return folder


def export(client, scope, path, **body):
    return client.post(f"/scopes/{scope}/exports/register", json={"path": str(path)} | body)


def preview(client, scope, **params):
    return client.get(f"/scopes/{scope}/exports/register/preview", params=params)


def lines(path):
    data = path.read_bytes()
    assert data.startswith(BOM)
    text = data[len(BOM):].decode("utf-8")
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    return text.split("\r\n")[:-1]


def audit(db_path):
    connection = sqlite3.connect(db_path)
    rows = [json.loads(p) for (p,) in connection.execute("SELECT after_json FROM audit_events WHERE action = 'register_exported' ORDER BY rowid")]
    connection.close()
    return rows


def test_posted_register_is_exported_in_the_twelve_column_order_oldest_first(api, out):
    client, db_path, _ = api
    post_statement(api)  # Sprint 6 fixture: HST 13%, zero-rated, an undetermined uncategorized fee, a refund
    target = out / "register.csv"
    response = export(client, PERSONAL, target)
    assert response.status_code == 201
    body = response.json()
    assert lines(target) == [
        HEADER_LINE,
        "2026-05-01,Synthetic Chequing,Synthetic Hardware,Synthetic Supplies,HST 13%,113.00,0.00,100.00,0.00,-13.00,Included,-100.00",
        "2026-05-02,Synthetic Chequing,Synthetic Groceries,Synthetic Food,Zero-rated,42.50,0.00,42.50,0.00,0.00,Zero-rated,-42.50",
        "2026-05-03,Synthetic Chequing,Synthetic Bank Fee,Uncategorized,,3.00,0.00,,,,Undetermined,",  # unknown stays empty, never 0
        "2026-05-04,Synthetic Chequing,Synthetic Store Refund,Synthetic Supplies,HST 13%,0.00,11.30,0.00,10.00,1.30,Included,10.00",
        "2026-05-05,Synthetic Chequing,Synthetic Small Purchase,Synthetic Supplies,HST 13%,1.00,0.00,0.88,0.00,-0.12,Included,-0.88",
    ]
    data = target.read_bytes()
    assert body == {"file_name": "register.csv", "path": str(target), "row_count": 5, "currency": "CAD", "date_from": None,
                    "date_to": None, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    assert audit(db_path) == [{"scope_id": PERSONAL, "row_count": 5, "currency": "CAD", "date_from": None, "date_to": None,
                               "sha256": body["sha256"]}]  # the path is never audited
    assert [p.name for p in target.parent.iterdir()] == ["register.csv"]  # no temporary file is left behind


def test_the_same_selection_always_produces_identical_bytes_and_the_ledger_is_untouched(api, out):
    client, db_path, _ = api
    post_statement(api)
    import_csv(api, PERSONAL, HEADER + "2026-05-09,Synthetic Staged Only,TEST-EXP,9.99,\n")  # staged, never posted
    connection = sqlite3.connect(db_path)
    before = connection.execute("SELECT * FROM transactions ORDER BY rowid").fetchall()
    connection.close()
    first, second = out / "a.csv", out / "b.CSV"
    assert export(client, PERSONAL, first).json()["sha256"] == export(client, PERSONAL, second).json()["sha256"]
    assert first.read_bytes() == second.read_bytes()
    assert b"Staged Only" not in first.read_bytes()
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT * FROM transactions ORDER BY rowid").fetchall() == before
    connection.close()


def test_date_range_is_inclusive_and_validated(api, out):
    client, _, _ = api
    post_statement(api)
    target = out / "may.csv"
    body = export(client, PERSONAL, target, date_from="2026-05-02", date_to="2026-05-04").json()
    assert (body["row_count"], body["date_from"], body["date_to"]) == (3, "2026-05-02", "2026-05-04")
    assert [line[:10] for line in lines(target)[1:]] == ["2026-05-02", "2026-05-03", "2026-05-04"]
    for bad in ({"date_from": "2026-02-30"}, {"date_to": "05/01/2026"}, {"date_from": "2026-05-04", "date_to": "2026-05-02"}):
        assert export(client, PERSONAL, out / "bad.csv", **bad).status_code == 422
        assert preview(client, PERSONAL, **bad).status_code == 422
    assert not (out / "bad.csv").exists()


def test_an_empty_selection_writes_nothing(api, out):
    client, db_path, _ = api
    post_statement(api)
    response = export(client, PERSONAL, out / "none.csv", date_from="2026-06-01")
    assert response.status_code == 409 and response.json()["detail"] == "No posted transactions match this selection; nothing was exported."
    assert not (out / "none.csv").exists() and audit(db_path) == []
    assert preview(client, PERSONAL, date_from="2026-06-01").json() == {"scope_id": PERSONAL, "date_from": "2026-06-01", "date_to": None,
                                                                         "row_count": 0, "currencies": []}


def test_one_currency_per_file(api, out):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-05-01", "CAD", 11300, 0, "included", -1300, -10000),
                             ("2026-05-02", "USD", 0, 2000, "exempt", 0, 2000)])
    assert preview(client, PERSONAL).json()["currencies"] == [{"currency": "CAD", "row_count": 1}, {"currency": "USD", "row_count": 1}]
    mixed = export(client, PERSONAL, out / "mixed.csv")
    assert mixed.status_code == 409 and mixed.json()["detail"] == "This selection has more than one currency (CAD, USD); choose one to export."
    assert not (out / "mixed.csv").exists()
    usd = export(client, PERSONAL, out / "usd.csv", currency="USD").json()
    assert usd["row_count"] == 1 and lines(out / "usd.csv")[1].endswith(",0.00,20.00,,,0.00,Exempt,20.00")  # seeded without the before-HST pair
    assert export(client, PERSONAL, out / "eur.csv", currency="EUR").status_code == 409  # none in that currency
    assert export(client, PERSONAL, out / "xxx.csv", currency="XXX").status_code == 422


def test_scopes_are_isolated(api, out):
    client, db_path, _ = api
    post_statement(api)
    seed(db_path, BUSINESS, [("2026-05-01", "CAD", 5000, 0, "undetermined", None, None)])
    body = export(client, BUSINESS, out / "biz.csv").json()
    assert body["row_count"] == 1 and b"Synthetic Hardware" not in (out / "biz.csv").read_bytes()
    assert preview(client, PERSONAL).json()["row_count"] == 5
    assert export(client, "no-such-scope", out / "x.csv").status_code == 404
    assert preview(client, "no-such-scope").json() == {"detail": "Scope not found"}


def test_spreadsheet_formulas_in_text_are_neutralized(api, out):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-05-01", "CAD", 100, 0, "undetermined", None, None)])
    connection = sqlite3.connect(db_path)
    connection.execute("UPDATE transactions SET description = '=HYPERLINK(\"x\",\"Synthetic\")', payment_source = '+Synthetic'")
    connection.commit()
    connection.close()
    export(client, PERSONAL, out / "safe.csv")
    row = lines(out / "safe.csv")[1]
    assert row.startswith('2026-05-01,\'+Synthetic,"\'=HYPERLINK(""x"",""Synthetic"")",Uncategorized,,1.00,0.00,')


def test_large_amounts_are_exact(api, out):
    client, db_path, _ = api
    big = 9_007_199_254_740_993
    seed(db_path, PERSONAL, [("2026-05-01", "CAD", 0, big, "zero_rated", 0, big)])
    export(client, PERSONAL, out / "big.csv")
    assert lines(out / "big.csv")[1].endswith(",0.00,90071992547409.93,,,0.00,Zero-rated,90071992547409.93")


@pytest.mark.parametrize("make_path", [
    lambda tmp, db: "relative.csv",
    lambda tmp, db: str(tmp / "exports" / "register.txt"),
    lambda tmp, db: str(tmp / "missing-folder" / "register.csv"),
    lambda tmp, db: str(tmp / "exports" / "a-folder.csv"),  # an existing directory
    lambda tmp, db: str(db.parent / "register.csv"),  # the app-data folder beside the database
    lambda tmp, db: str(tmp / "evidence" / "default-personal" / "register.csv"),  # inside the evidence folder
    lambda tmp, db: str(tmp / "backups" / "register.csv"),
])
def test_unsafe_destinations_are_refused(api, tmp_path, out, make_path):
    client, db_path, _ = api
    post_statement(api)
    (out / "a-folder.csv").mkdir()
    for name in ("evidence/default-personal", "backups"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    path = make_path(tmp_path, db_path)
    response = export(client, PERSONAL, path)
    assert response.status_code == 422, response.text
    assert audit(db_path) == []


def test_replacing_a_file_is_atomic_and_a_failed_write_leaves_the_old_file(api, out, monkeypatch):
    client, _, _ = api
    post_statement(api)
    target = out / "register.csv"
    target.write_bytes(b"previous synthetic export")
    with monkeypatch.context() as patch:
        patch.setattr(exports.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("injected")))
        response = export(client, PERSONAL, target)
    assert response.status_code == 409 and "could not be written" in response.json()["detail"]
    assert target.read_bytes() == b"previous synthetic export" and [p.name for p in out.iterdir()] == ["register.csv"]
    assert export(client, PERSONAL, target).status_code == 201
    assert lines(target)[0] == HEADER_LINE


def test_unknown_fields_are_refused(api, out):
    client, _, _ = api
    assert client.post(f"/scopes/{PERSONAL}/exports/register", json={"path": str(out / "x.csv"), "scope_id": BUSINESS}).status_code == 422
    assert client.post(f"/scopes/{PERSONAL}/exports/register", json={}).status_code == 422

