"""The rule check: definitive findings about a scope's vendor rules, each with a fix shown as before → after.

Nothing changes until the user accepts findings (``tidy``); a tidy applies every accepted finding or none, and only
findings the check still reports (anything else is refused: the rules changed since the user looked).

Findings, each about active rules only:
- ``bank_words``: the rule's words are only a bank's transaction wording ("visa debit refund"), not a merchant. It
  would give every such transaction one category whoever was paid, so it matches nothing. Fix: stop it.
- ``redundant``: a shorter rule already gives the same category. Fix: stop it (matching does not change).
- ``disagrees``: of the user's own category choices on posted transactions the rule matches, at least two and more
  than half are one other category. Fix: point the rule at that category. A single exception is never a finding.
- ``inactive_category``: the rule's category is deactivated, so the rule does nothing. Fix: stop it.
- ``merchant_clash``: a merchant-list entry of the user's has the rule's name and another category; the rule always
  wins, so the entry never applies. Fix: remove the entry.
- ``combine``: two or more rules with one category start with the same leading words (at least 4 letters, not a
  common word), no rule exists on those words, every rule under them has that category, and a rule on them would
  not change a category the user chose. Fix: one rule on the leading words replaces them. Rules with another
  finding are left out, so fixes never overlap.
- ``learned``: an uncategorized merchant a pattern learned from accepted AI suggestions recognises (an alias like
  "amzn ≈ amazon" or leading words with their category, accepted 3 times; see ``ai_check``). Fix: a new rule.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from accounting.ai_check import learned_findings
from accounting.categories import (
    CategoryError,
    _audit,
    _stop_rule,
    _write,
    active_rules,
    covering_rule,
    is_prefix_only,
    match_key,
    merchant_key,
    rule_for,
    save_rule,
)
from accounting.merchant_list import _entry_audit

SCOPE_NOT_FOUND = "Scope not found"
CHANGED = "The rules changed since the check. Run the check again."
MIN_PREFIX_LETTERS = 4
# Leading words too general to be a merchant on their own.
COMMON_WORDS = {"the", "and", "for", "from", "with", "payment", "purchase", "transfer", "deposit", "withdrawal", "interac",
                "e-transfer", "online", "bill", "pos", "debit", "credit", "card", "visa", "mastercard", "store", "shop", "pay"}
_ALL_RULES = ("SELECT r.id, r.match_key, r.category_id, c.name, c.is_active AS category_active FROM vendor_rules r "
              "JOIN expense_categories c ON c.id = r.category_id AND c.scope_id = r.scope_id WHERE r.scope_id = ? AND r.is_active = 1")


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise CategoryError(SCOPE_NOT_FOUND, 404)


def _line(key: str, category: str) -> str:
    return f"{key} → {category}"


def _finding(kind: str, ids: list[str], title: str, detail: str, before: list[str], after: list[str], fix: dict[str, Any]) -> dict[str, Any]:
    return {"id": f"{kind}:{'|'.join(sorted(ids))}", "kind": kind, "title": title, "detail": detail, "before": before, "after": after, "fix": fix}


def _usable_prefix(prefix: str) -> bool:
    return (sum(ch.isalpha() for ch in prefix) >= MIN_PREFIX_LETTERS and prefix.split(" ")[-1] not in COMMON_WORDS
            and not (" " not in prefix and prefix in COMMON_WORDS) and not is_prefix_only(prefix))


def check_rules(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id)
    rows = connection.execute(_ALL_RULES + " ORDER BY r.match_key", (scope_id,)).fetchall()
    names = dict(connection.execute("SELECT id, name FROM expense_categories WHERE scope_id = ?", (scope_id,)).fetchall())
    applying = active_rules(connection, scope_id)  # rules that currently match (active category)
    # The user's own choices, each matched to its current rule once (the checks below only look these up).
    chosen = [{"category_id": category_id, "exact": match_key(description), "tokens": merchant_key(description).split(" "),
               "rule": rule_for(applying, description)}
              for description, category_id in connection.execute(
                  "SELECT description, category_id FROM transactions WHERE scope_id = ? AND category_source = 'user' AND removed_at IS NULL",
                  (scope_id,))]
    by_rule: dict[str, list[str]] = {}
    for choice in chosen:
        if choice["rule"]:
            by_rule.setdefault(choice["rule"]["rule_id"], []).append(choice["category_id"])
    findings: list[dict[str, Any]] = []
    flagged: set[str] = set()

    for row in rows:
        key, category = row["match_key"], row["name"]
        if not row["category_active"]:
            findings.append(_finding("inactive_category", [row["id"]], "Rule for a deactivated category",
                                     f"Its category {category} is deactivated, so this rule does nothing.",
                                     [_line(key, category)], [], {"stop": [row["id"]]}))
            flagged.add(row["id"])
            continue
        if is_prefix_only(key):
            findings.append(_finding("bank_words", [row["id"]], "Rule on bank wording, not a merchant",
                                     f"“{key}” is how the bank describes the payment and names no merchant; the merchant after it decides "
                                     "the category. This rule no longer matches anything.", [_line(key, category)], [], {"stop": [row["id"]]}))
            flagged.add(row["id"])
            continue
        cover = covering_rule(applying, key)
        if cover and cover["category_id"] == row["category_id"]:
            findings.append(_finding("redundant", [row["id"]], "Rule a shorter rule already covers",
                                     f"“{cover['match']}” already gives {category}, so this rule changes nothing.",
                                     [_line(key, category), _line(cover["match"], category)], [_line(cover["match"], category)],
                                     {"stop": [row["id"]]}))
            flagged.add(row["id"])
            continue
        mine = by_rule.get(row["id"], [])
        others = [c for c in mine if c != row["category_id"]]
        if len(others) >= 2:
            top = max(set(others), key=others.count)
            if others.count(top) * 2 > len(mine) and top in names:
                findings.append(_finding("disagrees", [row["id"]], "Rule your own choices keep overriding",
                                         f"{others.count(top)} of your {len(mine)} own choices for transactions this rule matches are "
                                         f"{names[top]}, not {category}.",
                                         [_line(key, category)], [_line(key, names[top])], {"repoint": {row["id"]: top}}))
                flagged.add(row["id"])
                continue

    entries = connection.execute("SELECT e.merchant_key, e.category_id, c.name FROM merchant_list_entries e JOIN expense_categories c "
                                 "ON c.id = e.category_id AND c.scope_id = e.scope_id WHERE e.scope_id = ?", (scope_id,)).fetchall()
    by_key = {row["match_key"]: row for row in rows if row["category_active"]}
    for entry in entries:
        rule = by_key.get(entry["merchant_key"])
        if rule and rule["category_id"] != entry["category_id"]:
            findings.append(_finding("merchant_clash", [f"entry={entry['merchant_key']}"], "Merchant-list entry a rule always overrides",
                                     "Your rule always wins over the merchant list, so this list entry never applies.",
                                     [_line(rule["match_key"], rule["name"]), "merchant list: " + _line(entry["merchant_key"], entry["name"])],
                                     [_line(rule["match_key"], rule["name"])], {"remove_entry": entry["merchant_key"]}))

    findings += _combine(rows, applying, chosen, flagged)
    findings += learned_findings(connection, scope_id, applying)
    return findings


def _takes(choice: dict[str, Any], prefix: str, applying: dict[str, dict[str, Any]]) -> bool:
    """Would a new rule on ``prefix`` match this choice's description (same order as ``categories.rule_for``)?"""
    if choice["exact"] == prefix:
        return True
    if choice["exact"] in applying:
        return False
    size = prefix.count(" ") + 1
    return choice["tokens"][:size] == prefix.split(" ") and (choice["rule"] is None or choice["rule"]["match"].count(" ") + 1 < size)


def _combine(rows: list[sqlite3.Row], applying: dict[str, dict[str, Any]], chosen: list[dict[str, Any]], flagged: set[str]) -> list[dict[str, Any]]:
    keys = {row["match_key"] for row in rows}
    by_first: dict[str, list[dict[str, Any]]] = {}
    for choice in chosen:
        by_first.setdefault(choice["tokens"][0], []).append(choice)
        by_first.setdefault(choice["exact"].split(" ")[0], []).append(choice)
    under: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        tokens = row["match_key"].split(" ")
        for size in range(1, len(tokens)):
            under.setdefault(" ".join(tokens[:size]), []).append(row)
    found, used = [], set()
    for prefix in sorted(under, key=lambda p: (p.count(" "), p)):
        group = under[prefix]
        candidates = [row for row in group if row["id"] not in flagged and row["id"] not in used and row["category_active"]]
        categories = {row["category_id"] for row in group}
        if len(candidates) < 2 or len(candidates) != len(group) or len(categories) != 1 or prefix in keys or not _usable_prefix(prefix):
            continue
        category_id, category = group[0]["category_id"], group[0]["name"]
        if any(c["category_id"] != category_id and _takes(c, prefix, applying) for c in by_first.get(prefix.split(" ")[0], [])):
            continue
        used.update(row["id"] for row in candidates)
        found.append(_finding("combine", [row["id"] for row in candidates], "Rules that can be combined",
                              f"{len(candidates)} rules with the same category start with “{prefix}”. One rule covers them all, "
                              f"and also other “{prefix}” lines.",
                              [_line(row["match_key"], category) for row in candidates], [_line(prefix, category)],
                              {"create": {prefix: category_id}, "stop": [row["id"] for row in candidates]}))
    return found


def tidy_rules(connection: sqlite3.Connection, scope_id: str, finding_ids: list[str]) -> dict[str, int]:
    """Apply the accepted findings, all or none."""
    current = {finding["id"]: finding for finding in check_rules(connection, scope_id)}
    wanted = list(dict.fromkeys(finding_ids))
    if not wanted or any(finding_id not in current for finding_id in wanted):
        raise CategoryError(CHANGED, 409)
    kinds: dict[str, int] = {}

    def apply():
        for finding_id in wanted:
            finding = current[finding_id]
            fix = finding["fix"]
            for key, category_id in fix.get("create", {}).items():
                save_rule(connection, scope_id, key, category_id)
            for rule_id in fix.get("stop", []):
                _stop_rule(connection, scope_id, rule_id)
            for rule_id, category_id in fix.get("repoint", {}).items():
                key = connection.execute("SELECT match_key FROM vendor_rules WHERE id = ?", (rule_id,)).fetchone()[0]
                save_rule(connection, scope_id, key, category_id)
            if key := fix.get("remove_entry"):
                connection.execute("DELETE FROM merchant_list_entries WHERE scope_id = ? AND merchant_key = ?", (scope_id, key))
                _entry_audit(connection, "merchant_list_entry_removed", scope_id, key, {})
            kinds[finding["kind"]] = kinds.get(finding["kind"], 0) + 1
        _audit(connection, "rules_tidied", "accounting_scope", scope_id, {"scope_id": scope_id, "applied": kinds})

    _write(connection, apply)
    return {"applied": len(wanted)}
