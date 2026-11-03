// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  accountSourceText, applyRecordUpdate, buildReviewPatch, currencySourceText, formatMinor, parserWarningText, parseAmountInput, reviewFormFrom, summarizeValidation,
  type ReviewedRecord, type ValidationResult,
} from "../../src/staging.ts";

function record(overrides: Partial<ReviewedRecord> = {}): ReviewedRecord {
  return {
    id: "r1", batch_id: "b1", scope_id: "default-personal", transaction_date: null, description: "Synthetic Staged",
    debit_minor: null, credit_minor: null, currency: null,
    review: { account_id: null, account_name: null, account_source: null, category_id: null, tax_category_id: null, transaction_date: null, description: null, direction: null,
      amount_minor: null, currency: null, overlap_confirmed: false, cross_scope_confirmed: false, status: "pending" },
    effective: { transaction_date: null, description: "Synthetic Staged", direction: null, amount_minor: null, currency: null },
    category: { id: null, name: null, source: null, rule_id: null },
    tax: { id: null, name: null, treatment: "undetermined", rate_bp: null, source: null, calculation: null, explanation: "" },
    currency_source: null,
    findings: [{ code: "account_missing", field: "account_id", message: "Choose the account this transaction belongs to." }],
    eligible: false,
    ...overrides,
  };
}

test("amounts are entered in dollars and cents and stored as whole cents", () => {
  assert.equal(parseAmountInput("12"), 1200);
  assert.equal(parseAmountInput("12.3"), 1230);
  assert.equal(parseAmountInput(" 1,234.56 "), 123456);
  assert.equal(parseAmountInput(""), null);
  for (const bad of ["0", "-5", "1.234", "abc", "12.", "1e3"]) assert.equal(parseAmountInput(bad), "invalid", bad);
  assert.equal(formatMinor(123456), "1234.56");
  assert.equal(formatMinor(5), "0.05");
});

test("only changed fields are sent; clearing a correction sends null", () => {
  const original = record({ review: { ...record().review, account_id: "a1", account_source: "user", transaction_date: "2026-02-04" } });
  const form = reviewFormFrom(original);
  assert.deepEqual(buildReviewPatch(original, form), {});
  assert.deepEqual(buildReviewPatch(original, { ...form, account_id: "a2", amount: "19.99", direction: "debit" }),
    { account_id: "a2", amount_minor: 1999, direction: "debit" });
  assert.deepEqual(buildReviewPatch(original, { ...form, transaction_date: "" }), { transaction_date: null });
  assert.deepEqual(buildReviewPatch(original, { ...form, account_id: "" }), { account_id: null });
  assert.throws(() => buildReviewPatch(original, { ...form, amount: "1.999" }), /amount/i);
  assert.throws(() => buildReviewPatch(original, { ...form, transaction_date: "02/04/2026" }), /YYYY-MM-DD/);
  // Shaped like a date but not a real one: refused here, as the server would refuse it.
  for (const impossible of ["2026-02-30", "2026-13-01", "2025-02-29"]) {
    assert.throws(() => buildReviewPatch(original, { ...form, transaction_date: impossible }), /real date/, impossible);
  }
  assert.deepEqual(buildReviewPatch(original, { ...form, transaction_date: "2024-02-29" }), { transaction_date: "2024-02-29" });
  // Above the server's limit of 10^13 cents.
  assert.equal(parseAmountInput("100000000000.01"), "invalid");
  assert.equal(parseAmountInput("100000000000"), 10_000_000_000_000);
});

test("readiness summary reflects the validation result", () => {
  const ready: ValidationResult = { batch_id: "b1", ready: true, batch_findings: [], rows: [], rows_truncated: false,
    counts: { rows: 3, excluded: 1, posted: 0, ready: 2, needs_attention: 0 } };
  assert.equal(summarizeValidation(ready), "Ready for posting: 2 rows (1 excluded).");
  const blocked: ValidationResult = { ...ready, ready: false, counts: { ...ready.counts, ready: 1, needs_attention: 1 },
    batch_findings: [{ code: "files_need_retry", message: "Some files in this import failed. Retry or review them first." }] };
  assert.equal(summarizeValidation(blocked), "1 ready to post; 1 row needs attention (1 excluded). Some files in this import failed. Retry or review them first.");
  const partial: ValidationResult = { ...blocked, partial_posting: true, counts: { ...blocked.counts, posted: 3 } };
  assert.equal(summarizeValidation(partial), "3 posted. 1 ready to post; 1 row needs attention (1 excluded). Some files in this import failed. Retry or review them first.");
});

test("a saved row updates only the page it belongs to", () => {
  const page = { page: 1, page_size: 25, total: 1, items: [record()] };
  const saved = record({ eligible: true, findings: [] });
  assert.equal(applyRecordUpdate(page, saved, "default-personal", "b1").items[0].eligible, true);
  assert.equal(applyRecordUpdate(page, saved, "default-business", "b1"), page);  // scope switched meanwhile
  assert.equal(applyRecordUpdate(page, saved, "default-personal", "b2"), page);  // another batch is open
  assert.equal(applyRecordUpdate(page, { ...saved, scope_id: "default-business" }, "default-personal", "b1"), page);
  assert.equal(applyRecordUpdate(null, saved, "default-personal", "b1"), null);
});

test("an account matched by the statement number is kept unless another account is chosen", () => {
  const matched = record({ review: { ...record().review, account_id: "card", account_name: "Synthetic Card", account_source: "statement" } });
  const form = reviewFormFrom(matched);
  assert.equal(form.account_id, ""); // "" = use the statement match; it is not saved as a choice
  assert.deepEqual(buildReviewPatch(matched, form), {});
  assert.deepEqual(buildReviewPatch(matched, { ...form, account_id: "other" }), { account_id: "other" });
});

test("where the account and currency came from is explained", () => {
  assert.match(accountSourceText(record({ review: { ...record().review, account_name: "Synthetic Card", account_source: "statement" } })) ?? "", /account number printed on the statement/);
  assert.equal(accountSourceText(record()), null);
  assert.match(currencySourceText({ effective: { ...record().effective, currency: "CAD" }, currency_source: "account" }) ?? "", /CAD.*account/);
  assert.match(currencySourceText({ effective: { ...record().effective, currency: "USD" }, currency_source: "default" }) ?? "", /USD.*default currency/);
  assert.equal(currencySourceText({ effective: { ...record().effective, currency: "EUR" }, currency_source: "file" }), null);
  assert.equal(currencySourceText({ effective: record().effective, currency_source: null }), null);
});

test("a parser warning that a fallback has since resolved says how it was resolved", () => {
  const base = { review_reasons: ["missing_currency"], effective: { ...record().effective, currency: "CAD" } };
  assert.equal(parserWarningText({ ...base, currency_source: "default" }), "no currency in file → CAD (default)");
  assert.equal(parserWarningText({ ...base, currency_source: "account" }), "no currency in file → CAD (account)");
  assert.equal(parserWarningText({ ...base, currency_source: "review" }), "no currency in file → CAD (chosen)");
  assert.equal(parserWarningText({ ...base, currency_source: null, effective: record().effective }), "missing currency");
  assert.equal(parserWarningText({ ...base, review_reasons: ["missing_currency", "ambiguous_date"], currency_source: "default" }),
    "no currency in file → CAD (default), ambiguous date");
  assert.equal(parserWarningText({ ...base, review_reasons: [], currency_source: "file" }), "No parser warnings");
});
