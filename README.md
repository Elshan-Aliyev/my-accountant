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

For every case, record the actual result, **PASS / FAIL / BLOCKED**, evidence path, and (for failures or blocks) the exact error and environment. Do not infer a pass from compilation or unit tests; do not delete or overwrite existing user data to make a case pass. A failed loopback socket with Windows error 10013 (`WSAEACCES`) blocks runtime HTTP acceptance in that environment: stop probes, keep security controls enabled, and repeat acceptance on a normal Windows machine where loopback is permitted.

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
