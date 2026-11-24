"""Run the app in a browser on a synthetic ledger: no installer, no real data.

    python tools/demo.py            build .demo/accounting.sqlite3 (if missing), start the backend and the UI
    python tools/demo.py --fresh    rebuild the demo ledger first
    python tools/demo.py --seed-only

The backend listens on 127.0.0.1 only, with a random token for this run; the Vite dev server is told the address and
token through VITE_BACKEND_URL / VITE_BACKEND_TOKEN, which only development builds read. Importing statements needs the
desktop app (it opens a native folder picker); everything else works: register, rules, rule check, AI check (with a
local Ollama), Charts & trends, reports, transfers.
"""
from __future__ import annotations

import argparse
import os
import random
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / ".demo"
DB = DEMO / "accounting.sqlite3"
PORT = 8765
PERSONAL = "default-personal"

# (description, category or None for uncategorized, typical amount in dollars, times per month)
MERCHANTS = [
    ("NO FRILLS #3456 TORONTO ON", "Groceries", 85, 4),
    ("LOBLAWS #1023 TORONTO ON", "Groceries", 120, 2),
    ("TIM HORTONS #2231 MARKHAM ON", "Restaurants & Coffee", 7, 8),
    ("STARBUCKS COFFEE #4471 OTTAWA ON", "Restaurants & Coffee", 9, 3),
    ("PETRO-CANADA 12345 RICHMOND HILL ON", "Fuel", 70, 3),
    ("SHOPPERS DRUG MART #0821 TORONTO ON", "Health & Pharmacy", 35, 1),
    ("SPOTIFY P1A2B3C4D5 STOCKHOLM", "Subscriptions", 12, 1),
    ("NETFLIX.COM 866-579-7172 ON", "Subscriptions", 18, 1),
    ("ROGERS ******4421", "Phone & Internet", 95, 1),
    ("TORONTO HYDRO", "Utilities", 110, 1),
    ("CANADIAN TIRE #0113 VAUGHAN ON", "Home & Household", 60, 1),
    ("AMZN MKTP CA*7H21Q09X2", "Home & Household", 45, 2),
    ("WALMART STORE #1234 THORNHILL ON", None, 55, 2),
    ("WAL-MART #3051 KINGSTON ON", None, 40, 1),
    ("DOLLARAMA #1122 TORONTO ON", None, 15, 1),
    ("PRESTO FARE/K3J2 TORONTO ON", None, 25, 2),
]
RULES = {"no frills": "Groceries", "loblaws": "Groceries", "tim hortons": "Restaurants & Coffee", "starbucks": "Restaurants & Coffee",
         "petro-canada": "Fuel", "shoppers drug mart": "Health & Pharmacy", "spotify": "Subscriptions", "netflix.com": "Subscriptions",
         "rogers": "Phone & Internet", "toronto hydro": "Utilities", "canadian tire": "Home & Household", "amzn mktp ca": "Home & Household"}


def seed(path: Path) -> None:
    sys.path.insert(0, str(ROOT / "backend"))
    from accounting.db import connect, migrate

    path.parent.mkdir(parents=True, exist_ok=True)
    connection = connect(path)
    migrate(connection, backup_dir=path.parent / "backups")
    connection.close()

    rng = random.Random(42)  # noqa: S311  (the same made-up ledger every time; not security)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    categories = {}
    for name in sorted({c for _, c, _, _ in MERCHANTS if c} | {"Salary", "Rent"}):
        categories[name] = f"cat-{uuid.uuid4().hex[:8]}"
        db.execute("INSERT INTO expense_categories(id, scope_id, name, name_key) VALUES (?,?,?,?)",
                   (categories[name], PERSONAL, name, name.casefold()))
    for key, name in RULES.items():
        db.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?,?,?,?)",
                   (str(uuid.uuid4()), PERSONAL, key, categories[name]))
    accounts = {}
    for name, kind in (("Demo Chequing", "chequing"), ("Demo Visa", "credit_card")):
        accounts[kind] = f"acct-{uuid.uuid4().hex[:8]}"
        db.execute("INSERT INTO bank_accounts(id, scope_id, name, name_key, account_type, currency) VALUES (?,?,?,?,?, 'CAD')",
                   (accounts[kind], PERSONAL, name, name.casefold(), kind))

    def add(day: date, account: str, description: str, cents: int, money_in: bool, category: str | None) -> None:
        db.execute(
            "INSERT INTO transactions(id, scope_id, account_id, transaction_date, payment_source, description, original_amount_minor,"
            " original_amount_kind, original_currency, withdrawal_hst_minor, deposit_hst_minor, net_amount_minor, category_id,"
            " category_source, review_required) VALUES (?,?,?,?,?,?,?,?, 'CAD', ?,?,?,?,?, 0)",
            (str(uuid.uuid4()), PERSONAL, accounts[account], day.isoformat(), "Demo", description, cents, "credit" if money_in else "debit",
             None if money_in else cents, cents if money_in else None, cents if money_in else -cents,
             categories.get(category or ""), "rule" if category else None))

    start, end = date(2025, 1, 1), date(2026, 11, 20)
    month = start
    while month <= end:
        growth = 1.0 + 0.06 * (month.year - 2025)  # this year costs a little more
        add(month.replace(day=1), "chequing", "PAYROLL DEPOSIT DEMO EMPLOYER INC", 412_000, True, "Salary")
        add(month.replace(day=15), "chequing", "PAYROLL DEPOSIT DEMO EMPLOYER INC", 412_000, True, "Salary")
        add(month.replace(day=1), "chequing", "E-TRANSFER RENT DEMO LANDLORD", 210_000, False, "Rent")
        for description, category, dollars, per_month in MERCHANTS:
            for _ in range(per_month):
                day = month + timedelta(days=rng.randrange(28))
                if day <= end:
                    add(day, "credit_card", description, int(dollars * growth * rng.uniform(0.6, 1.4) * 100), False, category)
        month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    db.commit()
    count = db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    db.close()
    print(f"Demo ledger: {count} synthetic transactions in {path}")


def wait_for(url: str, token: str, seconds: float = 30) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310  (loopback http)
            with urllib.request.urlopen(request, timeout=1):  # noqa: S310  (loopback http)
                return
        except OSError:
            time.sleep(0.3)
    raise SystemExit(f"The backend did not answer at {url}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fresh", action="store_true", help="rebuild the demo ledger")
    parser.add_argument("--seed-only", action="store_true", help="build the ledger and stop")
    args = parser.parse_args(argv)
    if args.fresh and DEMO.exists():
        shutil.rmtree(DEMO)
    if not DB.exists():
        seed(DB)
    if args.seed_only:
        return 0

    token = secrets.token_urlsafe(24)
    env = {**os.environ, "ACCOUNTING_DB_PATH": str(DB), "ACCOUNTING_BACKUP_DIR": str(DEMO / "backups"), "ACCOUNTING_LOG_DIR": str(DEMO / "logs"),
           "ACCOUNTING_API_TOKEN": token}
    backend = subprocess.Popen([sys.executable, "-m", "uvicorn", "accounting.main:app", "--app-dir", "backend", "--host", "127.0.0.1",
                                "--port", str(PORT)], cwd=ROOT, env=env)
    try:
        wait_for(f"http://127.0.0.1:{PORT}/health", token)
        ui_env = {**os.environ, "VITE_BACKEND_URL": f"http://127.0.0.1:{PORT}", "VITE_BACKEND_TOKEN": token}
        npm = shutil.which("npm") or "npm"
        print("Open http://localhost:5173 (Ctrl+C stops both).")
        return subprocess.call([npm, "run", "dev", "--", "--host", "localhost", "--port", "5173", "--strictPort"], cwd=ROOT, env=ui_env)
    except KeyboardInterrupt:
        return 0
    finally:
        backend.terminate()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
