// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyTaxCategoryChange, parseRatePercent, taxCategoryBody, taxSummary, type TaxCategory, type TaxRef } from "../../src/tax.ts";
import { buildReviewPatch, reviewFormFrom, type ReviewedRecord } from "../../src/staging.ts";

test("rates are typed as percentages and stored as exact basis points (no floating point)", () => {
  assert.equal(parseRatePercent("13"), 1300);
  assert.equal(parseRatePercent("14.975".slice(0, 5)), 1497); // "14.97"
  assert.equal(parseRatePercent(" 5.5 "), 550);
  assert.equal(parseRatePercent("0.01"), 1);
  assert.equal(parseRatePercent("50"), 5000);
  for (const bad of ["", "0", "50.01", "13.001", "-13", "abc", "1e1", "13%"]) assert.equal(parseRatePercent(bad), "invalid", bad);
});

test("the create request carries a rate only for HST included", () => {
  assert.deepEqual(taxCategoryBody("HST 13%", "included", "13"), { name: "HST 13%", treatment: "included", rate_bp: 1300 });
  assert.deepEqual(taxCategoryBody("Groceries", "zero_rated", "13"), { name: "Groceries", treatment: "zero_rated" });
  assert.throws(() => taxCategoryBody("No rate", "included", ""), /rate/);
});

test("a row's tax reads as undetermined until chosen, and a chosen tax shows how it was calculated", () => {
  const undetermined: TaxRef = { id: null, name: null, treatment: "undetermined", rate_bp: null, source: null, calculation: null,
    explanation: "Tax treatment not determined; HST is not calculated." };
  assert.equal(taxSummary(undetermined), "Tax undetermined");
  const chosen: TaxRef = { id: "x1", name: "HST 13%", treatment: "included", rate_bp: 1300, source: "user",
    calculation: { withdrawal_hst_minor: 11300, deposit_hst_minor: 0, withdrawal_ex_hst_minor: 10000, deposit_ex_hst_minor: 0,
      hst_amount_minor: -1300, net_amount_minor: -10000, hst_treatment: "included", tax_rate_bp: 1300, method: "included_rate" },
    explanation: "HST included at 13.00%: 113.00 × 13.00 / 113.00 = 13.00 HST; 100.00 before HST." };
  assert.equal(taxSummary(chosen), "HST 13%");
});

test("a changed tax category lands only in its own scope's list, active ones first", () => {
  const view = { scopeId: "default-business", loading: false, items: [] as TaxCategory[] };
  const hst: TaxCategory = { id: "x1", scope_id: "default-business", name: "HST 13%", treatment: "included", rate_bp: 1300, label: "HST included at 13.00%", is_active: true };
  assert.deepEqual(applyTaxCategoryChange(view, hst).items.map((t) => t.id), ["x1"]);
  assert.equal(applyTaxCategoryChange(view, { ...hst, scope_id: "default-personal" }), view);
});

test("choosing or clearing a tax category sends only that change", () => {
  const record = {
    id: "r1", batch_id: "b1", scope_id: "default-personal", transaction_date: "2026-05-01", description: "Synthetic Hardware",
    debit_minor: 11300, credit_minor: null, currency: "CAD",
    review: { account_id: "a1", account_name: "Synthetic", category_id: null, tax_category_id: null, transaction_date: null, description: null,
      direction: null, amount_minor: null, currency: null, overlap_confirmed: false, cross_scope_confirmed: false, status: "pending" },
    effective: { transaction_date: "2026-05-01", description: "Synthetic Hardware", direction: "debit", amount_minor: 11300, currency: "CAD" },
    category: { id: null, name: null, source: null, rule_id: null },
    tax: { id: null, name: null, treatment: "undetermined", rate_bp: null, source: null, calculation: null, explanation: "" },
    findings: [], eligible: true,
  } as ReviewedRecord;
  const form = reviewFormFrom(record);
  assert.equal(form.tax_category_id, "");
  assert.deepEqual(buildReviewPatch(record, { ...form, tax_category_id: "x1" }), { tax_category_id: "x1" });
  const chosen = { ...record, review: { ...record.review, tax_category_id: "x1" } };
  assert.deepEqual(buildReviewPatch(chosen, { ...reviewFormFrom(chosen), tax_category_id: "" }), { tax_category_id: null });
});
