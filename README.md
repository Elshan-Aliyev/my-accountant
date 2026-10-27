# Accounting Intelligence

Local-first Windows desktop accounting application. Sprint 2 adds local statement discovery and extraction to the Tauri + React + TypeScript shell, FastAPI backend, and versioned SQLite database. Financial data remains on the local machine by default. Imported files are treated as data and are never executed.

## Requirements

- Windows 10/11
- Python 3.11 or newer for development and backend packaging
- Node.js 20 or newer and npm
- Rust stable toolchain with Cargo (install via [rustup.rs](https://rustup.rs/))
- Microsoft C++ Build Tools and WebView2 Runtime for Tauri on Windows
- Tesseract OCR is optional; it enables extraction from scanned PDFs and JPEG images.

## Setup (PowerShell)

From this directory:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,build]"
npm ci
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again. Restart the terminal after installing Rust so `cargo` is on `PATH`.

The backend reads CSV, XLS, XLSX, PDF, and JPEG files from a folder selected in the desktop app. For OCR, install Tesseract separately and ensure `tesseract.exe` is on `PATH`, or set `TESSERACT_CMD` to its full path. Without it, image-only pages remain in the review queue.

## Run

For desktop development, start the app with:

```powershell
npm run tauri dev
```

The desktop shell starts and supervises the local backend. The production backend is packaged as `build/backend/accounting-backend.exe` and bundled as an application resource. Persistent SQLite data is stored in the operating system's Tauri app-data directory. Development API runs use the current directory only when neither `ACCOUNTING_DB_PATH` nor `ACCOUNTING_APP_DATA_DIR` is set.

To run the API directly for backend development only:

```powershell
python -m uvicorn accounting.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The managed desktop backend binds to loopback on an ephemeral port and requires its per-run bearer token. Do not expose it beyond the local machine.

## Checks

```powershell
.venv\Scripts\python.exe -m pytest
npm run build
npm run tauri build
```

## Fresh Windows release and acceptance

### Build the installer

In PowerShell, from the repository root, use the documented development environment and official Windows build tools. The build command compiles the frontend, rebuilds the PyInstaller sidecar, compiles the Tauri app, and creates configured installers:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,build]"
npm ci
npm run tauri build
```

The target machine does not need Python: the backend is shipped as `accounting-backend.exe`. Expected artifacts are `build\backend\accounting-backend.exe`, `src-tauri\target\release\accounting-intelligence.exe`, the MSI under `src-tauri\target\release\bundle\msi`, and the NSIS setup program under `src-tauri\target\release\bundle\nsis`. Only use packages created by the build just run; old files in those directories may not match the source. Record each package's path, timestamp, byte size, and SHA-256 before testing. Tauri may need internet to obtain its official WiX/NSIS bundler tools; the default WebView2 installer mode may also require internet on a machine without WebView2 Runtime.

Installer prerequisites (Tauri CLI 2.12.4, `tauri` crate 2.12.5, `bundle.targets: "all"`): the MSI target needs WiX Toolset 3.14 (Tauri downloads `wix314-binaries.zip` from the official WiX GitHub release into `%LOCALAPPDATA%\tauri\WixTools314`); the NSIS target needs Tauri's NSIS bundle in `%LOCALAPPDATA%\tauri\NSIS`. Rust commands need the Visual Studio 2019 Build Tools x64 environment (`vcvars64.bat`). Because `targets` is `"all"`, `npm run tauri build` exits with an error if NSIS is unavailable, even after the MSI has been written. When the build runs inside the Codex desktop app (a packaged Windows app), `%LOCALAPPDATA%` is redirected, and Tauri's tool cache is at `%LOCALAPPDATA%\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Local\tauri` (WixTools314 file version 3.14.1.8722, unsigned; written 2026-10-25 19:51Z). A normal shell does not see that cache, so a build from a normal shell downloads the tools again.

Reproducible build command (MSI only, so a missing NSIS bundle cannot fail the build), from PowerShell in the repository root:

```powershell
cmd /c "`"C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat`" && set PATH=%USERPROFILE%\.cargo\bin;%PATH% && npm run tauri build -- --bundles msi"
```

`tools/build_backend.py` adds a conda base interpreter's `Library\bin` (OpenSSL, libffi) to the DLL search path itself, builds with `--disable-windowed-traceback`, and runs `accounting-backend.exe --self-check` after packaging. The build fails if the packaged backend cannot load `ssl`, `ctypes`, `sqlite3`, pypdfium2, openpyxl, xlrd or Pillow. Before this fix, a build from a shell without conda's `Library\bin` on `PATH` silently produced a backend without `libssl`/`libcrypto`/`ffi.dll`. That backend crashed on startup and stayed alive on a hidden error dialog.

### Current installer result (Sprint 2.5, rebuilt 2026-10-27)

Built from the working tree on top of commit `84057d9`, including the import and packaging fixes in this sprint (uncommitted at build time). Every source file predates the build (newest: `imports.py` 18:29:22Z; build started 18:29:33Z). The MSI's WiX was downloaded by Tauri from the official `wixtoolset/wix3` 3.14.1 release and hash-validated by the bundler.

| Artifact | Status | UTC timestamp | Bytes | SHA-256 |
| --- | --- | --- | --- | --- |
| `src-tauri\target\release\bundle\msi\Accounting Intelligence_0.1.0_x64_en-US.msi` | **Current** (Sprint 2.6 rebuild with fix A1; WiX 3.14.1.8722, per-machine, v0.1.0). **Installed as an upgrade and acceptance-tested in Sprint 2.7 (results below).** | 2026-10-27 19:25:23 | 37552128 | `83D652C8A0FFD43E1ED44F615F0747B2A6AAA3A14694881FD32E64B5D64CB805` |
| `build\backend\accounting-backend.exe` | Current; byte-identical to the copy inside the MSI; contains `libssl-3-x64.dll`, `libcrypto-3-x64.dll` and `ffi.dll` | 2026-10-27 19:24:08 | 34780570 | `77704103475954E6955E36D95D65B47B762F3A52724099A706AD2C13C0130C76` |
| `src-tauri\target\release\accounting-intelligence.exe` | Current; differs from the MSI copy only in Tauri's 3-byte bundle-type marker | 2026-10-27 19:25:28 | 9263104 | `2C8D85A1007E4F430110AFEF040915E789F5D07A0DED17B1716F5B3D1A013235` |
| *(superseded)* MSI `0A4C5E2E1A082D1F34B05A496261420F28B4FC77BA227CE16BAD15BDEAC8EA0B` (2026-10-27 18:31:09) | Installed and acceptance-tested in Sprint 2.6 (results below); superseded by the A1 fix. The file was overwritten by the rebuild. | | | |
| `src-tauri\target\release\bundle\nsis\Accounting Intelligence_0.1.0_x64-setup.exe` | **STALE — do not test** (predates current source) | 2026-10-25 20:43:04 | 2014921 | `930AA31D69990957F19AF5343DE02D8BF282137E44D8273D3EC84924E5CBF1F9` |

MSI contents (administrative extract plus the File table): exactly `accounting-intelligence.exe` and `accounting-backend.exe`, plus Start-menu and desktop shortcuts. The PyInstaller archive listing contains no databases, CSV/PDF/Excel files, `.env` files, `Example` files or tests. Uninstall removes only the install directory and shortcuts; it does not remove the app-data database.

### Installed acceptance results (Sprint 2.6, 2026-10-27)

Executed on this Windows 11 machine against the installed MSI `0A4C5E2E…EAC8EA0B`, installed to `C:\Program Files\Accounting Intelligence` after the user approved a UAC prompt. The installed files are byte-identical to the MSI contents. The UI was driven through Windows UI Automation (the native folder picker was filled with `WM_SETTEXT`/`BM_CLICK`), using only synthetic fixtures in `%TEMP%\accounting-acceptance*`. The synthetic PDF was generated programmatically with the same two lines as the Notepad procedure. Letters follow the Sprint 2.6 brief.

| Case | Status | Evidence |
| --- | --- | --- |
| A. Install and startup | **PASS** | msiexec exit 0 ("Installation completed successfully"). Launched from the Start-menu shortcut; the app and backend run from Program Files, with the backend as a child of the app. The UI showed "Local service offline / Waiting…" before "Local service connected". |
| B. Authenticated local service | **PASS** | The only listener is `127.0.0.1:<ephemeral>`, with no UDP. Connections on all 6 non-loopback addresses (LAN, VirtualBox, IPv6) failed. No token or a wrong token returns 401 on `/health`, `/imports`, `/scopes` and an unauthenticated shutdown; the backend survived that shutdown attempt. The UI loaded `/scopes`, which needs the token. The token is not on the command line. |
| C. Synthetic intake | **PASS** | UI import: 6 staged rows, batch Partial, both files Review, NOT POSTED badge. Clean CSV rows show no warnings. Malformed date, unclear amount and both PDF rows (`ambiguous direction, missing currency`) are flagged. The evidence card shows method, a SHA-256 matching the fixture, document ID, "Source Hash Verified" and raw source values. `transactions` = 0. |
| D. Duplicates and overlaps | **PASS** | Exact rescan: 0 rows, both files Duplicate. Overlap file: 1 row flagged `overlap candidate` matching `synthetic.csv · row:2`; file Review, batch Partial; candidate stored. |
| E. Persistence | **PASS** | After a normal close and relaunch, all batches, rows, review reasons and the overlap candidate persist. The database is at `%APPDATA%\local.accounting.intelligence\accounting.sqlite3`. |
| F. Shutdown and recovery | **PASS with defect A1 (fixed in source; fix not yet installed)** | Normal close: app and backend gone in 1.47 s and 1.08 s, no orphans. The backend worker was killed mid-import of a 100,000-row synthetic CSV: uncommitted rows rolled back, and the UI showed "service stopped" with Restart. Restart recovered the batch to Partial and the file to Failed/`interrupted_import`, with an audit event. Retry produced exactly 100,000 rows (100,000 distinct locators), no duplicates, `integrity_check` ok. **A1:** the retried file showed Parsed but still displayed "Processing stopped before this file completed; retry is available." |
| G. Data safety | **PASS (install); upgrade and uninstall retention UNVERIFIED** | Writable data only in `%APPDATA%\local.accounting.intelligence`. The install directory holds only the two exes and an uninstall shortcut. The target needs no Python or conda (the backend loads OpenSSL from its own bundle). No data files in the package. `Example` hashes unchanged. The upgrade to the A1-fixed MSI was not performed because the UAC prompt was cancelled. |

### Upgrade acceptance results (Sprint 2.7, 2026-10-27)

The MSI with full SHA-256 `83D652C8A0FFD43E1ED44F615F0747B2A6AAA3A14694881FD32E64B5D64CB805` was installed over the `0A4C5E2E…` installation after the user approved UAC. msiexec exited 0. A major upgrade replaced product `{4F333CB1-…}` with `{50614FAB-…}`, and both installed exes match the MSI. Before the upgrade, the synthetic database was snapshotted and backed up with SQLite's backup API (integrity `ok`). The backup was not restored.

| Check | Status | Evidence |
| --- | --- | --- |
| A1 in the installed app | **PASS** | v2 bulk import interrupted by killing the backend worker mid-processing; recovered to Failed with "Processing stopped…" and the retry option. After Retry: file Parsed, `error_code`/`error_message` NULL, batch Completed, and the UI no longer shows "Processing stopped". 100,000 unique rows, integrity `ok`, 0 `transactions`. |
| Upgrade data retention | **PASS** | All 13 snapshot metrics are identical before and after the upgrade and first launch: integrity `ok`, 0 FK violations, schema [1,2], 4 batches, 6 file statuses, 100,007 records, 1 overlap, audit events, 0 transactions. The DB file was byte-identical after the installer ran. The UI showed all batches, evidence ("Source Hash Verified"), the Duplicate batch and the overlap candidate. |
| C. Intake (v2 fixtures) | **PASS** | −12.34 CAD and +4.50 CAD with no warnings (currency from headers); malformed date, unclear amount and PDF `ambiguous direction, missing currency` flagged; batch Partial, files Review, NOT POSTED. |
| D. Duplicates and overlaps (v2) | **PASS** | Exact rescan: 0 rows, both files Duplicate. Overlap: row flagged `overlap candidate`, file Review, batch Partial. |
| Uninstall retention | **UNVERIFIED** (standalone `msiexec /x` not executed) | Generated `main.wxs` has no custom action or `RemoveFile` targeting app data (`RemoveFolder` covers only INSTALLDIR and the shortcut folders; custom actions run at install only). The major upgrade's `RemoveExistingProducts` uninstalled the old product, and the DB came through byte-identical. |

The old bulk file from Sprint 2.6 still shows the stale `interrupted_import` text. That row was written by the pre-fix build, and the fix is not retroactive.

### Create fictitious test documents

Use a temporary folder and synthetic data only. The CSV includes a debit, a credit, a malformed date, and an unrecognized amount; those last two rows should remain reviewable:

```powershell
$testDir = Join-Path $env:TEMP 'accounting-acceptance'
New-Item -ItemType Directory -Force $testDir | Out-Null
@'
Date,Description,Account Number,Debit CAD,Credit CAD
2025-02-03,Synthetic Supplies,TEST-001,12.34,
2025-02-04,Synthetic Refund,TEST-001,,4.50
not-a-date,Malformed Date,TEST-001,3.00,
2025-02-05,Unclear Amount,TEST-001,not-a-number,
'@ | Set-Content -Encoding utf8 (Join-Path $testDir 'synthetic.csv')
@'
2025-02-03 Synthetic Supplies 12.34
2025-02-04 Synthetic Refund 4.50
'@ | Set-Content -Encoding utf8 (Join-Path $testDir 'synthetic-statement.txt')
```

Open `synthetic-statement.txt` in Notepad and use **Print > Microsoft Print to PDF** to save `synthetic.pdf` in `$testDir`. This produces a text PDF suitable for PDF text extraction. Keep the source text file outside the import folder (or remove it) before scanning so only the CSV and PDF are selected.

### Acceptance cases

Run each case after installing the fresh package, with no development server running. Record **PASS**, **FAIL**, or **BLOCKED** only from observed evidence; do not infer a pass from a build or unit test. Use screenshots and sanitized paths/log excerpts as evidence. Never capture the per-run bearer token or real financial data.

| Case | Exact steps | Expected result | Evidence and actual status |
| --- | --- | --- | --- |
| A. Fresh installation | On a clean Windows machine/profile without Python installed, install the just-built package, launch it from the installed shortcut, and wait for the main screen. | UI reports **Local service connected**. Supervisor code selects `127.0.0.1` and an ephemeral port; verify loopback-only binding using a local process/socket inspection tool. | Package hash/time; installer result; app version; screenshot; sanitized listener address and PID. **BLOCKED — requires a current installer and live acceptance.** |
| B. Synthetic intake | Select the folder containing `synthetic.csv` and `synthetic.pdf`; process the discovered files. | Batch and both document statuses appear. Rows show extracted values, source location/evidence, and review reasons. Rows remain staged and visibly **NOT POSTED**. | Batch/document/row screenshots; source locations; staged status; temporary folder path. **BLOCKED — awaits fresh installation.** |
| C. Review and validation | Open the malformed-date and unrecognized-amount rows; inspect their evidence and raw source values. | Invalid or ambiguous rows stay flagged for review; original values remain available. There is no confidence score or automatic approval to override validation, and nothing is posted. | Screenshots of reasons, raw values, evidence, and validation. **BLOCKED — awaits live acceptance.** |
| D. Duplicate protection | Scan the same folder again. Then create a distinct overlapping CSV with the separate command below and scan again. | Exact-file rescan is reported as duplicate and does not create a second set of staged rows. The distinct overlapping file is retained and its matching row is flagged for review. | Batch summaries and duplicate/overlap statuses; counts before/after. **BLOCKED — awaits live acceptance.** |
| E. Persistence | Close the app normally and relaunch it. Open the previous batch and its row evidence. | Batch, staged rows, evidence references, and review statuses persist. | Before/after screenshots and app-data database path (do not copy/share the database). **BLOCKED — awaits live acceptance.** |
| F. Shutdown and recovery | Close the app and inspect whether its `accounting-backend` process exits. Test interrupted-import recovery only in a disposable Windows account or VM using synthetic files. | Normal close stops the backend. If safely exercised, interrupted files become retryable and recovery creates no duplicate or silently lost records. | Process check after close; if interruption testing is skipped, record why. **BLOCKED — awaits live acceptance; interruption test needs a disposable environment.** |
| G. Data safety | Inspect the application-specific Tauri app-data directory and installed package; compare an `Example` file inventory/hash from before and after. | Writable database/runtime data is under user app data, not installation. Package contains the desktop app and backend, with no `Example` documents, databases, secrets, or temporary test files. | App-data listing (names only), package manifest/decompilation, before/after `Example` hashes. **BLOCKED — source path/config inspected; package inspection awaits installer.** |

Create the separate overlap file for case D:

```powershell
@'
Date,Description,Account Number,Debit CAD,Credit CAD
2025-02-03,Synthetic Supplies,TEST-001,12.34,
'@ | Set-Content -Encoding utf8 (Join-Path $testDir 'synthetic-overlap.csv')
```

For every case, record the actual result, **PASS / FAIL / BLOCKED**, evidence path, and (for failures or blocks) the exact error and environment. Do not infer a pass from compilation or unit tests; do not delete or overwrite existing user data to make a case pass. A failed loopback socket with Windows error 10013 (`WSAEACCES`) blocks runtime HTTP acceptance in that environment: stop probes, keep security controls enabled, and repeat acceptance on a normal Windows machine where loopback is permitted. (Sprint 2.5: 10013 occurred only inside the Codex sandbox. In a normal user session the packaged backend bound only to `127.0.0.1`, answered `/health` with a valid token, returned 401 for a missing or wrong token, and exited with code 0 after an authenticated shutdown.)

**Import defects found with a synthetic probe of the packaged backend (Sprint 2.5) and fixed with regression tests in `backend/tests/test_imports.py`:**

1. A positive amount in an explicit `Debit` column was flagged `debit_sign_conflict`. Now only a negative value in a `Debit` or `Credit` column is a sign conflict.
2. Currency was not taken from `Debit CAD` / `Credit CAD` headers, so it was stored as NULL and split-column CSVs could never produce overlap candidates. The header currency is now used, and any amount without currency evidence is flagged `missing_currency`.
3. Unsigned PDF/OCR text amounts were stored as credits with no review reason. They now keep only their magnitude (`unsigned_amount_minor` in the record JSON), with no direction, and are flagged `ambiguous_direction`. Explicitly negative amounts (`-12.34`, `(12.34)`) are still read as debits.

4. A file whose only issue was an overlap candidate was marked `parsed` and its batch `completed`, because the file status ignored the overlap reason. The file now stays in `review` and the batch is `partial`.
5. (Sprint 2.6, A1) After a successful retry of an interrupted file, the file stayed marked with the stale `interrupted_import` error, and the UI showed "Processing stopped…" next to a Parsed file. A successful parse now clears `error_code` and `error_message` (regression assertion in `test_recovery_preserves_completed_file_and_is_idempotent`).

Expected effect on acceptance: in case B, the PDF rows show `ambiguous_direction` and `missing_currency`. In case C, `Synthetic Supplies` and `Synthetic Refund` are clear. In case D, the overlap file produces one overlap candidate.

### Automated checks

Run before packaging:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m compileall -q backend
npm run build
cargo test --manifest-path src-tauri\Cargo.toml
npm run build:backend
npm run tauri build
```

For Rust commands, use the Visual Studio x64 Developer Command Prompt if Cargo cannot find the MSVC linker. Do not expose the local service beyond loopback or record its bearer token.

## Sprint 2 scope

Includes the Sprint 1 database and desktop foundations, managed local backend lifecycle, folder selection, safe recursive discovery, supported file validation, SHA-256 duplicate detection, CSV/XLS/XLSX extraction, PDF text extraction, optional OCR, scoped import history, staged-row and source-evidence inspection, and conservative overlap candidate flags. Extracted rows stay staged for review and are not inserted as accounting transactions. Ambiguous or incomplete values remain flagged instead of being guessed. The requested transaction register/export ordering remains a later-sprint requirement: Date, Payment Source, Description, Expense Category, Tax category, Withdrawal (HST), Deposit (HST), Withdrawal (-HST), Deposit (-HST), HST Amount $, HST, Net Amount.

Sprint 3 and later work includes the full record review/edit workflow, transaction register, vendor rules, reports, budgets, AI, and backup/restore. The schema prevents a transaction from referencing an account in a different accounting scope.

## Accounting value conventions

- Store monetary values as integer cents in the transaction currency. Preserve the statement's original unsigned amount and currency separately; `original_amount_kind` records debit, credit, or unknown.
- Withdrawal and deposit amounts are non-negative magnitudes. A transaction cannot have both withdrawal and deposit values for the same gross or net-of-HST pair. The gross pair includes HST only when the source/evidence supports that treatment; the net pair excludes it.
- `net_amount_minor` is signed cash flow: deposits are positive and withdrawals are negative. `hst_amount_minor` follows that same cash-flow sign. No HST is inferred merely because a purchase might be taxable; `undetermined` remains the default until evidence or a user decision establishes treatment.
- Calculations use decimal/rational rates and round once per transaction to the nearest cent, with exact half-cent results rounded away from zero. Refunds reverse the original cash-flow and HST signs. Transfers are cash movements between accounts, not income or expense, and must be identified and matched before reporting.
