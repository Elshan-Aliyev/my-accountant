# Sprint 5 — Tax categories and HST foundation

**Branch:** `sprint-5` (from the accepted Sprint 4 baseline `918bb02`). Status: implemented and accepted in an isolated development build; awaiting review. **Not released or installed:** the installed build stays 0.2.0.

## Why this scope

The Sprint 3 plan orders the work as categorization (Sprint 4), then HST and reports. The README's "Accounting value conventions" already define the HST model this sprint implements: the treatment values, the gross pair and the net (before-HST) pair, signed cash flow, rational rates, one rounding per transaction, half away from zero, and `undetermined` as the default.

## User workflow

1. In **Tax categories**, add the scope's tax categories:
   - **HST included**, with a rate you enter (for example 13 = 13.00%);
   - **Zero-rated**;
   - **Exempt**.

   The rate is stored as basis points (1300) and never assumed. A category's treatment and rate are fixed once created (a different rate is a new category). Names can be changed. Categories are deactivated, never deleted.
2. While reviewing a staged row, choose its **Tax**. The panel shows how the values are calculated, for example: "HST included at 13.00%: 113.00 × 13.00 / 113.00 = 13.00 HST; 100.00 before HST."
   - Leaving **Undetermined** calculates nothing: "Tax treatment not determined; HST is not calculated."
3. Each staged row shows its tax choice ("HST 13%", "Tax undetermined"). The choice is stored in the review layer; staged values are never changed.
4. **Post to ledger** writes the calculated columns; the register shows them in the unchanged 12-column order.

**What never sets tax:**
- Vendor rules and expense categories never set tax (an explicit, per-row choice is required).
- Completing the tax never posts anything.
- An inactive tax category on a row is a finding (`tax_category_inactive`) that blocks posting until the row's tax is changed or cleared. Leaving tax undetermined is allowed.

## Supported treatments and calculation

| Treatment | Gross pair (cols 6/7) | Before-HST pair (cols 8/9) | HST Amount $ (col 10) | HST (col 11) | Net Amount (col 12) |
| --- | --- | --- | --- | --- | --- |
| HST included at *r* | the statement amount on its side, 0 on the other | gross − HST | HST, signed | `included` | before-HST, signed |
| Zero-rated / Exempt | as above | = gross | 0 (a known zero) | `zero_rated` / `exempt` | gross, signed |
| Undetermined (no choice) | as above | NULL (shown "—") | NULL | `undetermined` | NULL |

- **Formula:** HST = gross × *r* / (10000 + *r*), with *r* in basis points. It uses integers only (no floating point), with **one rounding per transaction to the nearest cent, exact half cents away from zero**. Before-HST = gross − HST, so the pairs always reconcile to the cent.
- **Signs:** cash flow, money out negative. A refund (money in) reverses the HST and net signs.
- **Rate bounds:** 0.01%–50.00%.
- **Contradictory inputs are refused:** a rate on zero-rated or exempt, HST included without a rate, an unsupported treatment, or a non-positive amount.
- **Missing inputs:** with no amount or direction, nothing is calculated; it is never shown as zero.
- **Provenance:** each posted transaction stores the tax category name (column 5), `tax_category_id`, and `tax_rate_bp` (the rate actually used). The `transaction_posted` audit event records `tax_category_id`, `hst_treatment`, `tax_rate_bp` and `tax_method` (`included_rate`, `no_tax` or none). Renaming or deactivating a tax category later never changes posted values.

**Not supported (left undetermined):**
- `additional` (tax stated separately): statement imports carry no separate tax amount.
- "No HST claimed": this is not a value of the documented `hst_treatment` model; adding it needs a rebuild of the `transactions` table, deferred.
- Input tax credits (recoverable tax), mixed-use allocation, split transactions, HST returns, multi-currency rules and provincial rate tables.

## Schema: migration 8 (additive, no table rebuild)

- **`tax_categories`** (`id`, `scope_id`, `name`, `name_key`, `treatment`, `rate_bp`, `is_active`, timestamps):
  - CHECKs: a supported treatment; `rate_bp` is an integer from 1 to 5000; a rate is present exactly when the treatment is `included`;
  - unique `(scope_id, name_key)`;
  - triggers: no delete, and scope, treatment and rate are immutable.
- **`import_record_reviews.tax_category_id` and `transactions.tax_category_id`:** same-scope triggers.
- **`transactions.tax_rate_bp`.**
- **Existing transactions:** they stay `undetermined` with no tax category, so nothing is classified retroactively.
- **Checks:** the post-migration check is a foreign-key check of the three touched tables. The standard verified pre-migration backup and fail-closed rollback apply.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope}/tax-categories` | List, active first; each item has a `label` (e.g. "HST included at 13.00%") |
| `POST /scopes/{scope}/tax-categories` `{name, treatment, rate_bp?}` | Create. Invalid combinations → 422; a case-insensitive duplicate → 409 |
| `PATCH /scopes/{scope}/tax-categories/{id}` `{name}` | Rename only (treatment or rate → 422) |
| `POST /scopes/{scope}/tax-categories/{id}/deactivate` | Deactivate (idempotent) |
| `PATCH …/imports/records/{id}/review` | Accepts `tax_category_id` (null = undetermined). Another scope's or an unknown one → 404; an inactive one → 409 |

Record payloads gain `tax {id, name, treatment, rate_bp, source, calculation, explanation}` and `review.tax_category_id`.

## Verification

| Check | Result |
| --- | --- |
| Backend (`pytest`, `.venv`) | **351 passed** (305 + 23 calculation + 5 migration-8 + 18 workflow), 1 warning (unchanged Starlette `httpx` deprecation) |
| Frontend | **51 passed** (46 + 5) |
| `npm run build` (`tsc -b`) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed (no Rust changes) |

- **Updated tests:** `test_migration_7.py` now derives the latest schema version.
- **Mutation check:** rounding exact halves down instead of away from zero fails 3 rounding tests.

**Development UI acceptance (isolated):**
- **Setup:** `tauri dev` with a separate identifier (`local.accounting.intelligence.s5acceptance`) and `ACCOUNTING_DB_PATH`/`BACKUP_DIR`/`EVIDENCE_DIR` set to a disposable `%LOCALAPPDATA%\Accounting Intelligence Acceptance\sprint5-dev`. Isolation was verified before use, with a fresh schema-8 database.
- **Fixture:** a synthetic 5-row fixture, selected by the user in the folder picker and confirmed in the import preview.
- **Tax categories:** created, renamed and deactivated in the UI; a bad rate ("13.001") was refused; the rate field is disabled for zero-rated; the inactive category was not offered.
- **Review:** the explanations and choices persisted after reopening the batch.
- **Posting:** 0 transactions before confirming, then 5 after.
- **Register:** shows exactly the values in the table above for HST 13% (113.00 → 13.00/100.00; a refund of 11.30 → +1.30/+10.00; 1.00 → 0.12/0.88), zero-rated (0.00), and undetermined ("—").
- **Lock:** posted rows' tax is locked.
- **Integrity:** integrity ok and 0 FK violations in the dev database.
- **Protected data:** the fingerprint (live app data, backups, installed app, MSIs, `Example`, OneDrive) was identical before and after.
- **Not tested:** restart persistence of the dev build was not separately repeated this sprint (it was covered for Sprint 4's data path).

## Limitations

- Supported: HST included at an explicit rate, zero-rated and exempt. Not yet: `additional`, "no HST claimed", input tax credits, mixed use, splits, HST returns.
- One tax choice per transaction; transactions already posted (including earlier acceptance data) cannot be re-taxed until a correction or void workflow exists.
- The rate is per tax category, so the user must create the right categories for the right provinces; no rates are bundled.
- Installed-app testing needs a release build, which is not authorized in this sprint.
- `build\backend\accounting-backend.exe` is now the Sprint 5 development backend. The 0.2.0 copy is in `%LOCALAPPDATA%\Accounting Intelligence Release Archive\0.2.0-build-outputs`.
- Carried over: uninstall retention and WebView2 bootstrap untested; narrow-window layout and excluded-row wording unchanged.
