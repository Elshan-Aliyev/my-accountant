# Rule check

Settings → Categories and rules runs the rule check whenever it opens and after every rule change. It lists
definitive findings about the scope's active vendor rules. Each shows its fix as **before → after**; every fix
starts ticked, and **Apply N ticked** applies the ticked ones together (all or none). Replaced rules are stopped,
never deleted, and the change is in the history. If the rules changed since the check, nothing is applied and the
check runs again.

| Finding | When | Fix |
|---|---|---|
| Does nothing extra | A shorter rule already gives the same category ("aliexpress toronto" under "aliexpress"). | Stop it. No row changes category. |
| Disagrees with your choices | Of your own category choices on posted transactions the rule matches, at least two and more than half are one other category. A single exception is never a finding. | Point the rule at that category. |
| Uses a deactivated category | The rule's category is deactivated, so the rule does nothing. | Stop it. |
| Clashes with the merchant list | One of your merchant-list entries has the rule's name and another category. The rule always wins. | Remove the list entry. |
| Can be combined | Two or more rules with one category start with the same words (at least 4 letters, not a common word like "the" or "payment"), no rule exists on those words, every rule under them has that category, and a rule on them would not change a category you chose. | One rule on the shared words replaces them. |

Rules with another finding are never part of a combine, so fixes never overlap. Applying fixes can make a new
finding possible (for example a further combine); the check shows it next time.

The To do list counts these findings as "rules to tidy". This is the definitive layer the planned AI rule check
builds on: an AI finding the user accepts three times becomes a definitive check here.

## Rules on bank wording (`bank_words`)

A rule whose words are only how the bank describes the payment ("visa debit refund", "c-idp purchase") names no
merchant. Refunds, returns and reversals are read like purchases: the merchant after the bank's words decides the
category, so a refund from a merchant gets that merchant's rule. Such a rule matches nothing; the fix stops it.
