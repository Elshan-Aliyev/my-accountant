# Sprint 3 Plan — Controlled Review and Posting Foundation

*Status: proposal awaiting approval. Written 2026-10-27 from a read-only audit of the working tree. No source, test, schema, dependency, installer or user-data changes were made.*

---

## 1. Executive summary

Sprint 2 delivered a safe, well-tested **document intake and staging** pipeline. The pipeline handles discovery, hashing, parsing, review reasons, exact-file duplicates, overlap candidates and interrupted-import recovery, and it passed installed Windows acceptance.

**The application does not yet record any accounting transactions.** No code writes to the `transactions` table. Staged rows have no decision state. The user cannot correct a staged value, approve a row, or link a committed transaction to its source evidence. Categories, vendor rules, HST calculation, transfers and reports exist only as schema columns or not at all.

The audit also found one correctness defect in the accepted Sprint 2 code that can silently drop data. **Exact-file duplicate detection ignores the accounting scope.** A statement imported under *Personal* is silently skipped (status `duplicate`, 0 rows) when it is later imported under *Business*.

**Recommended Sprint 3 scope:** fix that defect, then build the smallest end-to-end path from a staged row to a committed, auditable transaction:

1. Scope-aware duplicate handling and complete audit events for import actions.
2. An automatic, verified pre-migration backup, needed because Sprint 3 brings the first schema change against populated databases.
3. Per-scope bank-account registration.
4. Explicit review decisions with audited user corrections.
5. A validation gate that no confidence score can bypass.
6. Explicit, idempotent, all-or-nothing posting into `transactions`, with a mandatory link to the source record.
7. A read-only, scope-filtered 12-column transaction register.
8. Void, not delete, for posted transactions.

**Deferred:** categorization, vendor rules, HST calculation, transfer matching, reports and **vector retrieval** (Sprint 5 at the earliest). Each of these needs trustworthy committed transactions and user-confirmed decisions, and neither exists yet.

---

## 2. Verified current-state baseline

| Item | Verified state | How verified |
| --- | --- | --- |
| Source control | Git repository exists. One commit `84057d9` ("Add Accounting Intelligence project source"). | `git log` |
| Uncommitted work | Modified: `README.md`, `backend/accounting/imports.py`, `backend/launcher.py`, `backend/tests/test_imports.py`, `backend/tests/test_runtime.py`, `tools/build_backend.py`. Untracked: `backend/tests/test_packaging.py`. These are exactly the accepted Sprint 2.5–2.7 changes (+206/−14 lines); no unrelated user work was found. | `git status`, `git diff --stat` |
| Ignored | `.venv/`, `node_modules/`, `build/`, `dist/`, `src-tauri/target/`, `src-tauri/gen/`, `Example/`, caches. | `git status --ignored` |
| Versions | `package.json`, `tauri.conf.json`, `Cargo.toml` and `pyproject.toml` are all **0.1.0**. **Discrepancy:** `FastAPI(version="0.3.0")` in `backend/accounting/main.py`. | file inspection |
| Accepted MSI | `src-tauri/target/release/bundle/msi/Accounting Intelligence_0.1.0_x64_en-US.msi`, SHA-256 `83D652C8A0FFD43E1ED44F615F0747B2A6AAA3A14694881FD32E64B5D64CB805`. The hash is recorded in `README.md`. No source file is newer than the MSI. | `Get-FileHash`, timestamps |
| Installed app | Product `{50614FAB-6669-4D3D-994F-93C1FFCD8CC7}` v0.1.0. Installed exes match the MSI (`accounting-backend.exe` `77704103…`, `accounting-intelligence.exe` `6CB13F9E…`). | registry, file hashes |
| Installed data | `%APPDATA%\local.accounting.intelligence\accounting.sqlite3`: about 200,014 synthetic staged rows, 0 `transactions`. **Not touched by this audit.** | Sprint 2.7 snapshot (not re-read) |
| Automated tests | 38 backend tests (`test_database.py` 7, `test_imports.py` 20, `test_packaging.py` 3, `test_runtime.py` 8), 2 Rust tests, **0 frontend tests, 0 API-level (`TestClient`) tests**. | file inspection |
| `Example/` | Three files unchanged: `A7FE4301…`, `AC7D1612…`, `A8DAC127…`. | `Get-FileHash` |
| `docs/` | Did not exist; created for this plan, matching the original blueprint's `docs/` layout. | `Test-Path` |

**Cannot be verified from code:** uninstall data retention (static WiX evidence only) and WebView2 bootstrap on a machine without WebView2.

---

## 3. Architecture (as implemented today)

```mermaid
flowchart LR
    subgraph Desktop["Tauri shell (src-tauri/src/main.rs)"]
        UI["React UI<br/>src/main.tsx<br/>(single Imports page)"]
        SUP["BackendManager<br/>spawn · health · token · job object · shutdown"]
    end
    subgraph Backend["accounting-backend.exe (PyInstaller, backend/launcher.py)"]
        API["FastAPI app<br/>backend/accounting/main.py<br/>bearer-token dependency"]
        IMP["imports.py<br/>scan_folder · process_batch<br/>parsers · recovery · read APIs"]
        DB["db.py<br/>connect · migrate (v1, v2)"]
    end
    FS[("User folder<br/>(original files, read-only)")]
    SQL[("SQLite<br/>%APPDATA%\\local.accounting.intelligence")]

    UI -- "invoke backend_config / restart_backend" --> SUP
    SUP -- "env: APP_DATA_DIR, API_TOKEN, BIND 127.0.0.1:port" --> API
    UI -- "fetch + Bearer token (127.0.0.1)" --> API
    UI -- "dialog:allow-open (folder picker)" --> FS
    API --> IMP --> DB --> SQL
    IMP -- "hash + parse (never executes)" --> FS

    classDef missing stroke-dasharray: 5 5
    TX["transactions table<br/>(schema only — no writer)"]:::missing
    SQL -.-> TX
```

Write paths that exist today: `scan_folder`, `process_batch` and `recover_interrupted_batches` (all in `backend/accounting/imports.py`) and `migrate` (`backend/accounting/db.py`). **Nothing writes to `transactions`, `bank_accounts`, `expense_categories` or `application_settings`.**

---

## 4. Feature-completeness matrix

| Area | Status | Evidence |
| --- | --- | --- |
| Backend supervision (spawn, health-gated ready, per-run token, loopback, job object, bounded shutdown) | **Implemented and tested** (2 Rust unit tests + installed acceptance B/F) | `BackendManager::start/stop`, `health_check`, `ChildJob` in `src-tauri/src/main.rs`; `require_local_token`, `/_internal/shutdown` in `main.py`; `launcher.main` loopback check |
| Single-instance lock | Implemented and tested | `acquire_instance_lock` (`runtime.py`); `test_exclusive_backend_lock_prevents_second_worker` |
| Versioned migrations, reject newer schema | Implemented and tested | `migrate` (`db.py`); `test_sprint_one_database_migrates_forward_without_losing_existing_rows` |
| Pre-migration backup | **Missing** | `migrate` applies DDL directly |
| Folder discovery, file validation, executable rejection, symlink/junction refusal | Implemented and tested | `scan_folder`, `_validate_file`, `_is_directory_link`; `test_csv_scan_hashes_parses_and_detects_repeat_files` |
| CSV / XLS / XLSX / text-PDF parsing | Implemented and tested | `_parse_csv`, `_parse_xlsx`, `_parse_xls`, `_parse_pdf`, `_pdf_rows` |
| OCR (scanned PDF / JPEG) | Partial: the "Tesseract missing → review" path is tested; real OCR is unverified | `_ocr_image`; `test_scanned_pdf_without_tesseract_remains_in_review` |
| Exact-file duplicate detection | **Implemented, but scope-unaware (defect)** | `scan_folder` looks up `source_documents.sha256` globally; reproduced: Business import of a Personal file → `duplicate`, 0 rows, `duplicate_of` → Personal batch |
| Overlap candidates | Implemented and tested (same scope; CSV/XLS(X) only; PDF rows have no account so they never fingerprint) | `_overlap_fingerprint`, `process_batch`; `test_split_column_csv_overlap_is_flagged_across_documents`, `test_overlap_candidate_endpoint_data_is_scope_constrained` |
| Savepoint per file, interrupted-import recovery, retry | Implemented and tested (unit + installed 100k-row acceptance) | `process_batch`, `recover_interrupted_batches`; three `test_recovery_*` tests |
| Staged-row review reasons and filters | Implemented and tested | `_normalize_row`, `list_batch_records(review_status, review_reason)` |
| Source provenance (locator, extracted text, raw values, document hash, live source status) | Implemented and tested for staged rows | `_record_payload`; `test_records_documents_filters_pagination_and_scope_are_inspectable` |
| Evidence durability | **Partial**: original files are *not* retained; evidence depends on the user's file staying at `original_path` (otherwise `source_status` = `missing` / `changed`) | `_record_payload` |
| Review decisions on staged rows (approve, exclude, correct) | **Missing**: no state column, no endpoint, no UI | `import_records` schema |
| Posting to `transactions` | **Missing**: no writer anywhere | grep of `backend/accounting` |
| Transaction ↔ source-record link | **Missing**: `transactions` has no reference to `import_records` or `source_documents` | `_migration_1` |
| 12-column transaction register | **Missing** in the UI; schema columns exist | `transactions` in `_migration_1`; `src/main.tsx` |
| Bank accounts | **Schema only** (never populated; staged rows keep a raw `account_identifier` string) | `bank_accounts`, `import_records.account_identifier` |
| Personal/business scopes | Partial: seeded scopes, scoped read APIs and composite FKs are tested; **`GET /imports` and `GET /imports/{id}` are not scope-filtered**; duplicate detection crosses scopes | `import_history`, `batch_detail`, `main.py` routes |
| Categories / tax categories | **Schema only** (`expense_categories` empty, `tax_category` free text) | `_migration_1` |
| Vendors / vendor rules | **Missing** (no tables) | — |
| HST calculation | **Schema only** (columns, `hst_treatment` CHECK, sign/rounding documented in README; no code) | `_migration_1`, README |
| Transfers / refunds / reversals | **Missing** | — |
| Confidence scores | **Schema only** (unused columns) | `transactions.extraction_confidence`, `classification_confidence` |
| Audit events | Partial: immutable triggers tested; **only `recovered_interrupted_import` is ever written** (scan and process are not audited) | `recover_interrupted_batches`; probe: 0 events after scan + process |
| Settings | Schema only | `application_settings` |
| Reports, budgets, notifications, backup/restore UI, AI assistant | **Missing** | — |
| Packaging (MSI, self-check, OpenSSL bundling) | Implemented and tested | `tools/build_backend.py`, `test_packaging.py` |
| NSIS installer | Not working (tool unavailable) | README |
| Frontend tests | **Missing** | no `*.test.*` files |

---

## 5. Transaction-correctness audit

| Requirement | Classification | Evidence and notes |
| --- | --- | --- |
| Precision-safe amounts | **Implemented and tested** | `_money_value` uses `Decimal`, rejects fractional minor units (`fractional_minor_unit`); integer `typeof` CHECKs on `import_records` and `transactions`; `test_monetary_values_reject_fractional_minor_units`, `test_date_and_money_normalization_preserve_ambiguity` |
| Explicit debit/credit direction | **Implemented and tested** (staging) | `_normalize_row`: separate `debit_minor`/`credit_minor`, sign conflicts flagged; CHECK forbids both non-zero; `test_positive_value_in_explicit_debit_column_is_a_clear_debit`, `test_negative_value_in_explicit_debit_column_requires_review` |
| Missing currency / ambiguous direction not guessed | **Implemented and tested** | `missing_currency`, `ambiguous_direction` in `_normalize_row` / `_pdf_rows`; `test_amount_without_any_currency_evidence_requires_review`, `test_unsigned_pdf_amount_keeps_magnitude_without_guessing_direction` |
| HST-inclusive/exclusive column convention | **Partially implemented** (schema and documented convention only; no calculation, no tests of arithmetic) | `transactions.withdrawal_hst_minor` … `net_amount_minor`, `hst_treatment` default `undetermined`; README "Accounting value conventions" |
| Refunds, reversals, transfers, duplicates not counted as income/expense | **Missing** (no counting or reporting exists; duplicates and overlaps are only staged flags) | — |
| Same-entity transfers excludable from consolidated totals | **Missing** | — |
| Personal/business isolation | **Partially implemented** | Tested: composite FKs (`test_transaction_scope_cannot_reference_account_in_another_scope`, `…_category_in_another_scope`) and scoped record/overlap reads. Defects: global duplicate detection in `scan_folder` (reproduced) and unscoped `list_imports` / `get_import` in `main.py` |
| Review-required rows cannot bypass validation via confidence | **Partially implemented (true only because nothing can be posted)** | Confidence columns are unused and no posting path exists, so there is nothing to test yet. Must become an explicit, tested gate in Sprint 3. |
| Every committed transaction has traceable evidence | **Missing** | No FK from `transactions` to `import_records` / `source_documents`; originals not retained |
| User corrections persisted and auditable | **Missing** | No correction model or endpoint; audit only for recovery |
| Reprocessing idempotent | **Implemented and tested** (staging) | SHA-256 document dedupe (`scan_folder`), `_read_verified` hash re-check, per-file `SAVEPOINT`, `recover_interrupted_batches`; `test_failed_file_rolls_back_all_rows_and_can_be_retried`, `test_recovery_rolls_back_uncommitted_rows_before_retry`, `test_recovery_after_file_commit_before_batch_summary`, `test_content_duplicate_survives_database_reopen` |
| Migrations safe for existing data | **Implemented but incompletely tested** | `migrate` is atomic (`BEGIN IMMEDIATE` + version row in one commit) and rejects newer schemas; forward-migration test exists. No pre-migration backup and no post-migration `foreign_key_check`; never exercised on a large populated DB |

---

## 6. Critical gaps and risks

**Correctness gaps found in code**

1. **G1: cross-scope duplicate suppression (data loss).** `scan_folder` treats any previously seen SHA-256 as a duplicate regardless of scope. A business statement first imported under Personal by mistake cannot then be imported under Business, and nothing tells the user why. Reproduced with an in-memory probe.
2. **G2: no posting path.** Staged rows are the end of the pipeline, so `transactions` is always empty.
3. **G3: no evidence link or durability.** A future posted transaction could not be traced to its row, and moved or deleted source files leave only stored text and hash.
4. **G4: import actions are not audited.** Only recovery writes `audit_events`.
5. **G5: unscoped batch endpoints.** `GET /imports` returns all scopes and `GET /imports/{batch_id}` ignores scope. The UI shows the scope name, but the API contract is inconsistent with the scoped routes.
6. **G6: no pre-migration backup.** Sprint 3 brings the first schema change against populated user databases.
7. **G7: no API or frontend tests.** Auth and scope regressions in new endpoints would be caught only by installed acceptance.
8. **G8: version inconsistency.** The FastAPI app reports `0.3.0`, every other manifest `0.1.0`. Same-version MSI upgrades have worked so far, but versioned releases are needed for traceability.

**Operational risks**

| Risk | Mitigation in this plan |
| --- | --- |
| About 200,014 synthetic rows in the installed database | Never clear without explicit approval and a verified backup; see §12 for separation |
| Uninstall retention unverified | Static WiX evidence only; test in a disposable Windows account or VM (§11) |
| WebView2 bootstrap unverified | Same disposable environment, without WebView2 installed |
| NSIS unavailable | Keep `--bundles msi`; decide whether to set `bundle.targets: ["msi"]` (§15) |
| Uncommitted Sprint 2 changes | Commit on a branch before any Sprint 3 work (§15, decision 1) |
| Real financial data in tests | Synthetic fixtures only; `Example/` stays ignored and untouched |
| Regression of loopback binding, token auth or shutdown | Keep Rust tests and acceptance case B/F; add `TestClient` 401 tests for every new route |
| Python dependency drift (open version ranges, no lock file; `uvicorn[standard]` pulls unused extras) | Recommend a pinned requirements lock as part of Increment 0 (approval needed) |
| Source re-hashing on every record page (`_record_payload`) | Acceptable now (cached per request); revisit if evidence is retained (§9) |

---

## 7. Recommended Sprint 3 scope and rationale

**Goal:** a user can turn reviewed staged rows into committed transactions in the correct scope and account. Every transaction is traceable to its source evidence, every correction is audited, and no row is posted without passing a deterministic validation gate.

**Measurable outcome:** with the synthetic fixtures, a user can do all of the following through the installed app:

- register account `TEST-001` under Business;
- correct the malformed-date row;
- resolve the overlap candidate as "duplicate — do not post";
- post the eligible rows;
- see them in the 12-column register.

All of that must happen with 0 rows posted twice, 0 rows posted while blocking reasons remain, and one audit event per decision, correction, posting and void.

**Why this before other candidates**

- *Categorization and vendor rules* need committed transactions to categorize and confirmed decisions to learn from. Building them on staged rows would bake in rework.
- *HST and reports* need categories and tax treatments, so they come after categorization.
- *Transfers* need committed transactions in at least two registered accounts.
- *Vector retrieval* needs a corpus of user-confirmed decisions, and that corpus does not exist yet (§10).
- G1 and G6 are correctness and data-safety issues in the accepted code. They are the highest priority (priority 1) and must land first.

---

## 8. Implementation sequence (small, testable increments)

Each increment ends with the full backend suite green; the frontend increments also need a manual smoke test in `tauri dev`.

| # | Increment | Tests that must be written first |
| --- | --- | --- |
| 0 | **Housekeeping (approval needed):** commit the Sprint 2 baseline on a branch; align versions to `0.2.0`, including the FastAPI string; optionally pin Python dependencies | Existing 38 + 2 Rust tests green |
| 1 | **G1 scope-aware duplicates — implemented as migration 3 (approved 2026-10-27).** `source_documents` is rebuilt with `scope_id` and `UNIQUE(scope_id, sha256)`. Triggers stop batch files from referencing another scope's document or `duplicate_of` row, and make batch/document scope immutable. Same file and same scope → `duplicate` (unchanged). Same hash only in another scope → own document row, rows staged, file `review` with `error_code='cross_scope_duplicate'` and the neutral message "This file requires review before it can be imported in this accounting scope." A minimal verified pre-migration backup (SQLite backup API, integrity, FK, counts, manifest) is required before upgrading any existing database. Legacy files skipped only because another scope had the hash are repaired to `failed`/retryable (earliest per scope; later ones stay duplicates of it). | `backend/tests/test_cross_scope.py`, `backend/tests/test_migration_3.py` |
| 2 | **G4/G5 audit and scope — implemented (2026-10-27, awaiting review).** Removed `GET /imports` and `GET /imports/{id}`; scan and process/retry also moved under the scope (`POST /scopes/{scope_id}/imports/scan`, `POST /scopes/{scope_id}/imports/{batch_id}/process`), so every import route is `/scopes/{scope_id}/…`. Unknown scope, unknown ID and another scope's ID all return the same `404 {"detail":"Import resource not found"}`. Audit events (scope in `after_json`; IDs, counts and codes only): `import_scanned`, `import_scan_failed`, `import_file_duplicate`, `import_file_processed` (outcome parsed/review/failed, attempt initial/retry), `import_batch_processed`, and the existing `recovered_interrupted_import` (now scoped). No audit read API exists. Hardening: failures are labelled `parse_failed` / `state_write_failed` / `audit_write_failed` by where they occur; the migration-3 repair event includes `scope_id`; a history loader drops stale responses after a scope switch (Node built-in test runner, 5 tests). | `backend/tests/test_scope_api.py`, `backend/tests/test_import_audit.py` |
| 3 | **G6 backups and evidence — implemented (2026-10-27, awaiting review).** The pre-migration backup (Increment 1) became a reusable service: `create_verified_backup` / `backup_database` / `verify_backup` share one verifier (integrity, FK, schema versions + schema fingerprint, row counts, manifest hash/size/path, distinct from source). Writes are exclusive, a failed attempt removes only its own file, and there is no pruning. Increment 11 (evidence retention) was brought forward here: verified copies of imported originals at `<app data>\evidence\<scope_id>\<document_id>.evidence`, linked by the scope-owned document and its SHA-256 (no schema change), written temp → fsync → re-hash → `os.link`, reused after interruption, never overwritten or deleted. Audit event `import_evidence_preserved`. Hardening: **recovery sets** (`backend/accounting/recovery.py`): a database snapshot plus every referenced evidence file and a manifest, inventoried from the snapshot itself, verified end to end (artifacts, paths, links, hashes, DB checks, scope-consistent document↔evidence associations), published by renaming a verified staging directory, and restorable only into a new or empty target. Pre-migration backups are labelled database-only. Not yet exercised in the packaged app. | `backend/tests/test_backup_service.py`, `backend/tests/test_evidence.py` |
| 4 | **Migration 4 + financial accounts — implemented (2026-10-27, awaiting review).** `bank_accounts` rebuilt (same name, so the existing `transactions(account_id, scope_id)` composite FK keeps enforcing account/scope consistency) with `name`, `name_key` (`UNIQUE(scope_id, name_key)`: whitespace collapsed, case-insensitive), `account_type` (chequing/savings/credit_card/cash/other), 3-letter `currency`, `is_active`, timestamps. `account_identifier` and `institution_name` are kept but optional and unused (no account numbers required). Triggers: scope immutable; no deletes (deactivate only, so IDs are never reused). Scoped API `GET/POST /scopes/{scope_id}/accounts`, `GET/PATCH /scopes/{scope_id}/accounts/{account_id}`, `POST …/deactivate`; audit `account_created` / `account_updated` / `account_deactivated` (no names). UI: "Financial accounts" section on the existing page. Staged-row ↔ account linking moves to Increment 5. | `backend/tests/test_migration_4.py`, `backend/tests/test_accounts_api.py`, `tests/frontend/accounts.test.ts` |
| 5 | **Account assignment, corrections and the validation gate — implemented as Increment 5 with migration 5 (2026-10-27, awaiting review).** Additive table `import_record_reviews` (account via composite FK to the row's scope; date/description/direction/amount/currency overrides beside the untouched staged values; overlap and cross-scope confirmations; status `pending`/`excluded`/`posted`). `PATCH /scopes/{scope_id}/imports/records/{record_id}/review`, `GET /scopes/{scope_id}/imports/{batch_id}/validation`, review state and findings on record payloads. Deterministic, database-only findings. A batch is ready only when every non-excluded row passes and no file is failed or unprocessed. UI: readiness check, per-row status, review-and-correct panel. Nothing is posted. Stale-version 409s were not needed: writes are single-row and atomic. | `backend/tests/test_migration_5.py`, `backend/tests/test_staged_review.py`, `tests/frontend/staging.test.ts` |
| 6 | **Review decisions and corrections:** delivered in Increment 5 (see row 5). | — |
| 7 | **Validation gate** (pure function, no I/O): computes effective values and returns `blocking_reasons`. Postable only when the date is valid ISO, exactly one direction is set, amount > 0, currency is present, the account is registered **in the same scope**, every parser reason is resolved by an explicit override or acknowledgement, and any overlap is resolved as `keep`. Confidence is never consulted. | Table-driven tests covering every review reason; a row with "confidence 1.0" but an open reason stays blocked |
| 8 | **Posting — implemented as Increment 6 with migration 6 (2026-10-28, awaiting review).** Batch-scoped `POST /scopes/{scope_id}/imports/{batch_id}/post` (no client-supplied rows, values or versions: everything is read from the database). One `BEGIN IMMEDIATE` transaction: already-posted check → revalidation → evidence file re-hash → effective-value duplicate check → `transactions` inserts with `source_record_id` (UNIQUE) → `transaction_posted` per transaction → reviews `posted` → `import_batch_postings` row → `import_batch_posted`. Any failure rolls all of it back. A retry or concurrent attempt returns the original result (`already_posted: true`) and writes nothing. Excluded rows stay excluded and are counted. | `backend/tests/test_migration_6.py`, `backend/tests/test_posting.py`, `tests/frontend/posting.test.ts` |
| 9 | **Void:** `POST /scopes/{scope_id}/transactions/{id}/void {reason}` sets `status='voided'`; the row is kept and audited. The source record becomes `voided` and is not re-postable unless explicitly re-opened (decision §15). | Void audited; voided rows excluded from register totals; no hard delete endpoint exists |
| 10 | **Register (read-only) — implemented as Increment 7 (2026-10-28, awaiting review), no migration.** `GET /scopes/{scope_id}/transactions?page&page_size` (page size 1–200) returns `columns` (the 12 labels in order) and items with `cells[12]` exactly as stored (integer cents, NULL kept), newest date first, then most recently posted (rowid), paged on the existing `(scope_id, transaction_date)` index. Scope-isolated; unknown scope → 404. UI: "Transaction register" section with contained horizontal scroll, paging, refresh after posting, stale-response-safe scope switching. Account filter, date filters and evidence links are deferred. | `backend/tests/test_register.py`, `tests/frontend/register.test.ts` |
| 11 | **Evidence retention** *(only if approved, §15)*: on first posting from a document, copy the original into `%APPDATA%\…\evidence\{sha256}` (content-addressed, read-only attribute); `source_status` prefers the retained copy. | Copy verified by hash; moving the original leaves evidence `available (retained)` |
| 12 | **Frontend tests** (Vitest + Testing Library, approval needed for dev dependencies) for the review form, posting blocked states and register column order | — |

**Increment 8 (2026-10-28, awaiting review): workflow verification.** The essential workflow (scope → account → scan → process → evidence → review/correct → validate → post → register, plus retry and cross-scope checks) is covered end to end through the real API in `backend/tests/test_workflow.py`. Three frontend defects were fixed (see checkpoints). Frontend tests stay on Node's built-in runner; Vitest/Testing Library and a Python lock file were not added. Installed-app acceptance remains Increment 9.

**Increment 9 (2026-10-28, awaiting review): 0.2.0 MSI and installed acceptance.** MSI-only 0.2.0 built from `255c728` (`91E11065…`) and installed; cases A–G pass in the installed app. Fixes found by acceptance: recovery sets for schema-2 databases, first-start migration within 25 s, native confirmation dialogs, and a read-only import preview with a token-bound Start Import. Two accidental imports of a real folder during automated picker testing were recovered from the verified recovery set (see checkpoints).

---

## 9. Proposed API and data-model changes (posting: **migration 6**; migration 3 is cross-scope isolation, 4 financial accounts, 5 staged-row reviews — see §8)

*The `bank_accounts` additions sketched below were superseded by migration 4 (`name`, `account_type`, etc.).*

*Proposal only. Nothing is created in this task.*

```sql
-- Review state and audited overrides for staged rows (one row per staged record once touched)
CREATE TABLE import_record_reviews (
    record_id TEXT PRIMARY KEY REFERENCES import_records(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL DEFAULT 'pending'
        CHECK (decision IN ('pending', 'approved', 'excluded', 'posted', 'voided')),
    override_transaction_date TEXT,
    override_description TEXT,
    override_direction TEXT CHECK (override_direction IN ('debit', 'credit')),
    override_amount_minor INTEGER CHECK (override_amount_minor IS NULL OR (typeof(override_amount_minor)='integer' AND override_amount_minor > 0)),
    override_currency TEXT,
    account_id TEXT REFERENCES bank_accounts(id) ON DELETE RESTRICT,
    overlap_resolution TEXT CHECK (overlap_resolution IN ('keep', 'duplicate')),
    acknowledged_reasons_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- Posting link, lifecycle and evidence traceability on transactions
ALTER TABLE transactions ADD COLUMN source_record_id TEXT REFERENCES import_records(id) ON DELETE RESTRICT;
ALTER TABLE transactions ADD COLUMN status TEXT NOT NULL DEFAULT 'posted' CHECK (status IN ('posted', 'voided'));
ALTER TABLE transactions ADD COLUMN posted_at TEXT;
ALTER TABLE transactions ADD COLUMN voided_at TEXT;
ALTER TABLE transactions ADD COLUMN void_reason TEXT;
CREATE UNIQUE INDEX transactions_source_record_uq ON transactions(source_record_id) WHERE source_record_id IS NOT NULL;
CREATE INDEX transactions_scope_account_date_idx ON transactions(scope_id, account_id, transaction_date);

-- Optional account metadata
ALTER TABLE bank_accounts ADD COLUMN display_name TEXT;
ALTER TABLE bank_accounts ADD COLUMN account_kind TEXT NOT NULL DEFAULT 'other'
    CHECK (account_kind IN ('chequing', 'savings', 'credit_card', 'other'));

-- Only if evidence retention is approved
CREATE TABLE retained_evidence (
    sha256 TEXT PRIMARY KEY REFERENCES source_documents(sha256) ON DELETE RESTRICT,
    stored_relative_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    retained_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
```

Notes:
- `ON DELETE CASCADE` from `import_batch_files` to `import_records` would conflict with the new RESTRICT references once rows are posted. No delete API exists, but the conflict is intended: posted evidence must never cascade-delete.
- Existing rows: every existing `import_records` row stays implicitly `pending` (no review row). `transactions` is empty in all known databases, so the `ALTER TABLE` defaults are safe.

**Posting to the 12 columns** (no HST is inferred; matches the README conventions):

| # | Column | Source on posting |
| --- | --- | --- |
| 1 | Date | effective `transaction_date` |
| 2 | Payment Source | registered account `display_name` (falls back to the staged `payment_source`) |
| 3 | Description | effective description |
| 4 | Expense Category | NULL (shown "Uncategorized") until Sprint 4 |
| 5 | Tax category | NULL / `hst_treatment='undetermined'` |
| 6 / 7 | Withdrawal (HST) / Deposit (HST) | statement gross magnitude on the side matching the effective direction; 0 on the other side |
| 8 / 9 | Withdrawal (-HST) / Deposit (-HST) | NULL while undetermined (shown "—") |
| 10 | HST Amount $ | NULL while undetermined |
| 11 | HST | `undetermined` |
| 12 | Net Amount | NULL while undetermined |

`original_amount_minor`, `original_amount_kind` and `original_currency` hold the statement values unchanged.

**New or changed endpoints** (all under the existing bearer-token dependency):

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope_id}/imports`, `GET /scopes/{scope_id}/imports/{batch_id}` | Scoped replacements for the current unscoped routes |
| `GET /scopes/{scope_id}/account-identifiers` | Distinct staged identifiers and whether each is registered |
| `GET, POST /scopes/{scope_id}/accounts`, `PATCH /scopes/{scope_id}/accounts/{id}` | Account registry |
| `GET, PUT /scopes/{scope_id}/imports/records/{record_id}/review` | Decision, overrides, `blocking_reasons`, `version` |
| `POST /scopes/{scope_id}/postings` | All-or-nothing posting |
| `GET /scopes/{scope_id}/transactions` | 12-column register |
| `POST /scopes/{scope_id}/transactions/{id}/void` | Void with reason |
| `GET /scopes/{scope_id}/audit?entity_type&entity_id` | Read-only audit trail for a record or transaction |

**Frontend:**
- **Imports page:** a review drawer for each staged row (overrides, acknowledge, approve or exclude, blocking reasons shown) and an "Accounts" step.
- **Register page:** the 12 columns, scope and account filters, an evidence link per row, and void.
- **Posting:** a confirmation dialog listing exactly which rows will be posted.

---

## 10. Vector-search architecture recommendation

**Decision: defer.** Vector retrieval does **not** belong in Sprint 3. It should follow deterministic categorization (Sprint 4) and should be considered from Sprint 5 at the earliest, once at least a few hundred user-confirmed categorizations exist to retrieve from and to measure against.

**Future design (for approval later, not now):**

```mermaid
flowchart LR
    SQL[("SQLite — source of truth<br/>transactions · categories · tax decisions<br/>vendor_rules · audited corrections")]
    EX["decision_examples (view/table)<br/>only user-confirmed, non-voided decisions"]
    IDX[("Derived index (rebuildable)<br/>app-data/index/v{n}/ + manifest.json")]
    RES["Resolver"]
    REV["Review queue"]

    SQL --> EX --> IDX
    RES -- "1 explicit user choice" --> SQL
    RES -- "2 exact vendor rule" --> SQL
    RES -- "3 deterministic patterns (normalized vendor, FTS5)" --> SQL
    RES -- "4 similarity suggestions (top-k + score)" --> IDX
    RES -- "conflict / below threshold / ambiguous" --> REV
```

- **Authority:** SQLite stays authoritative. The index stores only `(example_id, vector)` plus a manifest, and can be deleted and rebuilt at any time from `decision_examples`.
- **Corpus:** only decisions a user explicitly confirmed (a posted, non-voided transaction whose category was set or confirmed by the user) become examples. Machine suggestions never become examples on their own.
- **Precedence:** explicit user selection > exact vendor rule > deterministic patterns > similarity. Similarity output is a *suggestion with its supporting examples shown*. It can never approve, post or override a blocking reason. Disagreement between layers, or between the top-k neighbours, keeps the row in review.
- **Consistency:** the manifest records the embedding model ID and version, the example count, a checksum of example IDs and the highest audit-event timestamp included. On startup, any mismatch marks the index stale and suggestions are disabled until it is rebuilt. A void or recategorization removes or updates the example and triggers an incremental rebuild; versioned index directories allow atomic swap.
- **Deterministic baseline first:** SQLite FTS5 or trigram matching on normalized vendor text, measured for precision and recall on synthetic and user-approved samples. Add embeddings only if that baseline measurably fails.
- **If embeddings are justified:** a small local sentence-embedding model via ONNX Runtime, or local Ollama embeddings (model choice, licence and size to be evaluated then), with brute-force cosine over a few thousand to hundreds of thousands of examples (no vector database server needed; `sqlite-vec` is an optional later step).
- **Privacy:** no data leaves the machine unless the user explicitly authorizes an external service, per feature, revocably and audited.

---

## 11. Test and acceptance strategy

**Automated (must stay green):** the existing 38 backend tests, 2 Rust tests and `--self-check` at build time.

**Automated (new):**
- unit tests for each increment in §8;
- `TestClient` tests asserting 401 without or with a wrong token on **every** new route, and 404 for cross-scope IDs;
- a migration-3 test on a synthetic populated v2 database, including a timing run on a *copy* of the Sprint 2.7 backup (never the live database);
- a pre-migration backup test (created, verified, migration aborted when the backup fails);
- a posting idempotence and atomicity test (simulated termination before commit → 0 transactions);
- a column-order contract test for the 12-column register.

**Installed Windows acceptance (Sprint 3 MSI, upgrade over the current install):**

| Case | Steps | Pass criteria |
| --- | --- | --- |
| S3-A Upgrade + migration | Snapshot the database (counts, integrity) → install the MSI (user approves UAC) → launch | A verified pre-migration backup (`*-pre-v{N}-*.sqlite3` plus its `.json` manifest) exists in `%LOCALAPPDATA%\Accounting Intelligence Backups\pre-migration` with integrity `ok` and the same counts; live DB schema at the final version; all pre-existing counts unchanged; app connects |
| S3-B Scope-aware duplicates | Import a v3 synthetic CSV under Personal, then the same file under Business | Business: own document and rows staged, file `review` / `cross_scope_duplicate`, batch `partial`; Personal unchanged; nothing from Personal visible in Business |
| S3-C Accounts | Register `TEST-003` under Business | Appears only in Business; the Personal list does not show it |
| S3-D Review and correction | Fix the malformed date, set direction on a PDF row, resolve the overlap as duplicate | Blocking reasons clear only as resolved; one audit event per change (before/after) |
| S3-E Posting | Post the eligible rows; try to post a blocked row; post the same rows again | Eligible rows posted once; blocked attempt posts nothing; repeat → 409, 0 new rows |
| S3-F Register | Open the Register | 12 columns in the exact order; undetermined HST shown "—"; each row opens its evidence |
| S3-G Crash during posting | Kill the backend worker during a large synthetic posting | After restart: either all rows posted or none; `integrity_check` ok |
| S3-H Void | Void a transaction with a reason | Row kept with `voided`; excluded from totals; audit event present |
| S3-I Regression | Repeat the Sprint 2 cases B (auth/loopback), D (duplicates/overlap) and F (shutdown/recovery) | Same results as Sprint 2.7 |
| S3-J Data safety | Hash `Example/`; list app data | `Example` unchanged; writes only under `%APPDATA%\local.accounting.intelligence` |
| S3-K *(environment-dependent)* | In a disposable Windows account or VM without WebView2: install, use, uninstall | WebView2 bootstraps; app data retained after uninstall (otherwise UNVERIFIED) |

---

## 12. Migration, backup, recovery and data separation

- **Before any Sprint 3 install,** take a verified backup (SQLite backup API plus `integrity_check`) of the live database outside the app folder. A Sprint 2.7 backup already exists in the session scratchpad; make a fresh one, because that copy may be cleaned up.
- **Automatic pre-migration backup** is mandatory before any migration runs on an existing database. A minimal version shipped with migration 3 in Increment 1 (`backend/accounting/backup.py`, called from `migrate`); Increment 3 turns it into the reusable backup service.
- **Failure policy:** migration failure → roll back → service does not start → the UI shows the error and the backup path. **Never auto-restore.** Restore is a documented manual step until a restore feature is built.
- **Synthetic vs real data.** The release build always uses Tauri's app-data directory, so `ACCOUNTING_APP_DATA_DIR` cannot be overridden in an installed build. Recommended options, in order:
  1. **Archive the synthetic database (needs approval):** close the app → verified backup → *move* (not delete) `accounting.sqlite3` to `%APPDATA%\local.accounting.intelligence\archive\synthetic-acceptance-2026-10-27.sqlite3` → the next launch creates a fresh database for real use. Reversible by moving it back.
  2. **Run future acceptance in a separate Windows user account** (or a VM). Each account has its own app-data directory, so synthetic testing can never touch real data.
  3. *(Later feature)* an in-app "data profile" selector stored outside the database. Not in Sprint 3.
- **No real financial data** is used in any test, and `Example/` remains ignored, untracked and untouched.

---

## 13. Explicitly out of scope for Sprint 3

- Expense categories and tax categories (beyond NULL/undetermined), vendors and vendor rules, learning from corrections.
- HST calculation, input tax credits, mixed-use allocation.
- Transfer detection or matching, refund/reversal linking, consolidated reports, monthly or annual reports, budgets, notifications.
- Splits or allocations of one bank line into several transactions.
- AI assistant, Ollama integration, embeddings, vector index, semantic retrieval.
- OCR improvements, new file formats, bank-specific PDF profiles, PDF account extraction.
- Period locking, backup/restore UI, encryption at rest (SQLCipher), code signing, NSIS.
- Editing posted transactions (void only), hard deletes, bulk "auto-post" of any kind.

---

## 14. Definition of done

1. Increments 1–10 are merged. Increment 11 is merged too if approved; if declined, its absence is documented.
2. All new behaviour has tests that failed first.
3. The full suite passes: the existing 38 backend tests plus the new ones, the Rust tests, and frontend tests if Increment 12 is approved.
4. Migrations 3–6 are verified on a copy of a populated synthetic v2 database. It records counts, integrity and duration, and creates and verifies a pre-migration backup.
5. A fresh MSI is built from a committed tree, its full SHA-256 is recorded, and its contents are verified (two exes, OpenSSL bundled, no data files).
6. Installed acceptance cases S3-A … S3-J pass with evidence. S3-K is executed or explicitly marked UNVERIFIED.
7. 0 transactions are posted without passing the validation gate, 0 duplicate postings occur, and every posting, correction and void has an audit event.
8. README documents the new workflow, the 12-column mapping, the backup location and the restore steps.
9. `Example/` hashes are unchanged, and the user's live database has not been reset or cleared without explicit approval.

---

## 15. Decisions requiring approval before implementation

1. **Commit the Sprint 2 baseline** (6 modified and 1 new file) on a branch, e.g. `sprint-2-acceptance`, before starting Sprint 3.
2. **Version bump** to `0.2.0` across manifests, aligning the FastAPI `0.3.0` string.
3. **Cross-scope duplicate policy:** *decided* — stage for review with `cross_scope_duplicate` and the neutral message (Increment 1).
4. **Old unscoped routes** `GET /imports` and `GET /imports/{id}`: *decided* — removed in Increment 2, with no compatibility aliases.
5. **Evidence retention** (Increment 11): copy originals into app data on first posting. This costs disk space and makes evidence durable.
6. **Posting semantics:** all-or-nothing per request (recommended), and void-only with no re-posting of voided source rows unless explicitly re-opened.
7. **Account registration required before posting** (recommended), with no automatic account creation from statement text.
8. **Synthetic data separation:** archive the current synthetic database as in §12 option 1, and/or use a separate Windows account for future acceptance.
9. **Dependency changes:** a pinned Python lock file; Vitest and Testing Library as frontend dev dependencies.
10. **NSIS:** set `bundle.targets` to `["msi"]` permanently, or keep `"all"` and build with `--bundles msi`.
