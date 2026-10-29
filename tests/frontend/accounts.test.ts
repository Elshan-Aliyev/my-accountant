// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { ACCOUNT_INVALID, accountNumberKey, accountWithNumber, applyAccountChange, errorDetailMessage, validateAccountName, validateAccountNumber, type Account } from "../../src/accounts.ts";
import { createHistoryLoader, type HistoryView } from "../../src/historyLoader.ts";

function account(id: string, scope_id: string, overrides: Partial<Account> = {}): Account {
  return {
    id, scope_id, name: `Synthetic ${id}`, account_type: "chequing", account_type_label: "Chequing", currency: "CAD",
    account_number: null, is_active: true, created_at: "2026-10-27T00:00:00.000Z", updated_at: "2026-10-27T00:00:00.000Z", ...overrides,
  };
}

test("account names follow the server's rules", () => {
  assert.equal(validateAccountName("  Synthetic   Chequing "), null);
  assert.match(validateAccountName("   ") ?? "", /1 to 80/);
  assert.match(validateAccountName("x".repeat(81)) ?? "", /1 to 80/);
  assert.match(validateAccountName("Bad\u0007Name") ?? "", /1 to 80/);
});

test("a created account is added to its own scope's list, in server order", () => {
  const view: HistoryView<Account> = { scopeId: "default-personal", items: [account("b", "default-personal")], loading: false };
  const next = applyAccountChange(view, account("a", "default-personal", { name: "Synthetic A" }));
  assert.deepEqual(next.items.map((item) => item.id), ["a", "b"]);
});

test("an edited or deactivated account replaces its row; inactive accounts sort last", () => {
  const view: HistoryView<Account> = {
    scopeId: "default-business", loading: false,
    items: [account("a", "default-business", { name: "Synthetic A" }), account("b", "default-business", { name: "Synthetic B" })],
  };
  const deactivated = applyAccountChange(view, account("a", "default-business", { name: "Synthetic A", is_active: false }));
  assert.deepEqual(deactivated.items.map((item) => [item.id, item.is_active]), [["b", true], ["a", false]]);
  const renamed = applyAccountChange(view, account("b", "default-business", { name: "Synthetic Renamed" }));
  assert.equal(renamed.items.find((item) => item.id === "b")?.name, "Synthetic Renamed");
});

test("a result for another scope never enters the shown list", () => {
  const view: HistoryView<Account> = { scopeId: "default-business", items: [account("b1", "default-business")], loading: false };
  assert.equal(applyAccountChange(view, account("p1", "default-personal")), view);
});

test("server validation errors are shown as readable text, never raw objects", () => {
  assert.equal(errorDetailMessage("An account with this name already exists in this accounting scope.", 409),
    "An account with this name already exists in this accounting scope.");
  assert.equal(errorDetailMessage([{ loc: ["body", "currency"], msg: "Input should be 'CAD'", type: "literal_error" }], 422,
    ACCOUNT_INVALID), "Please check the account name, type and currency.");
  assert.equal(errorDetailMessage(undefined, 500), "Request failed (500)");
});

test("switching scope clears the account list and ignores a stale response", async () => {
  const pending: { scope: string; resolve: (items: Account[]) => void }[] = [];
  const views: HistoryView<Account>[] = [];
  const loader = createHistoryLoader<Account>(
    (scope) => new Promise((resolve) => pending.push({ scope, resolve })), (view) => views.push(view));
  const personalLoad = loader.switchScope("default-personal");
  const businessLoad = loader.switchScope("default-business");
  assert.deepEqual(views[views.length - 1], { scopeId: "default-business", items: [], loading: true });
  pending[1].resolve([account("b1", "default-business")]);
  await businessLoad;
  pending[0].resolve([account("p1", "default-personal")]);
  await personalLoad;
  assert.deepEqual(views[views.length - 1].items.map((item) => item.id), ["b1"]);
});

test("account numbers follow the server's rules", () => {
  assert.equal(validateAccountNumber("5446 12XX XXXX 0897"), null);
  assert.equal(validateAccountNumber("  01234-5678901 "), null);
  assert.equal(validateAccountNumber(""), null); // optional
  for (const bad of ["12", "XXXX XXXX", "5446/0897", "5446\n0897", "1".repeat(41), "５４４６ 0897"]) {
    assert.match(validateAccountNumber(bad) ?? "", /account number/, bad);
  }
});

test("account numbers match regardless of spaces, dashes and case", () => {
  assert.equal(accountNumberKey(" 5446-12xx XXXX 0897 "), "544612XXXXXX0897");
  const card = account("c", "default-personal", { account_number: "5446 12XX XXXX 0897" });
  const plain = account("p", "default-personal", { account_number: null });
  assert.equal(accountWithNumber([plain, card], "544612xxxxxx0897")?.id, "c");
  assert.equal(accountWithNumber([plain, card], "9999"), undefined);
  assert.equal(accountWithNumber([plain, card], null), undefined);
});
