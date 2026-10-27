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
