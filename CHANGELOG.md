# Changelog

Versions follow `MAJOR.MINOR.PATCH`. `python tools/version.py X.Y.Z` sets the version everywhere; a `vX.Y.Z` tag builds
the Windows installer in CI.

## 0.5.2 — 2026-11-30

- Fix: the Transactions page's Amount column was empty for every transaction whose HST is not set yet. It showed the
  net amount before HST, which stays unknown until the tax treatment is decided. Amount is now the statement amount
  (money in positive, money out negative); the net amount is still under Columns as "Net amount (before HST)". The
  column choice starts again from the default.
- The first version installed over the previous one through Check for updates.

## 0.5.1 — 2026-11-30

- **Redesigned interface.**
  - Five pages instead of one long one: Inbox, Transactions, Reports, Rules and Settings.
  - A sidebar that stays in view, with the Personal/Business switch at the top.
  - Readable text sizes and contrast.
  - One money format (83,801.77) and one date format (Nov 20, 2026).
  - Clear button styles; destructive actions are red.
- **Transactions:** one line per transaction and four columns by default, with the rest under Columns. Uncategorized and Flagged are one-click filters, and the rarely used filters are under More filters.
- **Reports:** By category and By period share one date range with presets, and update as soon as it changes.
- 10 Playwright UI tests run in CI against the demo ledger.

- **Check for updates** (Settings → Preferences): the app checks GitHub only when clicked, shows the new version's
  notes, and installs it after a confirmation. Installers are signed; an update whose signature does not match the key
  built into the app is refused. The local service is stopped before Windows Installer replaces it.
- The release workflow signs the MSI and publishes `latest.json`; a draft release is never offered as an update.
- MIT licence, SECURITY.md.
- Dependencies: Tauri 2.12.7, tauri-build 2.7.6, the dialog plugin 2.8.4, uuid 1.29.3, windows-sys 0.61; GitHub
  Actions v7 (Node 24); Pillow below 14 and pytest below 10 allowed.

## 0.5.0 — 2026-11-24

- Fix: the AI check accepted two businesses that only share a town ("toronto hydro", "toronto pizza") as one.
- Engineering:
  - ruff lint, and the bugs it found;
  - CI on every push (tests on Python 3.12 and 3.14, lint, type check, frontend build, the AI evaluation);
  - a release workflow that builds the MSI from a tag;
  - one command sets the version in every file;
  - structured JSON logs that never carry financial content;
  - a labelled evaluation set for the AI check;
  - the API split into routers, and the report panels split out of `main.tsx`;
  - `python tools/demo.py` runs the app in a browser on a synthetic ledger.
- Python 3.12 is now the minimum (3.11 never actually worked).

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
