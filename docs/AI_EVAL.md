# Evaluating merchant names and the AI check

The AI check asks a small local model (Ollama) to categorize merchants and to spot rules that name one business twice.
Code checks every answer before a person sees it (see [AI_CHECK.md](AI_CHECK.md)). This page is how both are measured.

```powershell
python tools/eval_ai_check.py                          # offline: scripted answers with planted mistakes (runs in CI)
python tools/eval_ai_check.py --model llama3.1:latest  # end to end with a local model
python tools/eval_ai_check.py --model llama3.2:3b --out results.json
```

## The set

[`tools/eval/ai_check_cases.json`](../tools/eval/ai_check_cases.json) is synthetic: made-up statement lines with public
business names, never real data.

- **Merchant names**: 28 statement lines with the merchant name a bookkeeper would write down.
- **Scenarios**: 5 small ledgers. Each has categories, existing rules, uncategorized transactions and the cards that would
  be right:
  - branches of one business;
  - refunds that start with bank wording;
  - well-known merchants;
  - unknown names that must be skipped;
  - two rules for one business with different categories, next to two businesses that only share a town.

Each scenario runs in a throwaway database through the real API, so what is measured is what the app does.

## Scoring

Every card the user would see is one of the following:

- **right**: the merchant and category are an acceptable answer;
- **wrong category**: a known merchant got a category a bookkeeper wouldn't use;
- **forbidden**: a card the code is meant to stop, such as bank wording, an invented merchant, a category that does
  not exist, or two businesses that only share a town;
- **judgment**: a confident guess about a name nobody could know. Only the model can avoid it, so it is reported but
  does not fail CI;
- **unexpected**: not covered by the set.

**Precision** is right cards ÷ all cards. **Recall** is the expected cards that appeared ÷ expected cards. CI fails when
any *forbidden* card gets through the scripted run.

## Results (2026-11-24, laptop CPU, temperature 0)

| | Precision | Recall | Forbidden | Judgment | Wrong category | Time |
|---|---|---|---|---|---|---|
| Scripted answers (17 given, mistakes planted) | 0.83 | 0.77 | 0 | 1 | 1 | 0.3 s |
| llama3.1 8B | 0.87 | 1.00 | 0 | 2 | 0 | 149–237 s |
| llama3.2 3B | 0.85 | 0.85 | 0 | 0 | 2 | 71–78 s |

Merchant names: 22 of 28 exact (79%).

### What the numbers changed

- **A real bug.** "toronto hydro" and "toronto pizza" were accepted as one business because they share the first word.
  The "same business" check now knows Canadian place names: when the shared first word is a place, one name has to
  contain the other ("toronto hydro" and "toronto hydro electric"). A regression test covers it.
- **A prompt change that did nothing.** Asking the model to "skip any name you do not recognise as a business" left
  llama3.1's guesses about unknown names unchanged, and every score stayed the same. It was reverted rather than
  shipped.
- **Choosing a model.** llama3.1 finds everything but guesses on names it cannot know. llama3.2 is 2–3× faster and
  doesn't guess, but put Spotify and Netflix under "Phone & Internet". Both are acceptable because every card waits for
  a person. llama3.1 stays the default for its recall.

### Known misses in merchant names

These are left for a later change, because changing `merchant_key` changes which existing rules match:

| Statement line | Today | Should be |
|---|---|---|
| `VISA DEBIT REFUND AMAZON.CA*2K4LL` | `amazon.ca*2k4ll` | `amazon.ca` |
| `BELL CANADA (Apple Pay) MONTREAL QC` | `bell canada (apple pay) montreal` | `bell canada` |
| `PRESTO FARE/K3J2 TORONTO ON` | `presto fare/k3j2 toronto` | `presto fare` |
| `UBER CANADA/UBERTRIP TORONTO` | `uber canada/ubertrip toronto` | `uber canada/ubertrip` |
| `SQ *JOES BARBER SHOP TORONTO` | `sq *joes barber shop toronto` | `sq *joes barber shop` |

The pattern: a reference code after `*` or `/`, a town without a province, and a wallet tag that isn't at the end.

## Adding a case

Add a statement line to `merchant_names`, or a scenario with `expect`, `forbid` and `scripted` answers. Run the scripted
evaluation, and run a model before changing a prompt or the answer checks. Put the numbers in the commit message.
