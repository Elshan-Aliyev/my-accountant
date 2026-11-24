"""Evaluate merchant names and the AI rule check on a synthetic labelled set (tools/eval/ai_check_cases.json).

    python tools/eval_ai_check.py                         scripted model: replays answers with planted mistakes,
                                                          measuring what the code-side checks let through
    python tools/eval_ai_check.py --model llama3.1:latest a local Ollama model, end to end
    python tools/eval_ai_check.py --out results.json      also write the full results

Each scenario runs in its own throwaway database through the real API (seed, run the check, read the cards), so the
prompts, the answer checks, the branch merge and the card wording are what the app does. Nothing leaves this computer:
the real model is reached only at 127.0.0.1.

Scoring, per card: right (the merchant and category are in "expect" or "also_right"), wrong category, forbidden
(a merchant that must never get a rule, e.g. bank wording or an unknown name), or unexpected. Recall counts the
"expect" entries that got a right card.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
CASES = ROOT / "tools" / "eval" / "ai_check_cases.json"
SCOPE = "default-personal"
TOKEN = "eval-token"  # noqa: S105  (a throwaway database's API token)


def merchant_name_scores(cases: list[list[str]]) -> dict[str, Any]:
    from accounting.categories import merchant_key

    misses = [{"description": d, "expected": want, "got": merchant_key(d)} for d, want in cases if merchant_key(d) != want]
    return {"cases": len(cases), "exact": len(cases) - len(misses), "accuracy": round((len(cases) - len(misses)) / len(cases), 3),
            "misses": misses}


class ScriptedModel:
    """Answers with the scenario's recorded answers (right ones and planted mistakes), filtered to what was asked."""

    def __init__(self) -> None:
        self.answers: dict[str, list[dict[str, Any]]] = {}
        self.given = 0

    def ask(self, model: str, prompt: str) -> Any:
        if '"new_rules"' in prompt:
            asked = prompt.split("Uncategorized merchants:\n", 1)[1].split("\nFor each", 1)[0].split("\n")
            items = [item for item in self.answers.get("new_rules", []) if any(item["merchant"].split(" ")[0] in key for key in asked)]
            self.given += len(items)
            return {"new_rules": items}
        items = self.answers.get("same_business", [])
        self.given += len(items)
        return {"same_business": items}


def _seed(client, db_path: Path, scenario: dict[str, Any]) -> None:
    existing = {c["name"]: c["id"] for c in client.get(f"/scopes/{SCOPE}/categories").json()}
    ids = {}
    for name in scenario["categories"]:
        ids[name] = existing.get(name) or client.post(f"/scopes/{SCOPE}/categories", json={"name": name}).json()["id"]
    connection = sqlite3.connect(db_path)
    for match, name in scenario.get("rules", {}).items():
        response = client.post(f"/scopes/{SCOPE}/vendor-rules", json={"match_text": match, "category_id": ids[name]})
        if response.status_code not in (200, 201):  # a rule today's app refuses (bank wording) but older versions saved
            connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?,?,?,?)",
                               (str(uuid.uuid4()), SCOPE, match, ids[name]))
    account = f"acct-{uuid.uuid4().hex[:8]}"
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES (?,?,?,?,'chequing','CAD')",
                        (account, SCOPE, "Eval chequing", "eval chequing"))
    for description, count in scenario.get("transactions", {}).items():
        for n in range(count):
            connection.execute(
                "INSERT INTO transactions(id,scope_id,account_id,transaction_date,payment_source,description,original_amount_minor,"
                "original_amount_kind,withdrawal_hst_minor,deposit_hst_minor) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), SCOPE, account, f"2026-03-{1 + n:02d}", "Eval", description, 1000 + n, "debit", 1000 + n, None))
    connection.commit()
    connection.close()


def _score(scenario: dict[str, Any], cards: list[dict[str, Any]]) -> dict[str, Any]:
    expect = scenario.get("expect", {})
    right_keys = {**scenario.get("also_right", {}), **expect}
    forbid = set(scenario.get("forbid", []))
    judgment = set(scenario.get("code_cannot_catch", []))
    outcome = {"right": 0, "wrong_category": 0, "forbidden": 0, "unexpected": 0, "forbidden_judgment": 0}
    found, notes = set(), []
    for card in cards:
        if card["kind"] == "ai_align":
            rules = sorted(line.split(" → ")[0] for line in card["after"])
            category = card["after"][0].split(" → ")[1]
            good = next((a for a in scenario.get("expect_align", []) if sorted(a["rules"]) == rules), None)
            if any(sorted(f) == rules for f in scenario.get("forbid_align", [])):
                verdict = "forbidden"
            elif good is None:
                verdict = "unexpected"
            else:
                verdict = "right" if category in good["category"] else "wrong_category"
                if verdict == "right":
                    found.add("align:" + "|".join(rules))
        else:
            key, category = card["after"][0].split(" → ")
            if key in forbid:
                verdict = "forbidden_judgment" if key in judgment else "forbidden"
            elif key not in right_keys:
                verdict = "unexpected"
            else:
                verdict = "right" if category in right_keys[key] else "wrong_category"
                if verdict == "right" and key in expect:
                    found.add(key)
        outcome[verdict] += 1
        if verdict != "right":
            notes.append(f"{verdict}: {' / '.join(card['after'])}")
    wanted = set(expect) | {"align:" + "|".join(sorted(a["rules"])) for a in scenario.get("expect_align", [])}
    return {**outcome, "cards": len(cards), "expected": len(wanted), "found": len(found & wanted),
            "missed": sorted(wanted - found), "notes": notes}


def run_scenarios(scenarios: list[dict[str, Any]], model: str) -> list[dict[str, Any]]:
    from fastapi.testclient import TestClient

    import accounting.ai_check as ai
    from accounting.db import connect, migrate
    from accounting.main import app

    scripted = ScriptedModel() if model == "scripted" else None
    if scripted:
        ai.ask_model = scripted.ask
        ai.list_models = lambda: ["scripted"]
    ai._spawn = lambda work: work()  # run each check inline
    results = []
    for scenario in scenarios:
        with tempfile.TemporaryDirectory(prefix="ai-eval-") as folder:
            db_path = Path(folder) / "eval.sqlite3"
            os.environ["ACCOUNTING_DB_PATH"] = str(db_path)
            os.environ["ACCOUNTING_API_TOKEN"] = TOKEN
            connection = connect(db_path)
            migrate(connection)
            connection.close()
            client = TestClient(app)
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            _seed(client, db_path, scenario)
            if scripted:
                scripted.answers, scripted.given = scenario.get("scripted", {}), 0
            start = time.perf_counter()
            response = client.post(f"/scopes/{SCOPE}/ai-check/run", json={"model": model})
            if response.status_code != 202:
                raise SystemExit(f"{scenario['name']}: could not start the check: {response.text}")
            body = client.get(f"/scopes/{SCOPE}/ai-check").json()
            seconds = round(time.perf_counter() - start, 2)
            if body["run"]["status"] != "done":
                raise SystemExit(f"{scenario['name']}: run {body['run']['status']}: {body['run'].get('error')}")
            score = _score(scenario, body["suggestions"])
            if scripted:
                score["model_answers"] = scripted.given
            results.append({"scenario": scenario["name"], "seconds": seconds, **score})
            client.close()
    return results


def summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = {key: sum(r[key] for r in results)
             for key in ("cards", "right", "wrong_category", "forbidden", "forbidden_judgment", "unexpected", "expected", "found")}
    total["precision"] = round(total["right"] / total["cards"], 3) if total["cards"] else None
    total["recall"] = round(total["found"] / total["expected"], 3) if total["expected"] else None
    total["seconds"] = round(sum(r["seconds"] for r in results), 2)
    if all("model_answers" in r for r in results):
        total["model_answers"] = sum(r["model_answers"] for r in results)
    return total


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", default="scripted", help='"scripted" (default, offline) or an installed Ollama model name')
    parser.add_argument("--out", type=Path, help="write the full results as JSON")
    parser.add_argument("--min-precision", type=float, default=None, help="fail when card precision is below this")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # card text has arrows; Windows consoles default to a code page

    cases = json.loads(CASES.read_text(encoding="utf-8"))
    names = merchant_name_scores(cases["merchant_names"])
    results = run_scenarios(cases["scenarios"], args.model)
    total = summary(results)

    print(f"Merchant names: {names['exact']}/{names['cases']} exact ({names['accuracy']:.0%})")
    for miss in names["misses"]:
        print(f"  {miss['description']!r}: got {miss['got']!r}, expected {miss['expected']!r}")
    print(f"\nAI check, model {args.model}:")
    for r in results:
        print(f"  {r['scenario']:<32} cards {r['cards']:>2}  right {r['right']:>2}  found {r['found']}/{r['expected']}  {r['seconds']:>6}s")
        for note in r["notes"]:
            print(f"      {note}")
        for missed in r["missed"]:
            print(f"      missed: {missed}")
    print(f"\n  precision {total['precision']}  recall {total['recall']}  forbidden {total['forbidden']} "
          f"(+{total['forbidden_judgment']} the model's own judgment)  wrong category {total['wrong_category']}  time {total['seconds']}s"
          + (f"  (scripted answers given: {total['model_answers']})" if "model_answers" in total else ""))

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"model": args.model, "merchant_names": names, "scenarios": results, "total": total}, indent=2),
                            encoding="utf-8")
    if total["forbidden"]:
        print("FAIL: a suggestion the code should have stopped reached the user", file=sys.stderr)
        return 1
    if args.min_precision is not None and (total["precision"] or 0) < args.min_precision:
        print(f"FAIL: precision below {args.min_precision}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
