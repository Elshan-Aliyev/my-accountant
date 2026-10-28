"""HST foundation: scope-owned tax categories and exact, explainable HST arithmetic.

Supported treatments (a subset of ``transactions.hst_treatment``):

* ``included``: the statement amount is gross and includes HST at the category's rate. HST = gross × rate /
  (1 + rate), computed exactly with integers (rate in basis points) and rounded once, to the nearest cent,
  with exact half cents rounded away from zero (README "Accounting value conventions").
* ``zero_rated`` / ``exempt``: a known HST of zero; the amount before HST equals the gross amount.
* ``undetermined`` (no tax category chosen): nothing is calculated and nothing is shown as zero.

``additional`` (tax stated separately) is not supported: statement imports carry no separate tax amount. The
rate is always the user's explicit input on a tax category; no rate is assumed for any province. Amounts are
non-negative magnitudes on the side matching the direction; the HST amount and the net amount (before HST) are
signed cash flow (money out negative), so a refund reverses both signs.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from accounting.db import account_name_key

TREATMENTS = ("included", "zero_rated", "exempt")
MAX_RATE_BP = 5000  # 50.00%: a sanity bound, far above any HST rate
NOT_FOUND = "Tax category not found"
DUPLICATE_NAME = "A tax category with this name already exists in this accounting scope."
UNDETERMINED = "Tax treatment not determined; HST is not calculated."


class TaxCategoryError(ValueError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _round_half_away(numerator: int, denominator: int) -> int:
    """Nearest integer of a non-negative fraction; exact halves go up (away from zero)."""
    quotient, remainder = divmod(numerator, denominator)
    return quotient + (1 if 2 * remainder >= denominator else 0)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def calculate(amount_minor: int | None, direction: str | None, treatment: str | None, rate_bp: int | None) -> dict[str, Any] | None:
    """The register's tax columns for one transaction, or None when the tax cannot be determined.

    Raises ValueError for contradictory inputs (a rate on a no-tax treatment, an included treatment without a
    valid rate, an unsupported treatment, a non-positive or non-integer amount).
    """
    if treatment in (None, "undetermined") or amount_minor is None or direction is None:
        return None
    if treatment not in TREATMENTS:
        raise ValueError(f"unsupported tax treatment: {treatment}")
    if direction not in ("debit", "credit"):
        raise ValueError("direction must be debit or credit")
    if not _is_int(amount_minor) or amount_minor <= 0:
        raise ValueError("amount must be a positive whole number of cents")
    if treatment == "included":
        if not _is_int(rate_bp) or not 1 <= rate_bp <= MAX_RATE_BP:
            raise ValueError("an HST-included treatment needs a rate between 0.01% and 50.00%")
        hst = _round_half_away(amount_minor * rate_bp, 10000 + rate_bp)
        method = "included_rate"
    else:
        if rate_bp is not None:
            raise ValueError("zero-rated and exempt treatments have no rate")
        hst, method = 0, "no_tax"
    before_tax = amount_minor - hst
    withdrawal = direction == "debit"
    sign = -1 if withdrawal else 1
    return {
        "withdrawal_hst_minor": amount_minor if withdrawal else 0, "deposit_hst_minor": 0 if withdrawal else amount_minor,
        "withdrawal_ex_hst_minor": before_tax if withdrawal else 0, "deposit_ex_hst_minor": 0 if withdrawal else before_tax,
        "hst_amount_minor": sign * hst, "net_amount_minor": sign * before_tax,
        "hst_treatment": treatment, "tax_rate_bp": rate_bp if treatment == "included" else None, "method": method,
    }


def _money(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def rate_text(rate_bp: int) -> str:
    return f"{rate_bp // 100}.{rate_bp % 100:02d}"


def label(treatment: str, rate_bp: int | None) -> str:
    if treatment == "included":
        return f"HST included at {rate_text(rate_bp)}%"
    return {"zero_rated": "Zero-rated", "exempt": "Exempt"}.get(treatment, "Undetermined")


def explain(amount_minor: int | None, treatment: str | None, rate_bp: int | None, calculation: dict[str, Any] | None) -> str:
    """Which inputs produced the values, in plain words (no rounding is hidden: the result is shown to the cent)."""
    if treatment in (None, "undetermined"):
        return UNDETERMINED
    if calculation is None:
        return f"{label(treatment, rate_bp)}: the amount or direction is missing, so HST is not calculated yet."
    hst, before = abs(calculation["hst_amount_minor"]), abs(calculation["net_amount_minor"])
    if treatment == "included":
        return (f"{label(treatment, rate_bp)}: {_money(amount_minor)} × {rate_text(rate_bp)} / {rate_text(10000 + rate_bp)} = "
                f"{_money(hst)} HST; {_money(before)} before HST.")
    return f"{label(treatment, rate_bp)}: no HST; {_money(before)} before HST."


# --- scope-owned tax categories -------------------------------------------------------------------------------

def _audit(connection: sqlite3.Connection, action: str, entity_id: str, after: dict[str, Any], before: dict[str, Any] | None = None) -> None:
    from accounting.imports import _audit as write_audit

    write_audit(connection, action, "tax_category", entity_id, after, before)


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise TaxCategoryError(NOT_FOUND, 404)


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "scope_id": row["scope_id"], "name": row["name"], "treatment": row["treatment"],
            "rate_bp": row["rate_bp"], "label": label(row["treatment"], row["rate_bp"]), "is_active": bool(row["is_active"])}


def _row(connection: sqlite3.Connection, scope_id: str, tax_id: str) -> sqlite3.Row:
    _require_scope(connection, scope_id)
    row = connection.execute("SELECT * FROM tax_categories WHERE id = ? AND scope_id = ?", (tax_id, scope_id)).fetchone()
    if row is None:
        raise TaxCategoryError(NOT_FOUND, 404)
    return row


def _name_taken(connection: sqlite3.Connection, scope_id: str, key: str, except_id: str | None = None) -> bool:
    return connection.execute("SELECT 1 FROM tax_categories WHERE scope_id = ? AND name_key = ? AND id IS NOT ?",
                              (scope_id, key, except_id)).fetchone() is not None


def _write(connection: sqlite3.Connection, statements) -> None:
    try:
        statements()
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def list_tax_categories(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id)
    return [_payload(row) for row in connection.execute(
        "SELECT * FROM tax_categories WHERE scope_id = ? ORDER BY is_active DESC, name_key", (scope_id,))]


def create_tax_category(connection: sqlite3.Connection, scope_id: str, name: str, treatment: str, rate_bp: int | None) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    calculate(100, "debit", treatment, rate_bp)  # validates the treatment/rate combination (ValueError)
    name = " ".join(name.split())
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key):
        raise TaxCategoryError(DUPLICATE_NAME, 409)
    tax_id = str(uuid.uuid4())

    def insert():
        connection.execute("INSERT INTO tax_categories(id, scope_id, name, name_key, treatment, rate_bp) VALUES (?,?,?,?,?,?)",
                           (tax_id, scope_id, name, key, treatment, rate_bp))
        _audit(connection, "tax_category_created", tax_id, {"scope_id": scope_id, "treatment": treatment, "rate_bp": rate_bp, "is_active": True})

    _write(connection, insert)
    return _payload(_row(connection, scope_id, tax_id))


def rename_tax_category(connection: sqlite3.Connection, scope_id: str, tax_id: str, name: str) -> dict[str, Any]:
    """Only the name can change: a different treatment or rate is a different tax category."""
    row = _row(connection, scope_id, tax_id)
    name = " ".join(name.split())
    if name == row["name"]:
        return _payload(row)
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key, tax_id):
        raise TaxCategoryError(DUPLICATE_NAME, 409)

    def update():
        connection.execute("UPDATE tax_categories SET name = ?, name_key = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                           "WHERE id = ? AND scope_id = ?", (name, key, tax_id, scope_id))
        _audit(connection, "tax_category_updated", tax_id, {"scope_id": scope_id, "changed_fields": ["name"]})

    _write(connection, update)
    return _payload(_row(connection, scope_id, tax_id))


def deactivate_tax_category(connection: sqlite3.Connection, scope_id: str, tax_id: str) -> dict[str, Any]:
    row = _row(connection, scope_id, tax_id)
    if not row["is_active"]:
        return _payload(row)

    def update():
        connection.execute("UPDATE tax_categories SET is_active = 0, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                           "WHERE id = ? AND scope_id = ?", (tax_id, scope_id))
        _audit(connection, "tax_category_deactivated", tax_id, {"scope_id": scope_id, "is_active": False}, before={"is_active": True})

    _write(connection, update)
    return _payload(_row(connection, scope_id, tax_id))


def require_active_tax_category(connection: sqlite3.Connection, scope_id: str, tax_id: str) -> None:
    row = connection.execute("SELECT is_active FROM tax_categories WHERE id = ? AND scope_id = ?", (tax_id, scope_id)).fetchone()
    if row is None:
        raise TaxCategoryError(NOT_FOUND, 404)
    if not row["is_active"]:
        raise TaxCategoryError("This tax category is inactive. Choose an active one or leave the tax undetermined.", 409)
