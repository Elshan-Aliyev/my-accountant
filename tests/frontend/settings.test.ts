// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { SETTINGS_TABS, settingsHash, viewFromHash } from "../../src/settings.ts";

test("settings tabs are reached by their hash; anything else is the workspace", () => {
  assert.deepEqual(viewFromHash("#settings/categories"), { view: "settings", tab: "categories", anchor: null });
  assert.deepEqual(viewFromHash("#settings/tax"), { view: "settings", tab: "tax", anchor: null });
  assert.deepEqual(viewFromHash("#settings"), { view: "settings", tab: "accounts", anchor: null });
  assert.deepEqual(viewFromHash("#settings/unknown"), { view: "settings", tab: "accounts", anchor: null });
  assert.deepEqual(viewFromHash("#transfers"), { view: "workspace", tab: null, anchor: "transfers" });
  assert.deepEqual(viewFromHash(""), { view: "workspace", tab: null, anchor: null });
});

test("every tab has a label and a hash that leads back to it", () => {
  assert.deepEqual(SETTINGS_TABS.map((tab) => tab.id), ["accounts", "categories", "tax", "preferences"]);
  for (const tab of SETTINGS_TABS) {
    assert.ok(tab.label);
    assert.equal(viewFromHash(settingsHash(tab.id)).tab, tab.id);
  }
});
