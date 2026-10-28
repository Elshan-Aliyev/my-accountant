# Sprint 3 Checkpoints

Each increment is recorded here when it is reported. An increment is not considered accepted until the user approves it.

## Increment 0 — Baseline, branch, backup, version investigation (2026-10-27)

**Source control**
- `main` at `84057d9` (initial commit) was left unchanged. Remote `origin` (GitHub) exists; nothing was pushed.
- Branch `sprint-2-acceptance` holds the accepted Sprint 2 state: D1–D4 import fixes, P1 packaging fix, A1 retry fix, `backend/tests/test_packaging.py`, and the README acceptance evidence.
- Branch `sprint-3` (from `sprint-2-acceptance`) adds `docs/SPRINT_3_PLAN.md` and this file.

**Baseline verification**
- Code and test changes all predate the accepted MSI (built 2026-10-27T19:25:23Z). Only `README.md` and docs are newer.
- Accepted MSI SHA-256: `83D652C8A0FFD43E1ED44F615F0747B2A6AAA3A14694881FD32E64B5D64CB805` (recorded in README).
- Tests: pytest 38 passed; `compileall` clean; `npm run build` OK; `cargo test` 2 passed.

**Version strings**

| Declaration | Value | Notes |
| --- | --- | --- |
| `package.json` / `package-lock.json` | 0.1.0 | Frontend package |
| `src-tauri/tauri.conf.json` | 0.1.0 | Authoritative for the app and the MSI `ProductVersion` |
| `src-tauri/Cargo.toml` / `Cargo.lock` | 0.1.0 | Rust crate |
| `pyproject.toml` | 0.1.0 | Backend package |
| `backend/accounting/main.py` `FastAPI(version=…)` | 0.3.0 | Present since `84057d9`. Metadata only: OpenAPI and docs are disabled, so it is not exposed. |
| `src/main.tsx` "SPRINT 02" label | — | UI text, not a version |

Planned change (later increment, needs approval): set all five declarations to `0.2.0`, and derive the FastAPI version from package metadata instead of a literal.

**Synthetic database backup (verified, app stopped, no sidecar files)**
- Source: `%APPDATA%\local.accounting.intelligence\accounting.sqlite3`, 139,780,096 bytes, SHA-256 `88325F6A7DD91272567005601B858129BC638DFA55BC03A41AAFEE4669FC03B0`, unchanged by the backup.
- Backup (SQLite backup API): `%LOCALAPPDATA%\Accounting Intelligence Backups\synthetic-acceptance-2026-10-27\accounting.sqlite3`, SHA-256 `89B234CBB978359C981A058AC8C1A0FC518761A58C590E0D6DABC0359B5669E6`. The verification report sits beside it.
- Source and backup: `integrity_check` ok, 0 FK violations, schema [1,2]; 8 batches, 12 files, 8 documents, 200,014 staged records, 2 overlap candidates, 2 audit events, 0 transactions. All metrics match.
- All data is synthetic: account IDs `TEST-*` (or none, for PDF rows), the four synthetic fixture file names, every folder under `%TEMP%\accounting-acceptance*`.

**Isolation plan (not executed; needs explicit approval)**
1. Confirm the app is stopped and no `accounting-*` process exists.
2. Re-verify that the backup above opens and passes `integrity_check` and `foreign_key_check`.
3. Move (not copy, not delete) the live `accounting.sqlite3` to `%APPDATA%\local.accounting.intelligence\archive\synthetic-acceptance-2026-10-27.sqlite3`; leave `backend.instance.lock` in place.
4. Verify the archived file's SHA-256 equals the pre-move source hash, and re-run the integrity checks on it.
5. The next app launch creates a fresh database. Future acceptance runs in a separate Windows account (preferred) or a disposable VM, never in the production profile.

## Increment 1 — Migration 3: cross-scope import isolation (2026-10-27, awaiting review)

**Root cause:** `source_documents.sha256` was globally `UNIQUE` and had no scope. `scan_folder` matched on hash alone, so the second scope's import became `duplicate` with 0 rows, pointing at the first scope's document and batch file. That exposed the other scope's file name, document ID and batch-file ID through the second scope's own API. Reproduced in both orders.

**Changes**
- Migration 3 (`backend/accounting/db.py` `_migration_3`) rebuilds `source_documents` using SQLite's table-rebuild procedure: FK enforcement off outside the transaction, `BEGIN IMMEDIATE`, then create / copy / drop / rename. It adds `scope_id` and `UNIQUE(scope_id, sha256)`, `UNIQUE(id, scope_id)` and a `sha256` index.
- Backfill: the owner is the scope of the earliest referencing batch. Every other scope that references the document gets its own row built from its own batch-file path and timestamp. Cross-scope `duplicate_of` links are cleared. A document with no references stops the migration (no guessing).
- Legacy repair: `repair_cross_scope_skips` is idempotent. The earliest skipped file per scope becomes `failed`/`cross_scope_duplicate`/retryable (its batch goes `completed` → `partial`, and an audit event `repaired_cross_scope_skip` is written); later skipped files stay duplicates of it.
- Triggers reject cross-scope `document_id` and `duplicate_of` links on `import_batch_files` and make the scope of `source_documents` and `import_batches` immutable.
- `_verify_document_rebuild` requires `foreign_key_check` empty, `integrity_check` ok and zero cross-scope references, otherwise the migration rolls back. FK enforcement is restored to the caller's setting afterwards.
- `backend/accounting/backup.py`: a minimal verified backup (SQLite backup API, exclusive create, `integrity_check`, `foreign_key_check`, table counts, schema versions, source and backup SHA-256, JSON manifest). `migrate` refuses to upgrade an existing database without a backup location or if verification fails. The service uses `%LOCALAPPDATA%\Accounting Intelligence Backups\pre-migration`, overridable with `ACCOUNTING_BACKUP_DIR`.
- Imports: duplicates are judged per `(scope_id, sha256)`. A hash that exists only in another scope (existence check only) is staged with `cross_scope_duplicate` on every record, the file stays in `review` with the neutral message, and the batch is `partial`. Read queries join documents on the batch's scope.

**Evidence**
- pytest: 56 passed (38 baseline + 17 new + 1 updated). `compileall` clean, `npm run build` OK, `cargo test` 2 passed. The D1–D4, P1 and A1 regressions pass.
- Disposable copy of the 200,014-row synthetic backup: migration in 13.8 s including backup; all counts and batch-file rows unchanged; integrity ok; 0 FK violations; FK enforcement back on; backup manifest verified.
- Live database (`88325F6A…`), verified backup (`89B234CB…`), installed app, MSI and `Example` files are unchanged. Migration 3 has **not** been run on the live database.

**Known limitations**
- A file first imported in one scope is not retroactively flagged when the other scope imports it later; only the later import is flagged.
- The installed supervisor waits 25 s for health. Startup on a large database now includes a backup plus migration (about 14 s for 140 MB here), so much larger databases could exceed that wait. Revisit in Increment 3 or 9.
- The backup directory currently grows without pruning; retention policy is planned for Increment 3.

**Final verification (accepted):** the packaged backend built from `700a510` reached `/health` 17.75 s after launch on a disposable copy of the 200,014-row pre-migration database (25 s deadline), with a verified backup and an intact migrated database. A failure injected after the rebuild left the database byte-identical and FK enforcement restored (21/21 checks).

## Increment 2 — Scope-safe import APIs and audit events (2026-10-27, awaiting review)

**Scope model:** the per-run token authenticates the single local user, who owns both scopes. "Permitted" therefore means the scope exists and every object is resolved within the scope named in the request. No per-user authorization layer exists, and none was added.

**API changes (`backend/accounting/main.py`)**
- Removed `GET /imports` and `GET /imports/{batch_id}` (no aliases).
- Moved the two body- or ID-scoped actions under the scope: `POST /scopes/{scope_id}/imports/scan` (body `{selected_folder}`) and `POST /scopes/{scope_id}/imports/{batch_id}/process` (process and retry). New `GET /scopes/{scope_id}/imports` and `GET /scopes/{scope_id}/imports/{batch_id}`.
- Every route except `/health`, `/scopes` and `/_internal/shutdown` now starts with `/scopes/{scope_id}/`. An unknown scope, an unknown ID or another scope's ID always returns the identical `404 {"detail": "Import resource not found"}`. The scope check runs before any action. Batch scope is immutable (migration 3 trigger) and batches are never deleted, so the check cannot go stale.
- The frontend (`src/main.tsx`) uses only scoped routes; changing scope clears the open batch and reloads that scope's history.

**Audit events (`backend/accounting/imports.py`; scope recorded in `after_json`, no schema change)**

| Action | Entity | Written with |
| --- | --- | --- |
| `import_scanned` | batch | same transaction as the batch and file rows (counts by status and issue code) |
| `import_scan_failed` | scope | its own transaction; reason `folder_not_found` / `folder_unreadable` / `not_a_folder` / `too_many_files`; no batch exists |
| `import_file_duplicate` | batch file | same transaction as the scan |
| `import_file_processed` | batch file | inside the file's savepoint (success) or with the failed status (failure); outcome `parsed` / `review` / `failed`, attempt `initial` / `retry`, record count, review-reason codes, reason code |
| `import_batch_processed` | batch | same transaction as the final batch status; skipped when a request processed no files |
| `recovered_interrupted_import` | batch | existing event, now with `scope_id` and outcome |

Payloads contain IDs (own scope only), counts and machine codes. They never contain paths, file names, descriptions, account numbers, amounts or tokens. There is no audit read API.

**Failure behaviour:** if an audit write fails, the state change it describes is rolled back. A failed scan leaves no batch. A failed batch event leaves the batch in `processing`, which recovery resolves on restart. If a file's success event fails, that file's staging rolls back and it is recorded as `failed` (`parse_failed`), never as a silent success.

**Evidence**
- pytest: 74 passed (56 previous + 8 API in `test_scope_api.py` + 10 audit in `test_import_audit.py`). One warning: Starlette's `TestClient` notes that `httpx` is deprecated in favour of `httpx2`; dependencies are unchanged and this is left for Increment 8.
- `compileall` clean, `npm run build` OK, `cargo test` 2 passed. Increment 1 tests: 18/18.
- Live database, verified backup, installed app, MSI, repo build exe and `Example` files are unchanged.

**Known limitations at review** (both addressed by the hardening below)
- A history refresh started under the old scope could finish after a scope switch and briefly show the old scope's list (no cross-scope data access; the server returns 404).
- The migration-3 repair event carried no `scope_id`.

### Increment 2 hardening — audit failure labels and scope-switch race (2026-10-27, awaiting review)

**Audit failure classification** (`process_batch`, `_record_file_failure` in `backend/accounting/imports.py`)

| Failure point | Before | After |
| --- | --- | --- |
| Reading or parsing the file | `parse_failed` | `parse_failed` (unchanged); source verification still uses its own code (`source_changed`) |
| Saving staged rows or file status | `parse_failed` (mislabelled) | `state_write_failed` |
| Writing the success audit event | `parse_failed` (mislabelled) | `audit_write_failed` ("The import could not be recorded in the audit log; retry is available.") |
| Recording the failure itself (status + failure event) | failed status could commit without its event | nothing commits; the file stays `processing` and interrupted-import recovery makes it retryable |

In every case the file's staged rows roll back with its savepoint, so no success state can exist without its success event. Messages are fixed text; exception details are never stored, logged or returned. The interim test that injected an `import_records` write failure and expected `parse_failed` was corrected to expect `state_write_failed`.

**Migration-3 repair event:** now includes `scope_id`. It is taken from the repaired file's own batch, whose scope migration 3 has already validated, so it is unambiguous and reveals nothing from another scope. Migration 3 has still not run on the live database, so no stored event is affected.

**Scope-switch race** (`src/historyLoader.ts`, `src/main.tsx`)
- `createHistoryLoader` applies a history response only when it belongs to the newest request *and* the still-selected scope. It aborts superseded requests (best effort) and ignores errors from stale requests.
- Switching scope shows an empty "Loading imports…" list for the new scope immediately. A render-time guard also hides any list whose scope differs from the selected one. `refresh` no longer depends on the scope, so a switch does not start a competing request.
- The backend is unchanged and still enforces scope on every route.

**Evidence**
- pytest: 77 passed (74 − 1 corrected + 4 new), 1 warning (Starlette `httpx` deprecation, unchanged). Audit + scope API 21/21; Increment 1 18/18; recovery/duplicate/retry 28/28.
- Frontend: `npm run test:frontend` (Node's built-in runner, no new dependencies), 5/5. Covers: a stale Personal response after switching to Business, immediate clearing, an older same-scope refresh, an error after a switch, and abort/error reporting.
- `npm run build` (includes `tsc -b`) OK, `compileall` clean, `cargo test` 2 passed.
- Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged.

**Remaining limitations (hardening)**
- The frontend tests cover the loader logic, not React rendering. Component-level tests (account selection, review/edit, posting flows) remain in Increment 8 with Vitest.
- If a file's failure itself cannot be recorded, `process_batch` raises (HTTP 500 with no details) and the batch stays `processing` until the next app start runs recovery.

## Increment 3 — Verified backups and original import evidence (2026-10-27, awaiting review)

**Backup service (`backend/accounting/backup.py`)**
- `create_verified_backup(connection, dir, label)` is used by migrations, unchanged in contract. New `backup_database(path, dir, label)` backs up a database file through a read-only connection. New `verify_backup(backup, manifest=None)` independently re-verifies an existing backup.
- All of them use one verifier, `_verify_backup`. It checks: the file exists; it opens read-only; `integrity_check` is `ok`; `foreign_key_check` is empty; schema versions and a **schema fingerprint** (hash of every table, index and trigger definition) match; row counts per table match. `verify_backup` additionally checks the manifest: the file is not the source database (`not_distinct`), and its path, size, SHA-256, counts, versions and fingerprint match (`manifest_mismatch`). A missing or unreadable manifest is rejected.
- Failures raise `BackupVerificationError` with a safe `code`: `backup_missing`, `backup_unreadable`, `integrity_failed`, `foreign_key_violations`, `schema_mismatch`, `counts_mismatch`, `manifest_missing`, `manifest_unreadable`, `manifest_mismatch`, `not_distinct` or `source_missing`.
- Writes: the backup file is created exclusively (never overwrites), and the manifest is written exclusively last. Success is returned only after both. A failed attempt removes only the file it created itself. The manifest now records `manifest_version`, `status`, source/backup paths, sizes, SHA-256, source and backup schema versions, fingerprint and counts.
- Concurrency: the copy uses SQLite's backup API on a connection that the service's single-instance lock makes the only writer, so the source cannot change between the state snapshot and the copy.
- Migration safety is unchanged: an existing database is upgraded only after a verified backup. A missing location or a failed backup leaves it byte-identical (Increment 1 tests still pass).
- **Retention: no pruning or deletion.** Pre-migration backups accumulate in `%LOCALAPPDATA%\Accounting Intelligence Backups\pre-migration`, one full database copy per migration run. A retention policy needs a user decision.

**Original-file evidence (`backend/accounting/evidence.py`, wired into `process_batch`)**
- Location: `<app data>\evidence\<scope_id>\<document_id>.evidence` (override with `ACCOUNTING_EVIDENCE_DIR`). Both parts are validated internal identifiers; user file names are never used as storage paths. The scope-owned `source_documents` row (migration 3) is the link, and its `sha256` is the expected hash. **No schema change.**
- When: during processing, from the exact hash-verified bytes that are then parsed (`_read_verified`). Same-scope duplicates are never processed, so they get no extra copies. Cross-scope matches have their own document and their own evidence under their own scope folder, and keep the `cross_scope_duplicate` review.
- How: exclusive temporary file → flush + fsync → re-hash → `os.link` into place, which fails instead of overwriting. The final path only ever holds complete, verified bytes. The current attempt deletes only its own `.partial` file.
- Consistency with SQLite (not atomic, by design): evidence is written first. If the database work then fails or the process stops, the verified evidence stays and the retry re-verifies and reuses it (`verified_existing`). An existing file whose hash does not match is never overwritten or deleted; it is reported as `evidence_integrity_failed` for manual review.
- Failure codes (the file becomes `failed` and retryable, with 0 staged rows): `source_unreadable`, `source_changed`, `evidence_dir_unavailable`, `evidence_write_failed`, `evidence_integrity_failed` and `evidence_identifier_invalid`. A failure after evidence was secured keeps its own code (`parse_failed`, `state_write_failed` or `audit_write_failed`), and its event records `"evidence": "written"` or `"verified_existing"`.
- Scope isolation: `evidence_status(connection, root, scope_id, document_id)` resolves only within the scope (`Import resource not found` otherwise, including for hashes) and never returns a path. No evidence download API was added.

**Audit**
- New `import_evidence_preserved` event (entity: source document; payload: scope, batch, document ID, outcome `written` / `verified_existing`, SHA-256). It is written in the same savepoint as the staged rows, so it never commits without a successful, verified copy.
- `import_file_processed` now carries `evidence`. Evidence failures use `import_file_processed` with `outcome: failed` and the evidence reason code; there is no separate failure event.
- Payloads hold no paths, file names or contents. There is no audit read API.

**Evidence**
- pytest: 104 passed (77 + 8 backup-service + 19 evidence), 1 warning (Starlette `httpx` deprecation, unchanged). Subsets: backup + evidence 27; migration 3 + cross-scope 18; scope API + audit 21; recovery/duplicates/retry/schema/packaging 38.
- Frontend 5/5, `npm run build` OK, `compileall` clean, `cargo test` 2 passed.
- `backend/tests/conftest.py` points `ACCOUNTING_EVIDENCE_DIR` and `ACCOUNTING_BACKUP_DIR` at each test's temporary directory. No real `pre-migration` or app-data `evidence` folder was created.
- Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged.

**Remaining risks**
- Evidence storage grows by the size of every distinct imported file per scope, with no pruning. The evidence folder lives in app data, so backups of the database alone do not include it. Backup of evidence and an end-to-end restore are not implemented.
- A crash between writing the temporary file and linking it can leave an orphan `.partial` file. It is harmless and never treated as evidence, but nothing removes it.
- Evidence is captured when a file is processed, not when it is scanned. The desktop UI always processes immediately after scanning.
- Not yet exercised in the packaged or installed app (planned for Increment 9).

### Increment 3 hardening — recovery sets: database plus evidence (2026-10-27, awaiting review)

**Two kinds of backup.** The pre-migration backup is a **database-only safety copy**; its manifest says `"kind": "database_only", "includes_evidence": false`. It cannot restore the whole application. **Full recovery uses a recovery set** (`backend/accounting/recovery.py`). Migration behaviour and its fail-closed checks are unchanged, and migrations do not depend on the evidence folder.

**Recovery-set format** (directory, `format: accounting-intelligence-recovery-set`, `format_version: 1`)
- `database.sqlite3`: SQLite backup-API snapshot (`backup._snapshot_database`, the same copy-and-verify path as migration backups).
- `evidence/<scope_id>/<document_id>.evidence`: one verified copy per document that has evidence.
- `manifest.json` (written last, exclusively): `kind: recovery_set`; database size, SHA-256, schema versions, schema fingerprint, table counts, integrity and FK results; `evidence_count`; per-entry `document_id`, `scope_id`, `sha256`, `size`, canonical relative `path` and `required`; and `documents_without_evidence` (`not_captured` / `unverified`). It contains no source paths, folder names, tokens or transaction data.

**Consistency model.** The database is snapshotted first, and the evidence inventory is read **from the snapshot copy**. Evidence files are never overwritten once linked, and documents' `sha256` and `scope_id` are immutable, so a live evidence file whose bytes match the snapshot's hash is exactly the evidence that snapshot references. Documents created after the snapshot are not in its inventory. A document with a committed `import_evidence_preserved` event **must** have matching evidence, otherwise creation fails: `evidence_missing`, `evidence_mismatch` or `evidence_unreadable`. Other documents (imported before Increment 3, or whose copy failed) are listed explicitly in `documents_without_evidence`, never silently dropped. SQLite and the filesystem are **not** treated as atomic together.

**Publication.** The set is assembled in a unique `.<name>.partial-<uuid>` directory, its manifest is written, the whole set is independently re-verified, and only then is it renamed to its final name. A rename onto an existing name fails, so nothing is overwritten. Any failure removes only that staging directory. A directory without a verified manifest, or with a `.partial-` / `.restore-` name, is not a recovery set.

**Verifier (`verify_recovery_set`)** checks, in order:
1. The set directory is not a link.
2. No link, junction or special entry anywhere inside (`unsafe_entry`).
3. The manifest exists, is readable, and has a supported format and version.
4. The database path is fixed. Every evidence path is exactly `evidence/<scope>/<doc>.evidence` with safe IDs; absolute, drive-letter, backslash and `..` paths are rejected (`unsafe_path`).
5. No duplicate documents or paths (`duplicate_artifact`). `evidence_count` matches the list.
6. The files on disk are exactly the manifest's (`artifact_missing` / `unexpected_artifact`).
7. Database size and hash; database integrity, FK, versions, fingerprint and counts (`database_*`).
8. Every entry's document exists in the backed-up database, in the **same scope**, with the same hash (`scope_mismatch` / `evidence_mismatch`). File size and hash match.
9. Every database document appears exactly once across entries and `documents_without_evidence` (`inventory_mismatch`), and no document with committed evidence is listed as missing.

**Restore (`restore_recovery_set`, internal only, no API)**
1. Verifies the whole set before anything else.
2. Refuses a target that is the set, inside it or containing it (`target_overlaps_set`), a link, or a non-empty directory (`target_not_empty`).
3. Copies each artifact into a new sibling `.<target>.restore-<uuid>` directory with a hash check on every copy.
4. Checks the staged files are exactly the expected ones and re-runs the full database and evidence checks.
5. Renames the staging directory to the target.

The result is laid out like the app's data folder (`accounting.sqlite3` and `evidence/`). The running app is never switched to it, and no migration runs. On any failure the staging directory is removed and no target is created. Filesystem limit: a multi-file restore cannot be replaced atomically in place, so it is only ever published by renaming a fully verified staging directory into a new or empty target.

**Evidence**
- pytest: 124 passed (104 + 20 recovery), 1 warning (Starlette `httpx`, unchanged). Recovery 20; backup + evidence 27; migration 3 + cross-scope 18; scope API + audit 21; recovery/duplicates/retry/schema/packaging 38.
- Frontend 5/5, `npm run build` OK, `compileall` clean, `cargo test` 2 passed. The symlink-escape test ran (symlinks are permitted on this machine).
- Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged. No real `pre-migration` or app-data `evidence` folder was created.

**Remaining limitations**
- No retention or pruning, and nothing creates recovery sets automatically. Each set is a full copy of the database plus evidence, so disk use grows with every set.
- Restore produces a separate folder; switching the app to restored data is a manual, future workflow.
- Creating a set reads all evidence into memory one file at a time (imports are capped at 50 MB per file).

### Increment 3 final restore-safety verification (2026-10-27, awaiting review)

Fault-injection tests in `backend/tests/test_recovery_safety.py` (12 cases, deterministic, synthetic data). They patch the internal copy and check steps and the `os.rename` / `shutil.rmtree` calls as `recovery.py` sees them.

| Check | Result on `1cfb1b1` | After fix |
| --- | --- | --- |
| A1 failure while staging (after DB + 1 evidence copied) | pass: no target, staging removed, unrelated files and source set unchanged | pass |
| A2 failure in the staged re-verification | pass | pass |
| A3 publication (rename) failure, new target | pass | pass |
| A3 publication failure, **pre-existing empty target** | **FAIL: the empty folder had been removed before the rename and was not put back** | pass: the empty folder is restored |
| A4 cleanup failure after a restore failure | **FAIL: cleanup errors were silently ignored** | pass: primary error preserved; marked `cleanup_incomplete` plus a path-free note; leftover `.restore-` folder is rejected (`staging_directory`) |
| A4 leftover create staging (`.partial-`, manifest already written) | **FAIL: it would have passed `verify_recovery_set` and could be used as a restore source** | pass: `verify_recovery_set` and restore reject staging folders (`staging_directory`) |
| A5 retry after failure | pass: succeeds once, then `target_not_empty`, contents unchanged | pass |
| B1 existing recovery set at the destination name | pass: `FileExistsError`, original byte-identical and still verifies | pass |
| B2 destination folder with unrelated content | pass: refused, contents unchanged | pass |
| B3 destination appearing at publication | pass: Windows `rename` refuses an existing directory; staging removed; intruder untouched | pass |
| B4 destination or restore target is a regular file; destination parent is a file | pass: refused, files unchanged | pass |

**Fixes (`backend/accounting/recovery.py`, narrow):**
- `_discard_staging` replaces `rmtree(..., ignore_errors=True)` in both create and restore. It never masks the original error and reports incomplete cleanup on that error.
- The public `verify_recovery_set` rejects `.partial-` / `.restore-` directories. Creation uses the internal `_verify` for its own staging self-check.
- Restore re-creates a caller-provided empty target if publication fails.

**Evidence:** pytest 136 passed (124 + 12), 1 warning (Starlette `httpx`, unchanged). Recovery-focused 40. `compileall` clean, frontend 5/5, `npm run build` OK, `cargo test` 2 passed. Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged; no real `pre-migration` or app-data `evidence` folder was created.

**Remaining limits (restore safety):** publication relies on Windows `rename`, which never replaces an existing directory; on POSIX, `rename` can replace an *empty* directory created in the instant between the existence check and the rename. A leftover staging folder from a failed cleanup stays on disk (clearly named and rejected by every reader) until removed manually.

## Increment 4 — Migration 4 and scoped financial accounts (2026-10-27, awaiting review)

**Schema (migration 4, `_migration_4` in `backend/accounting/db.py`).** The Sprint 1 `bank_accounts` table already had `UNIQUE(id, scope_id)`, and `transactions` already had `FOREIGN KEY(account_id, scope_id) REFERENCES bank_accounts(id, scope_id) ON DELETE RESTRICT`. That composite FK already prevents a transaction in one scope from using another scope's account, so no new transaction relationship was added. The table lacked a name, type and timestamps, and required an `account_identifier`. It is rebuilt with SQLite's procedure (FK off outside the transaction, `BEGIN IMMEDIATE`, verify, commit), **keeping its name** so the composite FK keeps working:
- `name` (1–80 chars) and `name_key` (whitespace collapsed + case-folded), `UNIQUE(scope_id, name_key)`; the same name is allowed in the other scope.
- `account_type` CHECK in `chequing`, `savings`, `credit_card`, `cash`, `other`; `currency` CHECK `[A-Z]{3}` (the API accepts the importer's 7 codes); `is_active` CHECK 0/1; `created_at`, `updated_at`.
- `account_identifier` and `institution_name` kept, now **optional** and unused by the API; full account numbers are never needed.
- Triggers: `bank_accounts_scope_immutable` (no scope changes) and `bank_accounts_no_delete` (accounts are deactivated, so IDs are never reused).
- Existing rows are reshaped, never invented: the old identifier becomes the name and the type becomes `other`. Names that collide after normalisation stop the migration for manual review. Migration 3 is unchanged. The standard verified pre-migration backup (label `pre-v4`) and fail-closed behaviour apply.

**Operations (`backend/accounting/accounts.py`, routes in `main.py`)**
- `GET /scopes/{scope_id}/accounts` (active first, then by name), `GET /scopes/{scope_id}/accounts/{account_id}`, `POST /scopes/{scope_id}/accounts` (`name`, `account_type`, `currency`; 201), `PATCH /scopes/{scope_id}/accounts/{account_id}` (any of `name`, `account_type`, `currency`), `POST /scopes/{scope_id}/accounts/{account_id}/deactivate`. There is no delete route (DELETE → 405).
- Request bodies forbid unknown fields, so `scope_id`, `is_active` and account numbers are rejected with 422, and client-supplied ownership is never trusted. Invalid names, types and currencies → 422. Duplicate name in scope → 409. Changing the currency of an account already referenced by a transaction → 409. Renaming and deactivating keep references intact.
- An unknown scope, an unknown account and another scope's account all return the identical `404 {"detail": "Account not found"}`, and attempts change nothing.
- Audit (`account_created`, `account_updated` with `changed_fields`, `account_deactivated`) is written in the same transaction. It records scope, type, currency and status, **never the name**. A no-op update, a repeated deactivation or a rejected request writes no event.

**UI.** A "Financial accounts" section on the existing page (no new navigation) lists the selected scope's accounts and lets the user register (name, type, currency), edit name/type, and deactivate (with confirmation). It reuses the stale-response-safe loader from Increment 2. The list clears immediately on a scope switch, and a create/update result is applied only to the list of its own scope. The `request` helper turns structured 422 bodies into a plain sentence.

**Posting prerequisite.** A transaction must reference a registered, active account in its own scope before it can be posted. The schema enforces scope consistency (composite FK); the active check and staged-row assignment belong to Increments 5–6. Imports and staging do not require accounts.

**Evidence**
- pytest: 161 passed (136 + 7 migration-4 + 18 account API), 1 warning (Starlette `httpx`, unchanged). Six existing tests that hard-coded "latest schema = 3" now derive the expected versions from `SCHEMA_VERSION`, and three Sprint 1 schema tests insert accounts with the new required columns.
- Frontend: 11/11 (5 existing + 6 account tests). `npm run build` (`tsc -b`) OK. `compileall` clean. `cargo test` 2 passed.
- Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged.

**Remaining limitations**
- The account UI has not been rendered in the desktop app. Running the dev shell would open the live app-data database, and migration 4 must not run on it; check in Increment 9. Frontend tests cover the helper logic, not React rendering.
- There is no reactivation operation.
- Only the 7 currencies the importer recognises are accepted.
- Accounts are not yet linked to staged rows or statement identifiers (Increment 5).

## Increment 5 — Staged-row account assignment, corrections and validation gate (2026-10-27, awaiting review)

**No posting occurred and none is implemented.** No code writes to `transactions`.

**Migration 5 (additive; `_migration_5` in `backend/accounting/db.py`).** Staged rows (`import_records`) have no scope column and nowhere to keep an account or corrections, so a schema change was needed. Migration 5 adds `import_record_reviews`, with no rebuild:
- One row per reviewed staged row: `record_id` (PK, FK to the row), `scope_id`, `account_id`, overrides `transaction_date` / `description` / `direction` / `amount_minor` / `currency`, `overlap_confirmed`, `cross_scope_confirmed`, `status` (`pending` / `excluded` / `posted`), and timestamps. Each column has a CHECK (valid ISO date, 1–500-char description, debit/credit, positive integer cents, `[A-Z]{3}`, 0/1 flags, known statuses).
- `FOREIGN KEY(account_id, scope_id) REFERENCES bank_accounts(id, scope_id)`: the database rejects another scope's account.
- Triggers: a review's `scope_id` must equal the staged row's batch scope, and `record_id`/`scope_id` are immutable.
- A missing review row means "pending, nothing assigned or corrected", so no rows are created for existing data. Staged values in `import_records` are never modified.
- The standard verified pre-migration backup (`pre-v5`) and fail-closed rollback apply. Migrations 1–4 are unchanged.

**API (`backend/accounting/staging.py`, routes in `main.py`)**
- `PATCH /scopes/{scope_id}/imports/records/{record_id}/review`. Fields: `account_id`, `transaction_date`, `description`, `direction`, `amount_minor`, `currency`, `overlap_confirmed`, `cross_scope_confirmed` and `excluded`. An omitted field is unchanged; `null` clears an override or the account. Unknown fields (scope, status, staged values, provenance) → 422.
  - The account must exist in the row's scope (otherwise the generic 404) and be active (409).
  - A posted row → 409, and a batch still processing → 409.
  - A no-op writes nothing. Each real change writes the review and one `staged_row_reviewed` audit event in a single transaction. The event records changed field names, scope, batch, account ID and flags, but no dates, amounts or descriptions.
- `GET /scopes/{scope_id}/imports/{batch_id}/validation` returns `ready`, `counts` (rows, excluded, posted, ready, needs_attention), `batch_findings`, the first 200 rows needing attention with their findings, and `rows_truncated`.
- Record list and record detail payloads now include `review`, `effective` values, `findings` and `eligible`.
- Unknown scope, unknown row and another scope's row or batch all return the identical `404 {"detail": "Import resource not found"}`.

**Validation rules** (effective value = override if set, else the staged value; computed only from database state, so the same state gives the same findings):
- Account: `account_missing`, `account_inactive`, `account_currency_mismatch`.
- Date: `date_missing`, `date_invalid`; `date_needs_review` while a date-class parser reason exists and no date override is set.
- `description_missing`.
- Amount: `amount_missing`, `amount_invalid` (≤ 0), `direction_missing`; `amount_needs_review` while an amount- or direction-class reason exists and the direction has not been set explicitly. An unsigned PDF amount's magnitude is used once a direction is chosen.
- Currency: `currency_missing`, `currency_unsupported`; `currency_needs_review` for currency-class reasons.
- Overlap: `overlap_unconfirmed` for parser overlap candidates **and** for corrections that make a row match a row from another document (the importer's fingerprint rule).
- `cross_scope_unconfirmed` (resolved by explicit confirmation).
- `not_a_transaction` (unrecognised columns, unreadable or OCR-unavailable pages; resolved only by excluding).
- `unknown_review_reason` (fail closed).
- `evidence_not_recorded` (no committed `import_evidence_preserved` event for the source document, for example rows imported before Increment 3).
- HST: staged rows carry no tax fields. Per the established convention, HST treatment will be `undetermined` at posting, so there is nothing to validate or correct yet.
- Excluded and posted rows produce no findings. Batch findings: `batch_processing`, `files_need_retry`, `files_not_processed`, `no_rows_to_post`.

**Correction fields supported:** account, date, description, direction, amount, currency, overlap confirmation, cross-scope confirmation, and exclusion/inclusion. **Not correctable:** payment source and statement account identifier (not used by the gate). HST fields do not exist on staged rows yet.

**UI:** in the batch detail, a "Check readiness" button shows the summary, batch blockers and up to five rows that need attention. Each row shows its account and status (Ready / Excluded / Posted / N to resolve). Selecting a row adds a "Review and correct" panel under the evidence card, with an account selector (active accounts of the current scope only), date, description, direction, amount and currency fields, confirm-overlap / confirm-scope / exclude buttons, and readable errors. Responses are applied only if the same scope and batch are still shown, and switching scope clears the review state.

**Evidence**
- pytest: 197 passed (161 + 5 migration-5 + 31 staged-review), 1 warning (Starlette `httpx`, unchanged). Subsets: review 36; migrations 3–4 + accounts + cross-scope 43; scope API + audit 21; backup + recovery + evidence 59; runtime/imports/schema/packaging 38. `test_migration_4.py` now derives the latest version from `SCHEMA_VERSION`.
- Frontend 15/15 (11 + 4). `npm run build` (`tsc -b`) OK. `compileall` clean. `cargo test` 2 passed.
- Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged.

**Known limitations**
- The review panel has not been rendered in the desktop app (the dev shell would open the live database); check in Increment 9. Frontend tests cover the helper logic, not React rendering.
- The corrected-overlap check compares a corrected row with other rows' *staged* fingerprints, not with their corrections.
- Validation lists at most 200 rows needing attention (with a count); there is no bulk assignment of one account to many rows.
- Evidence presence is checked from the audit record. The file's hash is to be re-verified at posting (Increment 6).

## Increment 6 — Atomic transaction posting (2026-10-28, awaiting review)

**Baseline:** `sprint-3` at `ea5ace6`, clean tree, schema 5, 197 backend and 15 frontend tests passing.

**Register discrepancy.** The brief refers to an existing 12-column register. None exists: there is no `GET …/transactions` route and no register UI (plan §4 lists it as missing; it is Increment 7). Posting was implemented in full. The import view shows what was posted (counts, time, transaction IDs). A test checks that a posted row fills the 12 columns in order (a SQL projection over `transactions`), but no register was built.

**Migration 6 (additive; `_migration_6` in `backend/accounting/db.py`), no rebuild:**
- `transactions.source_record_id` (FK to `import_records`, `ON DELETE RESTRICT`), with a partial UNIQUE index: one transaction per staged row.
- Triggers on `transactions`:
  - a sourced transaction's scope must equal its staged row's batch scope;
  - `source_record_id` and `scope_id` are immutable;
  - a sourced (posted) transaction cannot be deleted.
- `import_batch_postings`, one row per posted batch:
  - columns `batch_id` (PK), `scope_id`, `posted_count` (> 0), `excluded_count` (≥ 0) and `posted_at`;
  - the row's scope must match the batch;
  - the row cannot be updated or deleted.
  - This is the batch's posted state and the idempotency key; `import_batches.status` was not rebuilt.
- Review triggers: a `posted` review, and any review in a posted batch (including excluded rows), cannot be changed or created.
- Index `import_records(transaction_date)` for the effective-value duplicate check.
- The standard verified `pre-v6` backup and fail-closed rollback apply. Existing data is unchanged; no rows are created.

**Posting (`backend/accounting/posting.py`): `POST /scopes/{scope_id}/imports/{batch_id}/post`.** The request has no body. The scope, rows, values, accounts and validation all come from the database.

1. Another scope's batch, or an unknown batch, gets the generic 404. Nothing is written or audited.
2. `BEGIN IMMEDIATE` takes SQLite's write lock, so concurrent attempts are serialized.
3. If an `import_batch_postings` row exists, the original result is returned with `already_posted: true` and nothing is written. This covers both retries and concurrent attempts.
4. Revalidation uses the same gate as `GET …/validation`, recomputed under the lock. If the batch is not ready → 409 `batch_not_ready` with `rows` and `batch_findings`. This covers a failed, unprocessed or still-processing batch, no included rows, any included row with a finding, and an inactive or foreign account.
5. Evidence is re-verified (below). If verification fails → 409 `evidence_unavailable`, listing the affected rows.
6. For each included row:
   - one `transactions` insert, with a final defensive check of account, date, description, direction, amount and currency;
   - one `transaction_posted` audit event recording scope, batch, source row and account.
7. Reviews `pending` → `posted`; the `import_batch_postings` row is inserted; the `import_batch_posted` audit event records scope, `posted_count`, `excluded_count` and every transaction ID.
8. Commit. On any refusal or database error, everything in steps 3–8 is rolled back.
   - A database error returns 500 `posting_failed` ("Nothing was posted; you can try again.").
   - After the rollback, a separate best-effort `import_batch_post_rejected` event records the code and row count. It can never accompany posted data.

**Success response:** `{batch_id, scope_id, status: "posted", already_posted, posted_count, excluded_count, posted_at, transaction_ids}`. `GET …/validation` now also returns `posting` (the same summary, or `null`) and the batch finding `already_posted`.

Once posted, `PATCH …/review` returns 409 for every row in the batch, including excluded ones ("This import has been posted, so its rows can no longer be changed."). The database triggers enforce the same rule.

**Evidence verification at posting (`verify_evidence` in `evidence.py`, read-only).** For each source file with included rows:
- the batch file's document exists, belongs to the batch's scope, and its recorded SHA-256 equals the batch file's SHA-256;
- the evidence path is derived only from internal IDs (`_SAFE_ID`);
- a symbolic link or junction at the file or the scope folder is rejected, as is any path that resolves anywhere other than `<root>/<scope>/<document>.evidence`;
- the file exists and its SHA-256 equals the document's.

The `import_evidence_preserved` audit event is not accepted as proof. Evidence is never repaired, replaced or deleted. Errors name rows only, never paths.

**Duplicate and overlap checks on effective values** (`_effective_overlaps` in `staging.py`, used by record payloads, validation and posting). Matching is exact, with the importer's normalization (whitespace collapsed, case folded, currency upper-cased). Two keys:
- the statement key: account identifier, date, description, direction, amount, currency;
- the account key: assigned account, date, description, direction, amount, currency.

A pending row is flagged `overlap_unconfirmed` (unless confirmed) when a non-excluded row or ledger transaction from a **different source document in the same scope** shares a key, **except** when both rows are as imported and share the statement key. That pair is already covered by the importer's `overlap_candidate` flag, so the earlier statement's rows are not newly flagged.

This resolves the Increment 5 limitation. Newly caught:
- corrections on either side, including two corrected rows in one batch;
- matches with posted rows or ledger transactions;
- the same transaction on the same registered account from statements that label the account differently.

Never flagged:
- rows from the same document, such as identical recurring payments on one statement;
- rows in another scope (cross-scope copies keep their own confirmation rule);
- excluded rows.

Performance, measured on a synthetic 200k-row database: SQL first keeps only (date, amount) pairs seen in two or more documents, and exact matching runs only on those.

| Operation | Increment 5 | Increment 6 |
| --- | --- | --- |
| Validate a 200k-row batch | 6.3 s | ≈ 7.3 s |
| One 25-row records page (≈ 600 rows per day) | 3 ms | ≈ 0.2 s |
| Migration 5→6, including the verified backup | — | 1.3–3 s |

**Transaction mapping** (no tax inferred; staged values never changed):

| Column | Value |
| --- | --- |
| `scope_id`, `account_id` | the batch's scope and the review's account |
| `transaction_date`, `description` | effective values (description trimmed) |
| `payment_source` | the registered account's name (plan §9) |
| `original_amount_minor` / `original_amount_kind` / `original_currency` | effective amount, direction and currency |
| `withdrawal_hst_minor` / `deposit_hst_minor` (register columns 6/7, gross) | the gross amount on the direction's side (debit = withdrawal, credit = deposit), 0 on the other |
| `withdrawal_ex_hst_minor`, `deposit_ex_hst_minor`, `hst_amount_minor`, `net_amount_minor`, `category_id`, `tax_category` | NULL |
| `hst_treatment` | `undetermined` |
| `review_required` | default 1 (categorization and tax are still to be reviewed) |
| `source_record_id` | the staged row, which links to its review, file, document and evidence |

**UI (`src/posting.ts`, `src/main.tsx`)**
- **Readiness on open:** opening a batch loads its readiness, so the posted state shows immediately.
- **Posting:** "Post to ledger" is enabled only after a current "ready" result, and never while a post is in flight. A confirmation gives the row count and the excluded count.
- **Success:** the batch panel (row badges "Posted") and readiness are reloaded, and the result is shown ("Posted N transactions (M excluded rows not posted)").
- **Retry:** an already-posted result says no new transactions were created.
- **Lost response:** reported as "not yet known", followed by an automatic readiness check, never as a failure. Refusals show their message and up to five affected rows, linked to the row.
- **Posted state:** posted batches show a "POSTED" pill, the posting time and counts, and the transaction IDs. The review form locks.
- **Stale responses:** results are applied only while the same scope and batch are shown, and switching scope clears all posting state. `request()` keeps a structured error `detail` on the thrown error, and `errorDetailMessage` reads `detail.message`.

**Evidence of testing**
- `pytest` (project `.venv`, Python 3.14.6): **239 passed** (197 + 37 posting + 5 migration-6), 1 warning (Starlette `httpx`, unchanged).
- Subsets:
  - posting + migration 6: 42;
  - migrations 3–5 + accounts + cross-scope + staged review: 79;
  - scope API + audit: 21;
  - backup + recovery + evidence: 59;
  - runtime/imports/schema/packaging: 38.
- **Mutation checks** (each reverted after use):
  - disabling the evidence re-verification fails 7 evidence tests;
  - disabling the effective-value overlap check fails 4 overlap tests;
  - removing the already-posted check fails the retry and concurrency tests.
- **Test updates:**
  - `test_migration_5.py` now derives the latest version.
  - `test_migration_4.py` compares the columns that existed before the upgrade, since migration 6 adds `transactions.source_record_id`.
  - `test_staged_review.py`'s exact validation dict includes `posting: None`.
- Frontend `npm run test:frontend`: 23/23 (15 + 8 posting). `npm run build` (`tsc -b`) OK. `compileall` clean. `cargo test` 2 passed (no Rust changes).
- Running `pytest` with the Anaconda interpreter instead of `.venv` fails 3 PDF/packaging tests because `pypdfium2` is not installed there. Use `.venv`.
- Live database, verified backup, installed app, MSI, packaged executables and `Example` files are unchanged (hashes below).

**Known limitations**
- **Register:** there is no register view yet (Increment 7). Posted transactions are visible only as counts and IDs on the import, and in the database.
- **Desktop rendering:** the posting UI has not been rendered in the desktop app (the dev shell would open the live database); check in Increment 9. Frontend tests cover helper logic, not React rendering.
- **Duplicate matching** is exact on normalized values. Rows from statements without an account identifier are compared only by assigned account. A reworded description or a one-day date shift is not detected (deliberately: no fuzzy rule).
- **Locking:** posting holds the write lock while it hashes every evidence file of the batch (up to 50 MB per file). Other writes wait, with SQLite's 5 s busy timeout.
- **Speed:** the records page overlap check is ≈ 0.2 s on very dense data, and validating very large batches is ≈ 15% slower than in Increment 5.
- **Startup:** migration 6 adds ≈ 1.3–3 s to the first startup of a 200k-row database. Startup timing is still to be measured in installed acceptance (Increment 9).
- **Not in scope:** void, editing posted transactions and re-opening posted batches.

**Protected files (SHA-256 prefixes, 2026-10-28, unchanged):** live database `88325F6A…` (app-data still holds only `accounting.sqlite3` and `backend.instance.lock`); verified backup `89B234CB…` (Backups folder still holds only `synthetic-acceptance-2026-10-27`); MSI `83D652C8…`; installed backend `77704103…` and desktop `6CB13F9E…`; repo `build\backend\accounting-backend.exe` `77704103…`; `Example` files `A7FE4301…`, `AC7D1612…`, `A8DAC127…`.

## Increment 7 — Read-only 12-column transaction register (2026-10-28, awaiting review)

**Baseline:** `sprint-3` at `c43f4ff`, clean tree, schema 6. No migration in this increment, and the posting algorithm is unchanged.

**API (`backend/accounting/register.py`, route in `main.py`).** `GET /scopes/{scope_id}/transactions?page=1&page_size=50` is read-only and uses the existing bearer-token dependency. The route accepts no other method (405).
- **Paging:** `page` ≥ 1; `page_size` 1–200, default 50. Anything else → 422.
- **Unknown scope:** 404 `{"detail": "Scope not found"}`.
- **Response:** `{scope_id, columns, page, page_size, total, items}`.
  - `columns` holds the 12 labels in order.
  - Each item is `{id, cells[12], currency, account_id, account_name, source_record_id}`.
  - Amounts are integer cents in the row's `original_currency`. NULL stays `null`.
- **Data:** only rows in `transactions` with `scope_id` equal to the path scope. Staged, excluded and unposted rows are never ledger rows. Reads write nothing.
- **Order:** `transaction_date DESC, rowid DESC` (newest date, then most recently posted), so equal dates have a fixed order.
- **Query:** the page's rowids are chosen on the existing `(scope_id, transaction_date)` index (a covering index scan, since index entries carry the rowid), so only the requested rows are read. `total` is a covering-index `COUNT(*)`.

**The 12-column mapping** (stored values only; nothing is computed):

| # | Column | Source | Shown when NULL |
| --- | --- | --- | --- |
| 1 | Date | `transaction_date` | — |
| 2 | Payment Source | `payment_source` (account name at posting) | — |
| 3 | Description | `description` | — |
| 4 | Expense Category | `expense_categories.name` via `(category_id, scope_id)` | Uncategorized |
| 5 | Tax category | `tax_category` | — |
| 6 / 7 | Withdrawal (HST) / Deposit (HST) | `withdrawal_hst_minor` / `deposit_hst_minor` (gross) | — |
| 8 / 9 | Withdrawal (-HST) / Deposit (-HST) | `withdrawal_ex_hst_minor` / `deposit_ex_hst_minor` | — |
| 10 | HST Amount $ | `hst_amount_minor` | — |
| 11 | HST | `hst_treatment` (Undetermined / Included / Additional / Exempt / Zero-rated) | — |
| 12 | Net Amount | `net_amount_minor` | — |

Amounts are formatted from integer cents without floating point, as `700.00 CAD`, with "−" for negatives. Every posted row today has category, tax category, the ex-HST pair, HST amount and net amount NULL, and HST `undetermined`. These display as "Uncategorized", "—" and "Undetermined", never 0.

**Frontend (`src/register.ts`, `src/main.tsx`)**
- **Layout:** a "Transaction register" sidebar link (an anchor) leads to a new section below import history; the rest of the layout is unchanged. The section has a contained horizontal-scroll region holding the 12-column table in the exact order, plus Previous/Next paging, Refresh, and loading, empty and readable error states.
- **Scope switching:** `createRegisterLoader` follows the history loader's pattern. Switching scope immediately shows an empty loading view on page 1 and cancels the old request. Only the newest request for the selected scope is shown, and a response whose `scope_id` differs from the selected scope is dropped. The register is also only rendered when its `scopeId` equals the selected scope.
- **After posting:** a successful post reloads the register.
- **Read-only:** the loader exposes only `switchScope`, `goTo` and `reload` (GET). There are no edit, delete, void, account or posting actions.

**Performance** (disposable synthetic database with 200,000 transactions: 180,000 Personal, 20,000 Business; via the API, median of 5):

| Page | Time |
| --- | --- |
| First page | 25.5 ms |
| Middle page (1,800) | 30.0 ms |
| Last page (3,600) | 37.6 ms |

Each page returned 50 items. Plan: `SEARCH transactions USING COVERING INDEX transactions_scope_date_idx (scope_id=?)`, rowid lookups for the 50 rows, and the final sort on those 50 only. No new index was needed.

**Evidence of testing**
- `pytest` (project `.venv`): **259 passed** (239 + 20 register), 1 warning (Starlette `httpx`, unchanged).
  - Focused subset (register, posting, migration 6, scope API, backup, recovery, evidence): 129 passed.
  - Mutation checks (each reverted): ordering by UUID instead of rowid fails the stable-paging test, and dropping the scope filter fails the isolation test.
- Frontend 33/33 (23 + 10 register). `npm run build` (`tsc -b`) OK. `compileall` clean. `cargo test` 2 passed.

**Protected files (SHA-256 prefixes, unchanged):**
- live database `88325F6A`; app-data holds only `accounting.sqlite3` and `backend.instance.lock`;
- verified backup `89B234CB`; the Backups folder holds only `synthetic-acceptance-2026-10-27`;
- MSI `83D652C8`;
- installed backend `77704103` and desktop `6CB13F9E`; repo backend executable `77704103`;
- `Example` files `A7FE4301`, `AC7D1612`, `A8DAC127`.

**Known limitations**
- **Desktop rendering:** the register has not been rendered in the desktop app (the dev shell would open the live database); check in Increment 9. Frontend tests cover mapping, paging and the loader, not React rendering.
- **Features not included:** no filtering, sorting choices, account column or evidence link in the register (all outside this increment's scope). Paging uses offsets, so a post made while the user is paging can shift rows between pages until Refresh.
- **Payment Source** is the account name at posting time; renaming an account later does not change it. `account_name` (current) is returned but not displayed, to keep the 12 columns exact.
- **Currency:** amounts show their own currency code, and there is no conversion. Expense categories cannot be assigned yet (Sprint 4), so column 4 reads "Uncategorized" for every posted row.

## Increment 8 — Essential workflow verification and pre-release readiness (2026-10-28, awaiting review)

**Baseline:** `sprint-3` at `f08ebf5`, clean tree, schema 6. No schema change and no backend code change.

**Workflow verified end to end (`backend/tests/test_workflow.py`, 6 tests, real API routes, synthetic statement, disposable database):**
1. select the Business scope;
2. register an account;
3. scan and process a 4-row statement, and check the evidence file's hash;
4. assign the account to three rows, correct one description, exclude one row;
5. validate: ready, with 3 ready and 1 excluded;
6. post: 3 transactions, each staged row once, with the right audit events and no rejection event;
7. read the register: the 12 columns in order with the stored values, newest first;
8. retry: same result, `already_posted`, no ledger change;
9. check that posted reviews are frozen and that the staged rows and evidence bytes are unchanged;
10. from Personal, the batch, its rows, its validation, its record, the account and the transactions are all 404 or empty.

Further scenarios:
- an account deactivated after assignment blocks posting until the rows are reassigned;
- missing evidence blocks posting with a readable reason;
- an unresolved duplicate of an already-posted row blocks posting until it is excluded;
- an injected database failure on the second insert leaves no ledger rows and no posting, and a retry then succeeds;
- an impossible corrected date is refused with the server's own sentence.

No backend defect was found.

**Frontend defects found and fixed** (tests in `tests/frontend/`):
1. **Unusable validation messages.** Every 422 was shown as "Please check the account name, type and currency.", including review corrections. Also, the review form accepted dates shaped like a date but not real (`2026-02-30`), and amounts above the server's 10^13-cent limit.
   - Fix: `errorDetailMessage` shows a field validator's own sentence ("Enter the date as YYYY-MM-DD.") and otherwise a neutral "Please check the entered values."; the account form keeps its own message.
   - Fix: `buildReviewPatch` refuses impossible dates, and `parseAmountInput` refuses amounts over the limit. (`accounts.test.ts`, `posting.test.ts`, `staging.test.ts`)
2. **Batch-switch race.** The batch panel only checked the scope, so opening batch A and then B quickly could let A's slower answers replace B's rows and readiness.
   - Fix: a latest-request guard (`src/batchPanel.ts`) covers opening a batch and loading its panel. It is invalidated on a scope switch, and readiness is cleared when another batch opens. (`batchPanel.test.ts`)
3. **Readiness re-run on every page or filter change** (an Increment 6 regression). Each staged-rows page or filter change ran the whole batch validation (≈ 7 s for a 200k-row batch).
   - Fix: readiness is now fetched only when a batch is opened, imported, retried or posted, and by "Check readiness" or after a saved review, as in Increment 5. (`batchPanel.test.ts`)

Reviewed and found sound:
- the scope selector clears all scope data;
- accounts, history and batch details are reachable;
- row findings are actionable;
- posting is disabled unless ready, and its confirmation states included and excluded counts;
- the success and already-posted messages are clear;
- the register refreshes after posting, keeps its 12-column order and has no write actions;
- posted reviews are locked.

**Evidence of testing**
- `pytest` (project `.venv`): **265 passed** (259 + 6 workflow), 1 warning (Starlette `TestClient`: `httpx` deprecation; dependencies unchanged).
- Focused subset (workflow, imports, evidence, staged review, posting, register, scope API, cross-scope, backup, recovery): 189 passed.
- Frontend 35/35 (33 + 2 new tests, 3 extended). `npm run build` (`tsc -b`) OK. `compileall` clean. `cargo test` 2 passed.

**Protected files (SHA-256 prefixes, unchanged):**
- live database `88325F6A`; app-data holds only `accounting.sqlite3` and `backend.instance.lock`;
- verified backup `89B234CB`; the Backups folder holds only `synthetic-acceptance-2026-10-27`;
- MSI `83D652C8`;
- installed backend `77704103` and desktop `6CB13F9E`; repo backend executable `77704103`;
- `Example` files `A7FE4301`, `AC7D1612`, `A8DAC127`.

**Before Increment 9 (installed-app acceptance still pending)**
- **Not yet rendered:** none of the Sprint 3 screens (accounts, review, posting, register) has been rendered in the desktop shell. Frontend tests cover helper logic only.
- **Startup time:** the live database is schema v2 with ≈ 200k synthetic rows. First startup will run migrations 3–6 behind a verified backup. Startup was 17.75 s against a 25 s deadline before migrations 5–6, which add ≈ 1.5–3 s, so this needs measuring.
- **Release build:** the app version is still 0.1.0. The release build (MSI only, 0.2.0) is Increment 9 work.
- **Limits a first-time tester will notice:**
  - accounts are assigned one row at a time;
  - categories and HST cannot be set (every posted row is "Uncategorized" / "Undetermined");
  - there is no void;
  - the register has no filters;
  - readiness on very large batches (≈ 200k rows) takes several seconds.
- **Interpreter:** tests need the project `.venv`; the Anaconda interpreter lacks `pypdfium2`.

## Increment 9 — Version 0.2.0 MSI and installed-app acceptance (2026-10-28, awaiting review)

**Release:** version 0.2.0 everywhere (package.json/lock, tauri.conf.json, Cargo.toml/lock, pyproject.toml, backend metadata), MSI-only bundle.
- **Installed MSI:** built from `255c728` with the documented `cmd /c "vcvars64.bat && … npm run tauri build -- --bundles msi"` (exit 0): `src-tauri\target\release\bundle\msi\Accounting Intelligence_0.2.0_x64_en-US.msi`, 37,621,760 bytes, 2026-10-28 18:14:51 UTC, SHA-256 `91E110653B36641CDF54134C10EA0B5A16ADAA12B50700401CEE4F4B9DB87306`.
- **MSI metadata:** ProductVersion 0.2.0, ProductCode `{E3599578-E0B7-406A-BE77-CEA0158FF7C1}`, UpgradeCode `{67D9E3D9-436E-52A7-8ECC-82D47C4C0AB7}` (same family as 0.1.0).
- **Contents:** the packaged backend is byte-identical to `build\backend\accounting-backend.exe` (`453B5462…`, passed its self-check). The desktop executable reports 0.2.0 and differs from the target-folder copy only in Tauri's 3-byte bundle marker.
- **Install:** a normal msiexec upgrade (UAC approved by the user); the installed executables match the MSI.
- **Earlier builds:** the 0.1.0 MSI and the earlier 0.2.0 builds (`421E2363…`, `B0E96325…`, `BEB132E8…`) were superseded. The 0.1.0 build outputs are archived in `%LOCALAPPDATA%\Accounting Intelligence Release Archive\0.1.0-build-outputs`.

**Defects found by acceptance and fixed (each with tests):**

| Commit | Defect | Fix |
| --- | --- | --- |
| `06c0bf4` | Recovery sets failed on the live schema-2 database (`source_documents.scope_id` did not exist yet) | Pre-migration-3 documents take their batch's scope |
| `da36613` | First start on the 200k-row database took 27.9 s, past the 25 s deadline (migrations 3 and 4 re-checked the whole database) | Post-rebuild checks limited to the rebuilt table and the tables referencing it; the whole database is still checked on the verified backup |
| `a67fee9` | `window.confirm` returned true without showing anything in the installed WebView2 app | Native confirmation dialog; fails closed |
| `255c728` | Choosing a folder scanned and processed it immediately | Read-only `POST /scopes/{scope}/imports/preview` (real path, file counts, size, large-folder flag over 100 files; 5,000 stays the hard limit). The scan requires its `preview_token`, which covers scope, path and each file's relative path, size and mtime, and refuses with 409, writing nothing, if anything changed. UI: "Import this folder?" with the path, counts and Start Import / Cancel |

**Incidents (protected-data safety).** Twice, acceptance automation of the Windows folder picker returned the folder the picker opened in, the user's real documents folder in OneDrive, and the app imported it into Business: 2,760 files, 16,360 rows, 94 evidence copies (278.7 MB). Nothing was posted, nothing left the machine, and the originals were only read.
- **Recovery (both times, user-authorized):** the app was closed normally. The live database was restored with `restore_recovery_set` from the verified pre-0.2.0 recovery set, verified, and atomically replaced. Only the inventoried evidence copies were deleted (first 94 + 2 synthetic, then 94), each re-checked against a manifest first. The app then re-migrated normally.
- **Prevention:** the picker is no longer automated (the user picks by hand), and imports now need the explicit preview confirmation above.

**Pre-migration recovery set:** `%LOCALAPPDATA%\Accounting Intelligence Backups\pre-0.2.0-upgrade\recovery-pre-0-2-0-upgrade-20261028T091114133889Z`. It was independently verified: database `89b234cb…`, integrity ok, 0 FK violations, schema [1, 2], counts identical to the live database, and 0 evidence entries (the old documents predate evidence preservation).

**Migration and startup (installed app, 25 s target):**

| Start | Time to "connected" |
| --- | --- |
| First start migrating v2→v6 | 9.67 s |
| Re-migration after recovery 1 | 9.18 s |
| Re-migration after recovery 2 | 11.19 s |
| Ordinary start (examples) | 4.21 s, 5.66 s, 5.88 s |

Each migration first wrote a verified `pre-v6` backup and ended at schema 6, integrity ok, 0 FK violations, with all 200,014 synthetic rows, 8 documents and 8 batches still in Personal.

**Installed acceptance (synthetic fixture `%LOCALAPPDATA%\Accounting Intelligence Acceptance\synthetic-case-c`: 1 CSV, 4 rows, SHA-256 `36bcce71…`):**

| Case | Result | Evidence |
| --- | --- | --- |
| A. Install and launch | PASS | msiexec exit 0; the UI renders; "Local service connected"; one backend (bootloader + child) |
| B. Accounts and scope isolation | PASS | Personal and Business accounts are each visible only in their own scope; rename works; native dialog: Cancel keeps the account active, Continue deactivates; scope switch clears the lists |
| C. Import, evidence, duplicates | PASS | The panel shows the exact path and "1 file (1 supported statement file), 290 bytes"; Cancel → "Import cancelled. Nothing was read or saved.", no batch or evidence. Start Import (by the user) → batch `df89b353…` from the fixture path, 1 file, 4 rows, evidence hash = fixture. Rescan → `c07f469e…` duplicate, 0 rows. Personal → `15af473c…` flagged `cross_scope_duplicate` on every row, Business batch unchanged. An extra Personal rescan by hand (`839bbf06…`) was a duplicate with 0 rows |
| D. Review and validation | PASS | 3 rows assigned "Acceptance Business Operating", one description corrected, Card Fee excluded → "Ready for posting: 3 rows (1 excluded)."; nothing leaks across a scope switch |
| E. Posting | PASS | Dialog: "Post 3 rows as ledger transactions? 1 excluded row will not be posted."; Cancel posts nothing; Continue posts exactly 3 (`509908f4…`, `f8d81048…`, `717ba12a…`), posting record (3, 1). Reopening shows "Posted: 3 transactions…" with no Post button; posted and excluded reviews are locked |
| F. Register | PASS | Header is exactly the 12 columns in order; 3 rows with the stored values (the correction shown, gross amounts on the right side, "Uncategorized", "—", "Undetermined"); no excluded row; Refresh works; Previous/Next disabled on one page; no write actions; Personal shows none of it |
| G. Restart and retention | PASS | Normal close (backend exits); relaunch 5.88 s; accounts, posted batch, exactly 3 transactions and the excluded row persist; no Post button; Personal still isolated |

**Final data state:** schema 6, integrity ok, 0 FK violations, 3 transactions (all from `df89b353…`). The staged values are unchanged (the correction lives only in the review). Two evidence copies exist, both equal to the fixture, and there are no OneDrive batches.

**Tests (from `255c728`):** pytest (`.venv`) 283 passed, 1 warning (Starlette `httpx`, unchanged); frontend 42/42; `npm run build` OK; `compileall` clean; `cargo test` 2 passed.

**Protected items unchanged:** the OneDrive originals (same 2,760 files, sizes and timestamps), the recovery set, the old verified backup `89b234cb…`, the 0.1.0 MSI and the `Example` files.

**Limitations and unverified items**
- **Not tested:** uninstall retention and WebView2 bootstrap on a machine without WebView2.
- **Paging:** multi-page paging was not exercised in the installed app (only 3 transactions); it is covered by the automated tests.
- **Narrow windows:** at about 1,000 px the whole page scrolls horizontally, because the overall layout has a minimum width. The register keeps all 12 columns, but its own scroll area does not engage.
- **Wording:** saving an excluded row says "See what still needs attention." (cosmetic).
- **Folder picker:** the Windows picker remembers the last folder per app; with the preview safeguard, a wrong folder is now visible before anything is read.
- **Version:** the backend executable has no Windows version resource.
