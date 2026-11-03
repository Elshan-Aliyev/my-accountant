# Register editing

Four things can be done to a posted transaction from its row in the transaction register.

## Who set the category (colour)

The category cell has a coloured stripe: blue when you chose the category, orange when a vendor rule set it,
purple when the merchant list set it. Uncategorized rows have no stripe. Hovering the cell says which.

- When posting, the source is taken from the row's category: your own choice in review, else its rule, else the merchant list.
- A category you save in the register counts as yours. Rows filled in by "Apply to all other uncategorized
  transactions from these merchants" count as rule-set, because you did not pick them one by one.
- Transactions posted before this existed take their source from the history (migration 15): a later category
  change by you wins, else the source recorded when posted, else "you".

## B/P (business or personal)

A small pill per row. It starts as the ledger's own type (P in a personal ledger, B in a business one); a click
flips it and saves at once. It is a label only: the transaction stays in the same ledger, account and category.
The register can show "Business only" or "Personal only".

## Flag for review

⚑ flags a row for review and saves at once; click again to clear it. A note can be added from the edit panel
(✎). "Flagged only" shows just the flagged rows. Clearing a flag clears its note.

## Editing a transaction

✎ opens a panel to correct the date, description, amount and money in/out. Saving changes the transaction in
place; the first edit keeps the values as posted beside it, so the original is never lost, and an edited row is
marked ✎ next to its description (hover for the values as posted).

- Tax is recalculated from the transaction's own tax setting; undetermined tax stays undetermined.
- The amount or direction of a transaction in a confirmed transfer cannot change until the transfer is undone.
- The flag and B/P are not edits, so they do not mark a row edited.
- The history records which fields changed (and the flag and B/P changes), never the description or amounts.
