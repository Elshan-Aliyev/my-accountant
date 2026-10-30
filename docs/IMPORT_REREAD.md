# Account-activity statements, reading an import again, and excluding non-transactions

**Branch:** `category-exceptions`. No schema change. Not released or installed.

## Account-activity statement layout

Some banks print one **Activity** table per page: `DATE | POSTED DATE | DESCRIPTION | AMOUNT (CAD) | BALANCE (CAD)`. The table follows a summary giving the period (`Nov 1 – Nov 30, 2025`) and the opening and closing balances (`Nov 1 BALANCE`, `Nov 30 BALANCE`). Money out is printed with an en dash stuck to the dollar sign (`–$45.50`).

The generic line reader saw two amounts on each line (the amount and the running balance) and flagged every row `multiple_amounts_without_headers`, with no amount. `pdf_statements._parse_account_activity` now reads this layout from positioned text:

- **Rows:** every row starts with an ISO transaction date. The posted date is kept in `record_json.posted_date`, and the running balance in `balance_after_minor`.
- **Direction:** a negative amount (`-`, en dash `–` or minus sign `−`) is money out; a positive one is money in. `amount_minor` now accepts these signs.
- **Currency:** it comes from the column headings' `(CAD)`, so rows carry `CAD` and no `missing_currency`.
- **Wrapped descriptions:** a dateless line in the Description column joins the row above, as measured on real statements: such a line sits 10.5 pt below its row, and rows are 25.5 pt apart.
- **Not rows:** page footers (`Page N of M …`), the notes after the table and the summary are never rows.
- **Period check:** it uses the posted date, because a purchase made on the last day of one month can be posted in the next.
- **Reconciliation:**
  - `rows_complete`: every row has an amount and a balance;
  - `opening_to_closing`: the opening balance plus every row equals the closing balance;
  - `running_balances`: each row's balance equals the previous balance plus its amount.
  - A failed check flags every row `statement_totals_unreconciled`.

On the 12 real statements in this format (checked locally, by counts only), all 11 statements with activity reconciled on every check, giving 745 rows. The statement without activity gives 2 "not a transaction" rows.

## Reading an import again

`POST /scopes/{scope}/imports/{batch}/reread`. In the app: **Read this import again** in the import panel.

- **When it's allowed:** only when nothing has been posted from the import (409 otherwise). While it runs, the import shows as processing.
- **Which files:** every file with staged rows (`review` or `parsed`). Duplicate, rejected and failed files are left alone.
- **Where it reads from:** the kept evidence copy first, then the original file, both checked against the fingerprint (hash) recorded at import. If neither matches, it refuses, so a changed file is never read silently.
- **What it replaces:** a file's old rows and any review of them are replaced by the new rows in one transaction per file. Changes the user made to those rows are cleared, and the confirmation says so.
- **Audit:**
  - one `import_file_reread` event per file: the source (evidence or original), the previous and new row counts, the outcome and the reason codes;
  - one `import_batch_reread` event for the import.
- **Response:** `{batch, files_reread, rows_before, rows_after}`.

## Excluding every row that is not a transaction

`POST /scopes/{scope}/imports/{batch}/exclude-non-transactions`. In the app: **Exclude all N rows that are not transactions**, next to Post to ledger. The button appears only when there are such rows.

- **Which rows:** pending rows whose parser reasons mark them as not a transaction (an unread page, a file without transaction rows, unrecognised columns). Real transactions are never touched. A posted or processing import is refused.
- **Audit:** each row gets the same `staged_row_reviewed` event as a one-row exclusion, with `bulk: "not_a_transaction"`.
- **Readiness:** the readiness result now includes `not_a_transaction_count`.

## Tests

- `backend/tests/test_pdf_statements.py`: the synthetic `activity_statement` in `pdf_builder.py`, mismatches, the period and the minus signs.
- `backend/tests/test_reread_import.py`
- `tests/frontend/batchPanel.test.ts`
- **A dry run on a private copy of the test database,** deleted afterwards:
  - re-reading the 737-row import gave 745 rows, 743 ready;
  - the one-step exclude removed the 2 non-transactions;
  - the import was then ready to post.
