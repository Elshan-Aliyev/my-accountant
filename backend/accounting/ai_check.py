"""AI rule check with a local model (Ollama on this computer only): suggestions the definitive rule check cannot make.

Privacy: the model is only ever reached at ``OLLAMA_URL`` (this computer). It is sent category names, rule merchant
names with their categories and the merchant names of uncategorized posted transactions; never amounts, dates,
accounts or full descriptions.

A run (in the background, with progress) asks the model, in small batches, for the following. A laptop processor
reads long prompts slowly, so each request is kept small: at most ``RULES_IN_PROMPT`` rules that look related, and a
run asks about at most ``MAX_MERCHANTS`` merchants (the most frequent not asked before; the next run takes the next):
- ``ai_new_rule``: an uncategorized merchant's category, optionally because it is the same business as an existing
  rule written differently (``like``);
- ``ai_align``: rules that name one business but have different categories, and the one category they should share.
Every answer is checked by code before the user sees it: only real uncategorized merchants with no rule, real active
categories and real active rules are kept, never a suggestion the user rejected before. Suggestions wait as
``pending`` until the user accepts (applies) or rejects them; a new run replaces the pending ones.

Learning: an accepted suggestion records what it taught. A ``like`` whose merchant differs from the rule's by one
word teaches an ``alias`` ("amzn ≈ amazon"); a new rule without one teaches a ``prefix`` (its leading word, or two
when the first is short) for its category. A pattern accepted ``PROMOTE_AFTER`` times is promoted: the definitive
rule check (``rule_quality``) then finds such cases itself, without the AI (``learned_findings``).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Any

from accounting.categories import _audit, active_rules, is_prefix_only, merchant_key, rule_for, save_rule

OLLAMA_URL = "http://127.0.0.1:11434"
UNAVAILABLE = "The local AI (Ollama) is not running on this computer. Start Ollama and try again."
NOT_INSTALLED = "That model is not installed in Ollama on this computer."
RUNNING = "An AI check is already running for this scope."
CHANGED = "These suggestions are no longer current. Run the AI check again."
SCOPE_NOT_FOUND = "Scope not found"
PROMOTE_AFTER = 3
PREFERRED_MODELS = ("llama3.1:latest", "llama3.1:8b", "llama3.2:3b")
MERCHANT_BATCH, RULE_BATCH, MAX_MERCHANTS, RULES_IN_PROMPT = 15, 30, 60, 30
_SHORT_WORDS = 4
_COMMON = {"the", "and", "for", "from", "with", "payment", "purchase", "transfer", "deposit", "withdrawal", "interac", "online", "bill", "pos",
           "visa", "debit", "credit", "refund", "return", "reversal", "memo"}


class AiError(ValueError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


# --- talking to the local model (replaced by a fake in tests) -------------------------------------------------

def _post(path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(OLLAMA_URL + path, data=data, headers={"Content-Type": "application/json"},  # noqa: S310  (fixed loopback URL)
                                     method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310  (fixed loopback http URL)
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise AiError(UNAVAILABLE, 503) from exc


def list_models() -> list[str]:
    return [model["name"] for model in _post("/api/tags", None, 3).get("models", [])]


def ask_model(model: str, prompt: str) -> Any:
    """The model's answer to ``prompt`` as parsed JSON (an empty object when it is not valid JSON)."""
    answer = _post("/api/generate", {"model": model, "prompt": prompt, "stream": False, "format": "json",
                                     "options": {"temperature": 0, "num_ctx": 4096}}, 900)
    try:
        return json.loads(answer.get("response") or "{}")
    except ValueError:
        return {}


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="ai-check").start()


def models_state(connection: sqlite3.Connection) -> dict[str, Any]:
    try:
        names = list_models()
    except AiError:
        return {"available": False, "models": [], "default": None}
    saved = connection.execute("SELECT value_json FROM application_settings WHERE key = 'ai_model'").fetchone()
    saved_name = json.loads(saved[0]) if saved else None
    default = saved_name if saved_name in names else next((m for m in PREFERRED_MODELS if m in names),
                                                           next((m for m in names if m.startswith("llama")), names[0] if names else None))
    return {"available": True, "models": names, "default": default}


# --- what the model is asked ----------------------------------------------------------------------------------

def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise AiError(SCOPE_NOT_FOUND, 404)


def _uncategorized(connection: sqlite3.Connection, scope_id: str, applying: dict[str, dict[str, Any]]) -> Counter:
    """Merchant names of uncategorized posted transactions that no rule covers, with how many transactions each."""
    counts: Counter = Counter()
    for (description,) in connection.execute(
            "SELECT description FROM transactions WHERE scope_id = ? AND category_id IS NULL AND removed_at IS NULL", (scope_id,)):
        key = merchant_key(description)
        if key and sum(ch.isalpha() for ch in key) >= 3 and not rule_for(applying, description):
            counts[key] += 1
    return counts


def _name_form(key: str) -> str:
    """A merchant's first word reduced to its letters, first letter plus consonants: "wal*mart" and "walmart" agree,
    and so do "amzn" and "amazon"."""
    letters = "".join(ch for ch in key.split(" ")[0] if ch.isalpha())
    return letters[:1] + "".join(ch for ch in letters[1:] if ch not in "aeiouy")


# Canadian places that start merchant names without being the business ("toronto hydro", "toronto pizza").
_PLACES = {
    "toronto", "montreal", "vancouver", "calgary", "edmonton", "ottawa", "winnipeg", "quebec", "hamilton", "kitchener", "london",
    "victoria", "halifax", "oshawa", "windsor", "saskatoon", "regina", "sherbrooke", "barrie", "kelowna", "abbotsford", "kingston",
    "guelph", "moncton", "brantford", "thunder", "peterborough", "lethbridge", "nanaimo", "kamloops", "belleville", "sarnia",
    "fredericton", "chilliwack", "charlottetown", "mississauga", "brampton", "markham", "vaughan", "oakville", "burlington",
    "richmond", "surrey", "burnaby", "laval", "gatineau", "longueuil", "thornhill", "scarborough", "etobicoke", "york", "newmarket",
    "aurora", "pickering", "ajax", "whitby", "milton", "waterloo", "cambridge", "niagara", "welland", "cornwall", "timmins", "sudbury",
    "orillia", "stratford", "woodstock", "collingwood", "whitehorse", "yellowknife", "iqaluit", "north", "south", "east", "west",
    "downtown", "canada", "ontario", "alberta",
}


def _same_name(a: str, b: str) -> bool:
    """Whether two merchant names can be one business: they start with the same name (first word), written alike.
    When that first word is a place, sharing it says nothing: then one name's words must contain the other's."""
    form_a, form_b = _name_form(a), _name_form(b)
    if len(form_a) < 3 or form_a != form_b:
        return False
    words_a, words_b = a.split(" "), b.split(" ")
    if words_a[0] not in _PLACES and words_b[0] not in _PLACES:
        return True
    rest_a, rest_b = set(words_a[1:]), set(words_b[1:])
    return bool(rest_a and rest_b) and (rest_a <= rest_b or rest_b <= rest_a)


def _context(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    # A rule on bank wording alone ("visa debit refund") names no merchant; the model never sees it as one.
    applying = {key: rule for key, rule in active_rules(connection, scope_id).items() if not is_prefix_only(key)}
    categories = {name.casefold(): (category_id, name) for category_id, name in connection.execute(
        "SELECT id, name FROM expense_categories WHERE scope_id = ? AND is_active = 1 ORDER BY name", (scope_id,))}
    rejected = {row[0] for row in connection.execute(
        "SELECT dedupe_key FROM ai_suggestions WHERE scope_id = ? AND status = 'rejected'", (scope_id,))}
    return {"rules": applying, "categories": categories, "uncategorized": _uncategorized(connection, scope_id, applying), "rejected": rejected}


def _words(key: str) -> set[str]:
    return {word for word in key.split(" ") if sum(ch.isalpha() for ch in word) >= _SHORT_WORDS and word not in _COMMON}


def _related_rules(merchants: list[str], context: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Rules that may be the same business as one of ``merchants``: same first word, same first letters, or a shared word."""
    firsts = {m.split(" ")[0] for m in merchants}
    starts = {first[:3] for first in firsts if len(first) >= 3}
    words = set().union(*(_words(m) for m in merchants))
    scored = []
    for key, rule in context["rules"].items():
        first = key.split(" ")[0]
        score = 3 * (first in firsts) + 2 * bool(_words(key) & words) + (first[:3] in starts)
        if score:
            scored.append((-score, key, rule))
    return [(key, rule) for _, key, rule in sorted(scored)[:RULES_IN_PROMPT]]


def _new_rules_prompt(merchants: list[str], context: dict[str, Any]) -> str:
    rules = _related_rules(merchants, context)
    known = ("Existing rules (merchant -> category):\n" + "\n".join(f"{key} -> {rule['category_name']}" for key, rule in rules) + "\n"
             if rules else "")
    return (
        "You help categorize bank transactions. Use only these categories: "
        + ", ".join(name for _, name in context["categories"].values()) + ".\n"
        + known +
        "Uncategorized merchants:\n" + "\n".join(merchants) + "\n"
        "For each uncategorized merchant you are confident about, give its category. If it is the same business as an "
        "existing rule's merchant written differently, put that rule's merchant in \"like\", else leave \"like\" empty. "
        "Skip merchants you are unsure about. Answer only JSON: "
        '{"new_rules": [{"merchant": "...", "category": "...", "like": "..."}]}'
    )


def _same_business_prompt(keys: list[str], context: dict[str, Any]) -> str:
    return (
        "These are merchant rules (merchant -> category):\n"
        + "\n".join(f"{key} -> {context['rules'][key]['category_name']}" for key in keys) + "\n"
        "Find rules that name the same business written differently but have different categories, and the one "
        "category from their own categories they should all have. Do not list rules for different businesses. "
        'Answer only JSON: {"same_business": [{"rules": ["...", "..."], "category": "..."}]}'
    )


# --- checking the answers ------------------------------------------------------------------------------------

def _line(key: str, category: str) -> str:
    return f"{key} → {category}"


def _alias(merchant: str, like: str) -> tuple[str, str] | None:
    """(new word, rule word) when the two names differ in exactly one word."""
    a, b = merchant.split(" "), like.split(" ")
    differ = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    return (a[differ[0]], b[differ[0]]) if len(a) == len(b) and len(differ) == 1 else None


def _prefix(merchant: str) -> str | None:
    words = merchant.split(" ")
    prefix = words[0] if len(words[0]) >= _SHORT_WORDS or len(words) == 1 else " ".join(words[:2])
    return prefix if sum(ch.isalpha() for ch in prefix) >= _SHORT_WORDS and prefix.split(" ")[0] not in _COMMON else None


def _new_rule_suggestions(answer: Any, merchants: list[str], context: dict[str, Any], seen: set[str]) -> list[dict[str, Any]]:
    items = answer.get("new_rules") if isinstance(answer, dict) else None
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        merchant = str(item.get("merchant") or "").strip().casefold()
        category = context["categories"].get(str(item.get("category") or "").strip().casefold())
        like = str(item.get("like") or "").strip().casefold()
        if merchant not in merchants or category is None or merchant in context["rules"]:
            continue
        dedupe = f"{merchant}|{category[0]}"
        if dedupe in seen or dedupe in context["rejected"]:
            continue
        seen.add(dedupe)
        like = like if like in context["rules"] and _same_name(merchant, like) else ""
        alias = _alias(merchant, like) if like else None
        teaches = ({"kind": "alias", "signature": "|".join(sorted(alias)), "pattern": f"{alias[0]} ≈ {alias[1]}", "words": list(alias)}
                   if alias else None if like else
                   ({"kind": "prefix", "signature": f"{p}|{category[0]}", "pattern": f"{p} … → {category[1]}", "prefix": p, "category_id": category[0]}
                    if (p := _prefix(merchant)) else None))
        count = context["uncategorized"][merchant]
        found.append({"kind": "ai_new_rule", "dedupe_key": dedupe, "title": "New rule for an uncategorized merchant",
                      "detail": (f"Looks like the same business as your rule “{like}”." if like else "The AI recognises this merchant.")
                      + f" {count} uncategorized transaction{'s' if count != 1 else ''} would get a category.",
                      "before": [f"{merchant}: no rule ({count} uncategorized)"], "after": [_line(merchant, category[1])],
                      "fix": {"create": {merchant: category[0]}}, "teaches": teaches,
                      "merchant": merchant, "category_id": category[0], "like": like})
    return found


def _starts(key: str, prefix: str) -> bool:
    return key == prefix or key.startswith(prefix + " ")


def _merge_branches(found: list[dict[str, Any]], asked: list[str], context: dict[str, Any]) -> list[dict[str, Any]]:
    """Answers for several merchants that start with the same distinctive word(s) and got the same category become one
    rule on those words ("megamart thornhill", "megamart kingston" → "megamart"): rules match on leading words, so it
    covers every branch, now and later. Kept separate when any answer or existing rule starting with those words has
    another category, when a rule on them exists, or when the user rejected that merged rule before."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in found:
        if item["kind"] == "ai_new_rule" and (prefix := _prefix(item["merchant"])):
            groups.setdefault(prefix, []).append(item)
    merged, absorbed = [], set()
    for prefix, items in groups.items():
        categories = {item["category_id"] for item in items}
        if len(items) < 2 or len(categories) != 1 or prefix in context["rules"]:
            continue
        category_id = categories.pop()
        if any(_starts(key, prefix) and rule["category_id"] != category_id for key, rule in context["rules"].items()):
            continue
        dedupe = f"{prefix}|{category_id}"
        if dedupe in context["rejected"]:
            continue
        answered = [item["merchant"] for item in items]
        others = sorted((key for key in context["uncategorized"] if _starts(key, prefix) and key not in answered),
                        key=lambda key: (-context["uncategorized"][key], key))
        def today(key: str, answered: list[str] = answered) -> str:
            n = context["uncategorized"][key]
            note = "" if key in answered else ", the AI was unsure" if key in asked else ", not checked by the AI yet"
            return f"{key}: no rule ({n} uncategorized{note})"
        total = sum(context["uncategorized"][key] for key in answered + others)
        name = items[0]["after"][0].split(" → ", 1)[1]
        likes = sorted({item["like"] for item in items if item["like"]})
        merged.append({"kind": "ai_new_rule", "dedupe_key": dedupe, "title": "One rule for several branches of a business",
                       "detail": (f"Looks like the same business as your rule “{likes[0]}”. " if likes else "")
                       + f"The AI gave {len(items)} merchants starting with “{prefix}” the category {name}. One rule covers them all, "
                       f"and future branches: {total} uncategorized transaction{'s' if total != 1 else ''} would get a category.",
                       "before": [today(key) for key in answered + others], "after": [_line(prefix, name)],
                       "fix": {"create": {prefix: category_id}}, "merchants": answered,
                       "teaches": {"kind": "prefix", "signature": dedupe, "pattern": f"{prefix} … → {name}", "prefix": prefix, "category_id": category_id}})
        absorbed.update(id(item) for item in items)
    return [item for item in found if id(item) not in absorbed] + merged


def _align_suggestions(answer: Any, context: dict[str, Any], seen: set[str]) -> list[dict[str, Any]]:
    items = answer.get("same_business") if isinstance(answer, dict) else None
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("rules"), list):
            continue
        keys = sorted({str(key).strip().casefold() for key in item["rules"]})
        category = context["categories"].get(str(item.get("category") or "").strip().casefold())
        if len(keys) < 2 or category is None or any(key not in context["rules"] for key in keys):
            continue
        if not all(_same_name(keys[0], key) for key in keys[1:]):  # a shared town or word is not one business
            continue
        current = {context["rules"][key]["category_id"] for key in keys}
        if len(current) < 2 or category[0] not in current:
            continue
        dedupe = f"{'|'.join(keys)}|{category[0]}"
        if dedupe in seen or dedupe in context["rejected"]:
            continue
        seen.add(dedupe)
        pairs = [_alias(a, b) for a in keys for b in keys if a < b]
        alias = next((pair for pair in pairs if pair), None)
        found.append({"kind": "ai_align", "dedupe_key": dedupe, "title": "Rules for one business with different categories",
                      "detail": "The AI reads these as the same business. They should share one category.",
                      "before": [_line(key, context["rules"][key]["category_name"]) for key in keys],
                      "after": [_line(key, category[1]) for key in keys],
                      "fix": {"repoint": {key: category[0] for key in keys if context["rules"][key]["category_id"] != category[0]}},
                      "teaches": {"kind": "alias", "signature": "|".join(sorted(alias)), "pattern": f"{alias[0]} ≈ {alias[1]}",
                                  "words": list(alias)} if alias else None})
    return found


# --- runs ----------------------------------------------------------------------------------------------------

def start_run(connection: sqlite3.Connection, database: str, scope_id: str, model: str) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    if model not in list_models():
        raise AiError(NOT_INSTALLED, 422)
    if connection.execute("SELECT 1 FROM ai_runs WHERE scope_id = ? AND status = 'running'", (scope_id,)).fetchone():
        raise AiError(RUNNING, 409)
    run_id = str(uuid.uuid4())
    connection.execute("INSERT INTO ai_runs(id, scope_id, model, status) VALUES (?,?,?, 'running')", (run_id, scope_id, model))
    connection.execute("INSERT INTO application_settings(key, value_json) VALUES ('ai_model', ?) ON CONFLICT(key) DO UPDATE SET "
                       "value_json = excluded.value_json, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')", (json.dumps(model),))
    connection.commit()
    _spawn(lambda: _run(database, scope_id, run_id, model))
    return {"run_id": run_id}


def _undecided(connection: sqlite3.Connection, scope_id: str) -> set[str]:
    """Merchants of new-rule suggestions still waiting for the user: a new run replaces those cards, so it asks again."""
    merchants: set[str] = set()
    for (payload_json,) in connection.execute("SELECT payload_json FROM ai_suggestions WHERE scope_id = ? AND status = 'pending' "
                                              "AND kind = 'ai_new_rule'", (scope_id,)):
        payload = json.loads(payload_json)
        merchants.update(payload.get("merchants") or ([payload["merchant"]] if payload.get("merchant") else payload["fix"]["create"]))
    return merchants


def _next_merchants(connection: sqlite3.Connection, scope_id: str, uncategorized: Counter) -> list[str]:
    """The most frequent uncategorized merchants not asked about before; once all were asked, start over. Merchants
    whose cards are still undecided are asked again."""
    undecided = _undecided(connection, scope_id)
    if undecided:
        connection.executemany("DELETE FROM ai_asked WHERE scope_id = ? AND merchant_key = ?", [(scope_id, key) for key in undecided])
    asked = {row[0] for row in connection.execute("SELECT merchant_key FROM ai_asked WHERE scope_id = ?", (scope_id,))}
    fresh = [key for key, _ in uncategorized.most_common() if key not in asked]
    if not fresh and asked:
        connection.execute("DELETE FROM ai_asked WHERE scope_id = ?", (scope_id,))
        fresh = [key for key, _ in uncategorized.most_common()]
    return fresh[:MAX_MERCHANTS]


def _comparable_rules(rules: dict[str, dict[str, Any]]) -> list[str]:
    """Rules sharing a word with a rule of another category: only those can be one business with two categories."""
    by_word: dict[str, list[str]] = {}
    for key in rules:
        for word in _words(key):
            by_word.setdefault(word, []).append(key)
    keep = {key for keys in by_word.values() if len({rules[k]["category_id"] for k in keys}) > 1 for key in keys}
    return sorted(keep)


def _run(database: str, scope_id: str, run_id: str, model: str) -> None:
    from accounting import observability
    from accounting.db import connect

    connection = connect(database)
    started = time.perf_counter()
    try:
        context = _context(connection, scope_id)
        merchants = _next_merchants(connection, scope_id, context["uncategorized"])
        merchant_batches = [merchants[i:i + MERCHANT_BATCH] for i in range(0, len(merchants), MERCHANT_BATCH)]
        keys = _comparable_rules(context["rules"])
        rule_batches = [keys[i:i + RULE_BATCH] for i in range(0, len(keys), RULE_BATCH)]
        connection.execute("UPDATE ai_runs SET total_steps = ? WHERE id = ?", (len(merchant_batches) + len(rule_batches), run_id))
        connection.commit()
        found, seen = [], set()
        for batch in merchant_batches:
            found += _new_rule_suggestions(ask_model(model, _new_rules_prompt(batch, context)), batch, context, seen)
            connection.executemany("INSERT OR IGNORE INTO ai_asked(scope_id, merchant_key) VALUES (?,?)", [(scope_id, key) for key in batch])
            connection.execute("UPDATE ai_runs SET done_steps = done_steps + 1 WHERE id = ?", (run_id,))
            connection.commit()
        found = _merge_branches(found, merchants, context)
        for batch in rule_batches:
            found += _align_suggestions(ask_model(model, _same_business_prompt(batch, context)), context, seen)
            connection.execute("UPDATE ai_runs SET done_steps = done_steps + 1 WHERE id = ?", (run_id,))
            connection.commit()
        connection.execute("UPDATE ai_suggestions SET status = 'stale', decided_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                           "WHERE scope_id = ? AND status = 'pending'", (scope_id,))
        for suggestion in found:
            connection.execute("INSERT INTO ai_suggestions(id, scope_id, run_id, kind, dedupe_key, payload_json) VALUES (?,?,?,?,?,?)",
                               (str(uuid.uuid4()), scope_id, run_id, suggestion["kind"], suggestion["dedupe_key"], json.dumps(suggestion)))
        connection.execute("UPDATE ai_runs SET status = 'done', suggestion_count = ?, finished_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                           "WHERE id = ?", (len(found), run_id))
        _audit(connection, "ai_check_run", "accounting_scope", scope_id, {"scope_id": scope_id, "model": model, "suggestions": len(found)})
        connection.commit()
        observability.event("ai_check_done", model=model, merchants=len(merchants), rule_batches=len(rule_batches),
                            suggestions=len(found), seconds=round(time.perf_counter() - started, 1))
    except Exception as exc:  # noqa: BLE001 - any failure ends the run with a message
        observability.failure("ai_check_failed", model=model, seconds=round(time.perf_counter() - started, 1))
        connection.rollback()
        message = str(exc) if isinstance(exc, AiError) else "The AI check stopped unexpectedly."
        connection.execute("UPDATE ai_runs SET status = 'failed', error = ?, finished_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                           (message, run_id))
        connection.commit()
    finally:
        connection.close()


def stop_interrupted_runs(connection: sqlite3.Connection) -> int:
    """At start-up: a run still marked running was cut off when the app closed (its thread is gone)."""
    stopped = connection.execute("UPDATE ai_runs SET status = 'failed', error = 'Stopped because the app was closed. Run it again.', "
                                 "finished_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE status = 'running'").rowcount
    connection.commit()
    return stopped


def state(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    run = connection.execute("SELECT id, model, status, total_steps, done_steps, suggestion_count, error, started_at, finished_at "
                             "FROM ai_runs WHERE scope_id = ? ORDER BY rowid DESC LIMIT 1", (scope_id,)).fetchone()
    suggestions = [{"id": row[0], **{k: v for k, v in json.loads(row[1]).items() if k in ("kind", "title", "detail", "before", "after")}}
                   for row in connection.execute("SELECT id, payload_json FROM ai_suggestions WHERE scope_id = ? AND status = 'pending' "
                                                 "ORDER BY rowid", (scope_id,))]
    learned = [{"kind": row[0], "pattern": row[1], "accepted": row[2], "promoted": row[3] is not None}
               for row in connection.execute("SELECT kind, pattern, accepted, promoted_at FROM ai_learned WHERE scope_id = ? "
                                             "ORDER BY promoted_at IS NULL, accepted DESC, pattern", (scope_id,))]
    return {"scope_id": scope_id, "run": dict(run) if run else None, "suggestions": suggestions, "learned": learned}


def _pending(connection: sqlite3.Connection, scope_id: str, ids: list[str]) -> list[tuple[str, dict[str, Any]]]:
    wanted = list(dict.fromkeys(ids))
    marks = ",".join("?" * len(wanted))
    rows = connection.execute(f"SELECT id, payload_json FROM ai_suggestions WHERE scope_id = ? AND status = 'pending' AND id IN ({marks})",
                              (scope_id, *wanted)).fetchall() if wanted else []
    if not wanted or len(rows) != len(wanted):
        raise AiError(CHANGED, 409)
    return [(row[0], json.loads(row[1])) for row in rows]


def _learn(connection: sqlite3.Connection, scope_id: str, teaches: dict[str, Any]) -> None:
    payload = {k: v for k, v in teaches.items() if k not in ("kind", "signature", "pattern")}
    connection.execute(
        "INSERT INTO ai_learned(scope_id, kind, signature, pattern, payload_json, accepted) VALUES (?,?,?,?,?,1) "
        "ON CONFLICT(scope_id, kind, signature) DO UPDATE SET accepted = accepted + 1",
        (scope_id, teaches["kind"], teaches["signature"], teaches["pattern"], json.dumps(payload)))
    connection.execute("UPDATE ai_learned SET promoted_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE scope_id = ? AND kind = ? "
                       "AND signature = ? AND accepted >= ? AND promoted_at IS NULL", (scope_id, teaches["kind"], teaches["signature"], PROMOTE_AFTER))


def apply_suggestions(connection: sqlite3.Connection, scope_id: str, ids: list[str]) -> dict[str, int]:
    _require_scope(connection, scope_id)
    chosen = _pending(connection, scope_id, ids)
    try:
        for suggestion_id, suggestion in chosen:
            fix = suggestion["fix"]
            for key, category_id in fix.get("create", {}).items():
                if connection.execute("SELECT 1 FROM vendor_rules WHERE scope_id = ? AND match_key = ? AND is_active = 1",
                                      (scope_id, key)).fetchone():
                    raise AiError(CHANGED, 409)
                save_rule(connection, scope_id, key, category_id)
            for key, category_id in fix.get("repoint", {}).items():
                save_rule(connection, scope_id, key, category_id)
            if suggestion.get("teaches"):
                _learn(connection, scope_id, suggestion["teaches"])
            connection.execute("UPDATE ai_suggestions SET status = 'accepted', decided_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                               (suggestion_id,))
        _audit(connection, "ai_suggestions_applied", "accounting_scope", scope_id, {"scope_id": scope_id, "count": len(chosen)})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"applied": len(chosen)}


def reject_suggestions(connection: sqlite3.Connection, scope_id: str, ids: list[str]) -> dict[str, int]:
    _require_scope(connection, scope_id)
    chosen = _pending(connection, scope_id, ids)
    try:
        connection.executemany("UPDATE ai_suggestions SET status = 'rejected', decided_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                               [(suggestion_id,) for suggestion_id, _ in chosen])
        _audit(connection, "ai_suggestions_rejected", "accounting_scope", scope_id, {"scope_id": scope_id, "count": len(chosen)})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"rejected": len(chosen)}


# --- promoted patterns, used by the definitive rule check ------------------------------------------------------

def learned_findings(connection: sqlite3.Connection, scope_id: str, applying: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """New rules the promoted patterns find among uncategorized merchants, as rule-check findings (no AI involved)."""
    promoted = connection.execute("SELECT kind, pattern, payload_json FROM ai_learned WHERE scope_id = ? AND promoted_at IS NOT NULL",
                                  (scope_id,)).fetchall()
    if not promoted:
        return []
    names = dict(connection.execute("SELECT id, name FROM expense_categories WHERE scope_id = ? AND is_active = 1", (scope_id,)).fetchall())
    uncategorized = _uncategorized(connection, scope_id, applying)
    found: dict[str, dict[str, Any]] = {}
    for key, count in sorted(uncategorized.items()):
        words = key.split(" ")
        for kind, pattern, payload_json in promoted:
            payload = json.loads(payload_json)
            category_id, source = None, ""
            if kind == "alias":
                for index, word in enumerate(words):
                    if word in payload["words"]:
                        other = payload["words"][1 - payload["words"].index(word)]
                        rule = rule_for(applying, " ".join(words[:index] + [other] + words[index + 1:]))
                        if rule and rule["match"].count(" ") >= index:  # the rule reaches the replaced word
                            category_id, source = rule["category_id"], f"“{rule['match']}”"
                            break
            elif " ".join(words[:payload["prefix"].count(" ") + 1]) == payload["prefix"]:
                category_id, source = payload["category_id"], "its leading words"
            if category_id in names and key not in found:
                found[key] = {"id": f"learned:{key}", "kind": "learned", "title": "New rule from a learned pattern",
                              "detail": f"Learned from your AI approvals: {pattern}. {source} gives {names[category_id]}. "
                                        f"{count} uncategorized transaction{'s' if count != 1 else ''} would get a category.",
                              "before": [f"{key} → no rule ({count} uncategorized)"], "after": [_line(key, names[category_id])],
                              "fix": {"create": {key: category_id}}}
    return list(found.values())
