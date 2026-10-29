# Sprint 7 — Transfers between a scope's own accounts

**Branch:** `sprint-7` (from the accepted Sprint 6 baseline `27b7846`). Status: implemented and accepted in an isolated development build; awaiting review. **Not released or installed:** the installed build stays 0.2.0.

## Why this scope

No document numbers a Sprint 7, but the roadmap leaves one dependency open in front of reporting:
- **README:** transfers "are cash movements between accounts, not income or expense, and must be identified and matched before reporting".
- **Sprint 3 plan:** lists "same-entity transfers excludable from consolidated totals" as missing, and notes that transfers "need committed transactions in at least two registered accounts", which now exist.
- **Sprint 6:** named transfer matching as the next step.

Until now, moving money from chequing to savings, or paying a credit card from chequing, appeared in the Category summary as both money out and money in.

## User workflow

1. Post statements for two or more registered accounts as before.
2. Open **Transfers** (sidebar, below the transaction register). It lists **possible transfers**, each showing:
   - its money-out leg and money-in leg (date · account · description);
   - the amount;
   - how many days apart the legs are;
   - an **"Ambiguous: another pair also matches"** flag when either leg appears in more than one suggestion.
3. For each suggestion choose **Confirm transfer** or **Not a transfer**. Both decisions are listed below the suggestions with **Undo**.
4. The **Category summary** then shows confirmed transfers on their own **Confirmed transfers** row. While suggestions are unreviewed it says how many await review; until confirmed, they stay in their category rows.

Nothing is classified automatically. Posted transactions are never changed, and the 12-column register is unchanged.

## Classification rules

Every posted transaction is in exactly one of three states:

| State | Meaning | In the Category summary |
| --- | --- | --- |
| **Confirmed transfer** | The user confirmed it as one leg of a candidate pair | "Confirmed transfers" row (not its category) |
| **Candidate** (unresolved) | It currently matches the rule below, and the user hasn't confirmed or dismissed that pair | Its category row, plus the "N possible transfers await review" notice |
| **Ordinary** | Neither of the above, including a pair the user marked "Not a transfer" | Its category row |

**Candidate rule** (deterministic; `backend/accounting/transfers.py`). A posted withdrawal W and a posted deposit D in the **same scope** form a candidate pair when all of these hold:
1. they are in **different registered accounts**;
2. they have the **same currency**, and W's Withdrawal (HST) **exactly equals** D's Deposit (HST), with no tolerance;
3. their dates are **at most 3 calendar days apart**, in either order;
4. **neither is in a confirmed transfer**, and the user has not marked **this pair** "Not a transfer".

Descriptions, categories and tax are never used to match. A matching amount and date are evidence, not proof, so a candidate counts as a transfer only after the user confirms it.

**Decisions** (`transfer_links`):
- **Confirmed** and **dismissed** are recorded per pair. **Undo** marks the decision `withdrawn`, which is final; the pair can then be suggested and decided again.
- Decisions are never deleted. Each decision and each undo writes an audit event (`transfer_confirmed`, `transfer_dismissed`, `transfer_withdrawn`) with IDs and the amount only.
- A transaction can be in at most one confirmed transfer, and a pair can have at most one active decision. The database enforces both with partial unique indexes.
- Confirming or dismissing re-checks the rule inside a `BEGIN IMMEDIATE` transaction, so only a current candidate can be decided (otherwise 409 with the reason). A retry can't create a second link.

**Category summary (amended Sprint 6 definition):**
- Transactions in confirmed transfers are excluded from the category rows and reported per currency in `transfers`, with the same figures as the other rows.
- `totals` still cover every posted transaction exactly once, so the summary still reconciles with the register.
- A date range can include only one leg of a transfer. That leg is still shown as a transfer, so the transfers row's net is then not zero.
- `transfer_candidate_count` counts unreviewed suggestions across all dates.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope}/transfers` | `{window_days, candidates[{out, in, amount_minor, currency, days_apart, ambiguous}], confirmed[], dismissed[]}`. Each leg is `{transaction_id, date, account_id, account_name, description}` |
| `POST /scopes/{scope}/transfers` `{out_transaction_id, in_transaction_id}` | Confirm a current candidate → 201 |
| `POST /scopes/{scope}/transfers/dismissals` (same body) | Mark a current candidate "Not a transfer" → 201 |
| `POST /scopes/{scope}/transfers/{id}/undo` | Withdraw a confirmed or dismissed decision → 200. Already undone → 409 |

**Errors:**
- An unknown scope, an unknown transaction, or a transaction or link from another scope returns `404 {"detail": "Transfer resource not found"}`.
- A pair that isn't a current candidate returns 409 "These transactions are not a transfer candidate: …", with the reason: not a withdrawal or not a deposit, same account, currencies differ, amounts differ, already in a confirmed transfer, marked as not a transfer, or dates too far apart.
- Extra fields, or the same transaction given twice, return 422.

`GET …/reports/category-summary` gains `transfer_candidate_count` and, per currency, `transfers` (null when there are none).

## Schema: migration 9 (additive, no table rebuild)

**`transfer_links`** (`id`, `scope_id`, `out_transaction_id`, `in_transaction_id`, `status` confirmed/dismissed/withdrawn, timestamps):
- **CHECK:** the two legs differ.
- **Partial unique indexes:**
  - one confirmed link per withdrawal;
  - one confirmed link per deposit;
  - one active (confirmed or dismissed) decision per pair.
- **Triggers:**
  - both legs must be transactions of the link's scope;
  - a link must start as confirmed or dismissed;
  - scope and legs are immutable;
  - status can only change from confirmed or dismissed to withdrawn;
  - no deletes.

Existing data gets no links, so no transfer is assumed for history. The standard verified pre-migration backup and fail-closed rollback apply. The post-migration check is a foreign-key check of `transfer_links`. `SCHEMA_VERSION = 9`.

## Verification

| Check | Result |
| --- | --- |
| Backend (`pytest`, `.venv`) | **386 passed** (362 + 4 migration-9 + 19 transfer + 1 report), 1 warning (unchanged Starlette `httpx` deprecation) |
| Frontend (`npm run test:frontend`) | **61 passed** (56 + 4 transfers + 1 report) |
| `npm run build` (`tsc -b`) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed (no Rust changes) |

**Updated tests:**
- `test_migration_8.py` now derives the latest schema version instead of pinning 8.
- The Sprint 6 empty-report test includes `transfer_candidate_count`.

**New tests cover:**
- each part of the rule, including near misses: same account, one cent off, 4 days apart, another currency, two withdrawals, and exactly 3 days across a month end;
- descriptions being ignored;
- ambiguity;
- confirming without changing the ledger, with an audit event;
- only current candidates being decidable (409 reasons);
- one transfer per transaction, with retries never duplicating;
- scope isolation and generic 404s;
- dismissing a pair without blocking its legs from other pairs;
- the undo history;
- malformed requests;
- a transfer posted through the full import → review → post workflow;
- the summary's transfer row, the totals, and the one-leg date range;
- the migration: fresh database, data preserved, byte-identical rollback on failure, and every database guard;
- frontend: request shapes, display text, status text, the candidate notice and stale-response protection.

**Mutation checks:** widening the window to 4 days fails 5 tests; dropping the different-account condition fails 5 tests.

**Development UI acceptance (isolated):**
- **Setup:**
  - `tauri dev` with a separate identifier (`local.accounting.intelligence.s7acceptance`);
  - `ACCOUNTING_DB_PATH` / `BACKUP_DIR` / `EVIDENCE_DIR` set to a new disposable `%LOCALAPPDATA%\Accounting Intelligence Acceptance\sprint7-dev`;
  - the development backend rebuilt from this branch.
- **Data:**
  - **Personal:** 7 synthetic transactions in 3 accounts:
    - a 500.00 chequing → savings transfer;
    - a 250.00 card payment that matches both the card's "payment received" and a 250.00 savings refund (ambiguous);
    - a 500.00 rent payment 18 days after the transfer, which is not suggested;
    - a 113.00 HST 13% purchase.
  - **Business:** a 500.00 sweep of its own.
  - **Posting:** imported and posted through the app's API in-process against the disposable database. No folder picker was used, and the import, review and posting UI was accepted in Sprint 5.
- **In the visible app (Personal):**

  | Step | Suggestions | Category summary |
  | --- | --- | --- |
  | Start | 3 (two flagged ambiguous) | 7 transactions; out 1,363.00, in 1,000.00, net −363.00; "3 possible transfers await review" |
  | Confirm the chequing → savings pair | 2 | — |
  | "Not a transfer" on card payment → refund | 1 (the other card pair, no longer ambiguous) | — |
  | Confirm the card payment | none | Uncategorized 2 (−250.00); **Confirmed transfers 4 (750.00 out, 750.00 in, net 0.00)**; Total unchanged at 7 / 1,363.00 / 1,000.00 / −363.00; known HST −13.00 unchanged |
  | Undo, then confirm again | 1, then none | Transfers row 2, then 4 |

- **Business:** showed only its own suggestion throughout.
- **After a normal restart:**
  - every decision and the summary persisted;
  - undoing both card-payment decisions brought back two suggestions, each showing the ambiguous flag, and redoing them restored the final state;
  - the 12-column register in both scopes was unchanged.
- **Integrity:** ok, with 0 FK violations in the dev database. Transaction sums were unchanged by every decision. The link history and audit events matched the actions taken.
- **Protected data:** the fingerprint (live app data, backups, installed app, MSIs, `Example`, OneDrive) was identical before and after, and the live database was not written.

## Limitations

- **Coverage:**
  - Only transfers between two **registered accounts in the same scope** are detected. A transfer to an unregistered account, or between Personal and Business, looks like ordinary cash flow, so the category rows remain cash-flow totals, not income or expense.
  - Exact amounts only: transfers with fees, currency conversion, or one deposit covering several withdrawals are not matched.
  - The window is fixed at 3 days.
- **Not built:**
  - The register does not mark transfers (its 12 columns are fixed). There is no transfer filter or search.
  - There is no bulk confirmation; each pair is decided individually.
- **Performance:** candidates are computed with a scope-wide self-join on every read, which is fine for personal-scale ledgers but not tuned for very large ones.
- **Carried over from Sprint 6:** "HST (known)" is not an HST return; amounts above 2^53 cents are exact in the API but not in the browser display.
- **Development backend:** `build\backend\accounting-backend.exe` is now the Sprint 7 development backend. The 0.2.0 copy is in `%LOCALAPPDATA%\Accounting Intelligence Release Archive\0.2.0-build-outputs`.
- **Not yet tested in the installed app:** this needs a release build, which was not authorized.
