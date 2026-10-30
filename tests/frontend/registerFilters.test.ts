// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  NO_FILTER, filterProblem, isFiltered, matchingIdsPath, parseAmount, registerPath, selectionTotals, sortIndicator, sortedBy,
  totalsText, type RegisterFilter,
} from "../../src/register.ts";

const filter = (changes: Partial<RegisterFilter>): RegisterFilter => ({ ...NO_FILTER, ...changes });

test("typed amounts become exact cents, and anything else is refused", () => {
  assert.equal(parseAmount(""), null);
  assert.equal(parseAmount(" 45.2 "), 4520);
  assert.equal(parseAmount("$1,800.00"), 180000);
  assert.equal(parseAmount("19.99"), 1999);
  assert.equal(parseAmount("7"), 700);
  assert.equal(parseAmount("0.1"), 10);
  for (const bad of ["-5", "1.234", "abc", "1.2.3"]) assert.equal(parseAmount(bad), "invalid");
});

test("filter problems are found before anything is asked", () => {
  assert.equal(filterProblem(NO_FILTER), "");
  assert.equal(filterProblem(filter({ amountMin: "abc" })), "Amounts must be numbers like 45.20.");
  assert.equal(filterProblem(filter({ amountMin: "50", amountMax: "10" })), "The minimum amount is above the maximum.");
  assert.equal(filterProblem(filter({ dateFrom: "2026-03-01", dateTo: "2026-01-01" })), "The start date is after the end date.");
});

test("every filter, the sort and the page size go into the path; defaults stay out", () => {
  assert.equal(registerPath("s", 1, 50, NO_FILTER), "/scopes/s/transactions?page=1&page_size=50");
  const full = filter({ search: "khorak", category: "none", account: "a1", dateFrom: "2026-01-01", dateTo: "2026-01-31",
    direction: "out", amountMin: "10", amountMax: "$1,000", sort: "withdrawal", dir: "asc", pageSize: 200 });
  assert.equal(registerPath("s", 2, 200, full), "/scopes/s/transactions?page=2&page_size=200&search=khorak&category=none&account=a1"
    + "&date_from=2026-01-01&date_to=2026-01-31&direction=out&amount_min=1000&amount_max=100000&sort=withdrawal&dir=asc");
  assert.equal(matchingIdsPath("s", filter({ direction: "in" })), "/scopes/s/transactions/ids?direction=in");
});

test("sorting or a page size alone is not a filter", () => {
  assert.equal(isFiltered(filter({ sort: "description", dir: "asc", pageSize: 1000 })), false);
  assert.equal(isFiltered(filter({ account: "a1" })), true);
  assert.equal(isFiltered(filter({ amountMax: "5" })), true);
});

test("clicking a header sorts by it; clicking again reverses it", () => {
  const byDescription = sortedBy(NO_FILTER, "description");
  assert.deepEqual([byDescription.sort, byDescription.dir], ["description", "asc"]);
  assert.equal(sortedBy(byDescription, "description").dir, "desc");
  assert.deepEqual([sortedBy(byDescription, "withdrawal").sort, sortedBy(byDescription, "withdrawal").dir], ["withdrawal", "desc"]);
  assert.equal(sortedBy(NO_FILTER, "date").dir, "asc");
  assert.equal(sortIndicator(NO_FILTER, "date"), " ▼");
  assert.equal(sortIndicator(byDescription, "description"), " ▲");
  assert.equal(sortIndicator(byDescription, "date"), "");
});

test("totals read per currency, and say when an amount is unknown", () => {
  assert.equal(totalsText([]), "");
  assert.equal(totalsText([{ currency: "CAD", count: 3, money_out_minor: 6519, money_in_minor: 0, amount_unknown_count: 1 },
    { currency: "USD", count: 1, money_out_minor: 700, money_in_minor: 250, amount_unknown_count: 0 }]),
    "CAD: out 65.19, in 0.00 (1 without an amount) · USD: out 7.00, in 2.50");
});

test("a selection is totalled from the rows the screen knows, per currency", () => {
  const known = new Map([
    ["a", { currency: "CAD", withdrawal_minor: 1000, deposit_minor: null }],
    ["b", { currency: "CAD", withdrawal_minor: null, deposit_minor: 250 }],
    ["c", { currency: "USD", withdrawal_minor: 700, deposit_minor: null }],
    ["d", { currency: "CAD", withdrawal_minor: null, deposit_minor: null }],
  ]);
  assert.deepEqual(selectionTotals(new Set(["c", "a", "b", "d"]), known), [
    { currency: "CAD", count: 3, money_out_minor: 1000, money_in_minor: 250, amount_unknown_count: 1 },
    { currency: "USD", count: 1, money_out_minor: 700, money_in_minor: 0, amount_unknown_count: 0 },
  ]);
});
