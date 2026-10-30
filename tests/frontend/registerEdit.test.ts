// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  NO_FILTER, categoryChangeBody, categoryChangeConfirmText, categoryChangePath, categoryChangeResultText, createRegisterLoader,
  matchingIdsPath, pageSelection, registerPath, registerStatus, selectionText, toggleIds,
  type RegisterPage, type RegisterView,
} from "../../src/register.ts";

test("filters are added to the register path only when set, and encoded", () => {
  assert.equal(registerPath("s", 1, 50, NO_FILTER), "/scopes/s/transactions?page=1&page_size=50");
  assert.equal(registerPath("s", 2, 50, { search: "  Khorak & Co ", category: "none" }),
    "/scopes/s/transactions?page=2&page_size=50&search=Khorak+%26+Co&category=none");
  assert.equal(matchingIdsPath("s", { search: "khorak", category: "" }), "/scopes/s/transactions/ids?search=khorak");
  assert.equal(categoryChangePath("my scope"), "/scopes/my%20scope/transactions/category");
});

test("an empty filtered result says nothing matches, not that the ledger is empty", () => {
  const data: RegisterPage = { scope_id: "s", columns: [], page: 1, page_size: 50, total: 0, items: [] };
  const view: RegisterView = { scopeId: "s", page: 1, data, loading: false, error: "", filter: { search: "khorak", category: "" } };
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

test("the change body sends null for uncategorized and never remembers it", () => {
  assert.deepEqual(categoryChangeBody(["a", "b"], "c1", true), { transaction_ids: ["a", "b"], category_id: "c1", remember: true });
  assert.deepEqual(categoryChangeBody(["a"], "", true), { transaction_ids: ["a"], category_id: null, remember: false });
});

test("the confirmation names the count and the category, and what stays as posted", () => {
  assert.equal(categoryChangeConfirmText(28, "Groceries", false),
    "Set the category of 28 posted transactions to “Groceries”? Amounts, dates and tax stay as posted.");
  assert.equal(categoryChangeConfirmText(1, null, false),
    "Make 1 posted transaction uncategorized? Amounts, dates and tax stay as posted.");
  assert.match(categoryChangeConfirmText(2, "Groceries", true), /Future imports from the same merchants will also get “Groceries”\.$/);
});

test("the result says what changed, what already had it, and rules saved", () => {
  assert.equal(categoryChangeResultText({ changed: 26, unchanged: 2, rules_saved: 1 }, "Groceries"),
    "“Groceries” set on 26 transactions (2 already had it). Saved 1 rule for future imports.");
  assert.equal(categoryChangeResultText({ changed: 1, unchanged: 0, rules_saved: 0 }, null), "1 transaction is now uncategorized.");
  assert.equal(categoryChangeResultText({ changed: 0, unchanged: 3, rules_saved: 0 }, "Fuel"), "Nothing changed: all 3 already had “Fuel”.");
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
  await loader.setFilter({ search: "khorak", category: "" });
  assert.deepEqual(calls.at(-1), { scope: "s", page: 1, search: "khorak" });
  assert.equal(views.at(-1)?.filter.search, "khorak");
  await loader.reload();
  assert.deepEqual(calls.at(-1), { scope: "s", page: 1, search: "khorak" });
  await loader.switchScope("t");
  assert.deepEqual(calls.at(-1), { scope: "t", page: 1, search: "" });
});
