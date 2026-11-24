"""The built-in list of well-known Canadian merchants, used as a last, opt-in source of category suggestions.

Each entry maps a merchant key (``categories.merchant_key`` form) to a starter category *name*. An entry applies
to a row only when all of these hold: the scope has turned the list on; the entry is not switched off in that
scope; the scope has an active category of that name; the row is money out; the user has neither chosen a
category for the row nor has a vendor rule that matches it. ``prefix`` entries match a row's merchant key equal to
the entry key or starting with it followed by a space (the longest such entry wins); ``exact`` entries, used for
short or generic names (``rogers``, ``metro``), match only that exact key, so "rogers bank" or "metro vancouver"
are never caught.

A scope can give a built-in merchant another of its categories, and add merchants of its own (prefix entries that
name a category directly). Both are stored per scope (``merchant_list_entries``) and follow the same rules: they
apply only while the list is on, to money-out rows, after the user's own choices and vendor rules.

The list leaves out what a merchant name cannot settle: stores that sell everything (Costco, Walmart, Amazon,
Canadian Tire), transfers, card payments, cash withdrawals and income. Entries never imply tax treatment.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from accounting.categories import (
    CategoryError,
    _audit,
    _require_scope,
    _write,
    active_rules,
    merchant_key,
    require_active_category,
    typed_key,
)
from accounting.db import account_name_key

VERSION = "2026-10-ca-1"
NOT_FOUND = "Merchant not found in the built-in list"
ENTRY_NOT_FOUND = "This merchant has no change of yours to remove."


class Entry(NamedTuple):
    key: str
    category: str
    match: str = "prefix"


def _entries(category: str, *keys: str, match: str = "prefix") -> list[Entry]:
    return [Entry(key, category, match) for key in keys]


ENTRIES: tuple[Entry, ...] = tuple(
    _entries("Groceries", "loblaws", "no frills", "real canadian superstore", "zehrs", "fortinos", "provigo", "maxi",
             "food basics", "freshco", "sobeys", "safeway", "iga", "foodland", "save-on-foods", "thrifty foods", "farm boy",
             "longo's", "whole foods market", "whole foods", "t&t supermarket", "nations fresh foods", "adonis",
             "galleria supermarket", "h mart", "fresh st market", "your independent grocer", "valu-mart", "super c",
             "bulk barn", "m&m food market", "metro inc", "co-op food", "superstore")
    + _entries("Groceries", "metro", match="exact")
    + _entries("Restaurants & Coffee", "tim hortons", "starbucks", "second cup", "mcdonald's", "mcdonalds", "a&w", "wendy's",
               "wendys", "burger king", "subway", "pizza pizza", "pizza hut", "domino's", "dominos", "little caesars", "kfc",
               "popeyes", "harvey's", "harveys", "mary brown's", "swiss chalet", "boston pizza", "east side mario's", "the keg",
               "montana's", "kelseys", "milestones", "earls", "cactus club", "jack astor's", "chipotle", "freshii",
               "mucho burrito", "osmow's", "five guys", "dairy queen", "booster juice", "cora", "denny's", "uber eats",
               "uber *eats", "skipthedishes", "doordash", "coffee culture", "timothy's", "balzac's", "country style",
               "coffee time", "panago", "papa john's", "st-hubert", "a & w", "taco bell", "mr. sub", "quesada", "pita pit",
               "triple o's", "white spot", "tim horton's")
    + _entries("Transportation", "presto", "uber *trip", "uber canada/ubertrip", "lyft", "ttc", "oc transpo", "go transit",
               "via rail", "green p", "impark", "indigo park", "honk mobile", "paybyphone", "407 etr", "beck taxi",
               "communauto", "zipcar", "translink", "stm", "metrolinx")
    + _entries("Fuel", "petro-canada", "petro canada", "esso", "shell", "husky", "ultramar", "pioneer", "mobil", "chevron",
               "irving oil", "fas gas", "canadian tire gas", "costco gas", "co-op gas", "macewen", "olco")
    + _entries("Vehicle Maintenance", "midas", "mr. lube", "mr lube", "jiffy lube", "speedy auto", "kal tire", "ok tire",
               "active green + ross", "fountain tire", "great canadian oil change")
    + _entries("Utilities", "toronto hydro", "hydro one", "hydro ottawa", "alectra", "enbridge", "fortisbc", "bc hydro",
               "hydro-quebec", "hydro quebec", "epcor", "enmax", "saskpower", "manitoba hydro", "nova scotia power",
               "nb power", "union gas", "atco")
    + _entries("Phone & Internet", "bell canada", "bell mobility", "telus mobility", "telus communications", "fido", "koodo",
               "virgin plus", "virgin mobile", "freedom mobile", "chatr", "public mobile", "lucky mobile", "videotron",
               "cogeco", "eastlink", "sasktel", "teksavvy", "start.ca", "rogers wireless", "rogers communications")
    + _entries("Phone & Internet", "rogers", "telus", "shaw", "bell", match="exact")
    + _entries("Insurance", "intact insurance", "td insurance", "aviva", "desjardins insurance", "the co-operators",
               "belairdirect", "sonnet", "sun life", "economical insurance", "wawanesa", "allstate", "rbc insurance")
    + _entries("Healthcare & Pharmacy", "shoppers drug mart", "shoppers drug", "rexall", "jean coutu", "pharmasave",
               "lifelabs", "dynacare", "uniprix", "familiprix", "pharmaprix")
    + _entries("Personal Care", "great clips", "first choice haircutters", "sephora", "bath & body works", "lush",
               "sally beauty", "mac cosmetics")
    + _entries("Household & Home", "home depot", "the home depot", "rona", "lowe's", "lowes", "ikea", "home hardware",
               "structube", "the brick", "leon's", "homesense", "wayfair", "kitchen stuff plus", "linen chest")
    + _entries("Clothing & Shopping", "winners", "marshalls", "hudson's bay", "sport chek", "h&m", "uniqlo", "zara", "gap",
               "old navy", "roots", "aritzia", "simons", "lululemon", "mark's", "reitmans", "la vie en rose", "ardene",
               "foot locker", "aldo", "sporting life", "best buy", "the source", "indigo", "chapters", "atmosphere",
               "sail", "decathlon")
    + _entries("Office Supplies", "staples", "grand & toy", "bureau en gros")
    + _entries("Software & Subscriptions", "netflix", "netflix.com", "spotify", "disney plus", "disneyplus",
               "apple.com/bill", "adobe", "dropbox", "github", "openai", "amazon prime", "audible", "zoom.us", "canva",
               "1password", "microsoft", "google storage", "paramount+")
    + _entries("Entertainment & Recreation", "cineplex", "landmark cinemas", "ticketmaster", "steamgames.com",
               "steampowered.com", "playstation", "xbox", "nintendo", "goodlife fitness", "la fitness", "fit4less",
               "planet fitness", "anytime fitness", "ymca", "canada's wonderland", "ripley's aquarium", "ontario parks",
               "parks canada", "livenation", "live nation")
    + _entries("Travel & Accommodation", "air canada", "westjet", "porter airlines", "flair airlines", "airbnb", "expedia",
               "booking.com", "marriott", "hilton", "holiday inn", "best western", "fairmont", "enterprise rent-a-car",
               "avis", "hertz", "national car rental")
    + _entries("Bank Fees & Interest", "monthly fee", "nsf fee", "overdraft interest", "purchase interest", "annual fee",
               "cash advance interest", "service charge", "monthly account fee", "interac e-transfer fee",
               "overdraft fee", match="exact")
    + _entries("Taxes & Government Fees", "serviceontario", "service ontario", "service bc", "passport canada", "saaq")
    + _entries("Education", "coursera", "udemy", "skillshare", "chegg")
    + _entries("Donations", "canadahelps", "canadahelps.org", "sickkids foundation", "canadian red cross", "unicef canada",
               "world vision canada")
    + _entries("Professional Services", "h&r block")
)
_BY_KEY = {entry.key: entry for entry in ENTRIES}


def find_key(description: str | None, entries: dict[str, str]) -> str | None:
    """The entry key a description belongs to among ``entries`` (key -> match): its exact key, else the longest
    leading words of its merchant key that form a prefix entry."""
    key = merchant_key(description)
    if not key:
        return None
    if entries.get(key) == "exact":
        return key
    tokens = key.split(" ")
    for size in range(len(tokens), 0, -1):
        candidate = " ".join(tokens[:size])
        if entries.get(candidate) == "prefix":
            return candidate
    return None


@dataclass
class CategoryContext:
    """What decides a row's category besides its own choice: the scope's vendor rules and, when on, the list."""

    rules: dict[str, dict[str, Any]]
    # entry key -> {"category_id", "category_name", "match"} for entries (built-in, changed or added by the user) that
    # can apply in this scope; empty when the list is off
    builtin: dict[str, dict[str, Any]] = field(default_factory=dict)
    kinds: dict[str, str] | None = None  # entry key -> match, computed once by ``category_context``

    def builtin_for(self, description: str | None, direction: str | None) -> dict[str, Any] | None:
        if not self.builtin or direction != "debit":
            return None
        key = find_key(description, {k: v["match"] for k, v in self.builtin.items()} if self.kinds is None else self.kinds)
        if key is None:
            return None
        return {"category_id": self.builtin[key]["category_id"], "category_name": self.builtin[key]["category_name"], "match": key}


def _enabled(connection: sqlite3.Connection, scope_id: str) -> bool:
    row = connection.execute("SELECT enabled FROM merchant_list_settings WHERE scope_id = ?", (scope_id,)).fetchone()
    return bool(row and row[0])


def _excluded(connection: sqlite3.Connection, scope_id: str) -> set[str]:
    return {row[0] for row in connection.execute(
        "SELECT merchant_key FROM merchant_list_exclusions WHERE scope_id = ? AND excluded = 1", (scope_id,))}


def _active_categories(connection: sqlite3.Connection, scope_id: str) -> dict[str, tuple[str, str]]:
    """name_key -> (category id, name) of the scope's active categories."""
    return {row["name_key"]: (row["id"], row["name"]) for row in connection.execute(
        "SELECT id, name, name_key FROM expense_categories WHERE scope_id = ? AND is_active = 1", (scope_id,))}


def _scope_entries(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    """The list as this scope has it: merchants the user added (first, by name), then the built-in entries with any
    category the user chose for them. ``applies`` is (category id, name) when the entry's category is active, else None."""
    categories = _active_categories(connection, scope_id)
    excluded = _excluded(connection, scope_id)
    own = {row["merchant_key"]: row for row in connection.execute(
        "SELECT e.merchant_key, e.category_id, e.match, c.name, c.is_active FROM merchant_list_entries e JOIN expense_categories c "
        "ON c.id = e.category_id AND c.scope_id = e.scope_id WHERE e.scope_id = ? ORDER BY e.merchant_key", (scope_id,))}

    def chosen(row: sqlite3.Row) -> tuple[str, str] | None:
        return (row["category_id"], row["name"]) if row["is_active"] else None

    entries = [{"key": key, "category": row["name"], "default_category": None, "category_id": row["category_id"],
                "match": row["match"], "custom": True, "excluded": False, "applies": chosen(row)}
               for key, row in own.items() if key not in _BY_KEY]
    for entry in ENTRIES:
        row = own.get(entry.key)
        entries.append({"key": entry.key, "category": row["name"] if row else entry.category, "default_category": entry.category,
                        "category_id": row["category_id"] if row else None, "match": entry.match, "custom": False,
                        "excluded": entry.key in excluded,
                        "applies": chosen(row) if row else categories.get(account_name_key(entry.category))})
    return entries


def category_context(connection: sqlite3.Connection, scope_id: str) -> CategoryContext:
    context = CategoryContext(rules=active_rules(connection, scope_id))
    if not _enabled(connection, scope_id):
        return context
    for entry in _scope_entries(connection, scope_id):
        if entry["applies"] and not entry["excluded"]:
            context.builtin[entry["key"]] = {"category_id": entry["applies"][0], "category_name": entry["applies"][1], "match": entry["match"]}
    context.kinds = {key: value["match"] for key, value in context.builtin.items()}
    return context


def _pending_matches(connection: sqlite3.Connection, scope_id: str, context: CategoryContext) -> dict[str, int]:
    """entry key -> unposted, included, money-out rows that currently take their category from that entry."""
    from accounting.categories import rule_for

    counts: dict[str, int] = {}
    if not context.builtin:
        return counts
    for description, direction in connection.execute(
            "SELECT COALESCE(v.description, r.description), COALESCE(v.direction, CASE WHEN r.debit_minor IS NOT NULL THEN 'debit' "
            "WHEN r.credit_minor IS NOT NULL THEN 'credit' END) FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id "
            "JOIN import_batches b ON b.id = f.batch_id LEFT JOIN import_record_reviews v ON v.record_id = r.id "
            "WHERE b.scope_id = ? AND COALESCE(v.status, 'pending') = 'pending' AND v.category_id IS NULL", (scope_id,)):
        if rule_for(context.rules, description):
            continue
        match = context.builtin_for(description, direction)
        if match:
            counts[match["match"]] = counts.get(match["match"], 0) + 1
    return counts


def list_state(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    _require_scope(connection, scope_id, NOT_FOUND)
    enabled = _enabled(connection, scope_id)
    counts = _pending_matches(connection, scope_id, category_context(connection, scope_id))
    entries = [{key: value for key, value in entry.items() if key != "applies"}
               | {"category_available": entry["applies"] is not None, "pending_matches": counts.get(entry["key"], 0)}
               for entry in _scope_entries(connection, scope_id)]
    return {"scope_id": scope_id, "enabled": enabled, "version": VERSION, "entry_count": len(entries),
            "entries_without_category": sum(not e["category_available"] for e in entries), "entries": entries}


def set_enabled(connection: sqlite3.Connection, scope_id: str, enabled: bool) -> dict[str, Any]:
    _require_scope(connection, scope_id, NOT_FOUND)
    if _enabled(connection, scope_id) != enabled:
        def write():
            connection.execute(
                "INSERT INTO merchant_list_settings(scope_id, enabled) VALUES (?, ?) ON CONFLICT(scope_id) DO UPDATE SET "
                "enabled = excluded.enabled, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')", (scope_id, int(enabled)))
            _audit(connection, "merchant_list_changed", "accounting_scope", scope_id,
                   {"scope_id": scope_id, "enabled": enabled, "version": VERSION}, before={"enabled": not enabled})

        _write(connection, write)
    return list_state(connection, scope_id)


def set_excluded(connection: sqlite3.Connection, scope_id: str, key: str, excluded: bool) -> dict[str, Any]:
    _require_scope(connection, scope_id, NOT_FOUND)
    if key not in _BY_KEY:
        raise CategoryError(NOT_FOUND, 404)
    if (key in _excluded(connection, scope_id)) != excluded:
        def write():
            connection.execute(
                "INSERT INTO merchant_list_exclusions(scope_id, merchant_key, excluded) VALUES (?, ?, ?) ON CONFLICT(scope_id, merchant_key) "
                "DO UPDATE SET excluded = excluded.excluded, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')", (scope_id, key, int(excluded)))
            _audit(connection, "merchant_list_entry_changed", "accounting_scope", scope_id,
                   {"scope_id": scope_id, "merchant_key": key, "excluded": excluded})

        _write(connection, write)
    return list_state(connection, scope_id)


def _entry_audit(connection: sqlite3.Connection, action: str, scope_id: str, key: str, after: dict[str, Any]) -> None:
    # A built-in key is the app's own data; a merchant the user typed is not written to the audit log.
    builtin = key in _BY_KEY
    _audit(connection, action, "accounting_scope", scope_id,
           {"scope_id": scope_id, "custom": not builtin} | ({"merchant_key": key} if builtin else {}) | after)


def save_entry(connection: sqlite3.Connection, scope_id: str, text: str, category_id: str) -> dict[str, Any]:
    """Give a merchant a category in this scope's list: another category for a built-in merchant, or a merchant the
    user adds (matched on its leading words, like the built-in ones). Choosing a built-in merchant's own category
    again removes the change."""
    _require_scope(connection, scope_id, NOT_FOUND)
    key = typed_key(text)
    require_active_category(connection, scope_id, category_id)
    builtin = _BY_KEY.get(key)
    if builtin:
        (name_key,) = connection.execute("SELECT name_key FROM expense_categories WHERE id = ?", (category_id,)).fetchone()
        if name_key == account_name_key(builtin.category):
            if _own_row(connection, scope_id, key):
                return remove_entry(connection, scope_id, key)
            return list_state(connection, scope_id)
    row = _own_row(connection, scope_id, key)
    if row is None or row["category_id"] != category_id:
        def write():
            connection.execute(
                "INSERT INTO merchant_list_entries(scope_id, merchant_key, category_id, match) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(scope_id, merchant_key) DO UPDATE SET category_id = excluded.category_id, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')", (scope_id, key, category_id, builtin.match if builtin else "prefix"))
            _entry_audit(connection, "merchant_list_entry_saved", scope_id, key, {"category_id": category_id})

        _write(connection, write)
    return list_state(connection, scope_id)


def remove_entry(connection: sqlite3.Connection, scope_id: str, text: str) -> dict[str, Any]:
    """Drop a merchant the user added, or give a built-in merchant its own category back."""
    _require_scope(connection, scope_id, NOT_FOUND)
    key = typed_key(text)
    if _own_row(connection, scope_id, key) is None:
        raise CategoryError(ENTRY_NOT_FOUND, 404)

    def delete():
        connection.execute("DELETE FROM merchant_list_entries WHERE scope_id = ? AND merchant_key = ?", (scope_id, key))
        _entry_audit(connection, "merchant_list_entry_removed", scope_id, key, {})

    _write(connection, delete)
    return list_state(connection, scope_id)


def _own_row(connection: sqlite3.Connection, scope_id: str, key: str) -> sqlite3.Row | None:
    return connection.execute("SELECT category_id FROM merchant_list_entries WHERE scope_id = ? AND merchant_key = ?",
                              (scope_id, key)).fetchone()
