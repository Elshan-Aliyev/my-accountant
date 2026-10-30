# Changing categories of posted transactions

**Branch:** `category-exceptions`. No schema change and no migration. Not released or installed.

Posted transactions could not be recategorized before this change. The Transaction register now works like a filtered spreadsheet column.

## In the register

- **Search descriptions:** filters as you type, ignoring case. The text is matched as plain text (`%` and `_` are not wildcards).
- **Show category:** All, Uncategorized only, or one category (inactive ones are marked).
- **Select:** tick rows (the selection is kept across pages), tick the header box for the whole page, or use **Select all N matching** for every match on every page. A new search or filter clears the selection.
- **Set category:** applies one category (or Uncategorized) to every selected transaction after one confirmation.
  - **Also use for future imports from these merchants** saves one vendor rule per merchant key (see `docs/CATEGORY_RULES.md`) of the changed transactions.
- **Expense Category cell:** each row's category is a dropdown. Changing it updates that one transaction at once, like editing a cell, with no question.

## What changes

- Only `transactions.category_id` and `updated_at`. Amounts, dates, tax, account and source stay as posted. Posted staged reviews are not touched; they stay frozen.
- The request applies to all of the transactions or to none of them:
  - every ID must belong to the scope (404 `Transaction not found` otherwise);
  - the category must be an active category of the scope (404 if unknown or foreign, 409 if inactive).
- Each changed transaction writes one `transaction_category_changed` audit event: the transaction ID, the before and after category IDs, and the scope. It never records descriptions or names.
- The Category and Period summaries reflect the change at once. CSV files exported earlier do not change; a new export uses the new categories.

## API

- `GET /scopes/{scope}/transactions?search=&category=` gives the register page with filters; each item now carries `category_id`.
- `GET /scopes/{scope}/transactions/ids?search=&category=` returns `{total, ids}`: every matching ID in register order, at most 10,000.
- `POST /scopes/{scope}/transactions/category` takes `{transaction_ids: [1..10000], category_id: id | null, remember: bool}` and returns `{changed, unchanged, rules_saved}`. `remember` with a null category is refused (422).

## Tests

- `backend/tests/test_ledger_categories.py`
- `tests/frontend/registerEdit.test.ts`
- A UI check on a synthetic ledger:
  - search: 55 of 57 matched;
  - select all matching across 2 pages;
  - bulk set: 55 changed;
  - setting a row's cell;
  - the filter counts afterwards.
