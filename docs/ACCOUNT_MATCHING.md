# Account numbers and the default currency

**Branch:** `account-matching` (from `import-fixes` at `252049a`). Not released or installed: the installed build stays 0.2.0.

The real-document review left the Mastercard rows blocked on two things: no account, and no currency. The statement prints its account number (masked, e.g. `5446 12XX XXXX 0897`) but never a currency. This change lets the user:
- enter an account's number once, so every staged row printed with that number belongs to that account;
- choose a default currency for rows where nothing else states one.

## Account numbers (schema 10)

**Storage:** migration 10 adds two columns to `bank_accounts`:
- `account_number`: the number as the user entered it, with whitespace collapsed;
- `account_number_key`: the same number with spaces and dashes removed, in upper case.

The key is unique within a scope (a partial unique index), and triggers keep the two columns set together. The migration is additive and starts both columns empty. The legacy `account_identifier` is not copied, so no existing account is matched until the user enters its number. A verified pre-migration backup is taken as for every upgrade.

**Rules (server and form):**
- 4 to 40 characters: ASCII letters, digits, spaces, dashes and `*`;
- at least 4 digits, so a fully masked `XXXX XXXX` is refused;
- optional on create;
- on `PATCH`, `null` clears it.

A second account in the same scope with the same key is refused (409). The same number may exist in the other scope.

**Matching (`staging._ROWS`):**
- A row's account is the user's own choice. Failing that, it is the account in the batch's scope whose key equals the key of the row's printed `account_identifier`. This covers the CSV account column and the chequing and card statement headers.
- A match is computed when the row is read. Nothing is written to `import_record_reviews`, so changing or clearing an account's number changes the match.
- Saving another field of a matched row does not turn the match into an assignment.
- Choosing another account overrides the match.
- An inactive matched account blocks the row (`account_inactive`), as an assigned one would.
- The row payload's `review.account_source` is `user`, `statement` or null.

**Audit:** account events list `account_number` in `changed_fields` but never hold the number, as with names.

## Default currency (`GET`/`PATCH /settings`)

`application_settings.default_currency` is application-wide: one value for both scopes. It starts unset. Setting or clearing it writes a `setting_changed` audit event.

**A row's effective currency, first that applies:**
1. the user's correction (`review`);
2. the currency stated in the file (`file`);
3. the account's currency, when the row has an account in its scope (`account`);
4. the default currency (`default`).

Otherwise the row has no currency and `currency_missing` blocks it. The row payload's `currency_source` says which rule applied.

**What still needs the user:**
- **A row whose file showed several currencies** (`multiple_currency_amounts`) gets no fallback and still needs `currency_needs_review` resolved.
- **A row with no stated currency** (`missing_currency`) no longer raises `currency_needs_review`. `currency_missing` already blocks it until a fallback or a correction supplies a currency.

**Overlap checks:** the importer only fingerprints rows that state a currency. Rows whose currency comes from a fallback are therefore treated like corrected rows by the effective-overlap check, and candidate rows use the same account and currency rules. As a result, two statements without a stated currency that overlap are still flagged.

**Posting** writes the effective account and currency, and the `transaction_posted` audit event records `account_source` and `currency_source`. A later change to the default currency or an account number never changes posted transactions.

## Interface

**Accounts section:**
- a **Default currency** dropdown ("None (always ask)" or a currency);
- an optional **Account number on statements** field when registering or editing an account;
- the number shown in the account list.

**Row review:**
- The account dropdown's empty option reads "Matched by number: …" for a matched row.
- The currency option says whether the currency came from the file, the account or the default, with an explanatory line.
- When a row's printed number matches no registered account, an **Account printed on this statement** box offers two options:
  - register a new account with that number (name, type, currency);
  - or add the number to an existing account that has none.
  
  Either way, every row printed with that number is matched at once.

## Tests

- `backend/tests/test_account_matching.py`: storage, matching, uniqueness and scope isolation, validation, audit, the currency order, posting, overlaps and migration 10.
- `test_pdf_statements.py`: a synthetic card statement matched to its card.
- `tests/frontend/accounts.test.ts` and `staging.test.ts`: number rules and matching, and form behaviour for matched rows.
- Updated for the intended changes:
  - `test_staged_review.py`: a row with an unknown file currency now takes its assigned account's currency;
  - migration 5 and 9 tests: compare only the columns that existed before;
  - `test_scope_api.py`: `/settings` is application-wide.

**Results:** backend 465 passed, frontend 71 passed, `npm run build` clean.

**Real-document check (local only, counts only):**
- **Method:**
  - copy the `sprint9-import-fixes` database to the scratchpad with SQLite's backup API;
  - upgrade the copy to schema 10;
  - register a CAD credit card with the number above;
  - run `validate_batch`.
- **Result:**
  - 46 Mastercard rows carry that number, and all 46 matched and became ready;
  - the batch went from 113 to 159 of 160 rows ready;
  - the remaining row is the unread page-2 placeholder (`not_a_transaction`), which still needs the user's examination and exclusion.
- **Isolation:** the acceptance database's SHA-256 was the same before and after.
