# Duplicate check

**Find duplicates** in the transaction register lists groups of posted transactions that look like the same
transaction posted twice, for example when overlapping statements were imported.

## What counts as a duplicate

Transactions match only with the same currency, the same direction (money in or out) and the same amount, and
never when both lines come from the same statement file (equal lines of one statement are real, repeated
purchases).

- **Likely**: the same description or merchant (store numbers and reference codes ignored), dates at most 3 days apart.
- **Possible**: a different description on the same day in the same account. Possible groups show how alike the
  descriptions are, and the most alike are listed first.

## Removing copies

In each group one transaction is marked **Keep**: the one in a confirmed transfer, else the one you worked on most
(your own category, edited, flagged, any category), else the one posted first. In likely groups the other copies
start ticked; possible groups start with nothing ticked (**Tick extra copies** ticks them in one click).
**Remove N ticked** removes every ticked copy at once, after one confirmation. A group can never lose every copy,
and a transaction in a confirmed transfer is never removed.

Removing does not delete. A removed copy leaves the register, totals, reports, exports and transfer suggestions,
but keeps its values and source, so importing the same statement again still recognises it. **Show removed** in
the register filters lists removed copies with a **Restore** button.

## Not duplicates

**Not duplicates** on a group, or **Not duplicates: all groups with nothing ticked** for every untouched group at
once, records that those transactions are not duplicates, so they are not suggested together again. A new copy
posted later is still found.
