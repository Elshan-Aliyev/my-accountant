# AI check (local)

Settings → Categories and rules → **AI check · local**. A language model running in Ollama on this computer suggests
what the definitive [rule check](RULE_CHECK.md) cannot: new rules for uncategorized merchants, and rules that name
one business but have different categories.

## Privacy

The model is only reached at `http://127.0.0.1:11434` (fixed in code). It is sent category names, rule merchant
names with their categories, and the merchant names of uncategorized posted transactions: never amounts, dates,
accounts or full statement lines.

## A run

- **Run AI check** starts a run in the background, with progress. Keep using the app; closing it stops the run
  (it is shown as stopped next time).
- A run asks about the 60 most frequent uncategorized merchants not asked before; the next run takes the next ones.
  Each request carries at most 30 related rules, because a laptop processor reads long prompts slowly.
- Measured on the author's laptop (i7-1250U, no graphics card, Llama 3.1 8B): about 28 minutes per run, 2–5
  minutes per step. Llama 3.2 3B is faster but was wrong on a simple test; 3.1 8B is recommended when installed.

## Suggestions

Every answer is checked by code before it is shown: only real uncategorized merchants with no rule, real active
categories and real active rules are kept, and never a suggestion rejected before. Suggestions start ticked;
**Apply N ticked** applies them together; **Not this** or **Reject the unticked** rejects them for good. A new run
replaces suggestions not yet decided.

## Learning (3 accepts)

An accepted suggestion records what it taught:
- an **alias** when the merchant differs from the rule it resembles by one word ("amzn ≈ amazon");
- otherwise its **leading words** with the category ("tim hortons … → Coffee").

When the same pattern has been accepted 3 times it is promoted: the definitive rule check then finds such
merchants itself, without the AI (finding "New rule from a learned pattern"). The panel lists every pattern with how
many times it was accepted.

## Branches of one business become one rule

The model answers merchant by merchant. Code then looks at all of a run's answers together: when two or more
merchants that start with the same distinctive word (or two words, when the first is short) got the same category,
they become one suggestion for a rule on those words, for example `megamart thornhill` and `megamart kingston` →
`megamart → Groceries`. Rules match on leading words, so that one rule covers every branch, now and later. The card
lists every merchant the rule would cover, marking any the AI was unsure about or has not checked yet.

They stay separate cards when an answer or an existing rule starting with those words has another category, when a
rule on those words already exists, or when the user rejected that merged rule before.

A phone wallet tag ("(Apple Pay)", "(Google Pay)", "(Samsung Pay)") is not part of a merchant name, so
`MEGAMART THORNHILL ON (Apple Pay)` and `MEGAMART THORNHILL ON` are one merchant. A rule saved with the tag still matches.

Merchants whose cards were neither applied nor rejected are asked again on the next run, which replaces those cards.

## What counts as one business

The model is never shown bank wording as a merchant: "VISA DEBIT REFUND MEGAMART" is the merchant "megamart", and
rules made only of bank wording are left out of the prompts. Code then checks the model's "same business" answers:
the names must start with the same business name, written alike once symbols and vowels are set aside ("wal*mart" =
"walmart", "amzn" = "amazon"). Sharing a town or another later word is not enough; such answers are dropped, and a
"like" that fails this test is ignored.
