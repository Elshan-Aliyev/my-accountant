# Accounting Intelligence

[![CI](https://github.com/Elshan-Aliyev/my-accountant/actions/workflows/ci.yml/badge.svg)](https://github.com/Elshan-Aliyev/my-accountant/actions/workflows/ci.yml)

A Windows desktop bookkeeping app for a Canadian household and small business. It reads bank and card statements
(CSV, Excel, PDF and scanned images), keeps every transaction with evidence of where it came from, and categorizes
them with rules plus a local AI. **Nothing leaves the computer**: there is no cloud service and no account, and the AI
model runs on the user's own machine. The only network request is a signed-update check, made when the user clicks it.

![Transactions: search, filters, and who set each category shown by a coloured bar](docs/images/transactions.png)

| Reports: this year against the same dates last year | Rules: vendor rules, the rule check and the local AI check |
|---|---|
| ![Reports](docs/images/reports.png) | ![Rules](docs/images/rules.png) |

*Screenshots use the synthetic demo ledger (`python tools/demo.py`), not real data.*

## What it does

- **Import** statements from a folder. Files are hashed, inspected and read as data, never executed. Rows are
  staged for review with the source file, page and line they came from. Exact re-imports and overlapping statements
  are detected.
- **Review and post**: rows that are ambiguous (unclear amount, direction, currency or date) stay flagged until a person
  decides; nothing is guessed silently.
- **Categorize** with vendor rules, a built-in Canadian merchant list, one-off exceptions, and a **rule check** that
  finds overlapping, shadowed and contradictory rules and proposes before → after fixes.
- **AI check** with a local Llama model through [Ollama](https://ollama.com). It suggests rules for uncategorized
  merchants and spots rules that name one business twice. Code checks every answer, a person accepts or rejects each
  card, and a pattern accepted three times becomes a definitive rule check. See [docs/AI_CHECK.md](docs/AI_CHECK.md).
- **Register**: search, filter, edit a posted transaction, flag it for review, mark it business or personal, find and
  remove duplicates (they can be restored).
- **Reports**: category and period summaries, confirmed transfers between own accounts, Charts & trends against the
  same dates last year, CSV export.

## Architecture

```mermaid
flowchart LR
  subgraph Desktop["Tauri shell (Rust)"]
    UI["React + TypeScript UI"]
  end
  UI -- "HTTP on 127.0.0.1:random port<br/>per-launch bearer token" --> API
  subgraph Backend["Python sidecar (PyInstaller exe)"]
    API["FastAPI routers<br/>accounting/api/*"] --> Domain["imports · staging · posting<br/>categories · rules · reports"]
    Domain --> DB[("SQLite<br/>18 versioned migrations")]
    Domain --> Evidence["evidence copies<br/>(SHA-256 verified)"]
    AI["ai_check"] -- "127.0.0.1:11434" --> Ollama["Ollama<br/>(local Llama)"]
  end
  Desktop -- "starts, supervises,<br/>stops" --> Backend
```

| Layer | Stack | Where |
|---|---|---|
| Desktop shell | Tauri 2 (Rust): starts the backend on a random loopback port with a fresh token, restarts it, single instance | `src-tauri/` |
| UI | React 18, TypeScript (strict), Vite; logic in plain modules that are tested without a browser | `src/` |
| API | FastAPI, Pydantic models with strict validation, one router per area | `backend/accounting/api/` |
| Domain | Pure Python modules over `sqlite3`, no ORM | `backend/accounting/` |
| Data | SQLite with forward-only migrations, backup before each migration, triggers guarding invariants | `backend/accounting/db.py` |
| AI | Ollama on 127.0.0.1, JSON-mode answers, temperature 0; code validates each answer | `backend/accounting/ai_check.py` |

### Decisions worth knowing

- **Local-first, by design.** Statements are among the most sensitive data a person has. The backend binds only to
  127.0.0.1 and checks a per-launch bearer token on every call (constant-time compare). CORS admits only the app's own
  origin. The AI is reached only at a loopback address, and a test fails if that ever changes.
- **Money is integer cents.** Amounts are never floats. HST is never inferred: "undetermined" stays undetermined until
  evidence or a person decides. The full conventions are below.
- **Nothing is deleted.** Removed transactions, retired categories and stopped rules are marked, with a reason and an
  audit event, so every report can be explained afterwards.
- **The model suggests, code decides what may be shown, a person decides what happens.** Invented merchants,
  non-existent categories, bank wording such as "VISA DEBIT REFUND", and "same business" claims for names that only
  share a town are dropped before the user sees them. This is measured in [docs/AI_EVAL.md](docs/AI_EVAL.md).
- **Logs never carry financial content.** Requests are logged by route template, never the path values or query
  string. Errors are logged by type and stack, never the message. Tests enforce both rules.
- **Updates are signed and only fetched on request.** "Check for updates" (Settings → Preferences) is the app's only
  network request. The release workflow signs the MSI with a minisign key held as a repository secret and publishes
  `latest.json`; the app verifies the signature against the public key in `tauri.conf.json`, stops its backend so the
  installer can replace it, and hands over to Windows Installer. A draft release is never offered.

## Quality

- **~930 automated tests**: 760 backend (pytest, real SQLite, real HTTP through FastAPI's TestClient), 159 frontend
  (`node --test`) and 10 Playwright UI tests in a real browser on the demo ledger. They include speed tests on
  20,000-row ledgers and privacy tests for logs.
- **AI evaluation**: [`tools/eval_ai_check.py`](tools/eval_ai_check.py) scores the AI check on a labelled synthetic
  set. Precision, recall and the mistakes that get through are reported for scripted answers (in CI) and for real local
  models. Results and what they changed are in [docs/AI_EVAL.md](docs/AI_EVAL.md).
- **CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push and pull request:
  - ruff lint (including bandit security rules);
  - a check that the version agrees in every file;
  - backend tests on Python 3.12 and 3.14 on Windows;
  - the AI evaluation;
  - the TypeScript type check, frontend tests and a production build;
  - Playwright UI tests against the synthetic demo ledger.
- **Releases** ([`.github/workflows/release.yml`](.github/workflows/release.yml)): a `vX.Y.Z` tag runs the tests,
  builds and signs the MSI, writes the update manifest ([`tools/updater_manifest.py`](tools/updater_manifest.py)) and
  SHA-256 checksums, and drafts a GitHub release with the changelog section. Publishing the draft makes it the update
  every installed copy is offered. Dependabot keeps pip, npm, cargo and Actions dependencies current.

## Try it

**Demo in a browser** (synthetic ledger, no installer):

```powershell
py -3.14 -m venv .venv; .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"; npm ci
python tools/demo.py          # then open http://localhost:5173
```

Importing statements needs the desktop app because it opens a native folder picker. Everything else works in the demo.
For the AI check, install Ollama and run `ollama pull llama3.1`.

**Desktop app**: download the MSI from [Releases](https://github.com/Elshan-Aliyev/my-accountant/releases/latest); an
installed copy then updates itself from Settings → Preferences → Check for updates. Or build it (Rust, Visual Studio
C++ Build Tools and WebView2 needed):

```powershell
python -m pip install -e ".[dev,build]"; npm ci
npm run tauri build -- --bundles msi
```

Tesseract OCR is optional. With `tesseract.exe` on `PATH`, or `TESSERACT_CMD` set to it, scanned PDFs and JPEGs are
read; without it, image-only pages stay in the review queue.

## Develop

```powershell
cd backend; ..\.venv\Scripts\python.exe -m pytest -q; cd ..   # backend tests
python -m ruff check backend tools                             # lint
npx tsc -b; npm run test:frontend                              # type check, frontend tests
npx playwright test                                            # UI tests (starts the demo itself)
python tools/eval_ai_check.py                                  # AI evaluation (offline)
npm run tauri dev                                              # the desktop app with hot reload
python tools/version.py 0.5.2                                  # set the version in every file
```

A local `tauri build` signs the installer for updates, so it needs the update key:
`$env:TAURI_SIGNING_PRIVATE_KEY = Get-Content $HOME\.tauri\accounting-intelligence-updater.key -Raw`.

Data lives in `%APPDATA%\local.accounting.intelligence\` (database, `evidence\`, `logs\backend.log`). Pre-migration
backups go to `%LOCALAPPDATA%\Accounting Intelligence Backups\`. Feature notes are in [`docs/`](docs/), and releases
in [CHANGELOG.md](CHANGELOG.md).

## Accounting value conventions

- Store monetary values as integer cents in the transaction currency. Preserve the statement's original unsigned amount
  and currency separately; `original_amount_kind` records debit, credit or unknown.
- Withdrawal and deposit amounts are non-negative magnitudes. A transaction cannot have both a withdrawal and a deposit
  in the same gross or net-of-HST pair. The gross pair includes HST only when the source or evidence supports that
  treatment; the net pair excludes it.
- `net_amount_minor` is signed cash flow: deposits are positive and withdrawals are negative. `hst_amount_minor` follows
  the same sign. No HST is inferred merely because a purchase might be taxable: `undetermined` stays the default until
  evidence or a user decision establishes the treatment.
- Calculations use decimal or rational rates and round once per transaction to the nearest cent, with exact half-cent
  results rounded away from zero. Refunds reverse the original cash-flow and HST signs. Transfers are cash movements
  between accounts, not income or expense, and must be identified and matched before reporting.

## Licence

MIT; see [LICENSE](LICENSE). Security notes and how to report a problem: [SECURITY.md](SECURITY.md).

