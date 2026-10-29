// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  PERIOD_COLUMNS, SUMMARY_COLUMNS, candidateNotice, createSummaryLoader, periodLabel, periodSummaryPath, rangeLabel, rangeProblem, summaryCategoryLabel, summaryPath, summaryStatus, toSummaryRow,
  type CategorySummary, type DateRange, type SummaryFigures, type SummaryView,
} from "../../src/reports.ts";

const ALL: DateRange = { from: "", to: "" };

function figures(overrides: Partial<SummaryFigures> = {}): SummaryFigures {
  return { transaction_count: 1, money_out_minor: 300, money_in_minor: 0, net_cash_flow_minor: -300, tax_known_count: 0,
    hst_amount_minor: null, before_hst_net_minor: null, tax_undetermined_count: 1, tax_undetermined_cash_flow_minor: -300, ...overrides };
}

function summary(scope: string, count = 1, range: Partial<CategorySummary> = {}): CategorySummary {
  return { scope_id: scope, date_from: null, date_to: null, transaction_count: count, amount_unknown_count: 0, transfer_candidate_count: 0,
    currencies: [], ...range };
}

test("summary rows keep unknown HST visibly unknown and amounts exact", () => {
  assert.equal(SUMMARY_COLUMNS.length, 9);
  assert.deepEqual(toSummaryRow(figures(), "CAD", "Uncategorized"),
    ["Uncategorized", "1", "3.00 CAD", "0.00 CAD", "−3.00 CAD", "—", "—", "1", "−3.00 CAD"]);
  assert.deepEqual(toSummaryRow(figures({ transaction_count: 3, money_out_minor: 11400, money_in_minor: 1130, net_cash_flow_minor: -10270,
    tax_known_count: 3, hst_amount_minor: -1182, before_hst_net_minor: -9088, tax_undetermined_count: 0, tax_undetermined_cash_flow_minor: 0 }), "USD", "Supplies"),
  ["Supplies", "3", "114.00 USD", "11.30 USD", "−102.70 USD", "−11.82 USD", "−90.88 USD", "0", "0.00 USD"]);
  assert.equal(toSummaryRow(figures({ hst_amount_minor: 0, before_hst_net_minor: -4250 }), "CAD", "Food")[5], "0.00 CAD"); // known zero
  assert.equal(summaryCategoryLabel({ ...figures(), category_id: null, category: null }), "Uncategorized");
});

test("date ranges are optional, inclusive and validated before any request", () => {
  assert.equal(rangeProblem(ALL), "");
  assert.equal(rangeProblem({ from: "2026-05-01", to: "2026-05-01" }), "");
  assert.match(rangeProblem({ from: "2026-02-30", to: "" }), /start date/);
  assert.match(rangeProblem({ from: "", to: "05/01/2026" }), /end date/);
  assert.match(rangeProblem({ from: "2026-05-04", to: "2026-05-02" }), /not be after/);
  assert.equal(summaryPath("default-personal", ALL), "/scopes/default-personal/reports/category-summary");
  assert.equal(summaryPath("a b", { from: "2026-05-01", to: "2026-05-31" }),
    "/scopes/a%20b/reports/category-summary?date_from=2026-05-01&date_to=2026-05-31");
  assert.equal(summaryPath("s", { from: "", to: "2026-05-31" }), "/scopes/s/reports/category-summary?date_to=2026-05-31");
});

test("status text names the range and errors", () => {
  const view: SummaryView = { scopeId: "s", range: ALL, data: summary("s", 0), loading: false, error: "" };
  assert.equal(summaryStatus(view), "No posted transactions for all dates.");
  assert.equal(summaryStatus({ ...view, data: summary("s", 0, { date_from: "2026-05-01", date_to: "2026-05-31" }) }),
    "No posted transactions for 2026-05-01 to 2026-05-31.");
  assert.equal(summaryStatus({ ...view, data: summary("s", 2) }), "");
  assert.equal(summaryStatus({ ...view, loading: true }), "Loading summary…");
  assert.equal(summaryStatus({ ...view, error: "Scope not found" }), "The summary could not be loaded: Scope not found");
  assert.equal(rangeLabel(summary("s", 1, { date_to: "2026-05-31" })), "up to 2026-05-31");
});

test("a late answer for the previous scope or range never replaces the current one", async () => {
  const pending: Array<{ scope: string; range: DateRange; resolve: (s: CategorySummary) => void }> = [];
  const views: SummaryView[] = [];
  const loader = createSummaryLoader(
    (scope, range) => new Promise((resolve) => pending.push({ scope, range, resolve })),
    (view) => views.push(view),
  );
  void loader.switchScope("personal");
  void loader.switchScope("business");
  assert.equal(views.at(-1)?.scopeId, "business");
  assert.equal(views.at(-1)?.data, null); // cleared at once, never showing Personal figures
  pending[0].resolve(summary("personal", 5));
  await Promise.resolve();
  assert.equal(views.at(-1)?.data, null);
  const may = { from: "2026-05-01", to: "2026-05-31" };
  void loader.show(may);
  pending[1].resolve(summary("business", 9)); // the all-dates answer arrives after a range was chosen
  await Promise.resolve();
  assert.equal(views.at(-1)?.data, null);
  pending[2].resolve(summary("business", 1, { date_from: may.from, date_to: may.to }));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual([views.at(-1)?.data?.transaction_count, views.at(-1)?.range], [1, may]);
  void loader.reload();
  assert.deepEqual(pending[3].range, may); // reload keeps the chosen range
});

test("a failed request reports the error without showing stale figures", async () => {
  const views: SummaryView[] = [];
  const loader = createSummaryLoader(async () => { throw new Error("Scope not found"); }, (view) => views.push(view));
  await loader.switchScope("gone");
  assert.deepEqual([views.at(-1)?.data, views.at(-1)?.error, views.at(-1)?.loading], [null, "Scope not found", false]);
});

test("unreviewed transfer candidates are announced, never silently excluded", () => {
  assert.equal(candidateNotice(summary("s")), "");
  assert.equal(candidateNotice(summary("s", 1, { transfer_candidate_count: 1 })),
    "1 possible transfer awaits review in Transfers; until confirmed, it stays in the category rows below.");
  assert.match(candidateNotice(summary("s", 1, { transfer_candidate_count: 2 })), /^2 possible transfers await review.*they stay/);
});

test("period rows are labelled and requested by month or year", () => {
  assert.deepEqual([...PERIOD_COLUMNS], ["Period", ...SUMMARY_COLUMNS.slice(1)]);
  assert.deepEqual([periodLabel("2026-01"), periodLabel("2025-12"), periodLabel("2026"), periodLabel(null)],
    ["January 2026", "December 2025", "2026", "No date"]);
  assert.equal(periodSummaryPath("a b", { period: "month", from: "", to: "" }), "/scopes/a%20b/reports/period-summary?period=month");
  assert.equal(periodSummaryPath("s", { period: "year", from: "2025-01-01", to: "2026-12-31" }),
    "/scopes/s/reports/period-summary?period=year&date_from=2025-01-01&date_to=2026-12-31");
  assert.match(candidateNotice(summary("s", 1, { transfer_candidate_count: 1 }), "period rows"), /it stays in the period rows below\.$/);
});

test("a late answer for the previous period choice never replaces the current one", async () => {
  type Range = { from: string; to: string; period: "month" | "year" };
  const pending: Array<{ range: Range; resolve: (s: CategorySummary) => void }> = [];
  const views: Array<{ range: Range; data: CategorySummary | null }> = [];
  const loader = createSummaryLoader<CategorySummary, Range>(
    (_scope, range) => new Promise((resolve) => pending.push({ range, resolve })),
    (view) => views.push(view), { from: "", to: "", period: "month" });
  void loader.switchScope("s");
  assert.equal(pending[0].range.period, "month");
  void loader.show({ from: "", to: "", period: "year" });
  pending[0].resolve(summary("s", 9)); // the month answer arrives after "year" was chosen
  await Promise.resolve();
  assert.equal(views.at(-1)?.data, null);
  pending[1].resolve(summary("s", 2));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual([views.at(-1)?.data?.transaction_count, views.at(-1)?.range.period], [2, "year"]);
});
