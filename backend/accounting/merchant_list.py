"""The built-in list of well-known Canadian merchants, used as a last, opt-in source of category suggestions.

Each entry maps a merchant key (``categories.merchant_key`` form) to a starter category *name*. An entry applies
to a row only when all of these hold: the scope has turned the list on; the entry is not switched off in that
scope; the scope has an active category of that name; the row is money out; the user has neither chosen a
category for the row nor has a vendor rule that matches it. ``prefix`` entries match a row's merchant key equal to
the entry key or starting with it followed by a space (the longest such entry wins); ``exact`` entries, used for
short or generic names (``rogers``, ``metro``), match only that exact key, so "rogers bank" or "metro vancouver"
are never caught.

The list leaves out what a merchant name cannot settle: stores that sell everything (Costco, Walmart, Amazon,
Canadian Tire), transfers, card payments, cash withdrawals and income. Entries never imply tax treatment.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from accounting.categories import CategoryError, _audit, _require_scope, _write, active_rules, merchant_key
from accounting.db import account_name_key

VERSION = "2026-10-ca-1"
NOT_FOUND = "Merchant not found in the built-in list"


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
_PREFIX = {entry.key: entry for entry in ENTRIES if entry.match == "prefix"}
_EXACT = {entry.key: entry for entry in ENTRIES if entry.match == "exact"}
_BY_KEY = {entry.key: entry for entry in ENTRIES}


def find_entry(description: str | None) -> Entry | None:
    """The list entry a description belongs to, regardless of scope settings (longest prefix, or exact)."""
    key = merchant_key(description)
    if not key:
        return None
    if key in _EXACT:
        return _EXACT[key]
    tokens = key.split(" ")
    for size in range(len(tokens), 0, -1):
        candidate = " ".join(tokens[:size])
        if candidate in _PREFIX:
            return _PREFIX[candidate]
    return None


@dataclass
class CategoryContext:
    """What decides a row's category besides its own choice: the scope's vendor rules and, when on, the list."""

    rules: dict[str, dict[str, Any]]
    # entry key -> {"category_id", "category_name"} for entries that can apply in this scope; empty when the list is off
    builtin: dict[str, dict[str, Any]] = field(default_factory=dict)

    def builtin_for(self, description: str | None, direction: str | None) -> dict[str, Any] | None:
        if not self.builtin or direction != "debit":
            return None
        entry = find_entry(description)
        if entry is None or entry.key not in self.builtin:
            return None
        return self.builtin[entry.key] | {"match": entry.key}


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


def category_context(connection: sqlite3.Connection, scope_id: str) -> CategoryContext:
    context = CategoryContext(rules=active_rules(connection, scope_id))
    if not _enabled(connection, scope_id):
        return context
    categories = _active_categories(connection, scope_id)
    excluded = _excluded(connection, scope_id)
    for entry in ENTRIES:
        category = categories.get(account_name_key(entry.category))
        if category and entry.key not in excluded:
            context.builtin[entry.key] = {"category_id": category[0], "category_name": category[1]}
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
    categories = _active_categories(connection, scope_id)
    excluded = _excluded(connection, scope_id)
    counts = _pending_matches(connection, scope_id, category_context(connection, scope_id))
    entries = [{"key": entry.key, "category": entry.category, "match": entry.match,
                "category_available": account_name_key(entry.category) in categories, "excluded": entry.key in excluded,
                "pending_matches": counts.get(entry.key, 0)} for entry in ENTRIES]
    return {"scope_id": scope_id, "enabled": enabled, "version": VERSION, "entry_count": len(ENTRIES),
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
