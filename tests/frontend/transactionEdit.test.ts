// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { NO_FILTER, isFiltered, registerPath, type RegisterItem } from "../../src/register.ts";
import { asPostedText, categorySource, editBody, editDraft, editPath, useLabel, type EditDraft } from "../../src/transactionEdit.ts";

function item(overrides: Partial<RegisterItem> = {}): RegisterItem {
  return {
    id: "t1", cells: ["2026-02-01", "Synthetic", "Synthetic Khorak", null, null, 2500, 0, null, null, null, "undetermined", null],
    currency: "CAD", account_id: "a1", account_name: "Synthetic Chequing", source_record_id: "r1", direction: "debit",
    category_source: null, use_type: "personal", flagged: false, flag_note: null, edited: false, as_posted: null, ...overrides,
  };
}

test("the register can show only flagged rows, or only business or personal ones", () => {
  assert.equal(registerPath("s", 1, 50, { ...NO_FILTER, flagged: true }), "/scopes/s/transactions?page=1&page_size=50&flagged=true");
  assert.equal(registerPath("s", 1, 50, { ...NO_FILTER, use: "business" }), "/scopes/s/transactions?page=1&page_size=50&use=business");
  assert.equal(isFiltered({ ...NO_FILTER, flagged: true }), true);
  assert.equal(isFiltered({ ...NO_FILTER, use: "personal" }), true);
  assert.equal(isFiltered(NO_FILTER), false);
});

test("each category source has its own look and explanation; uncategorized has none", () => {
  assert.deepEqual(categorySource("user"), { className: "source-user", title: "Category chosen by you" });
  assert.deepEqual(categorySource("rule"), { className: "source-rule", title: "Category set automatically by a vendor rule" });
  assert.deepEqual(categorySource("builtin"), { className: "source-builtin", title: "Category set automatically by the merchant list" });
  assert.equal(categorySource(null), null);
});

test("the B/P pill shows one letter and says what a click does", () => {
  assert.deepEqual(useLabel("business"), { letter: "B", title: "Business. Click to mark as personal.", next: "personal" });
  assert.deepEqual(useLabel("personal"), { letter: "P", title: "Personal. Click to mark as business.", next: "business" });
});

test("the edit form starts from the row's current values in dollars", () => {
  assert.deepEqual(editDraft(item()), { transaction_date: "2026-02-01", description: "Synthetic Khorak", amount: "25.00", direction: "debit" });
  assert.deepEqual(editDraft(item({ cells: ["2026-02-02", "S", "Refund", null, null, 0, 905, null, null, null, "undetermined", null], direction: "credit" })),
    { transaction_date: "2026-02-02", description: "Refund", amount: "9.05", direction: "credit" });
});

test("only changed fields are sent, and a bad value is explained instead", () => {
  const draft: EditDraft = editDraft(item());
  assert.deepEqual(editBody(item(), draft), { problem: "Nothing has changed." });
  assert.deepEqual(editBody(item(), { ...draft, amount: "$1,026.5", description: " Synthetic Khorak " }), { body: { amount_minor: 102650 } });
  assert.deepEqual(editBody(item(), { ...draft, direction: "credit", transaction_date: "2026-02-03" }),
    { body: { transaction_date: "2026-02-03", direction: "credit" } });
  assert.deepEqual(editBody(item(), { ...draft, amount: "0" }), { problem: "The amount must be more than zero, like 45.20." });
  assert.deepEqual(editBody(item(), { ...draft, amount: "abc" }), { problem: "The amount must be more than zero, like 45.20." });
  assert.deepEqual(editBody(item(), { ...draft, description: "  " }), { problem: "The description cannot be empty." });
  assert.deepEqual(editBody(item(), { ...draft, transaction_date: "" }), { problem: "Choose a date." });
});

test("an edited row says what it was when posted", () => {
  assert.equal(asPostedText(item()), "");
  assert.equal(asPostedText(item({ edited: true, currency: "CAD",
    as_posted: { transaction_date: "2026-01-31", description: "Synthetic Original", amount_minor: 2400, direction: "debit" } })),
  "Edited. As posted: 2026-01-31 · Synthetic Original · money out 24.00 CAD");
});

test("edits go to the transaction's own address", () => {
  assert.equal(editPath("scope one", "t/1"), "/scopes/scope%20one/transactions/t%2F1");
});
