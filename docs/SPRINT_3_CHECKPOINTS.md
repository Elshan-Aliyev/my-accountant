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

**Known limitations**
- If a history refresh started under the old scope finishes after a scope switch, the UI can briefly show the old scope's list. Opening an entry fails with the generic 404 because the server enforces scope, so no data crosses scopes. Cover with the Increment 8 frontend tests.
- The migration-3 repair event (`repaired_cross_scope_skip`) predates this convention and carries no `scope_id`. The batch-file ID it references is scope-owned.
