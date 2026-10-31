// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { categoryLabel } from "../../src/categories.ts";
import { entryDetail, filterEntries, merchantListSummary, type MerchantEntry, type MerchantListState } from "../../src/merchantList.ts";

const entry = (key: string, category: string, overrides: Partial<MerchantEntry> = {}): MerchantEntry =>
  ({ key, category, default_category: category, category_id: null, custom: false, match: "prefix", category_available: true, excluded: false,
    pending_matches: 0, ...overrides });

const state = (overrides: Partial<MerchantListState> = {}): MerchantListState => ({
  scope_id: "default-personal", enabled: true, version: "v", entry_count: 3, entries_without_category: 0,
  entries: [entry("tim hortons", "Restaurants & Coffee", { pending_matches: 2 }), entry("esso", "Fuel", { pending_matches: 1 }),
    entry("rogers", "Phone & Internet", { match: "exact", excluded: true })],
  ...overrides,
});

test("a list suggestion reads as coming from the built-in list", () => {
  assert.equal(categoryLabel({ id: "c1", name: "Fuel", source: "builtin", rule_id: null, rule_match: "esso" }), "Fuel (built-in list)");
});

test("entries can be searched by merchant or category", () => {
  const entries = state().entries;
  assert.deepEqual(filterEntries(entries, "  TIM ").map((e) => e.key), ["tim hortons"]);
  assert.deepEqual(filterEntries(entries, "fuel").map((e) => e.key), ["esso"]);
  assert.equal(filterEntries(entries, "").length, 3);
});

test("the summary says whether the list is in use and what it does now", () => {
  assert.equal(merchantListSummary(state({ enabled: false })), "Off in this scope. 3 merchants are listed; nothing is categorized by the list.");
  assert.equal(merchantListSummary(state()), "On: 3 unposted rows are categorized by the list. 1 merchant switched off.");
  assert.equal(merchantListSummary(state({ entries_without_category: 2 })),
    "On: 3 unposted rows are categorized by the list. 1 merchant switched off. 2 merchants have no matching category in this scope (add the starter categories).");
});

test("the summary counts the user's own merchants and changed categories", () => {
  const own = state({ entries: [entry("synthetic deli", "Groceries", { custom: true, default_category: null, category_id: "c1" }),
    entry("esso", "Eating out", { default_category: "Fuel", category_id: "c2", pending_matches: 1 })] });
  assert.equal(merchantListSummary(own), "On: 1 unposted row is categorized by the list. 1 merchant of your own, 1 built-in merchant with your category.");
});

test("each entry says where its category comes from", () => {
  assert.equal(entryDetail(entry("esso", "Fuel", { pending_matches: 2 }), true), "→ Fuel · 2 unposted rows");
  assert.equal(entryDetail(entry("esso", "Fuel", { pending_matches: 2 }), false), "→ Fuel");
  assert.equal(entryDetail(entry("esso", "Eating out", { default_category: "Fuel", category_id: "c2" }), true), "→ Eating out (built-in: Fuel)");
  assert.equal(entryDetail(entry("synthetic deli", "Groceries", { custom: true, default_category: null, category_id: "c1" }), true), "→ Groceries · your merchant");
  assert.equal(entryDetail(entry("rogers", "Phone & Internet", { match: "exact" }), true), "→ Phone & Internet · exact name only");
  assert.equal(entryDetail(entry("x", "Treats", { category_available: false, custom: true }), true), "→ Treats (no such active category in this scope) · your merchant");
});
