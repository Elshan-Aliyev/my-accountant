# Charts & trends

A section of the workspace (sidebar: **Charts & trends**) that compares one calendar year with the year before.

## What is compared

- **Same span of dates.** While a year is still running (its latest posted transaction, in that currency, is in that
  year), both years are cut at that day: Jan 1 – Nov 21, 2026 against Jan 1 – Nov 21, 2025. A partial year is never set
  against a full one. A Feb 29 cut-off becomes Feb 28 in a year without one.
- **One currency at a time.** The default is the currency with the most transactions; others can be chosen.
- **Left out:** transfers you have confirmed (money between your own accounts), removed duplicates, and transactions
  without an amount or a valid date.
- Amounts are the gross amounts as posted (including any HST), in exact cents.

## What is shown

- Three tiles, each against last year's same span: money out, money in and net cash flow. Green means good news
  (spending less, receiving more); orange means the opposite.
- **By month:** last year (orange) and this year (blue) side by side, money out or money in. Hover a month, or move to
  it with Tab, for the exact amounts and the change. **Show the numbers** lists every month as a table.
- **Money out by category:** the eight biggest spending categories, with the rest folded into one row, this year above
  last year, with the exact amounts and the change.
- A note when part of this year's money out is still uncategorized.

The charts reload whenever the ledger changes (posting, edits, removals, transfers).

API: `GET /scopes/{scope_id}/reports/year-comparison?year=YYYY&currency=CAD` (both optional; read-only).
