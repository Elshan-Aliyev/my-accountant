// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  amountText, createTransferLoader, decisionRequest, gapText, legText, transfersPath, transfersStatus, undoPath,
  type TransferCandidate, type TransferList, type TransferView,
} from "../../src/transfers.ts";

const CANDIDATE: TransferCandidate = {
  out: { transaction_id: "w1", date: "2026-06-01", account_id: "a1", account_name: "Synthetic Chequing", description: "Synthetic Online Transfer" },
  in: { transaction_id: "d1", date: "2026-06-02", account_id: "a2", account_name: "Synthetic Savings", description: "" },
  amount_minor: 50000, currency: "CAD", days_apart: 1, ambiguous: false,
};

function list(scope: string, candidates: TransferCandidate[] = [], confirmed: TransferList["confirmed"] = []): TransferList {
  return { scope_id: scope, window_days: 3, candidates, confirmed, dismissed: [] };
}

test("decisions send the pair as money out then money in, to the right endpoint", () => {
  assert.equal(transfersPath("a b"), "/scopes/a%20b/transfers");
  assert.deepEqual(decisionRequest("s", CANDIDATE, "confirm"),
    { path: "/scopes/s/transfers", body: JSON.stringify({ out_transaction_id: "w1", in_transaction_id: "d1" }) });
  assert.equal(decisionRequest("s", CANDIDATE, "dismiss").path, "/scopes/s/transfers/dismissals");
  assert.equal(undoPath("s", "l/1"), "/scopes/s/transfers/l%2F1/undo");
});

test("legs, amounts and gaps read clearly", () => {
  assert.equal(legText(CANDIDATE.out), "2026-06-01 · Synthetic Chequing · Synthetic Online Transfer");
  assert.equal(legText(CANDIDATE.in), "2026-06-02 · Synthetic Savings · —");
  assert.equal(amountText(CANDIDATE), "500.00 CAD");
  assert.deepEqual([gapText(0), gapText(1), gapText(3)], ["same day", "1 day apart", "3 days apart"]);
});

test("status text separates nothing-to-review from loading and errors", () => {
  const view: TransferView = { scopeId: "s", data: list("s"), loading: false, error: "" };
  assert.equal(transfersStatus(view), "No possible transfers between this scope's accounts.");
  assert.equal(transfersStatus({ ...view, data: list("s", [CANDIDATE]) }), "");
  const link = { id: "l", status: "confirmed" as const, out: CANDIDATE.out, in: CANDIDATE.in, amount_minor: 1, currency: "CAD", updated_at: "" };
  assert.equal(transfersStatus({ ...view, data: list("s", [], [link]) }), "No possible transfers await review.");
  assert.equal(transfersStatus({ ...view, loading: true }), "Loading transfers…");
  assert.equal(transfersStatus({ ...view, error: "Transfer resource not found" }), "Transfers could not be loaded: Transfer resource not found");
});

test("a late answer for the previous scope never replaces the current one", async () => {
  const pending: Array<{ scope: string; resolve: (l: TransferList) => void }> = [];
  const views: TransferView[] = [];
  const loader = createTransferLoader((scope) => new Promise((resolve) => pending.push({ scope, resolve })), (v) => views.push(v));
  void loader.switchScope("personal");
  void loader.switchScope("business");
  assert.deepEqual([views.at(-1)?.scopeId, views.at(-1)?.data], ["business", null]);
  pending[0].resolve(list("personal", [CANDIDATE]));
  await Promise.resolve();
  assert.equal(views.at(-1)?.data, null);
  pending[1].resolve(list("business"));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual([views.at(-1)?.scopeId, views.at(-1)?.data?.candidates.length, views.at(-1)?.loading], ["business", 0, false]);
});
