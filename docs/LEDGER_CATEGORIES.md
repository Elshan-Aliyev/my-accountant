# Changing categories of posted transactions

**Branch:** `category-exceptions`. No schema change and no migration. Not released or installed.

Posted transactions could not be recategorized before this change. The Transaction register now works like a filtered spreadsheet column.

## In the register

- **Search descriptions:** filters as you type, ignoring case. The text is matched as plain text (`%` and `_` are not wildcards).
- **Show category:** All, Uncategorized only, or one category (inactive ones are marked).
- **Select:** tick rows (the selection is kept across pages), tick the header box for the whole page, or use **Select all N matching** for every match on every page. A new search or filter clears the selection.
- **Set category:** puts one category (or Uncategorized) on every selected transaction.
- **Expense Category cell:** each row's category is a dropdown.
- **Nothing is saved until Save changes.** The cell and Set category only change what the screen shows:
  - changed rows are highlighted;
  - a bar fixed at the bottom of the screen shows "N unsaved changes", with **Save changes** and **Discard changes**;
  - choosing a row's saved category again removes it from the unsaved changes;
  - unsaved changes stay while you search, filter or change page;
  - switching scope or discarding asks before dropping them.
- **Save changes** asks once, then saves every change in one request, each with its own category. If anything is refused, nothing is saved and the unsaved changes stay on screen.
- **Also use for future imports from these merchants** (on the Save bar) saves one vendor rule per merchant key (see `docs/CATEGORY_RULES.md`) of the changed transactions. A merchant is skipped if its transactions were given different categories in the same save, or set to Uncategorized.

## What changes

- Only `transactions.category_id` and `updated_at`. Amounts, dates, tax, account and source stay as posted. Posted staged reviews are not touched; they stay frozen.
- The request applies to all of the transactions or to none of them:
  - every ID must belong to the scope (404 `Transaction not found` otherwise);
  - the category must be an active category of the scope (404 if unknown or foreign, 409 if inactive).
- Each changed transaction writes one `transaction_category_changed` audit event: the transaction ID, the before and after category IDs, and the scope. It never records descriptions or names.
- The Category and Period summaries reflect the change at once. CSV files exported earlier do not change; a new export uses the new categories.

## API

- `GET /scopes/{scope}/transactions?search=&category=` gives the register page with filters; each item now carries `category_id`.
- `GET /scopes/{scope}/transactions/ids?search=&category=` returns `{total, ids, categories}`: every matching ID in register order with its saved category, at most 10,000.
- `POST /scopes/{scope}/transactions/category` takes `{changes: [{transaction_id, category_id: id | null}] (1..10000), remember: bool}` and returns `{changed, unchanged, rules_saved}`. A transaction listed twice is refused (422).

## Tests

- `backend/tests/test_ledger_categories.py`
- `tests/frontend/registerEdit.test.ts`
- A UI check on a synthetic ledger:
  - search: 55 of 57 matched;
  - select all matching across 2 pages;
  - bulk set: 55 changed;
  - setting a row's cell;
  - the filter counts afterwards.
- A save-button check on the same ledger:
  - 55 bulk and 1 cell change were staged, and nothing was written;
  - choosing a cell's saved value again removed it from the unsaved changes;
  - Discard dropped all of them;
  - Save wrote exactly 1 transaction and 1 audit event.

## Filters, sorting and totals (spreadsheet-style)

The register's filters work like spreadsheet column filters. They all combine, and they apply as you type.

- **Search** matches descriptions. It also matches amounts as shown: `45.20`, `$1,800.00` or `19.99` find rows whose amount contains that text.
- **Category:** All, Uncategorized, or one category.
- **Account:** All, or one account.
- **From / To dates:** inclusive.
- **Money:** in and out, out only, or in only.
- **Amount from / to:** inclusive, typed as dollars, whichever direction the money moved. Anything that isn't an amount is refused on screen with a reason.
- **Clear filters** keeps the sort order and page size.
- **Sorting:** click a column heading (Date, Payment Source, Description, Expense Category, Withdrawal, Deposit) to sort by it, and click it again to reverse.
  - Text sorts A→Z first; dates and amounts sort largest first.
  - Ties keep a stable order, so pages never repeat or skip rows.
- **Totals:**
  - the line above the table gives the number of matches and money out and in per currency, over every match rather than just the page, and counts rows without an amount separately;
  - the selection bar totals the selected rows the same way, even across pages.
- **Rows per page:** 50, 200 or 1,000.
- **Layout:**
  - the table scrolls inside its own frame, so its headings stay in view;
  - dates stay on one line, and the text is larger;
  - the page itself no longer scrolls sideways (`.main-content` has `min-width: 0`).

API additions:
- **`GET /transactions` and `/transactions/ids`** accept `account`, `date_from`, `date_to`, `direction` (out or in), `amount_min` and `amount_max` (in cents), `sort` (date, source, description, category, withdrawal, deposit) and `dir` (asc or desc). A bad value returns 422.
- **`GET /transactions`** returns `totals` (per currency: count, money out, money in, and the number of rows without an amount) and allows `page_size` up to 1000.
- **`/transactions/ids`** returns `items` with each match's id, category, currency and amounts.

Tests:
- `backend/tests/test_register_filters.py`
- `tests/frontend/registerFilters.test.ts`
- A UI check on the synthetic ledger, all 11 passing:
  - totals;
  - amount search;
  - an amount range with its totals;
  - a bad amount is refused;
  - clearing filters;
  - money in only;
  - a date range;
  - sorting by withdrawal and reversing it;
  - selection totals;
  - 1,000 rows per page.

## Applying a category to the other uncategorized transactions

Rules only ever apply on their own to rows that have not been posted and to future imports. Posted transactions change only through a save in the register. These two actions do that:

- **"Apply to all other uncategorized transactions from these merchants"** (checkbox on the Save bar):
  - On Save, every other posted, **uncategorized** transaction of the same merchants (matched like a rule: exact description first, then merchant key) gets the category chosen for that merchant, in the same all-or-nothing save.
  - Categorized transactions are never touched.
  - A merchant given different categories in one save is skipped.
  - Each extra change is audited like any other.
  - The result says how many were also set (`also_applied`).
  - The box clears after each save.
  - API: `apply_to_uncategorized: true` on `POST /transactions/category`.
- **"Apply rules to uncategorized"** (register toolbar), for rules saved earlier:
  - It lists the posted, uncategorized transactions that an active rule with an active category covers (`GET /transactions/rule-matches`, which changes nothing).
  - It puts them into the unsaved changes, highlighted, and switches the view to "Uncategorized only".
  - A row you already changed yourself keeps your choice.
  - Nothing is written until **Save changes**.

Tests:
- `backend/tests/test_ledger_categories.py`, covering:
  - also-applied rows;
  - skipped merchants;
  - categorized rows left alone;
  - rule matches, including stopped rules and inactive categories.
- `tests/frontend/registerEdit.test.ts`
- A UI check on the synthetic ledger:
  - one row of a merchant set by hand with the box ticked set its 2 other uncategorized rows;
  - the button staged 2 rule matches without writing anything;
  - Save wrote them;
  - the button then found nothing left.
