# Starter categories and merchant vendor rules

**Branch:** `category-rules` (from `settings-page` at `ef92817`). This change has no schema change and no migration. Not released or installed.

## Starter categories

`POST /scopes/{scope}/categories/starter` adds 22 expense categories (`categories.STARTER_CATEGORIES`) to one scope, from **Settings → Categories and rules → Add starter categories**:

> Groceries, Restaurants & Coffee, Transportation, Fuel, Vehicle Maintenance, Housing & Rent, Utilities, Phone & Internet, Insurance, Healthcare & Pharmacy, Personal Care, Household & Home, Clothing & Shopping, Office Supplies, Software & Subscriptions, Professional Services, Bank Fees & Interest, Travel & Accommodation, Entertainment & Recreation, Education, Taxes & Government Fees, Donations.

**Rules for adding them:**
- Only names that the scope does not already use are created, compared case-insensitively and including inactive categories.
- Existing categories are never renamed or reactivated.
- Repeating the action creates nothing and writes nothing.
- The other scope is untouched.
- The action writes one `category_created` event per new category and one `starter_categories_added` event with the counts.

**What is left out:**
- Income, refunds and transfers are not expense categories. Transfers stay transfer links.
- "Uncategorized" remains the absence of a category.
- No name implies tax treatment, and no tax category is created.

## Merchant vendor rules

**Merchant key** (`categories.merchant_key`): the normalized description (whitespace collapsed, case folded) with three things removed:
- a leading card-terminal prefix (`pos`, `pos purchase`, `debit purchase`, `visa debit purchase`);
- everything from the first store, phone or reference number onward (`#2231`, `98132`, `C02331`, `*2K4LM8RT1`, `******4421`);
- a trailing province code, when at least two words remain.

Words of the name are never removed: `PURCHASE INTEREST` stays as it is. If nothing name-like is left (fewer than 3 letters), the exact key is kept.

| Statement text | Merchant key |
|---|---|
| `TIM HORTONS #2231 TORONTO ON` | `tim hortons` |
| `SHELL C02331 OAKVILLE ON` | `shell` |
| `AMAZON.CA*2K4LM8RT1 AMAZON.CA` | `amazon.ca` |
| `407 ETR BILL PAYMENT` | `407 etr bill payment` |

**Learning:**
- "Remember for this merchant" is on by default in row review.
- A rule is saved only when that save newly chooses a category (`rememberWanted`). Clearing a category, or saving other fields, never creates a rule. A rule you stopped is not re-created by later edits.
- New rules store the merchant key.

**Matching** (`categories.rule_for`):
1. the exact normalized description, so rules saved before this change behave as before;
2. then the merchant key;
3. then the longest leading words of the merchant key. A rule `tabriz` covers `tabriz catering`, but never `tabrizi`: whole words only. A rule that is only a bank code (`c-idp`) is never matched this way.

As a result, an older rule whose text has no store number now also matches the same merchant's other branches. A row's own category always wins. The row payload's `category.rule_match` names the key that matched.

**Managing rules** (Settings → Categories and rules):
- each rule shows what it matches ("Descriptions starting with …" or "Exactly …") and how many unposted, included rows currently take their category from it;
- **Add rule:** type a merchant name and choose a category. `POST /scopes/{scope}/vendor-rules` with `{"match_text", "category_id"}`. The text is reduced to a merchant key (`categories.typed_key`): the bank's card code and store numbers are dropped, and at least 3 letters must remain (422 otherwise). A second active rule with the same key is refused (409).
- **Edit name:** `PATCH /scopes/{scope}/vendor-rules/{id}` with `{"match_text"}`, optionally with `category_id`. A rule's key never changes in place (a database trigger forbids it). New text stops the old rule (`vendor_rule_deactivated`) and saves a new one, which is returned with its new ID, in one transaction. Unchanged text changes nothing.
- the category can be changed: the same `PATCH` with `{"category_id"}`, active categories of the same scope only;
- "Stop applying" works as before.

Audit events for typed rules hold IDs and categories only, never the typed text.

Changing a rule affects only unposted rows. Posted transactions are never changed.

## Tests

- `backend/tests/test_category_library.py` covers:
  - merchant keys;
  - learning only when asked;
  - exact before merchant before nothing, with the user's choice winning;
  - match counts;
  - changing a rule's category (refused for inactive or foreign categories);
  - posted transactions unchanged;
  - starter categories: idempotent, scope isolation, the user's own categories preserved, no tax meaning.
- `test_categorization.py` exact payloads now include `rule_match`.
- Frontend: `ruleSummary` and `rememberWanted`.

**Results:** backend 493 passed, frontend 75 passed, `npm run build` clean.

## Exceptions: one row, rule unchanged

(Branch `category-exceptions`.)

A category chosen on a row always applies to that row only. It changes a rule only when "Remember" is ticked.

**Remember default:**
- **Ticked** for a row that nothing has categorized yet, so the app learns the merchant.
- **Unticked** for a row that a vendor rule or the built-in list already categorized, or that is already an exception. A different choice is then a one-off. The checkbox reads "Also change the rule for this merchant" and is ticked only when the user wants that.

**How an exception is reported:**
- The row's category carries `overrides`: the name, source (`rule` or `builtin`) and key of what it replaces. It is null when the choice agrees with the rule or list, or when nothing would apply.
- The interface labels the row "… (exception)" and explains: "Exception for this row only: the built-in list ("esso") gives Fuel, and still does for other rows."

**Counts and clearing:**
- Exceptions are not counted in a rule's or list entry's unposted-row count.
- Clearing the row's choice returns it to the rule or list.

Tests: `test_merchant_list.py` (exceptions to the list and to a vendor rule; agreeing choices are not exceptions) and `categories.test.ts` (`rememberDefault`, `exceptionText`, the label). Backend 524 passed, frontend 80 passed.

## Bank transaction-type prefixes

Some banks start every card purchase with a transaction-type code and a terminal or card number, for example `C-IDP PURCHASE-6181 <merchant>`. The merchant key used to stop at that number, which left only `c-idp`. A rule saved with that key would have matched every debit purchase, whatever the merchant.

`merchant_key` now removes a leading bank prefix first, together with any number attached to it:
- **Codes on their own:** `C-IDP`, `IDP`, `OPOS`, `POS`, each optionally followed by `PURCHASE`, or by one word joined to a dash-number (e.g. `C-IDP <WORD>-1234`).
- **Words only with PURCHASE:** `INTERAC PURCHASE`, `VISA DEBIT PURCHASE`, `DEBIT PURCHASE`. These words are not stripped on their own, so `INTERAC E-TRANSFER FEE` keeps its name.
- **Example:** `C-IDP PURCHASE-6181 TIM HORTONS #2231` now gives `tim hortons`.
- **No merchant after the prefix:** the exact description is kept as the key.

The built-in merchant list uses the same key, so it now also recognises these lines.

**Rules saved before this change** whose key is only a prefix (`is_prefix_only`) no longer match anything:
- the rules list returns them with `prefix_only: true`;
- Settings shows them highlighted with a warning to stop them and save the category again on a row of that merchant.

They are not deactivated automatically.

Tests: `backend/tests/test_category_library.py` (prefix keys, prefix-only rules and an imported C-IDP statement) and `tests/frontend/categories.test.ts`.

## Rules a shorter rule already covers

Because rules match leading words, a rule such as `aliexpress toronto` is not needed when `aliexpress` exists with the same category. Rules learned before leading-word matching can be like this.

- **Learning** (`categories.remember_rule`, used by row review and by posted-transaction saves): no new rule is saved when a shorter active rule already gives the same category. A shorter rule with a *different* category does not block it: the longer rule is then a real exception and is saved.
- **Settings:** each such rule reads "Not needed: “aliexpress” already gives … to these descriptions." and is dimmed. The button "Stop N rules a shorter rule already covers" (`POST /scopes/{scope}/vendor-rules/stop-covered`, returns `{"stopped": n}`) stops them all at once. No row changes category, since each falls to a shorter rule with the same category. Each stop is audited as `vendor_rule_deactivated`.
