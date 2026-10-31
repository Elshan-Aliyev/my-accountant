// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyCategoryChange, categoryLabel, coveredRulesText, exceptionText, rememberDefault, ruleSummary, validateCategoryName, validateMerchantText, type Category, type VendorRule } from "../../src/categories.ts";
import { buildReviewPatch, rememberWanted, reviewFormFrom, type ReviewedRecord } from "../../src/staging.ts";

function record(overrides: Partial<ReviewedRecord> = {}): ReviewedRecord {
  return {
    id: "r1", batch_id: "b1", scope_id: "default-personal", transaction_date: "2026-03-01", description: "Synthetic Coffee Shop",
    debit_minor: 450, credit_minor: null, currency: "CAD",
    review: { account_id: "a1", account_name: "Synthetic Chequing", category_id: null, tax_category_id: null, transaction_date: null, description: null,
      direction: null, amount_minor: null, currency: null, overlap_confirmed: false, cross_scope_confirmed: false, status: "pending" },
    effective: { transaction_date: "2026-03-01", description: "Synthetic Coffee Shop", direction: "debit", amount_minor: 450, currency: "CAD" },
    category: { id: null, name: null, source: null, rule_id: null },
    tax: { id: null, name: null, treatment: "undetermined", rate_bp: null, source: null, calculation: null, explanation: "" },
    findings: [], eligible: true, ...overrides,
  };
}

test("the category shown says where it came from, and nothing reads as categorized when it is not", () => {
  assert.equal(categoryLabel({ id: "c1", name: "Meals", source: "user", rule_id: null }), "Meals");
  assert.equal(categoryLabel({ id: "c1", name: "Meals", source: "rule", rule_id: "v1" }), "Meals (vendor rule)");
  assert.equal(categoryLabel({ id: null, name: null, source: null, rule_id: null }), "Uncategorized");
});

test("category names follow the same rule as the server", () => {
  assert.equal(validateCategoryName("  Meals  "), null);
  assert.equal(validateCategoryName(""), "Enter a category name of 1 to 80 characters.");
  assert.equal(validateCategoryName("x".repeat(81)), "Enter a category name of 1 to 80 characters.");
});

test("a changed category lands only in its own scope's list, active ones first", () => {
  const view = { scopeId: "default-personal", loading: false, items: [
    { id: "c2", scope_id: "default-personal", name: "Office", is_active: true },
    { id: "c3", scope_id: "default-personal", name: "Old", is_active: false },
  ] as Category[] };
  const added = applyCategoryChange(view, { id: "c1", scope_id: "default-personal", name: "Meals", is_active: true });
  assert.deepEqual(added.items.map((c) => c.name), ["Meals", "Office", "Old"]);
  assert.equal(applyCategoryChange(view, { id: "c9", scope_id: "default-business", name: "Equipment", is_active: true }), view);
});

test("choosing or clearing a category sends only that change; a rule suggestion is not a choice", () => {
  const ruled = record({ category: { id: "c1", name: "Meals", source: "rule", rule_id: "v1" } });
  const form = reviewFormFrom(ruled);
  assert.equal(form.category_id, ""); // the form holds the row's own choice, not the rule's suggestion
  assert.deepEqual(buildReviewPatch(ruled, form), {});
  assert.deepEqual(buildReviewPatch(ruled, { ...form, category_id: "c2" }), { category_id: "c2" });
  const chosen = record({ review: { ...record().review, category_id: "c2" } });
  assert.deepEqual(buildReviewPatch(chosen, { ...reviewFormFrom(chosen), category_id: "" }), { category_id: null });
});

test("a rule says what it matches and how many unposted rows it categorizes", () => {
  const rule = { id: "v1", scope_id: "default-personal", match_text: "tim hortons", match_kind: "merchant", category_id: "c1",
    category_name: "Restaurants & Coffee", category_active: true, is_active: true, pending_matches: 3, updated_at: "" } as VendorRule;
  assert.equal(ruleSummary(rule), "Descriptions starting with “tim hortons” → Restaurants & Coffee · 3 unposted rows");
  assert.equal(ruleSummary({ ...rule, match_kind: "exact", match_text: "x #1", pending_matches: 1 }), "Exactly “x #1” → Restaurants & Coffee · 1 unposted row");
  assert.equal(ruleSummary({ ...rule, category_active: false, pending_matches: 0 }),
    "Descriptions starting with “tim hortons” → Restaurants & Coffee (category inactive: rule not applied)");
  assert.equal(ruleSummary({ ...rule, match_text: "c-idp", prefix_only: true, pending_matches: 0 }),
    "“c-idp” is only the bank's card-purchase code, not a merchant: this rule no longer matches anything. Edit it to the merchant's name, or stop it.");
  assert.equal(categoryLabel({ id: "c1", name: "Meals", source: "rule", rule_id: "v1", rule_match: "tim hortons" }), "Meals (vendor rule)");
});

test("a rule is learned only when a category is newly chosen and remembering is on", () => {
  assert.equal(rememberWanted({ category_id: "c2" }, true), true);
  assert.equal(rememberWanted({ category_id: "c2" }, false), false);
  assert.equal(rememberWanted({ category_id: null }, true), false); // clearing a category teaches nothing
  assert.equal(rememberWanted({ account_id: "a2" }, true), false); // saving other fields never re-creates a stopped rule
});

test("choosing a category is a one-row exception when a rule or the list already categorized the row", () => {
  const base = { id: null, name: null, source: null, rule_id: null, rule_match: null, overrides: null } as const;
  assert.equal(rememberDefault({ ...base }), true); // uncategorized: teach the app
  assert.equal(rememberDefault({ ...base, id: "c1", name: "Fuel", source: "builtin", rule_match: "esso" }), false);
  assert.equal(rememberDefault({ ...base, id: "c1", name: "Coffee", source: "rule", rule_id: "v1", rule_match: "tim hortons" }), false);
  assert.equal(rememberDefault({ ...base, id: "c2", name: "Treats", source: "user", overrides: { name: "Coffee", source: "rule", match: "tim hortons" } }), false);
  assert.equal(rememberDefault({ ...base, id: "c2", name: "Treats", source: "user" }), true);
});

test("an exception says so and names what it replaces", () => {
  const exception = { id: "c2", name: "Restaurants & Coffee", source: "user", rule_id: null, rule_match: null,
    overrides: { name: "Fuel", source: "builtin", match: "esso" } } as const;
  assert.equal(categoryLabel(exception), "Restaurants & Coffee (exception)");
  assert.equal(exceptionText(exception), "Exception for this row only: the built-in list (“esso”) gives Fuel, and still does for other rows.");
  assert.equal(exceptionText({ ...exception, overrides: { name: "Coffee", source: "rule", match: "tim hortons" } }),
    "Exception for this row only: your rule (“tim hortons”) gives Coffee, and still does for other rows.");
  assert.equal(exceptionText({ ...exception, overrides: null }), null);
});

test("a typed merchant name needs at least three letters", () => {
  assert.equal(validateMerchantText("  Tabriz Catering "), null);
  assert.equal(validateMerchantText("7-Eleven"), null);
  for (const bad of ["", "ab", "  ", "12345", "a1-b2"]) assert.match(validateMerchantText(bad) ?? "", /at least 3 letters/);
});

test("a rule a shorter rule already covers says it is not needed", () => {
  const rule: VendorRule = { id: "v1", scope_id: "s", match_text: "aliexpress toronto", match_kind: "merchant", category_id: "c1", category_name: "Shopping",
    category_active: true, is_active: true, pending_matches: 0, covered_by: "aliexpress", updated_at: "" };
  assert.equal(ruleSummary(rule), "Not needed: “aliexpress” already gives Shopping to these descriptions.");
  assert.equal(coveredRulesText(3), "Stop 3 rules a shorter rule already covers");
  assert.equal(coveredRulesText(1), "Stop 1 rule a shorter rule already covers");
});
