# Changelog

Versions follow `MAJOR.MINOR.PATCH`. `python tools/version.py X.Y.Z` sets the version everywhere; a `vX.Y.Z` tag builds
the Windows installer in CI.

## Unreleased

- Engineering: ruff lint; one command sets the version in every file, and a test fails if they disagree.

## 0.4.9 — 2026-11-23

- Refunds and reversals ("VISA DEBIT REFUND AMAZON…") are named after their merchant, not the bank wording.
- Rule check: a rule on bank wording alone ("visa debit refund") is flagged and stopped.
- AI check: "same business as your rule X" is only accepted when the two share a business name.

## 0.4.8 — 2026-11-23

- AI check: branches of one business (Walmart Thornhill, Walmart Kingston) become one rule on the shared name.
- Wallet tags such as "(Apple Pay)" are no longer part of merchant names; old rules that include them still match.
- AI cards say plainly what exists today ("no rule, 4 uncategorized") instead of an invented before-state.

## 0.4.7 — 2026-11-21

- Charts & trends: money in and out against the same span of last year, by month and by category.

## 0.4.6 — 2026-11-20

- AI check with a local model (Ollama): small prompts, merchants checked in turns, accepted patterns promoted to
  definitive checks.

## 0.4.5 — 2026-11-20

- Definitive rule check: overlapping, shadowed and contradicted rules, with before/after fixes applied together.

## 0.4.4 — 2026-11-20

- Workspace To do list, getting-started steps, "?" help bubbles and first-use tips.

## 0.4.3 — 2026-11-04

- Register: find duplicate transactions, remove the extra copies at once, restore them.

## 0.4.2 — 2026-11-03

- Register: who set a category (rule, person, AI) is shown as the category cell's background.

## 0.4.1 — 2026-11-03

- Migration 15 indexes category history so the category-source backfill is fast.

## 0.4.0 — 2026-11-03

- Register: edit a posted transaction, flag it for review, mark business or personal use.
- Imports: bulk review, per-file accounts, partial posting, duplicate detection.

## 0.3.0 — 2026-10-31

- Register with search, filters, sorting and bulk category changes; vendor rules and a built-in Canadian merchant list;
  statement layouts for account-activity PDFs.
