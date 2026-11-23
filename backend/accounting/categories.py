"""Scope-owned expense categories, the optional starter set, and vendor rules.

A category belongs to one accounting scope for its whole life and is deactivated, never deleted. A vendor rule
maps a key to one category of the same scope. New rules store a *merchant key*: the normalized description
(whitespace collapsed, case folded) without store numbers, reference codes and a trailing province, so one rule
covers every branch of a merchant. Rules saved earlier hold the whole normalized description; a row is matched
on that exact key first, on its merchant key second, and on the longest leading words of its merchant key last,
so a rule typed in Settings ("tabriz") covers longer names ("tabriz catering"). Rules only suggest: a row's own category choice always
wins, a rule applies only while both it and its category are active, and nothing is posted because of a rule.
Audit events record IDs, status and counts, never category names, keys or descriptions.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from typing import Any

from accounting.db import account_name_key

NOT_FOUND = "Category not found"
RULE_NOT_FOUND = "Vendor rule not found"
DUPLICATE_NAME = "A category with this name already exists in this accounting scope."
INACTIVE_CATEGORY = "This category is inactive. Choose an active category."
MERCHANT_TEXT = "Enter a merchant name with at least 3 letters (the bank's card code and store numbers are left out)."
RULE_EXISTS = "A rule for “{}” already exists. Change that rule's category instead."
# An optional starting point, added only when the user asks, per scope. Expense categories only: income, refunds
# and transfers are not expense categories, "uncategorized" is the absence of one, and no name implies tax treatment.
STARTER_CATEGORIES = (
    "Groceries", "Restaurants & Coffee", "Transportation", "Fuel", "Vehicle Maintenance", "Housing & Rent", "Utilities",
    "Phone & Internet", "Insurance", "Healthcare & Pharmacy", "Personal Care", "Household & Home", "Clothing & Shopping",
    "Office Supplies", "Software & Subscriptions", "Professional Services", "Bank Fees & Interest",
    "Travel & Accommodation", "Entertainment & Recreation", "Education", "Taxes & Government Fees", "Donations",
)
# A phone wallet's tag at the end of a card line ("... TORONTO ON (Apple Pay)"): how the card was used, not who was paid.
_WALLETS = {("(apple", "pay)"), ("(google", "pay)"), ("(samsung", "pay)")}
_PROVINCES = {"ab", "bc", "mb", "nb", "nl", "ns", "nt", "nu", "on", "pe", "qc", "sk", "yt"}
# A bank's transaction-type prefix ("C-IDP PURCHASE-6181", "POS PURCHASE", "VISA DEBIT PURCHASE - 5678", "VISA DEBIT REFUND", "OPOS 0042"),
# with the terminal or card number that follows it. It says how the card was used, never who was paid.
_BANK_PREFIX = re.compile(
    r"^(?:(?:(?:c-)?idp|opos|pos)(?: purchase| [a-z]+(?=-(?:\s*\d|\s|$)))?|(?:interac|visa debit|debit) (?:purchase|refund|return|reversal))"
    r"(?:\s*-\s*\d*|\s+\d+)?(?:\s+|$)")


class CategoryError(ValueError):
    """A safe, user-displayable category or rule error with an HTTP-style status."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def match_key(description: str | None) -> str:
    """The exact-match key of a description for vendor rules ('' when there is nothing to match)."""
    return re.sub(r"\s+", " ", (description or "").strip()).casefold()


def merchant_key(description: str | None, keep_wallet: bool = False) -> str:
    """The merchant part of a description: the exact key without store numbers, reference codes, a phone wallet tag
    ("(apple pay)") and a trailing province. ``keep_wallet`` gives the form used before wallet tags were dropped.

    Only numbers, codes and a few card-terminal prefixes are removed, never words of the name. When nothing
    name-like (3+ letters) would remain, the exact key is returned unchanged.
    """
    exact = match_key(description)
    text = _BANK_PREFIX.sub("", exact, count=1)
    tokens: list[str] = []
    for token in text.split(" "):
        head, star, tail = token.partition("*")
        if star and sum(ch.isdigit() for ch in tail) >= 3:  # "amazon.ca*2k4lm8rt1", "******4421": a reference
            if head:
                tokens.append(head)
            break
        if tokens and (token.startswith("#") or sum(ch.isdigit() for ch in token) >= 3):  # a store or phone number
            break
        tokens.append(token)
    while tokens and not any(ch.isalnum() for ch in tokens[-1]):
        tokens.pop()
    if not keep_wallet and len(tokens) > 2 and tuple(tokens[-2:]) in _WALLETS:
        del tokens[-2:]
    if len(tokens) > 2 and tokens[-1] in _PROVINCES:
        tokens.pop()
    key = " ".join(tokens)
    return key if sum(ch.isalpha() for ch in key) >= 3 else exact


def is_prefix_only(key: str) -> bool:
    """True when a rule key holds nothing but a bank's transaction-type prefix (e.g. "c-idp"): it names no merchant.

    Such a rule (saved before bank prefixes were recognised) matches no real statement line any more."""
    rest = _BANK_PREFIX.sub("", match_key(key), count=1)
    return sum(ch.isalpha() for ch in rest) < 3 and rest != match_key(key)


def typed_key(text: str) -> str:
    """The key for a merchant name the user typed (a rule or a list entry), in the form statement lines reduce to.

    "C-IDP PURCHASE-6181 Tabriz Catering #12" gives "tabriz catering". Refused (422) when no merchant name is left.
    """
    key = merchant_key(text)
    if sum(ch.isalpha() for ch in key) < 3 or is_prefix_only(key):
        raise CategoryError(MERCHANT_TEXT, 422)
    return key


def rule_for(rules: dict[str, dict[str, Any]], description: str | None) -> dict[str, Any] | None:
    """The applicable rule for a description: on its exact key first, else on its merchant key, else on the longest
    leading words of its merchant key (a rule "tabriz" covers "tabriz catering"; never "tabrizi")."""
    exact = match_key(description)
    if not exact:
        return None
    if exact in rules:
        return rules[exact] | {"match": exact}
    current = merchant_key(description)
    legacy = merchant_key(description, keep_wallet=True)  # a rule saved while wallet tags were still part of the name
    if legacy != current and legacy in rules:
        return rules[legacy] | {"match": legacy}
    for full in (current, legacy) if legacy != current else (current,):
        tokens = full.split(" ")
        for size in range(len(tokens), 0, -1):
            key = " ".join(tokens[:size])
            if key in rules and (size == len(tokens) or not is_prefix_only(key)):
                return rules[key] | {"match": key}
    return None


def _audit(connection: sqlite3.Connection, action: str, entity_type: str, entity_id: str, after: dict[str, Any],
           before: dict[str, Any] | None = None) -> None:
    from accounting.imports import _audit as write_audit  # one audit writer for the whole service

    write_audit(connection, action, entity_type, entity_id, after, before)


def _require_scope(connection: sqlite3.Connection, scope_id: str, message: str = NOT_FOUND) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise CategoryError(message, 404)


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "scope_id": row["scope_id"], "name": row["name"], "is_active": bool(row["is_active"])}


def _row(connection: sqlite3.Connection, scope_id: str, category_id: str) -> sqlite3.Row:
    _require_scope(connection, scope_id)
    row = connection.execute("SELECT * FROM expense_categories WHERE id = ? AND scope_id = ?", (category_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(NOT_FOUND, 404)
    return row


def _name_taken(connection: sqlite3.Connection, scope_id: str, key: str, except_id: str | None = None) -> bool:
    return connection.execute("SELECT 1 FROM expense_categories WHERE scope_id = ? AND name_key = ? AND id IS NOT ?",
                              (scope_id, key, except_id)).fetchone() is not None


def _write(connection: sqlite3.Connection, statements) -> None:
    try:
        statements()
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def list_categories(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id)
    return [_payload(row) for row in connection.execute(
        "SELECT * FROM expense_categories WHERE scope_id = ? ORDER BY is_active DESC, name_key", (scope_id,))]


def create_category(connection: sqlite3.Connection, scope_id: str, name: str) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    name = " ".join(name.split())
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key):
        raise CategoryError(DUPLICATE_NAME, 409)
    category_id = str(uuid.uuid4())

    def insert():
        connection.execute("INSERT INTO expense_categories(id, scope_id, name, name_key) VALUES (?,?,?,?)", (category_id, scope_id, name, key))
        _audit(connection, "category_created", "expense_category", category_id, {"scope_id": scope_id, "is_active": True})

    _write(connection, insert)
    return _payload(_row(connection, scope_id, category_id))


def rename_category(connection: sqlite3.Connection, scope_id: str, category_id: str, name: str) -> dict[str, Any]:
    row = _row(connection, scope_id, category_id)
    name = " ".join(name.split())
    if name == row["name"]:
        return _payload(row)
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key, category_id):
        raise CategoryError(DUPLICATE_NAME, 409)

    def update():
        connection.execute("UPDATE expense_categories SET name = ?, name_key = ? WHERE id = ? AND scope_id = ?", (name, key, category_id, scope_id))
        _audit(connection, "category_updated", "expense_category", category_id, {"scope_id": scope_id, "changed_fields": ["name"]})

    _write(connection, update)
    return _payload(_row(connection, scope_id, category_id))


def deactivate_category(connection: sqlite3.Connection, scope_id: str, category_id: str) -> dict[str, Any]:
    """Inactive categories cannot be chosen; rules pointing at them stop applying; posted history keeps its category."""
    row = _row(connection, scope_id, category_id)
    if not row["is_active"]:
        return _payload(row)

    def update():
        connection.execute("UPDATE expense_categories SET is_active = 0 WHERE id = ? AND scope_id = ?", (category_id, scope_id))
        _audit(connection, "category_deactivated", "expense_category", category_id, {"scope_id": scope_id, "is_active": False},
               before={"is_active": True})

    _write(connection, update)
    return _payload(_row(connection, scope_id, category_id))


def require_active_category(connection: sqlite3.Connection, scope_id: str, category_id: str) -> None:
    """For assignment: another scope's or an unknown category is not found; an inactive one is refused (409)."""
    row = connection.execute("SELECT is_active FROM expense_categories WHERE id = ? AND scope_id = ?", (category_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(NOT_FOUND, 404)
    if not row["is_active"]:
        raise CategoryError(INACTIVE_CATEGORY, 409)


def add_starter_categories(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    """Create each starter category whose name the scope does not already use (active or not); change nothing else.

    Repeating it creates nothing and writes nothing. Existing categories are never renamed or reactivated.
    """
    _require_scope(connection, scope_id)
    missing = [name for name in STARTER_CATEGORIES if not _name_taken(connection, scope_id, account_name_key(name))]

    def insert():
        for name in missing:
            category_id = str(uuid.uuid4())
            connection.execute("INSERT INTO expense_categories(id, scope_id, name, name_key) VALUES (?,?,?,?)",
                               (category_id, scope_id, name, account_name_key(name)))
            _audit(connection, "category_created", "expense_category", category_id, {"scope_id": scope_id, "is_active": True})
        _audit(connection, "starter_categories_added", "accounting_scope", scope_id,
               {"scope_id": scope_id, "created": len(missing), "skipped": len(STARTER_CATEGORIES) - len(missing)})

    if missing:
        _write(connection, insert)
    return {"created": len(missing), "skipped": len(STARTER_CATEGORIES) - len(missing), "categories": list_categories(connection, scope_id)}


# --- vendor rules -----------------------------------------------------------------------------------------

def active_rules(connection: sqlite3.Connection, scope_id: str) -> dict[str, dict[str, Any]]:
    """match_key -> rule, for rules that currently apply (rule and category both active)."""
    return {row["match_key"]: {"rule_id": row["id"], "category_id": row["category_id"], "category_name": row["name"]}
            for row in connection.execute(
                "SELECT r.id, r.match_key, r.category_id, c.name FROM vendor_rules r JOIN expense_categories c "
                "ON c.id = r.category_id AND c.scope_id = r.scope_id WHERE r.scope_id = ? AND r.is_active = 1 AND c.is_active = 1",
                (scope_id,))}


def covering_rule(rules: dict[str, dict[str, Any]], key: str) -> dict[str, Any] | None:
    """The active rule on the longest *shorter* leading words of ``key`` (what would match without a rule on ``key``)."""
    tokens = key.split(" ")
    for size in range(len(tokens) - 1, 0, -1):
        shorter = " ".join(tokens[:size])
        if shorter in rules and not is_prefix_only(shorter):
            return rules[shorter] | {"match": shorter}
    return None


def _covered_by(rules: dict[str, dict[str, Any]], key: str, category_id: str) -> str | None:
    """The shorter rule that already gives ``key`` the same category, making a rule on ``key`` unnecessary."""
    cover = covering_rule(rules, key)
    return cover["match"] if cover and cover["category_id"] == category_id else None


def _rule_payload(row: sqlite3.Row, pending_matches: int = 0, covered_by: str | None = None) -> dict[str, Any]:
    key = row["match_key"]
    return {"id": row["id"], "scope_id": row["scope_id"], "match_text": key,
            "match_kind": "merchant" if merchant_key(key) == key else "exact", "category_id": row["category_id"],
            "category_name": row["name"], "category_active": bool(row["category_active"]), "is_active": bool(row["is_active"]),
            "pending_matches": pending_matches, "prefix_only": is_prefix_only(key), "covered_by": covered_by,
            "updated_at": row["updated_at"]}


def _pending_matches(connection: sqlite3.Connection, scope_id: str) -> dict[str, int]:
    """rule ID -> how many unposted, included rows of the scope currently take their category from that rule."""
    rules = active_rules(connection, scope_id)
    counts: dict[str, int] = {}
    if not rules:
        return counts
    for (description,) in connection.execute(
            "SELECT COALESCE(v.description, r.description) FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id "
            "JOIN import_batches b ON b.id = f.batch_id LEFT JOIN import_record_reviews v ON v.record_id = r.id "
            "WHERE b.scope_id = ? AND COALESCE(v.status, 'pending') = 'pending' AND v.category_id IS NULL", (scope_id,)):
        rule = rule_for(rules, description)
        if rule:
            counts[rule["rule_id"]] = counts.get(rule["rule_id"], 0) + 1
    return counts


_RULES = ("SELECT r.*, c.name, c.is_active AS category_active FROM vendor_rules r JOIN expense_categories c "
          "ON c.id = r.category_id AND c.scope_id = r.scope_id ")


def list_rules(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    counts = _pending_matches(connection, scope_id)
    rules = active_rules(connection, scope_id)
    return [_rule_payload(row, counts.get(row["id"], 0),
                          _covered_by(rules, row["match_key"], row["category_id"]) if row["is_active"] else None)
            for row in connection.execute(_RULES + "WHERE r.scope_id = ? ORDER BY r.is_active DESC, r.match_key", (scope_id,))]


def remember_rule(connection: sqlite3.Connection, scope_id: str, key: str, category_id: str) -> str | None:
    """Learn a rule from a categorized row inside the caller's transaction, unless a shorter rule already gives the
    same category ("aliexpress" makes "aliexpress toronto" unnecessary). Returns the rule ID, or None when not needed."""
    rules = active_rules(connection, scope_id)
    if key not in rules and _covered_by(rules, key, category_id):
        return None
    return save_rule(connection, scope_id, key, category_id)


def stop_covered_rules(connection: sqlite3.Connection, scope_id: str) -> dict[str, int]:
    """Stop every active rule a shorter rule already covers with the same category. Matching is unchanged: each
    stopped rule's rows fall to a shorter rule with the same category."""
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    rules = active_rules(connection, scope_id)
    covered = [rule["rule_id"] for key, rule in rules.items() if _covered_by(rules, key, rule["category_id"])]
    if covered:
        _write(connection, lambda: [_stop_rule(connection, scope_id, rule_id) for rule_id in covered])
    return {"stopped": len(covered)}


def save_rule(connection: sqlite3.Connection, scope_id: str, key: str, category_id: str) -> str:
    """Create or repoint the active rule for ``key`` inside the caller's transaction. Returns the rule ID."""
    existing = connection.execute("SELECT id, category_id FROM vendor_rules WHERE scope_id = ? AND match_key = ? AND is_active = 1",
                                  (scope_id, key)).fetchone()
    if existing and existing["category_id"] == category_id:
        return existing["id"]
    if existing:
        connection.execute("UPDATE vendor_rules SET category_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                           (category_id, existing["id"]))
        rule_id = existing["id"]
    else:
        rule_id = str(uuid.uuid4())
        connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?,?,?,?)", (rule_id, scope_id, key, category_id))
    _audit(connection, "vendor_rule_saved", "vendor_rule", rule_id, {"scope_id": scope_id, "category_id": category_id, "is_active": True},
           before={"category_id": existing["category_id"]} if existing else None)
    return rule_id


def _rule_exists(connection: sqlite3.Connection, scope_id: str, key: str) -> bool:
    return connection.execute("SELECT 1 FROM vendor_rules WHERE scope_id = ? AND match_key = ? AND is_active = 1",
                              (scope_id, key)).fetchone() is not None


def _saved_rule(connection: sqlite3.Connection, scope_id: str, rule_id: str) -> dict[str, Any]:
    row = connection.execute(_RULES + "WHERE r.id = ?", (rule_id,)).fetchone()
    return _rule_payload(row, _pending_matches(connection, scope_id).get(rule_id, 0))


def create_rule(connection: sqlite3.Connection, scope_id: str, text: str, category_id: str) -> dict[str, Any]:
    """A rule typed in Settings: the merchant name the user entered, reduced to a merchant key, to one active category."""
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    key = typed_key(text)
    require_active_category(connection, scope_id, category_id)
    if _rule_exists(connection, scope_id, key):
        raise CategoryError(RULE_EXISTS.format(key), 409)
    rule_id = ""

    def insert():
        nonlocal rule_id
        rule_id = save_rule(connection, scope_id, key, category_id)

    _write(connection, insert)
    return _saved_rule(connection, scope_id, rule_id)


def update_rule(connection: sqlite3.Connection, scope_id: str, rule_id: str, category_id: str | None = None,
                text: str | None = None) -> dict[str, Any]:
    """Point an active rule at another active category of its scope, change the merchant name it matches, or both.

    A rule's key never changes in place: new text stops this rule and saves a new one (returned), so history shows
    both. Only unposted rows change; posted transactions never do.
    """
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    row = connection.execute(_RULES + "WHERE r.id = ? AND r.scope_id = ? AND r.is_active = 1", (rule_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(RULE_NOT_FOUND, 404)
    key = typed_key(text) if text is not None else row["match_key"]
    category_id = category_id or row["category_id"]
    require_active_category(connection, scope_id, category_id)
    if key == row["match_key"]:
        _write(connection, lambda: save_rule(connection, scope_id, key, category_id))
        return _saved_rule(connection, scope_id, rule_id)
    if _rule_exists(connection, scope_id, key):
        raise CategoryError(RULE_EXISTS.format(key), 409)
    new_id = ""

    def replace():
        nonlocal new_id
        _stop_rule(connection, scope_id, rule_id)
        new_id = save_rule(connection, scope_id, key, category_id)

    _write(connection, replace)
    return _saved_rule(connection, scope_id, new_id)


def _stop_rule(connection: sqlite3.Connection, scope_id: str, rule_id: str) -> None:
    connection.execute("UPDATE vendor_rules SET is_active = 0, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (rule_id,))
    _audit(connection, "vendor_rule_deactivated", "vendor_rule", rule_id, {"scope_id": scope_id, "is_active": False},
           before={"is_active": True})


def deactivate_rule(connection: sqlite3.Connection, scope_id: str, rule_id: str) -> dict[str, Any]:
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    row = connection.execute(_RULES + "WHERE r.id = ? AND r.scope_id = ?", (rule_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(RULE_NOT_FOUND, 404)
    if row["is_active"]:
        _write(connection, lambda: _stop_rule(connection, scope_id, rule_id))
        row = connection.execute(_RULES + "WHERE r.id = ?", (rule_id,)).fetchone()
    return _rule_payload(row)
