// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { KIND_LABELS, applyConfirmText, appliedText, checkPath, findingsSummary, tidyPath, type RuleFinding } from "../../src/ruleCheck.ts";

function finding(id: string, kind: RuleFinding["kind"]): RuleFinding {
  return { id, kind, title: "t", detail: "d", before: ["a → X"], after: [] };
}

test("every kind of finding has a plain label", () => {
  assert.deepEqual(Object.keys(KIND_LABELS).sort(), ["combine", "disagrees", "inactive_category", "merchant_clash", "redundant"]);
});

test("the summary counts findings by kind, most common first", () => {
  const findings = [finding("1", "redundant"), finding("2", "redundant"), finding("3", "combine")];
  assert.equal(findingsSummary(findings), "3 rules to tidy: 2 do nothing extra, 1 can be combined");
  assert.equal(findingsSummary([]), "Your rules are tidy. Nothing to fix.");
});

test("confirm and result texts", () => {
  assert.equal(applyConfirmText(1), "Apply 1 fix to your rules? Rules that are replaced are stopped, not deleted, and stay in the history.");
  assert.equal(applyConfirmText(3), "Apply 3 fixes to your rules? Rules that are replaced are stopped, not deleted, and stay in the history.");
  assert.equal(appliedText(2), "2 fixes applied.");
  assert.equal(checkPath("a b"), "/scopes/a%20b/rules/check");
  assert.equal(tidyPath("a b"), "/scopes/a%20b/rules/tidy");
});
