// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { NO_FILTER, isFiltered, registerPath } from "../../src/register.ts";
import {
  dismissUntickedText, duplicatesPath, initialTicks, removeConfirmText, removeProblem, removedResultText, summaryText, tickExtras,
  untickedGroups, type DuplicateGroup,
} from "../../src/duplicates.ts";

function group(ids: string[], keep: string, remove: string[], confidence: "likely" | "possible" = "likely", transfer: string[] = []): DuplicateGroup {
  return { confidence, similarity: 100, keep_id: keep, remove_ids: remove,
    items: ids.map((id) => ({ id, transaction_date: "2026-03-02", description: `Synthetic ${id}`, account_name: "Synthetic", currency: "CAD",
      direction: "debit", amount_minor: 1000, category: null, category_source: null, in_transfer: transfer.includes(id) })) };
}

test("the suggested extra copies start ticked", () => {
  const groups = [group(["a", "b"], "a", ["b"]), group(["c", "d"], "c", [], "possible")];
  assert.deepEqual([...initialTicks(groups)], ["b"]);
});

test("one click ticks every copy but the kept one, never a transfer", () => {
  const g = group(["a", "b", "c"], "a", [], "possible", ["c"]);
  assert.deepEqual([...tickExtras(new Set(["x"]), g)].sort(), ["b", "x"]);
});

test("every copy of a group can never be removed", () => {
  const groups = [group(["a", "b"], "a", ["b"])];
  assert.equal(removeProblem(groups, new Set(["b"])), "");
  assert.equal(removeProblem(groups, new Set()), "Tick the copies to remove first.");
  assert.equal(removeProblem(groups, new Set(["a", "b"])), "Every copy in a group is ticked. Keep at least one in each group.");
});

test("groups with nothing ticked can all be marked not duplicates at once", () => {
  const groups = [group(["a", "b"], "a", ["b"]), group(["c", "d"], "c", [], "possible"), group(["e", "f"], "e", [], "possible")];
  assert.deepEqual(untickedGroups(groups, new Set(["b"])).map((g) => g.keep_id), ["c", "e"]);
  assert.equal(dismissUntickedText(2), "Mark the 2 groups with nothing ticked as not duplicates? They will not be suggested again.");
  assert.equal(dismissUntickedText(1), "Mark the 1 group with nothing ticked as not duplicates? It will not be suggested again.");
});

test("texts count groups and copies plainly", () => {
  const groups = [group(["a", "b"], "a", ["b"]), group(["c", "d"], "c", [], "possible")];
  assert.equal(summaryText(groups, new Set(["b"])), "1 likely and 1 possible group · 1 copy ticked for removal");
  assert.equal(summaryText([], new Set()), "No duplicates found.");
  assert.equal(removeConfirmText(3), "Remove 3 duplicate copies from the ledger? They are kept in the history and can be restored with Show removed.");
  assert.equal(removedResultText(1), "1 duplicate copy removed. It can be restored with Show removed.");
});

test("the register can show the removed transactions instead of the ledger", () => {
  assert.equal(registerPath("s", 1, 50, { ...NO_FILTER, removed: true }), "/scopes/s/transactions?page=1&page_size=50&removed=true");
  assert.equal(isFiltered({ ...NO_FILTER, removed: true }), true);
  assert.equal(duplicatesPath("s 1"), "/scopes/s%201/duplicates");
});
