# Sprint 9 — Period summary (monthly and annual)

**Branch:** `sprint-9` (from the accepted Sprint 8 baseline `382f615`). Status: implemented and accepted in an isolated development build; awaiting review. **Not released or installed:** the installed build stays 0.2.0.

## Why this scope

No document numbers a Sprint 9. The roadmap's deferred list (Sprint 3 plan §13) reads: "Transfer detection or matching, refund/reversal linking, consolidated reports, **monthly or annual reports**, budgets, notifications."
- **Already delivered:** transfer matching (Sprint 7), category reporting (Sprint 6) and export (Sprint 8).
- **Why this one:** monthly or annual reports are the next listed item that builds directly on accepted work. They need only posted transactions, the Category summary's figure definitions and the confirmed-transfer split.
- **Not chosen:** refund linking and budgets would each need a new data model. A Category-summary export is not on the roadmap.

The Category summary answers "where did the money go?" but not "when?".

## User workflow

1. Open **Period summary** (sidebar, after Category summary).
2. Choose **Group by: Month** or **Year**, optionally **From** / **To** (inclusive), then **Show periods**. "All dates" resets the range. An impossible range is explained, and the button is disabled.
3. Each currency gets its own table with:
   - one row per period that has posted transactions, chronological ("May 2026", or "2026" by year);
   - a **Confirmed transfers** row;
   - a **Total** row.

   While transfer suggestions are unreviewed, the summary says how many await review and that they stay in the period rows.
4. The summary refreshes after posting, after a transfer decision, and on **Refresh**. Switching scope clears it at once.

## Report definition

The period summary is the Category summary (`docs/SPRINT_6.md`, as amended in `docs/SPRINT_7.md`) with the **calendar period of the transaction date** in place of the expense category. The definitions are shared in code (`_FIGURE_SQL` in `backend/accounting/reports.py`):

- **Columns:** Period · Transactions · Money out · Money in · Net cash flow · HST (known) · Before HST (known) · Tax undetermined · Undetermined cash flow.
- **Data:** posted transactions only, each once; integer sums of stored cents.
- **Unknown tax:** HST and before-HST include only transactions whose tax is known. A period with none shows "—", never 0.
- **Transfers:**
  - Transactions in a **confirmed** transfer are excluded from the period rows and summed on the currency's **Confirmed transfers** row.
  - Suggested, ambiguous, dismissed or undone pairs are ordinary transactions in their periods.
  - A date range can contain only one leg of a transfer; that leg is still a transfer.
- **Currencies:** never mixed. **Scopes:** never mixed.
- **Periods:** `YYYY-MM` (month) or `YYYY` (year) of the transaction date. Months or years without posted transactions are not listed. A transaction without a valid date is shown on a **"No date"** row (listed last) so it is still counted; posting always writes a valid date, so this row is a safeguard only.
- **Totals:** the period rows plus Confirmed transfers equal the **Total**. For the same range, the Total equals the Category summary's Total (tested for month and year across several ranges).

**Correction carried into the Category summary:** a date range now matches only transactions with a valid date (`date(transaction_date) = transaction_date`). Previously a malformed stored date such as `not-a-date` compared as text and could fall inside a range. Posting never writes such a value, so no posted data changes; a regression test covers it.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope}/reports/period-summary?period=month\|year&date_from=&date_to=` | `{scope_id, period, date_from, date_to, transaction_count, amount_unknown_count, transfer_candidate_count, currencies[{currency, periods[{period, …figures}], transfers, totals}]}`. A bad period, date or range → 422; an unknown scope → 404 `Scope not found`. Read-only |

**No schema change** (still schema 9). Files:
- backend: `backend/accounting/reports.py` (shared figure SQL, `_range` helper, `period_summary`) and the route in `main.py`;
- frontend: `src/reports.ts` (period types, path, labels; the summary loader made generic over its data and selection) and the section in `src/main.tsx`;
- tests: `backend/tests/test_period_reports.py` and additions to `test_reports.py` and `tests/frontend/reports.test.ts`.

## Verification

| Check | Result |
| --- | --- |
| Backend (`pytest`, `.venv`) | **414 passed** (403 + 10 period + 1 date-guard), 1 warning (unchanged Starlette `httpx` deprecation) |
| Frontend (`npm run test:frontend`) | **67 passed** (65 + 2 new) |
| `npm run build` (`tsc -b`) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed (no Rust changes) |

**New tests cover:**
- an empty scope;
- months across a year end, with an unconfirmed candidate kept in its months and unknown HST;
- confirmed transfers leaving the period rows, and undo bringing them back;
- a dismissed candidate staying ordinary;
- yearly grouping;
- agreement with the Category summary totals for several ranges in both groupings;
- an inclusive range that cuts a transfer, the empty state and validation;
- scope and currency separation;
- undated and amountless rows;
- exact integers above 2^53;
- the malformed-date range guard;
- frontend: period labels, request paths, the "period rows" notice, and a late answer for the previous grouping being dropped.

**Mutation checks:** removing the valid-date guard fails 2 tests; treating unknown HST as 0 fails 6.

**Development UI acceptance (isolated):**
- **Setup:**
  - `tauri dev` with a separate identifier (`local.accounting.intelligence.s9acceptance`);
  - `ACCOUNTING_DB_PATH` / `BACKUP_DIR` / `EVIDENCE_DIR` set to a new disposable `%LOCALAPPDATA%\Accounting Intelligence Acceptance\sprint9-dev`;
  - the development backend rebuilt from this branch.
- **Data:**
  - **Personal:** 6 synthetic transactions from December 2025 to February 2026 in two accounts, including a 500.00 chequing → savings transfer on 31 January / 1 February, HST 13%, zero-rated and an undetermined fee.
  - **Business:** 1 transaction.
  - **Posting:** through the app's API in-process against the disposable database.
- **In the visible app (Personal):**

  | View | Rows shown |
  | --- | --- |
  | Months, before any decision | December 2025 (−113.00, HST −13.00); January 2026 (2 transactions, −503.00, HST "—"); February 2026 (3, +468.80); Total 6 / −147.20; notice "1 possible transfer awaits review" |
  | After **confirming** the transfer in Transfers | January 1 (−3.00); February 2 (−31.20); **Confirmed transfers 2 (500.00 / 500.00, 0.00)**; Total unchanged |
  | Years | 2025 (−113.00); 2026 (3, −34.20); Confirmed transfers 2; Total unchanged |
  | 2026-01-01 to 2026-01-31 | January 1 (−3.00); Confirmed transfers 1 (the January leg, −500.00); Total 2 / −503.00 |
  | March 2026 | "No posted transactions for 2026-03-01 to 2026-03-31." |
  | Start date after end date | Message shown; **Show periods** disabled |

- **Business:** only its own January 2026 transaction (+999.00).
- **After a normal restart:**
  - the confirmed transfer and every figure persisted;
  - **undoing** the transfer in Transfers put both legs back into January and February with the review notice;
  - confirming it again restored the split; the Total never changed.
- **Integrity:** ok, with 0 FK violations. Transaction sums were unchanged, and the link history was 1 withdrawn plus 1 confirmed.
- **Protected data:** the fingerprint (live app data, backups, installed app, MSIs, `Example`, OneDrive) was identical before and after, and the live database was not written.
- **Found during acceptance:** the period summary's "All dates" button had the same accessible name as the Category summary's. It now reads "Period summary: all dates" for assistive technology; the visible text is unchanged.

## Limitations

- **Calendar periods only:** no fiscal years, quarters or weeks. Empty periods are not listed (no zero rows).
- **Not built:** no period × category breakdown and no export of the period summary (the register export is unchanged).
- **Still cash flow:** as in the Category summary, only confirmed transfers between registered accounts are separated, so period rows are cash-flow totals, not income or expense. "HST (known)" is not an HST return.
- **Carried over:** amounts above 2^53 cents are exact in the API but not in the browser display.
- **Development backend:** `build\backend\accounting-backend.exe` is now the Sprint 9 development backend. The 0.2.0 copy is in `%LOCALAPPDATA%\Accounting Intelligence Release Archive\0.2.0-build-outputs`.
- **Not yet tested in the installed app:** this needs a release build, which was not authorized.
