"""Sprint 5: scope-owned tax categories chosen per staged row, calculated at posting, shown in the register."""
import sqlite3
import uuid

import pytest
from test_posting import post
from test_staged_review import (  # noqa: F401  (``api`` is a fixture)
    BUSINESS,
    HEADER,
    PERSONAL,
    account,
    api,
    import_csv,
    records,
    review,
    validation,
)

STATEMENT = HEADER + ("2026-05-01,Synthetic Hardware,TEST-TAX,113.00,\n"
                      "2026-05-02,Synthetic Groceries,TEST-TAX,42.50,\n"
                      "2026-05-03,Synthetic Bank Fee,TEST-TAX,3.00,\n"
                      "2026-05-04,Synthetic Store Refund,TEST-TAX,,11.30\n")
NOT_FOUND = {"detail": "Tax category not found"}


def tax(client, scope, name, treatment, rate_bp=None):
    body = {"name": name, "treatment": treatment} | ({"rate_bp": rate_bp} if rate_bp is not None else {})
    return client.post(f"/scopes/{scope}/tax-categories", json=body)


def rows(client, scope, batch_id):
    return {row["description"]: row for row in records(client, scope, batch_id)}


def register(client, scope):
    return {item["cells"][2]: item["cells"] for item in client.get(f"/scopes/{scope}/transactions").json()["items"]}


# --- tax categories -------------------------------------------------------------------------------------------

def test_tax_categories_are_created_renamed_and_deactivated(api):
    client, db_path, _ = api
    created = tax(client, PERSONAL, "HST 13% (ON)", "included", 1300)
    assert created.status_code == 201
    hst = created.json()
    assert {k: hst[k] for k in ("name", "treatment", "rate_bp", "is_active", "label")} == {
        "name": "HST 13% (ON)", "treatment": "included", "rate_bp": 1300, "is_active": True, "label": "HST included at 13.00%"}
    zero = tax(client, PERSONAL, "Zero-rated groceries", "zero_rated").json()
    assert (zero["rate_bp"], zero["label"]) == (None, "Zero-rated")
    assert tax(client, PERSONAL, "hst 13% (on)", "included", 1300).status_code == 409
    renamed = client.patch(f"/scopes/{PERSONAL}/tax-categories/{hst['id']}", json={"name": "HST 13% Ontario"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "HST 13% Ontario" and renamed.json()["rate_bp"] == 1300
    assert client.post(f"/scopes/{PERSONAL}/tax-categories/{zero['id']}/deactivate").json()["is_active"] is False
    assert [(t["name"], t["is_active"]) for t in client.get(f"/scopes/{PERSONAL}/tax-categories").json()] == [("HST 13% Ontario", True), ("Zero-rated groceries", False)]
    connection = sqlite3.connect(db_path)
    events = [r[0] for r in connection.execute("SELECT after_json FROM audit_events WHERE action LIKE 'tax_category_%'")]
    connection.close()
    assert len(events) == 4 and not any("Ontario" in e or "groceries" in e for e in events)


@pytest.mark.parametrize("body", [
    {"name": "No rate", "treatment": "included"},
    {"name": "Rate on zero", "treatment": "zero_rated", "rate_bp": 1300},
    {"name": "Too high", "treatment": "included", "rate_bp": 5001},
    {"name": "Zero rate", "treatment": "included", "rate_bp": 0},
    {"name": "Float", "treatment": "included", "rate_bp": 13.5},
    {"name": "Added", "treatment": "additional", "rate_bp": 1300},
    {"name": "Undetermined", "treatment": "undetermined"},
    {"name": "", "treatment": "exempt"},
    {"name": "Scope", "treatment": "exempt", "scope_id": BUSINESS},
])
def test_invalid_tax_categories_are_refused(api, body):
    client, _, _ = api
    assert client.post(f"/scopes/{PERSONAL}/tax-categories", json=body).status_code == 422


def test_treatment_and_rate_cannot_be_changed_after_creation(api):
    client, _, _ = api
    hst = tax(client, PERSONAL, "HST 13%", "included", 1300).json()
    for body in ({"rate_bp": 1500}, {"treatment": "exempt"}, {"name": "x", "rate_bp": 1500}):
        assert client.patch(f"/scopes/{PERSONAL}/tax-categories/{hst['id']}", json=body).status_code == 422


def test_tax_categories_are_isolated_by_scope(api):
    client, _, _ = api
    business = tax(client, BUSINESS, "HST 15%", "included", 1500).json()
    assert client.get(f"/scopes/{PERSONAL}/tax-categories").json() == []
    for response in (client.patch(f"/scopes/{PERSONAL}/tax-categories/{business['id']}", json={"name": "Taken"}),
                     client.post(f"/scopes/{PERSONAL}/tax-categories/{business['id']}/deactivate"),
                     client.get("/scopes/no-such-scope/tax-categories")):
        assert (response.status_code, response.json()) == (404, NOT_FOUND)


# --- review layer and calculation preview ----------------------------------------------------------------------

def test_choosing_a_tax_category_previews_the_calculation_and_keeps_staged_values(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STATEMENT)
    hst = tax(client, PERSONAL, "HST 13%", "included", 1300).json()
    hardware = rows(client, PERSONAL, batch["id"])["Synthetic Hardware"]
    assert hardware["tax"]["source"] is None and hardware["tax"]["calculation"] is None  # undetermined until chosen
    saved = review(client, PERSONAL, hardware["id"], {"tax_category_id": hst["id"]}).json()
    assert saved["review"]["tax_category_id"] == hst["id"]
    assert saved["tax"]["source"] == "user" and saved["tax"]["treatment"] == "included" and saved["tax"]["rate_bp"] == 1300
    assert saved["tax"]["calculation"]["hst_amount_minor"] == -1300 and saved["tax"]["calculation"]["withdrawal_ex_hst_minor"] == 10000
    assert saved["tax"]["explanation"] == "HST included at 13.00%: 113.00 × 13.00 / 113.00 = 13.00 HST; 100.00 before HST."
    assert saved["debit_minor"] == 11300  # the staged value is untouched
    corrected = review(client, PERSONAL, hardware["id"], {"amount_minor": 5650}).json()  # a corrected amount recalculates
    assert corrected["tax"]["calculation"]["hst_amount_minor"] == -650
    cleared = review(client, PERSONAL, hardware["id"], {"tax_category_id": None}).json()
    assert cleared["tax"] == {"id": None, "name": None, "treatment": "undetermined", "rate_bp": None, "source": None,
                              "calculation": None, "explanation": "Tax treatment not determined; HST is not calculated."}
    connection = sqlite3.connect(db_path)
    assert '"tax_category_id"' in connection.execute("SELECT after_json FROM audit_events WHERE action='staged_row_reviewed' ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    connection.close()


def test_foreign_unknown_or_inactive_tax_categories_are_refused(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, STATEMENT)
    row = records(client, PERSONAL, batch["id"])[0]
    foreign = tax(client, BUSINESS, "Business HST", "included", 1300).json()
    for tax_id in (foreign["id"], str(uuid.uuid4())):
        assert review(client, PERSONAL, row["id"], {"tax_category_id": tax_id}).status_code == 404
    closed = tax(client, PERSONAL, "Closed", "exempt").json()
    client.post(f"/scopes/{PERSONAL}/tax-categories/{closed['id']}/deactivate")
    assert review(client, PERSONAL, row["id"], {"tax_category_id": closed["id"]}).status_code == 409


def test_an_inactive_tax_category_blocks_posting_until_changed(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, HEADER + "2026-05-05,Synthetic Lamp,TEST-TAX,22.60,\n")
    (row,) = records(client, PERSONAL, batch["id"])
    chequing, hst = account(client, PERSONAL), tax(client, PERSONAL, "HST 13%", "included", 1300).json()
    review(client, PERSONAL, row["id"], {"account_id": chequing["id"], "tax_category_id": hst["id"]})
    client.post(f"/scopes/{PERSONAL}/tax-categories/{hst['id']}/deactivate")
    result = validation(client, PERSONAL, batch["id"])
    assert [f["code"] for f in result["rows"][0]["findings"]] == ["tax_category_inactive"]
    assert post(client, PERSONAL, batch["id"]).status_code == 409
    review(client, PERSONAL, row["id"], {"tax_category_id": None})  # back to undetermined: allowed
    assert validation(client, PERSONAL, batch["id"])["ready"] is True


def test_a_vendor_rule_never_sets_tax_treatment(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, HEADER + "2026-05-06,Synthetic Coffee,TEST-TAX,4.52,\n2026-05-07,Synthetic Coffee,TEST-TAX,4.52,\n")
    first, second = records(client, PERSONAL, batch["id"])
    meals = client.post(f"/scopes/{PERSONAL}/categories", json={"name": "Meals"}).json()
    hst = tax(client, PERSONAL, "HST 13%", "included", 1300).json()
    review(client, PERSONAL, first["id"], {"category_id": meals["id"], "tax_category_id": hst["id"], "remember_category": True})
    other = [r for r in records(client, PERSONAL, batch["id"]) if r["id"] == second["id"]][0]
    assert other["category"]["source"] == "rule" and other["tax"]["source"] is None and other["tax"]["treatment"] == "undetermined"


# --- posting and the register -----------------------------------------------------------------------------------

def test_posting_writes_calculated_and_undetermined_tax_into_the_twelve_columns(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STATEMENT)
    chequing = account(client, PERSONAL)
    hst = tax(client, PERSONAL, "HST 13%", "included", 1300).json()
    zero = tax(client, PERSONAL, "Zero-rated food", "zero_rated").json()
    by = rows(client, PERSONAL, batch["id"])
    review(client, PERSONAL, by["Synthetic Hardware"]["id"], {"account_id": chequing["id"], "tax_category_id": hst["id"]})
    review(client, PERSONAL, by["Synthetic Groceries"]["id"], {"account_id": chequing["id"], "tax_category_id": zero["id"]})
    review(client, PERSONAL, by["Synthetic Bank Fee"]["id"], {"account_id": chequing["id"]})  # left undetermined
    review(client, PERSONAL, by["Synthetic Store Refund"]["id"], {"account_id": chequing["id"], "tax_category_id": hst["id"]})
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    cells = register(client, PERSONAL)
    # Date, Payment Source, Description, Expense Category, Tax category, W(HST), D(HST), W(-HST), D(-HST), HST $, HST, Net
    assert cells["Synthetic Hardware"][4:] == ["HST 13%", 11300, 0, 10000, 0, -1300, "included", -10000]
    assert cells["Synthetic Groceries"][4:] == ["Zero-rated food", 4250, 0, 4250, 0, 0, "zero_rated", -4250]
    assert cells["Synthetic Bank Fee"][4:] == [None, 300, 0, None, None, None, "undetermined", None]  # unknown stays unknown
    assert cells["Synthetic Store Refund"][4:] == ["HST 13%", 0, 1130, 0, 1000, 130, "included", 1000]  # refund: signs reverse
    connection = sqlite3.connect(db_path)
    stored = dict(connection.execute("SELECT description, tax_rate_bp FROM transactions").fetchall())
    staged = connection.execute("SELECT debit_minor FROM import_records WHERE description='Synthetic Hardware'").fetchone()[0]
    events = [r[0] for r in connection.execute("SELECT after_json FROM audit_events WHERE action='transaction_posted' ORDER BY rowid")]
    connection.close()
    assert stored == {"Synthetic Hardware": 1300, "Synthetic Groceries": None, "Synthetic Bank Fee": None, "Synthetic Store Refund": 1300}
    assert staged == 11300
    assert sum('"tax_method": "included_rate"' in e for e in events) == 2 and sum('"tax_method": "no_tax"' in e for e in events) == 1
    assert sum('"tax_method": null' in e for e in events) == 1
    # Posted rows are frozen; later tax-category changes never alter the ledger.
    assert review(client, PERSONAL, by["Synthetic Hardware"]["id"], {"tax_category_id": zero["id"]}).status_code == 409
    client.patch(f"/scopes/{PERSONAL}/tax-categories/{hst['id']}", json={"name": "HST 13% renamed"})
    assert register(client, PERSONAL)["Synthetic Hardware"][4:] == ["HST 13%", 11300, 0, 10000, 0, -1300, "included", -10000]


def test_tax_routes_require_the_run_token(api):
    client, _, _ = api
    assert client.get(f"/scopes/{PERSONAL}/tax-categories", headers={"Authorization": "Bearer wrong"}).status_code == 401
