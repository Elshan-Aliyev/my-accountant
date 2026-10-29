# Transaction-classifier evaluation: default categories and local suggestions

**Branch:** `classifier-evaluation` (from `account-matching` at `ebd6821`). This branch has documentation only: no application code changed, no categories were created, and nothing was posted.

**Subject:** [maaz-zaidi/Transaction-Classifier](https://github.com/maaz-zaidi/Transaction-Classifier) and its Hugging Face models.

**Evaluation environment:** `%LOCALAPPDATA%\Accounting Intelligence Acceptance\classifier-evaluation`. Everything is local, inside a separate virtual environment:
- the models;
- the virtual environment itself;
- synthetic predictions;
- the real-data pilot files.

The scripts live in the session scratchpad, outside the repository.

## 1. The external project

| Item | Finding |
|---|---|
| Code licence | **None.** The GitHub API reports `license: null` and there is no LICENSE file, so by default no right to copy, modify or redistribute the code is granted. |
| Model weights | Apache-2.0, on Hugging Face, **not gated**. There are 7 models: SGD, FastText, SetFit, MiniLM v4, augmented MiniLM, CANINE and MiniLM "en-ca" v7. |
| Training data | `mitulshah/transaction-categorization`: MIT licence, **gated**, synthetic, with machine-generated labels. |
| Merchant knowledge base | Canadian subset of Foursquare OS Places (`foursquare/fsq-os-places`), **gated** behind an access approval. Its built artifacts total about **12 GB** (SQLite FTS about 2.4 GB, Chroma vectors about 7.1 GB), and a rebuild takes 1–2 h. |
| Runtime | Python ≥ 3.10. Full pipeline: FastAPI, chromadb, sentence-transformers, setfit, fasttext, pandas/pyarrow, plus torch and transformers. **The model alone** needs only torch and transformers. |
| Model | v7: BERT (MiniLM-L6, 22 M parameters), 6 layers, max 96 tokens. `model.safetensors` is 91 MB. |
| Input | Description text only. No amount, account or direction is used. The project's own pipeline detects direction with rules *before* the model; the model cannot see it. |
| Labels | 10 coarse labels: Food & Dining, Transportation, Shopping & Retail, Entertainment & Recreation, Healthcare & Medical, Utilities & Services, Financial Services, Income, Government & Legal, Charity & Donations. There are no Transfer, Refund or Unknown labels. |
| Uncertainty | Softmax probabilities only. The model **always outputs a label**; abstaining has to be added as a threshold. |
| Offline | Yes. Inference ran with `HF_HUB_OFFLINE=1` from local folders. |
| Published accuracy | 73.9% (unique) and 83.6% (weighted) on 505 of the author's own RBC transactions, **labelled via OpenAI Codex**, using the full pipeline. Model alone: 77.1% with knowledge-base enrichment and 44.5% "ML only" on unresolved cases. The evaluation set is not published. |

**Size and speed in this evaluation** (Windows, CPU, Python 3.13, torch 2.15 CPU, transformers 5.22):
- the virtual environment is **909 MB**;
- the two models are 88 MB each;
- loading takes about 2 s, including the torch import;
- inference takes **3–7 ms per description**;
- the process grew by about **+210 MB** of resident memory.

The 12 GB knowledge base was not downloaded. The model works without it, at lower accuracy than the published full-pipeline figures.

## 2. Synthetic evaluation (independently labelled)

**Set:** 96 strings I wrote in Canadian bank-statement style. All were labelled in the model's taxonomy *before* any prediction:
- 82 ordinary purchases, fees and income;
- 8 transfers;
- 6 strings that cannot be classified.

The set is merchant-heavy, so these numbers are likely **optimistic**. **Preliminary.**

| | v7 en-ca | v4 MiniLM |
|---|---|---|
| Accuracy (82 labelled) | **69.5%** | 63.4% |
| Macro-average | 73.7% | 63.4% |
| Coverage / accuracy at p ≥ 0.7 | 40/82 / 82.5% | 0/82 |
| Coverage / accuracy at p ≥ 0.8 | 14/82 / 92.9% | 0/82 |
| Wrong predictions kept at p ≥ 0.7 | 7 | 0 |

v4's probabilities stay below 0.5 for almost everything, so a threshold cannot make it abstain usefully.

**Failure patterns (v7):**
- **Fees and interest are called Income.** 5 of 6 bank-fee and interest strings came out as Income, at p 0.72–0.80.
- **A tax payment** came out as Income (p 0.72).
- **Transfers are always classified, never rejected.** The 8 transfer strings became Financial Services 5 times, Income twice and Charity once. Two of them reached p ≥ 0.8: an online-banking transfer and a card payment.
- **Unclassifiable strings** are mostly called Income, at low probability (median 0.34).

## 3. Real-data pilot (prediction only, no ground truth)

**Source:** the `sprint9-import-fixes` database, opened read-only. Its SHA-256 was the same before and after.

**Input:** 160 staged rows.
- 1 excluded: a placeholder extraction row (the unread page 2).
- 159 evaluated, with **118 unique descriptions**: 109 only ever money out, 9 only money in.

**Existing categories:** 0 active vendor rules, 0 user-chosen categories and 0 posted transactions. **No ground truth exists**, so no real accuracy can be stated.

**Measured without labels:**
- **v7 coverage:** p ≥ 0.5 on 85/118, p ≥ 0.7 on 36/118, p ≥ 0.8 on 3/118, p ≥ 0.9 on 0.
- **v4 coverage:** p ≥ 0.5 on 0/118.
- **Agreement:** the two models agree on only **66/118** descriptions.
- **Certain errors:** **10 of v7's 13 "Income" predictions fall on descriptions that only appear as money out.** That makes at least 10/118 (8.5%) wrong for direction alone, before any labelling.
- **v7 predicted distribution (unique):**
  - Shopping 62, Food 17, Income 13, Transportation 11, Financial Services 11;
  - Utilities, Charity, Healthcare and Entertainment 1 each.

**Files for the user's own labelling** (in `classifier-evaluation\real\`):
- `descriptions.csv`: id, description and occurrences. This is the model input.
- `labels_TO_FILL.csv`: id, description and an empty label. **Predictions are kept out of it.**
- `predictions_*.csv`: id, label, p, margin and second choice.

After the user copies `labels_TO_FILL.csv` to `labels.csv` and fills it in, `run_eval.py score` reports:
- accuracy per category, macro and frequency-weighted;
- confusions;
- coverage and accuracy at each threshold;
- what was predicted for TRANSFER and UNCLEAR rows.

The descriptions in that folder are a local copy of personal data. Delete the folder when the evaluation is over.

## 4. Approaches compared

| | A. Exact vendor rules (current) | B. Classifier alone (v7) | C. Rules, then classifier |
|---|---|---|---|
| Real coverage now | 0/159 (no rules yet) | 159/159 raw; 36/118 unique at p ≥ 0.7 | Same as B until rules exist |
| Correctness | Exact: the user decided | Synthetic 69.5% (82.5% at p ≥ 0.7). Real: unknown, ≥ 8.5% certainly wrong | Rules exact; the rest as B |
| Uncertainty | Matches or not | Always answers; threshold required; confident errors on fees and transfers | As B |
| Privacy | Local | Local after download | Local |
| Footprint | None | +~900 MB dependencies (torch) in the packaged backend; +~210 MB RAM; ~2 s start-up | As B |
| Maintenance | None | Model updates; no licence for the pipeline code | As B |
| Windows desktop fit | Good | Heavy for the MSI; an ONNX export could cut it but is untested | As B |

## 5. Proposed default category library (design; not implemented)

**Current model:** `expense_categories` is scope-owned. Names are unique per scope and case-insensitive, and categories are deactivated, never deleted. There is no "kind" column. **Uncategorized** is the absence of a category, not a row. Transfers are recorded as `transfer_links`, not as categories. Tax is a separate, explicit choice.

**Proposed expense categories (22):**
- Groceries
- Restaurants & Coffee
- Transportation
- Fuel
- Vehicle Maintenance
- Housing & Rent
- Utilities
- Phone & Internet
- Insurance
- Healthcare & Pharmacy
- Personal Care
- Household & Home
- Clothing & Shopping
- Office Supplies
- Software & Subscriptions
- Professional Services
- Bank Fees & Interest
- Travel & Accommodation
- Entertainment & Recreation
- Education
- Taxes & Government Fees
- Donations

**Not expense categories:**
- **Income** and **Refunds & Reimbursements:** a category kind is needed so they never count as expenses in summaries. That is a migration, justified only when the library is implemented.
- **Transfers:** stay as transfer links (Sprint 7). Uncategorized stays "no category".

**No name implies anything about tax:** for example, not "Deductible meals", and HST stays a separate choice.

**Initialization rules (for a later implementation):**
- explicit and per scope ("Add starter categories" in the selected scope);
- creates only names whose `name_key` is absent, and skips existing ones, so it can be repeated safely;
- never renames or reactivates the user's categories;
- writes one audit event with counts.

No migration is needed for expense defaults alone.

**Model-label mapping**, as a suggestion only (6 of 10 labels are usable; all are coarse):

| Model label | Suggest | Why |
|---|---|---|
| Food & Dining | none automatically (Groceries **or** Restaurants) | cannot tell the two apart |
| Transportation | Transportation | fuel and maintenance not separated |
| Shopping & Retail | Clothing & Shopping | household and office not separated |
| Entertainment & Recreation | Entertainment & Recreation | |
| Healthcare & Medical | Healthcare & Pharmacy | |
| Utilities & Services | Utilities | phone and internet not separated |
| Government & Legal | Taxes & Government Fees | |
| Charity & Donations | Donations | |
| Financial Services | **none** | mixes fees, insurance, mortgage, card payments and transfers |
| Income | **none** | the model cannot see direction; 10/13 were on money-out rows |

## 6. Recommendation

**Reject integrating the external project's pipeline.**
- Its code has no licence.
- Its useful accuracy depends on a 12 GB knowledge base behind gated access.

**Do not integrate the model yet either.** Nothing shows useful accuracy on this user's data:
- the real pilot has no ground truth;
- the synthetic result is 69.5% at best;
- confident errors fall exactly where accounting is most sensitive: fees, transfers and income.

The model weights are Apache-2.0, so integration stays possible later.

**Next steps, smallest first:**
1. **User labels the 118 real descriptions** (`labels_TO_FILL.csv`), then run `run_eval.py score`. Decide on the model only from that result.
   - **Bar for integration:** at least 90% precision at a threshold that still covers a meaningful share. Income and Financial Services are never suggested.
2. **Starter categories:** add the idempotent, opt-in per-scope library from section 5. No migration; tests for idempotence, scope isolation and preserving user categories.
3. **Make vendor rules do the work:** the existing exact rules plus "Remember for this description" already give exact, explainable suggestions. A small built-in table of normalized Canadian merchant prefixes (deterministic, versioned, reviewable) would add coverage without ML.
4. **Only if step 1 clears the bar:** add the model as the last suggestion layer. The order would be:
   1. the user's choice;
   2. the exact vendor rule;
   3. the deterministic merchant table;
   4. the model above its threshold;
   5. otherwise uncategorized.

   Conditions:
   - money-in rows and Income/Financial Services labels are never suggested;
   - shown as a suggestion that is never saved until accepted;
   - no effect on tax or posting;
   - per scope;
   - the import still works when the model files are missing;
   - consider an ONNX export to avoid shipping torch.

## Safety record

- No transactions were posted.
- No application code changed and no categories were created.
- Unchanged:
  - the acceptance database (SHA-256 identical before and after the read-only export);
  - the live database and backups;
  - the installed 0.2.0 application;
  - the MSIs and the release archive;
  - `Example` and OneDrive.

  The Sprint 5 acceptance files were not touched; they were not re-hashed separately.
- No transaction data left the machine. The only network traffic was downloading public model files and reading public project pages.
