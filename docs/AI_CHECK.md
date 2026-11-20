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
