# Sprint 8 — CSV export of the posted register

**Branch:** `sprint-8` (from the accepted Sprint 7 baseline `40fcb85`). Status: implemented and accepted in an isolated development build; awaiting review. **Not released or installed:** the installed build stays 0.2.0.

## Why this scope

No document numbers a Sprint 8. The roadmap's remaining items are:
- refund and reversal linking;
- consolidated, monthly or annual reports;
- budgets and notifications;
- a backup/restore UI;
- the AI assistant.

The README also carries one explicit, still-open requirement: "The requested **transaction register/export ordering** remains a later-sprint requirement: Date, Payment Source, …, Net Amount". The register shipped in Increment 7, but the export did not.

Exporting is the smallest step that makes the verified ledger usable outside the app, for an accountant, a spreadsheet or an independent check. It depends only on accepted work: the posted ledger, the register's column order, categories, the tax columns and scope isolation.

## User workflow

1. Under **Transaction register**, in **Export CSV**, optionally pick **From** / **To** dates (inclusive).
2. The panel says what will be written, for example "7 posted transactions in CAD will be exported in the register's 12-column order, oldest first."
   - If the selection holds more than one currency, it says so, for example "CAD (7), USD (1)". Export stays disabled until a **Currency** is chosen.
   - An empty selection says there is nothing to export.
3. **Export CSV…** opens the native save dialog with a suggested name, for example `register-personal-CAD-2026-05-01-to-2026-05-31.csv`.
4. The app writes the file and reports "Exported N transactions (CAD) to *path*. SHA-256 *hash*." Cancelling the dialog writes nothing.

## File definition (`backend/accounting/exports.py`)

**Selection:**
- **Columns:** exactly the register's 12, in order: Date, Payment Source, Description, Expense Category, Tax category, Withdrawal (HST), Deposit (HST), Withdrawal (-HST), Deposit (-HST), HST Amount $, HST, Net Amount.
- **Rows:** the scope's **posted** transactions only, each once, in **one currency**. The columns carry no currency, so a file never mixes currencies. Order is oldest first: date, then posting order. The register on screen is newest first.

**Cell values:**
- **Amounts:** exact decimals from the stored integer cents, with no floating point, for example `113.00` or `-0.12`.
  - The gross and before-HST pairs are magnitudes.
  - HST Amount $ and Net Amount are signed cash flow (money out negative), exactly as stored.
- **Unknown values:** a value that has not been established (NULL) is an **empty cell**, never `0`. For example, an undetermined-tax row has empty before-HST, HST Amount $ and Net Amount cells.
- **Labels:** Expense Category reads "Uncategorized" when there is none, and HST uses the register's labels (Included, Zero-rated, Exempt, Undetermined).
- **Spreadsheet safety:** a text cell starting with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading apostrophe, so a description taken from an imported statement can't run as a formula. Amount cells are not changed.

**Format and integrity:**
- **Encoding:** UTF-8 with a byte-order mark (so spreadsheet programs read accents and dashes correctly), commas, CRLF line endings, and quoting only where needed (RFC 4180).
- **Determinism:** the same ledger and selection always produce the same bytes; no timestamp is written. The SHA-256 is shown and audited so a copy can be checked.
- **Atomic write:** the file is written to a temporary file in the destination folder, flushed, and renamed over the destination. A failed write leaves any existing file unchanged and no partial file.
- **Destination checks** (422 otherwise): the path must be absolute and end in `.csv`, its folder must exist, and it must not be a folder. It must not be the folder that holds the database, or anywhere inside the evidence or backup folders.
- **Refusals:** an empty selection writes nothing (409). A selection with several currencies and none chosen writes nothing (409, naming them).
- **Audit:** the ledger is not changed. One `register_exported` audit event records scope, currency, date range, row count and SHA-256. It never records the path, which may contain personal folder names.

**Transfers:** the export is the register, so confirmed transfers appear as ordinary rows; the 12 columns have no transfer marker. Use the Category summary for the transfer split.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope}/exports/register/preview?date_from=&date_to=` | `{row_count, currencies[{currency, row_count}]}`. Read-only |
| `POST /scopes/{scope}/exports/register` `{path, date_from?, date_to?, currency?}` | Write the CSV → 201 `{file_name, path, row_count, currency, date_from, date_to, size_bytes, sha256}` |

**Errors:**
- Invalid dates or range, an unsupported currency, an unsafe destination, or unknown fields return 422.
- An unknown scope returns 404 `Scope not found`.
- An empty selection, an unchosen currency among several, or a failed write returns 409.

**No schema change** (still schema 9). The desktop capability adds `dialog:allow-save` for the native save dialog. Files:
- backend: `backend/accounting/exports.py` and the routes in `main.py`;
- frontend: `src/exports.ts` and the panel in `src/main.tsx`, plus styles;
- shell: `src-tauri/capabilities/default.json`;
- tests: `backend/tests/test_exports.py` and `tests/frontend/exports.test.ts`.

## Verification

| Check | Result |
| --- | --- |
| Backend (`pytest`, `.venv`) | **403 passed** (386 + 17 new), 1 warning (unchanged Starlette `httpx` deprecation) |
| Frontend (`npm run test:frontend`) | **65 passed** (61 + 4 new) |
| `npm run build` (`tsc -b`) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed (capability change only) |

**New tests cover:**
- exact file bytes for HST 13%, zero-rated, undetermined (empty cells) and refund rows, oldest first;
- the response and audit payload, with no path audited and no temporary file left;
- identical bytes on repeat, with staged rows never exported and the ledger unchanged;
- an inclusive, validated date range;
- an empty selection writing nothing;
- one currency per file;
- scope isolation;
- formula neutralization and quoting;
- exactness above 2^53;
- every destination refusal;
- atomic replacement, where a failed rename keeps the old file;
- unknown request fields;
- frontend: request shapes, currency choice, preview and result text, and the suggested name.

**Mutation checks:** writing unknown values as `0.00` fails 3 tests; dropping the formula guard fails 1.

**Development UI acceptance (isolated):**
- **Setup:**
  - `tauri dev` with a separate identifier (`local.accounting.intelligence.s8acceptance`);
  - `ACCOUNTING_DB_PATH` / `BACKUP_DIR` / `EVIDENCE_DIR` set to a new disposable `%LOCALAPPDATA%\Accounting Intelligence Acceptance\sprint8-dev`;
  - the development backend rebuilt from this branch.
- **Data:**
  - **Personal:** 7 CAD transactions over May–June, including HST 13%, zero-rated, undetermined, a refund, a description starting with `=`, and one with a comma and quotes. Also 1 USD transaction in a USD account.
  - **Business:** 1 transaction.
  - **Posting:** through the app's API in-process against the disposable database.
- **In the visible app:**
  - Business previewed its single transaction.
  - Personal previewed "CAD (7), USD (1). Choose one currency per file" with Export disabled. Choosing CAD gave "7 posted transactions in CAD will be exported…".
  - **The user chose the destination in the native save dialog**, which was not automated.
  - The saved file's SHA-256 matched the one shown. Its bytes matched a hand-written expectation exactly (formula neutralized, quoted description, empty unknown cells, no USD or Business rows) and an independent rebuild from the read-only database.
- **After a normal restart:**
  - a rebuild of the first selection still produced identical bytes;
  - a second, user-saved export for 2026-05-01 to 2026-05-31 held exactly the 5 May rows and passed the same three checks;
  - the 12-column register in both scopes was unchanged.
- **Integrity:** ok, with 0 FK violations. There were two `register_exported` audit events, with hashes and no paths.
- **Protected data:** the fingerprint (live app data, backups, installed app, MSIs, `Example`, OneDrive) was identical before and after, and the live database was not written.
- **Not exercised in the UI:** cancelling the save dialog. Its message is covered only by code review; nothing is written in that path.

## Limitations

- **Content:**
  - One currency per file, and the file itself carries no currency column (the currency is in the suggested name and the result message).
  - Confirmed transfers are not marked.
  - Only the register can be exported, not the Category summary.
- **Format:** CSV only; no XLSX or PDF. Dates are always ISO `YYYY-MM-DD`, and amounts always have two decimals, as in the register.
- **Destinations:** a file saved inside an app data, backup or evidence folder is refused. Other folders are the user's choice, so exporting into a cloud-synced folder is possible and remains the user's decision.
- **Development backend:** `build\backend\accounting-backend.exe` is now the Sprint 8 development backend. The 0.2.0 copy is in `%LOCALAPPDATA%\Accounting Intelligence Release Archive\0.2.0-build-outputs`.
- **Not yet tested in the installed app:** this needs a release build, which was not authorized.
