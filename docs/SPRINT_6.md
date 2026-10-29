# Sprint 6 — Reporting foundation: category summary

**Branch:** `sprint-6` (from the accepted Sprint 5 baseline `af62bb9`). Status: implemented and accepted in an isolated development build; awaiting review. **Not released or installed:** the installed build stays 0.2.0.

## Why this scope

The Sprint 3 plan orders the work as categorization (Sprint 4), then HST and reports ("HST and reports need categories and tax treatments, so they come after categorization"). Sprint 5 delivered HST, so this sprint starts reports.

It is the smallest useful report: a **read-only category summary of the posted ledger**. It answers "where did the money go, and how much HST do I actually know about?" It uses only data that categorization, tax and posting already store. It needs no schema change, and nothing in it can alter the ledger.

Transfers between a scope's own accounts are not identified yet. The README requires them to be "identified and matched before reporting", so the report presents **cash-flow** totals, not income or expense, and says so on screen.

## User workflow

1. Open **Category summary** (sidebar link, below the transaction register). It shows the selected scope's posted transactions for all dates.
2. Optionally pick **From** / **To** dates (inclusive), then **Show summary**. **All dates** resets the range. An impossible range (start after end) is explained, and the button stays disabled.
3. There is one table per currency: a row per expense category (by name, "Uncategorized" last) and a **Total** row.
4. The summary refreshes after posting and on **Refresh**. Switching scope clears it at once and loads the other scope's figures. A late answer for the previous scope or range is never shown.

## Report definition

Only rows in `transactions` (the posted ledger) for the selected scope are read, each exactly once; staged rows never count. All sums are SQLite integer sums of stored integer cents. There is no floating point, and nothing is re-calculated, so every figure can be re-added from the register (column numbers below).

| Column | Definition |
| --- | --- |
| Transactions | Count of posted transactions in the group |
| Money out | Σ Withdrawal (HST), col 6: the posted amount, including any HST |
| Money in | Σ Deposit (HST), col 7 |
| Net cash flow | Money in − Money out |
| HST (known) | Σ HST Amount $ (col 10, signed cash flow), over transactions whose tax is **known**. "—" when the group has none: unknown, never 0 |
| Before HST (known) | Σ Net Amount (col 12, signed), over the same known-tax transactions; "—" when none |
| Tax undetermined | Count of transactions whose tax is not known |
| Undetermined cash flow | Σ (deposit − withdrawal) of those transactions |

- **Known tax:** `hst_treatment` is not `undetermined`, and HST and net are both stored. Zero-rated and exempt are known (HST 0.00); everything else is "undetermined".
- **Reconciliation:** HST (known) + Before HST (known) = Net cash flow − Undetermined cash flow (tested).
- **Currencies:** never mixed. Each currency has its own table and totals.
- **Rows without any gross amount:** these can't come from posting, but the schema allows them. They aren't summed; they're counted in `amount_unknown_count` and shown as "N without a recorded amount (not included in totals)".
- **Not decided here:** whether HST is recoverable (input tax credits), whether an expense is deductible, or what is income versus a transfer. The report does not infer any of these from a category or a rate.
- **Category names:** the current name, so a renamed or deactivated category keeps its posted totals under its present name. Posted values themselves never change.

Example (the synthetic acceptance data, Personal, all dates):

| Expense Category | Tx | Out | In | Net | HST (known) | Before HST (known) | Undet. | Undet. cash flow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Groceries | 2 | 62.50 | 0.00 | −62.50 | 0.00 | −42.50 | 1 | −20.00 |
| Supplies | 3 | 339.00 | 11.30 | −327.70 | −37.70 | −290.00 | 0 | 0.00 |
| Uncategorized | 1 | 3.00 | 0.00 | −3.00 | — | — | 1 | −3.00 |
| **Total** | 6 | 404.50 | 11.30 | −393.20 | −37.70 | −332.50 | 2 | −23.00 |

Check: −37.70 + −332.50 = −370.20 = −393.20 − (−23.00).

## API

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope}/reports/category-summary?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD` | Both dates optional and inclusive. A malformed or impossible date, or `date_from` after `date_to` → 422. An unknown scope → 404 `Scope not found`. Read-only: it never writes or audits |

Response: `{scope_id, date_from, date_to, transaction_count, amount_unknown_count, currencies: [{currency, categories: [{category_id, category, …figures}], totals: {…figures}}]}`. The figures are `transaction_count`, `money_out_minor`, `money_in_minor`, `net_cash_flow_minor`, `tax_known_count`, `hst_amount_minor` (null when unknown), `before_hst_net_minor` (null when unknown), `tax_undetermined_count` and `tax_undetermined_cash_flow_minor`.

**No schema change** (still schema 8). Files:
- backend: `backend/accounting/reports.py` and the route in `main.py`;
- frontend: `src/reports.ts` and the section in `src/main.tsx`, plus styles;
- tests: `backend/tests/test_reports.py` and `tests/frontend/reports.test.ts`.

## Verification

| Check | Result |
| --- | --- |
| Backend (`pytest`, `.venv`) | **362 passed** (351 + 11 new), 1 warning (unchanged Starlette `httpx` deprecation) |
| Frontend (`npm run test:frontend`) | **56 passed** (51 + 5 new) |
| `npm run build` (`tsc -b`) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed (no Rust changes) |

**New tests cover:**
- an empty scope;
- exact figures for HST 13%, a refund, zero-rated, undetermined and uncategorized rows;
- agreement with the register, with each transaction counted once;
- scope isolation and the unknown-scope 404;
- an inclusive, validated date range;
- separate currencies;
- rows with no amount or incomplete tax not counted as zero;
- exactness above 2^53 with integer types;
- the report being read-only (ledger, audit, staged rows and reviews unchanged; staged rows never counted);
- renamed or deactivated categories;
- frontend: formatting, range validation, status text, and stale-response protection.

**Mutation checks:** treating unknown HST as 0 fails 3 tests; summing amounts as floats fails the exactness test.

**Development UI acceptance (isolated):**
- **Setup:**
  - `tauri dev` with a separate identifier (`local.accounting.intelligence.s6acceptance`);
  - `ACCOUNTING_DB_PATH` / `BACKUP_DIR` / `EVIDENCE_DIR` set to a new disposable `%LOCALAPPDATA%\Accounting Intelligence Acceptance\sprint6-dev`;
  - the development backend rebuilt from this branch (`npm run build:backend`).
- **Data:**
  - **Fixtures:** synthetic CSV fixtures (Personal: 6 rows over May and June; Business: 2 rows), written into that folder.
  - **Posting:** imported, reviewed and posted through the app's own API in-process (FastAPI `TestClient`) against the disposable database. The native folder picker was not used, and the import, review and posting UI was accepted in Sprint 5.
- **In the visible app:**
  - Personal all dates matched the table above.
  - 2026-05-01 to 2026-05-31 gave 4 transactions: out 158.50, in 11.30, net −147.20, known HST −11.70, before-HST −132.50, and 1 undetermined (−3.00).
  - July showed "No posted transactions for 2026-07-01 to 2026-07-31."
  - A start date after the end date showed the message and disabled the button; equal dates were accepted.
  - Business showed only its own 2 transactions: net +443.50, known HST −6.50, and the 500.00 deposit as undetermined.
- **After a normal restart:** identical figures. The 12-column register in both scopes was unchanged and adds up to the summary.
- **Integrity:** ok, with 0 FK violations in the dev database.
- **Protected data:** the fingerprint (live app data, backups, installed app, MSIs, `Example`, OneDrive) was identical before and after, and the live database was not written.

## Limitations

- **Transfers:** not identified, so totals are cash flow, not income or expense. Transfer matching is a later sprint.
- **No HST return:** "HST (known)" is the HST contained in posted amounts. It is not an HST return, and input tax credits, recoverability and mixed use are not determined.
- **Views not built:** no per-account or per-tax-category breakdown, monthly columns, export or printing.
- **Large amounts:** amounts above 2^53 cents are exact in the API but not in the browser's number type (this existing register limitation is unchanged). Currencies without two decimal places are formatted with two, as in the register.
- **Development backend:** `build\backend\accounting-backend.exe` is now the Sprint 6 development backend. The 0.2.0 copy is in `%LOCALAPPDATA%\Accounting Intelligence Release Archive\0.2.0-build-outputs`.
- **Not yet tested in the installed app:** this needs a release build, which was not authorized.
