# Import fixes after the Sprint 9 real-document test

**Branch:** `import-fixes` (from `sprint-9` at `eac4942`). The implementation is commit `8901839`; this document is the next commit. Not released or installed: the installed build stays 0.2.0.

The Sprint 9 real-document acceptance test found two importer defects:
- a CSV left 42 of 104 dates "ambiguous" although the rest of the file established month/day/year;
- two statement PDFs produced placeholder rows instead of transactions.

Both are fixed without a schema change. All new tests use synthetic fixtures; no real document, value or account number is in the repository.

## CSV: file-level date order (`backend/accounting/imports.py`)

**Per row:** a numeric date `a/b/yyyy` (or `a-b-yy`) is:
- **ambiguous** when both readings are real dates (both parts ≤ 12);
- **read directly** when only one reading is a real date;
- **unrecognized** when neither is (for example `13/14/2025`, `0/5/2025` or `2/30/2025`; the first two were previously reported as ambiguous).

**Per file**, before the rows are staged:
- **Evidence** is a real date that only fits one order (first part > 12 → day/month/year; second part > 12 → month/day/year).
- **The order is applied to the file's ambiguous rows only when all of these hold:**
  - at least **2** dates agree (`MIN_DATE_ORDER_EVIDENCE`);
  - **no** date disagrees;
  - every numeric date uses the **same separator and year width**.
- **Conflicting evidence:** every numeric date in the file gets `conflicting_date_formats`, which blocks posting until reviewed. Ambiguous dates stay blank; an unambiguous date keeps its own single reading.
- **Too little evidence, or mixed formats:** the ambiguity stays (`ambiguous_date`).
- **Not evidence:** ISO (`2025-01-02`) and written (`Feb 3, 2025`) dates never count. Blank lines are skipped.
- **Scope:** the order is never carried to another file or a later import. An exact re-import of a file is a duplicate and is not re-parsed, so a reviewed row is never re-dated.

**Provenance:** each affected row keeps its original values (`source_values`) and adds `date_interpretation`: status, order, evidence counts and original text. The source-evidence panel shows it as a note, for example *"Date read as month/day/year: 62 unambiguous dates in this file establish that order (original text: …)."*

## PDF: two statement layouts (`backend/accounting/pdf_statements.py`)

PDF pages are read as **visual rows** from positioned characters:
- loose boxes group characters into rows, so mixed font sizes on one line stay together;
- tight boxes give horizontal positions;
- words split where the PDF has a space, or at a gap.

Two layouts are recognized by **structure**, not by institution:

| Layout | Recognized by | Rows | Direction | Excluded |
| --- | --- | --- | --- | --- |
| Deposit-account statement | header *Date · Description · Withdrawals ($) · Deposits ($) · Balance ($)* and a *From … to …* period | a row with a Withdrawals or Deposits amount completes a transaction; text rows without an amount are the start of the next description (wrapping); an undated row continues the previous date | the amount's column (right-aligned under its header label) | opening/closing balance, summary, legal text after the closing balance, page numbers, margin text |
| Credit-card statement | header *… Transaction description · Amount ($)* and a *For the period: … to …* line | a row starts `Mon DD Mon DD` (transaction date, posting date); a description may wrap onto later lines, or onto the line just below its amount; rows continue across pages | negative = credit to the card (payments, refunds), positive = charge; a sign that contradicts its section (e.g. a positive refund) is left for review | account summary, section totals, interest-rate and equal-payments tables, the notes column beside the table, *(continued on next page)* footers |

**Every statement is reconciled against its own printed figures:**
- **Deposit account:**
  - total withdrawals and total deposits;
  - opening + deposits − withdrawals = closing;
  - every printed running balance.
- **Credit card:**
  - each section (payments, returns, purchases, cash, fees, interest) against the summary, and the printed purchase totals;
  - previous balance − credits + charges = new balance;
  - every row has an amount.

If any check fails, or a total cannot be found, **every row** gets `statement_totals_unreconciled` and must be reviewed. A non-zero fee or interest charge with no rows, for example, is caught.

**Other rules:**
- **Year:** day/month dates take their year from the statement period. A date outside the period gets `date_outside_statement_period`.
- **Account:** the account or card number is recorded only as printed.
- **Currency:** never assumed. These statements print only "$", so every row keeps `missing_currency` for the user to confirm.
- **Image-only pages:** OCR is tried as before. Without it, the page stays an explicit `ocr_unavailable` row, and every statement row notes which pages were not read. Text pages without transactions (cover, legal, header-only pages) produce no rows.
- **Fallback:** a PDF that matches neither layout uses the previous generic line reader and its review flags, unchanged.
- **Provenance:** rows keep `extraction_method = pdf_text` (the database's allowed values are unchanged) and `page:N:line:M` locators. `record_json.statement` holds the layout, period, reconciliation results and unread pages; `statement_notes` holds the notes shown in the source-evidence panel.

**New review reasons:**
- `conflicting_date_formats` and `date_outside_statement_period` resolve like other date reasons (a reviewed date);
- `statement_totals_unreconciled` resolves like other amount reasons (a reviewed direction and amount).

## Verification

| Check | Result |
| --- | --- |
| Backend `pytest` | **435 passed** (414 + 10 CSV-date + 11 PDF), 1 warning (unchanged Starlette deprecation) |
| Frontend tests | 67 passed |
| `npm run build` (`tsc -b`) | OK |
| `compileall` | clean |
| `cargo test` | 2 passed |

**Mutation checks** (each makes tests fail):
- a 1-date evidence threshold;
- ignoring conflicting evidence;
- dropping the *(continued …)* footer guard.

**Real-document retest** (isolated `%LOCALAPPDATA%\Accounting Intelligence Acceptance\sprint9-import-fixes`; development build of `8901839`; counts only, no values exposed):

| Source | Staged | Result |
| --- | --- | --- |
| RBC debit CSV | 104 of 104 | 0 mismatches in date, amount/direction, currency, account and description against an independent reading. The 42 previously ambiguous dates were resolved as month/day/year from 62 unambiguous dates. No row flagged |
| Chequing PDF | 9 transactions (8 withdrawals, 1 deposit) | all dated; 9/9 descriptions verbatim from the page; all 4 statement checks pass; only `missing_currency` |
| Mastercard PDF | 46 transactions (45 purchases, 1 payment) + 1 row for image-only page 2 | all dated; 46/46 descriptions verbatim; all 9 statement checks pass; only `missing_currency`, plus page 2 `ocr_unavailable` |

**Other results:**
- **Duplicates:** the per-file copies, imported after the originals, were all reported as duplicates with 0 new rows.
- **Posting blocked:** readiness reports "Not ready: 160 rows need attention", and Post to ledger is disabled. Nothing was posted.
- **After a normal restart:** the state was identical and integrity ok, with 0 FK violations.
- **Protected data:** `Example`, the previous `sprint9-real-documents` environment, the Sprint 5 files and all protected data were unchanged.

## Limitations

- **OCR:** not installed. Image-only pages (Mastercard page 2) stay unread until OCR is added or the page is reviewed manually; nothing is sent to an external OCR service.
- **Currency:** never inferred for these PDFs, so it must be confirmed on each row. There is no bulk edit yet.
- **Layouts:** only these two PDF layouts are parsed. Other banks' statements fall back to the generic reader.
- **Unchanged XLS/XLSX:** the date inference applies to CSV files only; XLS and XLSX date cells are usually real dates.
