// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  NO_FILTER, REGISTER_COLUMNS, registerAmountText, createRegisterLoader, signedAmountMinor, formatSignedMinor, pageCount, registerPath, registerStatus, toRegisterRow,
  type RegisterItem, type RegisterPage, type RegisterView,
} from "../../src/register.ts";

const COLUMNS = ["Date", "Payment Source", "Description", "Expense Category", "Tax category", "Withdrawal (HST)", "Deposit (HST)",
  "Withdrawal (-HST)", "Deposit (-HST)", "HST Amount $", "HST", "Net Amount"];

function item(cells: RegisterItem["cells"], overrides: Partial<RegisterItem> = {}): RegisterItem {
  return { id: "t1", cells, currency: "CAD", account_id: "a1", account_name: "Synthetic Chequing", source_record_id: "r1", ...overrides };
}

function page(scope: string, n: number, ids: string[], total = 120): RegisterPage {
  return { scope_id: scope, columns: COLUMNS, page: n, page_size: 50, total,
    items: ids.map((id) => item(["2026-02-01", "Synthetic", id, null, null, 100, 0, null, null, null, "undetermined", null], { id })) };
}

test("the register has exactly the twelve columns in the required order", () => {
  assert.deepEqual([...REGISTER_COLUMNS], COLUMNS);
});

test("a posted row maps to twelve cells and unknown values stay visibly unknown", () => {
  const row = toRegisterRow(item(["2026-02-01", "Synthetic Chequing", "Synthetic Clean Rent", null, null, 70000, 0, null, null, null, "undetermined", null]));
  assert.deepEqual(row, ["Feb 1, 2026", "Synthetic Chequing", "Synthetic Clean Rent", "Uncategorized", "—",
    "700.00 CAD", "0.00 CAD", "—", "—", "—", "Undetermined", "—"]);
  assert.equal(row.length, 12);
});

test("stored tax values and categories are shown as stored", () => {
  const row = toRegisterRow(item(["2026-04-01", "Synthetic", "Synthetic Taxed", "Synthetic Supplies", "Taxable", 11300, 0, 10000, 0, 1300, "included", -10000], { currency: "USD" }));
  assert.deepEqual(row.slice(3), ["Synthetic Supplies", "Taxable", "113.00 USD", "0.00 USD", "100.00 USD", "0.00 USD", "13.00 USD", "Included", "−100.00 USD"]);
});

test("the Amount column is the statement amount, known even when HST is undetermined", () => {
  const out = item(["2026-02-01", "S", "Synthetic Rent", null, null, 70000, 0, null, null, null, "undetermined", null]);
  const inflow = item(["2026-02-02", "S", "Synthetic Pay", null, null, 0, 125050, null, null, null, "undetermined", null]);
  assert.equal(signedAmountMinor(out), -70000);
  assert.equal(signedAmountMinor(inflow), 125050);
  assert.equal(registerAmountText(out), "−700.00 CAD");
  assert.equal(registerAmountText(inflow), "1,250.50 CAD");
  assert.equal(signedAmountMinor(item(["2026-02-03", "S", "x", null, null, null, null, null, null, null, "undetermined", null])), null);
  assert.equal(registerAmountText(item(["2026-02-03", "S", "x", null, null, null, null, null, null, null, "undetermined", null])), "—");
});

test("amounts are exact from integer cents, including large and negative ones", () => {
  assert.equal(formatSignedMinor(1), "0.01");
  assert.equal(formatSignedMinor(-5), "−0.05");
  assert.equal(formatSignedMinor(900719925474099), "9007199254740.99");
  assert.equal(formatSignedMinor(0), "0.00");
});

test("paging arithmetic and the empty, loading and error states", () => {
  assert.equal(pageCount(0, 50), 1);
  assert.equal(pageCount(120, 50), 3);
  assert.equal(registerPath("default-business", 2, 50), "/scopes/default-business/transactions?page=2&page_size=50");
  const base: RegisterView = { scopeId: "s", page: 1, data: null, loading: true, error: "", filter: NO_FILTER };
  assert.equal(registerStatus(base), "Loading transactions…");
  assert.equal(registerStatus({ ...base, loading: false, error: "Request failed (500)" }), "The register could not be loaded: Request failed (500)");
  assert.equal(registerStatus({ ...base, loading: false, data: page("s", 1, [], 0) }), "No posted transactions in this scope yet.");
  assert.equal(registerStatus({ ...base, loading: false, data: page("s", 1, ["a"]) }), "");
});

type Pending = { scope: string; page: number; resolve: (p: RegisterPage) => void; reject: (e: unknown) => void; signal: AbortSignal };

function harness() {
  const pending: Pending[] = [];
  const views: RegisterView[] = [];
  const loader = createRegisterLoader(
    (scope, n, signal) => new Promise<RegisterPage>((resolve, reject) => pending.push({ scope, page: n, resolve, reject, signal })),
    (view) => views.push(view),
  );
  return { loader, pending, views, shown: () => views[views.length - 1] };
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test("switching scope clears rows at once, resets to page 1 and ignores the old scope's late answer", async () => {
  const { loader, pending, shown } = harness();
  void loader.switchScope("default-personal");
  pending[0].resolve(page("default-personal", 1, ["p1"]));
  await settle();
  void loader.goTo(2);
  assert.equal(shown().page, 2);
  void loader.switchScope("default-business");
  assert.deepEqual(shown(), { scopeId: "default-business", page: 1, data: null, loading: true, error: "", filter: NO_FILTER });
  assert.equal(pending[1].signal.aborted, true);
  pending[1].resolve(page("default-personal", 2, ["p51"]));  // late Personal page
  pending[2].reject(new Error("Request failed (500)"));  // the current request fails
  await settle();
  assert.equal(shown().data, null);
  assert.equal(shown().scopeId, "default-business");
  assert.equal(shown().error, "Request failed (500)");
});

test("moving between pages shows only the newest request's page", async () => {
  const { loader, pending, shown } = harness();
  void loader.switchScope("default-personal");
  pending[0].resolve(page("default-personal", 1, ["p1"]));
  await settle();
  void loader.goTo(2);
  void loader.goTo(3);
  pending[2].resolve(page("default-personal", 3, ["p101"]));
  pending[1].resolve(page("default-personal", 2, ["p51"]));
  await settle();
  assert.equal(shown().page, 3);
  assert.deepEqual(shown().data?.items.map((i) => i.id), ["p101"]);
  assert.equal(shown().loading, false);
});

test("a response for another scope is never shown, even if the server answered for it", async () => {
  const { loader, pending, shown } = harness();
  void loader.switchScope("default-business");
  pending[0].resolve(page("default-personal", 1, ["p1"]));
  await settle();
  assert.equal(shown().data, null);
});

test("refresh after posting reloads the current page of the current scope", async () => {
  const { loader, pending, shown } = harness();
  void loader.switchScope("default-personal");
  pending[0].resolve(page("default-personal", 1, ["p1"], 1));
  await settle();
  void loader.reload();
  assert.deepEqual([pending[1].scope, pending[1].page], ["default-personal", 1]);
  pending[1].resolve(page("default-personal", 1, ["new", "p1"], 2));
  await settle();
  assert.deepEqual(shown().data?.items.map((i) => i.id), ["new", "p1"]);
});

test("the loader only reads: it has no write actions", () => {
  const { loader } = harness();
  assert.deepEqual(Object.keys(loader).sort(), ["goTo", "reload", "setFilter", "switchScope"]);
});
