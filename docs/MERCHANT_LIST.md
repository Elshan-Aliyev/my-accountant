# Built-in Canadian merchant list

**Branch:** `merchant-list` (from `category-rules` at `944ea35`). Schema 11. Not released or installed.

A fixed, versioned list (`backend/accounting/merchant_list.py`, version `2026-10-ca-1`) of 333 well-known Canadian merchant keys. Each key maps to a starter category name: gas stations → Fuel, grocers → Groceries, restaurants and coffee chains → Restaurants & Coffee, carriers → Phone & Internet, utilities, pharmacies, retailers, subscriptions, travel, exact bank-fee phrases, and others. It ships with the app and is never edited by the user.

## When an entry applies to a row

All of these must hold:
1. The scope has turned the list on (Settings → Categories and rules → "Use the built-in merchant list in this scope"). It is **off by default** in every scope.
2. The entry is not switched off in that scope.
3. The scope has an **active** category with the entry's name, normally from "Add starter categories". An entry whose category is missing does nothing.
4. The row is **money out** (effective direction is debit). Refunds and other money in are never categorized by the list.
5. The user has not chosen a category for the row, and no vendor rule matches it.

**Category order:** the user's choice, then the exact vendor rule, then the merchant vendor rule, then the built-in list, then uncategorized.

The row's category shows source `builtin` with `rule_match` set to the entry key. Posting records it, and `transaction_posted` audits `category_source: "builtin"`.

## Matching

- The row's merchant key (`categories.merchant_key`) is compared with the entries.
- A **prefix** entry matches the key exactly or as its leading words; the longest entry wins (`indigo park` before `indigo`).
- An **exact** entry matches only the whole key. It is used for short or generic names: `rogers`, `telus`, `shaw`, `bell`, `metro` and the bank-fee phrases. So "Rogers Bank" and "Metro Vancouver" are not caught.

**Left out on purpose:**
- **Stores that sell everything:** Costco (except `costco gas`), Walmart, Amazon / AMZN Marketplace (except `amazon prime`), Canadian Tire (except `canadian tire gas`).
- Transfers, e-transfers, card payments, ATM withdrawals, payroll and other income.

No entry implies tax treatment.

**Known limits:**
- A gas-station purchase that was really a snack is still Fuel.
- Merchants missing from the list stay uncategorized until the user decides, and "Remember for this merchant" covers them from then on.

## Storage (migration 11)

Migration 11 adds two tables, both starting empty, so the list is off everywhere:
- `merchant_list_settings(scope_id, enabled)`;
- `merchant_list_exclusions(scope_id, merchant_key, excluded)`.

Both changes are audited: `merchant_list_changed` (scope, enabled, list version) and `merchant_list_entry_changed` (scope, entry key, excluded). Entry keys are public merchant names, not user data.

## Your changes to the list (migration 12)

`merchant_list_entries(scope_id, merchant_key, category_id, match)`, starting empty. A row whose key is a built-in entry gives that merchant another active category of the scope. Any other row is a merchant the user added: a prefix entry naming a category directly. Both follow the list's rules: they apply only while the list is on, to money-out rows, after the user's own choices and vendor rules, and only while their category is active.

- `PUT /scopes/{scope}/merchant-list/entries` with `{"merchant", "category_id"}` saves one. The name is reduced like a typed rule (`categories.typed_key`, 422 without 3 letters). Choosing a built-in merchant's own category again removes the change.
- `POST /scopes/{scope}/merchant-list/entries/remove` with `{"merchant"}` drops an added merchant or resets a built-in one (404 when there is no change of yours).

Both return the list state. Audited as `merchant_list_entry_saved` / `merchant_list_entry_removed` with `custom` and the category. The key is recorded only for built-in merchants; a typed merchant name is never written to the audit log.

Each entry in the list state also carries `default_category` (the built-in category, or null), `category_id` (your choice, or null) and `custom`. The user's own merchants come first.

## API

| Method and path | Purpose |
|---|---|
| `GET /scopes/{scope}/merchant-list` | Returns whether the list is on, its version, the entry count, entries without a category in the scope, and every entry's category, match type, exclusion and count of unposted matching rows. |
| `PATCH /scopes/{scope}/merchant-list` | Body `{"enabled": bool}`. |
| `PATCH /scopes/{scope}/merchant-list/entry` | Body `{"merchant_key": str, "excluded": bool}`. An unknown key returns 404. |

## Interface

Settings → Categories and rules has a **Built-in merchant list** section with:
- an on/off checkbox for the scope;
- a one-line summary (rows categorized by the list, merchants switched off, merchants without a category);
- a search by merchant or category;
- "Add a merchant": a name and a category;
- per entry: a category dropdown, "Reset" (built-in merchant with your category) or "Remove" (your merchant), and "Switch off" / "Use again" for built-in merchants.

In row review, the category's empty option reads "Built-in list (esso): Fuel".

Turning the list off, or switching an entry off, affects unposted rows only.

## Tests

- `backend/tests/test_merchant_list.py` covers:
  - data rules: normalized, unique and mapped to starter categories, with the ambiguous names, transfers and income absent;
  - off by default;
  - money out only;
  - exact entries not over-matching;
  - user choice and rules first;
  - a missing or inactive category does nothing;
  - per-scope exclusions;
  - match counts;
  - audit, validation and 404s;
  - posting with source `builtin`, later changes leaving posted transactions alone;
  - migration 11.
- Frontend: `merchantList.test.ts` (label, search, summary).

**Results:** backend 521 passed, frontend 78 passed, `npm run build` clean.
