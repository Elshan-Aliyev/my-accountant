// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  NO_FILTER, categoryChangePath, createRegisterLoader, matchingIdsPath, pageSelection, registerPath, registerStatus,
  saveBody, saveConfirmText, saveResultText, selectionText, shownCategory, stageCategory, toggleIds, unsavedText,
  type RegisterItem, type RegisterPage, type RegisterView,
} from "../../src/register.ts";

test("filters are added to the register path only when set, and encoded", () => {
  assert.equal(registerPath("s", 1, 50, NO_FILTER), "/scopes/s/transactions?page=1&page_size=50");
  assert.equal(registerPath("s", 2, 50, { ...NO_FILTER, search: "  Khorak & Co ", category: "none" }),
    "/scopes/s/transactions?page=2&page_size=50&search=Khorak+%26+Co&category=none");
  assert.equal(matchingIdsPath("s", { ...NO_FILTER, search: "khorak" }), "/scopes/s/transactions/ids?search=khorak");
  assert.equal(categoryChangePath("my scope"), "/scopes/my%20scope/transactions/category");
});

test("an empty filtered result says nothing matches, not that the ledger is empty", () => {
  const data: RegisterPage = { scope_id: "s", columns: [], page: 1, page_size: 50, total: 0, items: [] };
  const view: RegisterView = { scopeId: "s", page: 1, data, loading: false, error: "", filter: { ...NO_FILTER, search: "khorak" } };
  assert.equal(registerStatus(view), "No posted transactions match this search or filter.");
  assert.equal(registerStatus({ ...view, filter: NO_FILTER }), "No posted transactions in this scope yet.");
});

test("page selection is none, some or all of the rows on the page", () => {
  assert.equal(pageSelection(new Set(), ["a", "b"]), "none");
  assert.equal(pageSelection(new Set(["a", "z"]), ["a", "b"]), "some");
  assert.equal(pageSelection(new Set(["a", "b"]), ["a", "b"]), "all");
  assert.equal(pageSelection(new Set(["a"]), []), "none");
});

test("toggling a page adds every row, and toggling again removes only that page's rows", () => {
  const selected = toggleIds(new Set(["x"]), ["a", "b"], true);
  assert.deepEqual([...selected].sort(), ["a", "b", "x"]);
  assert.deepEqual([...toggleIds(selected, ["a", "b"], false)], ["x"]);
});

test("the selection line counts the selected rows against the matches", () => {
  assert.equal(selectionText(0, 28), "");
  assert.equal(selectionText(1, 28), "1 transaction selected");
  assert.equal(selectionText(3, 28), "3 transactions selected");
  assert.equal(selectionText(28, 28), "All 28 matching transactions selected");
});

const original = new Map([["a", ""], ["b", "groceries"], ["c", "fuel"]]);

test("staging a category records only real changes, and going back to the original removes it", () => {
  let pending = stageCategory(new Map(), ["a", "b"], "groceries", original);
  assert.deepEqual([...pending], [["a", "groceries"]]);
  pending = stageCategory(pending, ["c"], "", original);
  assert.deepEqual([...pending], [["a", "groceries"], ["c", ""]]);
  pending = stageCategory(pending, ["a"], "", original);
  assert.deepEqual([...pending], [["c", ""]]);
  assert.deepEqual([...stageCategory(new Map(), ["unknown"], "fuel", original)], [["unknown", "fuel"]]);
});

test("a row shows its unsaved category until it is saved", () => {
  const item = { id: "b", category_id: "groceries" } as RegisterItem;
  assert.equal(shownCategory(new Map(), item), "groceries");
  assert.equal(shownCategory(new Map([["b", ""]]), item), "");
  assert.equal(shownCategory(new Map(), { ...item, category_id: null }), "");
});

test("the save body lists each change, with null for uncategorized", () => {
  assert.deepEqual(saveBody(new Map([["a", "groceries"], ["c", ""]]), true), {
    changes: [{ transaction_id: "a", category_id: "groceries" }, { transaction_id: "c", category_id: null }], remember: true,
  });
});

test("the unsaved, confirmation and result texts", () => {
  assert.equal(unsavedText(0), "");
  assert.equal(unsavedText(1), "1 unsaved change");
  assert.equal(unsavedText(12), "12 unsaved changes");
  assert.equal(saveConfirmText(12, false), "Save the category changes to 12 posted transactions? Amounts, dates and tax stay as posted.");
  assert.equal(saveConfirmText(1, true),
    "Save the category change to 1 posted transaction? Amounts, dates and tax stay as posted. Future imports from the same merchants will also get these categories.");
  assert.equal(saveResultText({ changed: 12, unchanged: 0, rules_saved: 0 }), "Saved: 12 transactions changed.");
  assert.equal(saveResultText({ changed: 1, unchanged: 2, rules_saved: 3 }),
    "Saved: 1 transaction changed (2 already had their category). Saved 3 rules for future imports.");
});

test("a new filter reloads page 1 with that filter, and switching scope clears it", async () => {
  const calls: { scope: string; page: number; search: string }[] = [];
  const views: RegisterView[] = [];
  const loader = createRegisterLoader((scope, page, _signal, filter) => {
    calls.push({ scope, page, search: filter.search });
    return Promise.resolve({ scope_id: scope, columns: [], page, page_size: 50, total: 0, items: [] });
  }, (view) => views.push(view));
  await loader.switchScope("s");
  await loader.goTo(3);
  await loader.setFilter({ ...NO_FILTER, search: "khorak" });
  assert.deepEqual(calls.at(-1), { scope: "s", page: 1, search: "khorak" });
  assert.equal(views.at(-1)?.filter.search, "khorak");
  await loader.reload();
  assert.deepEqual(calls.at(-1), { scope: "s", page: 1, search: "khorak" });
  await loader.switchScope("t");
  assert.deepEqual(calls.at(-1), { scope: "t", page: 1, search: "" });
});
