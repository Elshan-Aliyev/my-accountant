// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { axisScale, changeText, comparisonPath, compactAmount, deltaTone, groupCategories, moneyText, spanText, type CompareCategory } from "../../src/charts.ts";

test("the request names the year and currency only when chosen", () => {
  assert.equal(comparisonPath("a b"), "/scopes/a%20b/reports/year-comparison");
  assert.equal(comparisonPath("s", 2025, "USD"), "/scopes/s/reports/year-comparison?year=2025&currency=USD");
});

test("the axis rounds up to clean steps", () => {
  assert.deepEqual(axisScale(0), { max: 100, ticks: [0, 25, 50, 75, 100] });
  assert.deepEqual(axisScale(873_400), { max: 1_000_000, ticks: [0, 250_000, 500_000, 750_000, 1_000_000] });
  assert.deepEqual(axisScale(132_000), { max: 150_000, ticks: [0, 50_000, 100_000, 150_000] });
});

test("amounts read compactly on the axis and exactly in tooltips", () => {
  assert.equal(compactAmount(0), "0");
  assert.equal(compactAmount(95_000), "950");
  assert.equal(compactAmount(250_000), "2.5K");
  assert.equal(compactAmount(1_000_000), "10K");
  assert.equal(compactAmount(250_000_000), "2.5M");
  assert.equal(moneyText(1_234_567, "CAD"), "12,345.67 CAD");
  assert.equal(moneyText(-5, "CAD"), "−0.05 CAD");
  assert.equal(moneyText(null, "CAD"), "—");
});

test("change against last year is a signed percent, or says new or gone", () => {
  assert.equal(changeText(11_200, 10_000), "+12%");
  assert.equal(changeText(9_200, 10_000), "−8%");
  assert.equal(changeText(10_000, 10_000), "0%");
  assert.equal(changeText(500, 0), "new");
  assert.equal(changeText(0, 500), "−100%");
  assert.equal(changeText(0, 0), "—");
  assert.equal(deltaTone("out", 120, 100), "bad");
  assert.equal(deltaTone("out", 80, 100), "good");
  assert.equal(deltaTone("in", 120, 100), "good");
  assert.equal(deltaTone("in", 100, 100), "flat");
});

test("the compared span is named in plain words", () => {
  assert.equal(spanText(2026, "11-21"), "Jan 1 – Nov 21");
  assert.equal(spanText(2025, null), "the full year");
});

test("small categories fold into one row so the chart stays readable", () => {
  const cat = (name: string | null, out: number): CompareCategory => ({ category_id: name, category: name, current_out_minor: out, previous_out_minor: 1, current_in_minor: 0, previous_in_minor: 0 });
  const rows = groupCategories([cat("A", 50), cat(null, 40), cat("C", 30), cat("D", 20)], 2);
  assert.deepEqual(rows.map((r) => [r.label, r.current_out_minor, r.previous_out_minor]), [["A", 50, 1], ["Uncategorized", 40, 1], ["2 other categories", 50, 2]]);
  assert.equal(groupCategories([cat("A", 1), cat("B", 2)], 2).length, 2);
  // Categories with no money out in either year (income) are not spending.
  assert.deepEqual(groupCategories([{ ...cat("Pay", 0), previous_out_minor: 0, current_in_minor: 9 }], 5), []);
});
