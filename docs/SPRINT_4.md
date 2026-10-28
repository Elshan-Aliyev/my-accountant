# Sprint 4 — Expense categories and exact vendor rules

**Branch:** `sprint-4` (from the accepted Sprint 3 baseline `bfeee23`, version 0.2.0). Status: implemented, awaiting review. **Not released or installed:** the accepted installed build stays 0.2.0 from Sprint 3.

## Why this scope

The Sprint 3 plan deferred **deterministic categorization** to Sprint 4, ahead of HST, reports and similarity search, all of which depend on it (plan §6–§10). Every posted transaction currently reads "Uncategorized" in register column 4, and the user has no way to record what a transaction was for.

## User workflow

1. In **Categories**, add the scope's expense categories (for example "Office supplies"). Categories can be renamed and deactivated, never deleted.
2. While reviewing a staged row, choose a **Category**. Optionally tick **Remember for this description**: a vendor rule then suggests the same category for every row whose effective description is *exactly* the same, after collapsing whitespace and ignoring case.
3. Each staged row shows its category: its own choice, "Name (vendor rule)", or "Uncategorized".
4. **Post to ledger** as before. Each transaction records its effective category, and register column 4 shows it.
5. In **Categories → Vendor rules**, "Stop applying" turns a rule off.

**Precedence:** the row's own choice wins, then an active exact rule whose category is active, then none.
- Rules only suggest. They never post, approve, or override a blocking finding, and they are not written into the row's review.
- Categories are optional: an uncategorized row still posts as "Uncategorized".
- A row whose chosen category was later deactivated gets the finding `category_inactive`, which blocks posting until the user picks another category or clears it.

**Tax:** categories do not set a tax category or an HST treatment. Tax category stays NULL and HST stays `undetermined` (HST is a later sprint).

## Schema: migration 7 (additive, no table rebuild)

- **`expense_categories`:** gains `name_key` (whitespace collapsed, case-folded), unique per scope (`expense_categories_name_key_uq`). Triggers: no delete, and the scope is immutable.
- **`import_record_reviews.category_id`:** references `expense_categories`. Insert/update triggers require the category's scope to equal the review's scope, and the existing posted-review freeze applies.
- **`vendor_rules`** (`id`, `scope_id`, `match_key`, `category_id`, `is_active`, timestamps):
  - `FOREIGN KEY(category_id, scope_id) REFERENCES expense_categories(id, scope_id)`;
  - at most one *active* rule per `(scope_id, match_key)`;
  - no deletes, and `scope_id`/`match_key` are immutable (to change a description, deactivate the rule and create a new one).
- **Checks:** the post-migration check is a foreign-key check of the three changed tables only. On a disposable 200k-row copy, migration 7 took 0.01 s; the whole first start (verified backup + migrations 3–7) took 10.3 s, against the 25 s startup deadline.
- **Safety:** the standard verified pre-migration backup and fail-closed rollback apply.

## API (scope-aware, run-token protected, no new auth)

| Method and path | Purpose |
| --- | --- |
| `GET /scopes/{scope}/categories` | List categories, active first |
| `POST /scopes/{scope}/categories` `{name}` | Create (1–80 characters); a case-insensitive duplicate → 409 |
| `PATCH /scopes/{scope}/categories/{id}` `{name}` | Rename |
| `POST /scopes/{scope}/categories/{id}/deactivate` | Deactivate (idempotent) |
| `GET /scopes/{scope}/vendor-rules` | List rules with the category name and status |
| `POST /scopes/{scope}/vendor-rules/{id}/deactivate` | Stop a rule (idempotent) |
| `PATCH /scopes/{scope}/imports/records/{id}/review` | Now also accepts `category_id` (null clears) and `remember_category` |

`remember_category` creates the rule, or repoints the existing one, in the same transaction as the review. It needs a category and a non-empty description; otherwise it returns 409.

Responses and errors:
- Another scope's category or rule, or an unknown one, gets a 404. An inactive category gets a 409.
- Record payloads gain `category {id, name, source: "user" | "rule" | null, rule_id}` and `review.category_id`.

**Audit events** (IDs and status only, no names or descriptions): `category_created`, `category_updated`, `category_deactivated`, `vendor_rule_saved`, `vendor_rule_deactivated`. `staged_row_reviewed` now includes `category_id`, and `transaction_posted` includes `category_id`, `category_source` and `rule_id`.

**Posting** copies the effective category into `transactions.category_id` in the same atomic transaction. Later rule or category changes never alter posted transactions; a renamed category shows its new name in the register.

## Tests

| Check | Result |
| --- | --- |
| Backend (`pytest`, `.venv`) | **305 passed** (283 + 5 migration-7 + 17 categorization), 1 warning (the unchanged Starlette `httpx` deprecation) |
| Frontend (`npm run test:frontend`) | **46 passed** (42 + 4) |
| `npm run build` (`tsc -b` + Vite) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed |

Updated tests: `test_migration_6.py` derives the latest schema version and compares the columns that existed before the upgrade; `staging.test.ts` fixtures include the new category fields.

Mutation checks (each reverted):
- letting a rule override the row's own choice fails 2 categorization tests;
- posting without the category fails 1.

## Limitations

- **Not rendered or installed:** the new UI has only been checked through the frontend helper tests and the type-checked build. It has not been rendered in the desktop app, because the dev shell would open the live app data. Installed-app acceptance needs a release build, which is not authorized in this sprint.
- **Exact matching only:** no partial or fuzzy matching (by design: precision first; see plan §10). One rule per description, and one category per transaction (no splits).
- **Posted transactions stay as posted:** a transaction posted uncategorized (including the three Sprint 3 acceptance transactions) cannot be categorized afterwards. Correcting posted records needs the planned void/correction workflow.
- **No tax:** categories carry no tax treatment, and HST is unchanged (undetermined).
- **Carried over from Increment 9:**
  - uninstall retention and WebView2 bootstrap are untested;
  - installed multi-page register navigation is untested;
  - the narrow-window layout and the excluded-row "See what still needs attention" wording are unchanged.
