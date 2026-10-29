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
2. then the merchant key.

As a result, an older rule whose text has no store number now also matches the same merchant's other branches. A row's own category always wins. The row payload's `category.rule_match` names the key that matched.

**Managing rules** (Settings → Categories and rules):
- each rule shows what it matches ("Any description from …" or "Exactly …") and how many unposted, included rows currently take their category from it;
- the category can be changed: `PATCH /scopes/{scope}/vendor-rules/{id}`, active categories of the same scope only;
- "Stop applying" works as before.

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
