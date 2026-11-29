// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { PAGES, TABS, pageHash, settingsHash, viewFromHash } from "../../src/settings.ts";

test("each page and tab is reached by its hash; a page without a tab opens its first tab", () => {
  assert.deepEqual(viewFromHash("#inbox"), { page: "inbox", tab: null, anchor: null });
  assert.deepEqual(viewFromHash("#transactions"), { page: "transactions", tab: null, anchor: null });
  assert.deepEqual(viewFromHash("#reports"), { page: "reports", tab: "overview", anchor: null });
  assert.deepEqual(viewFromHash("#reports/period"), { page: "reports", tab: "period", anchor: null });
  assert.deepEqual(viewFromHash("#rules/merchants"), { page: "rules", tab: "merchants", anchor: null });
  assert.deepEqual(viewFromHash("#settings/tax"), { page: "settings", tab: "tax", anchor: null });
  assert.deepEqual(viewFromHash("#settings/unknown"), { page: "settings", tab: "accounts", anchor: null });
});

test("no hash or an unknown one opens the inbox", () => {
  assert.deepEqual(viewFromHash(""), { page: "inbox", tab: null, anchor: null });
  assert.deepEqual(viewFromHash("#nowhere"), { page: "inbox", tab: null, anchor: null });
});

test("links from earlier versions (and To do items) still lead to the right place", () => {
  assert.deepEqual(viewFromHash("#todo"), { page: "inbox", tab: null, anchor: null });
  assert.deepEqual(viewFromHash("#imports"), { page: "inbox", tab: null, anchor: "imports" });
  assert.deepEqual(viewFromHash("#transaction-register"), { page: "transactions", tab: null, anchor: null });
  assert.deepEqual(viewFromHash("#transfers"), { page: "reports", tab: "transfers", anchor: null });
  assert.deepEqual(viewFromHash("#charts"), { page: "reports", tab: "overview", anchor: null });
  assert.deepEqual(viewFromHash("#category-summary"), { page: "reports", tab: "category", anchor: null });
  assert.deepEqual(viewFromHash("#period-summary"), { page: "reports", tab: "period", anchor: null });
});

test("every page and tab has a label and a hash that leads back to it", () => {
  assert.deepEqual(PAGES.map((page) => page.id), ["inbox", "transactions", "reports", "rules", "settings"]);
  for (const page of PAGES) {
    assert.ok(page.label);
    assert.equal(viewFromHash(pageHash(page.id)).page, page.id);
    for (const tab of TABS[page.id] ?? []) {
      assert.ok(tab.label);
      assert.deepEqual(viewFromHash(pageHash(page.id, tab.id)), { page: page.id, tab: tab.id, anchor: null });
    }
  }
  assert.equal(settingsHash("preferences"), "#settings/preferences");
});
