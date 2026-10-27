// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { createHistoryLoader, type HistoryView } from "../../src/historyLoader.ts";

type Batch = { id: string };
type Pending = { scopeId: string; signal: AbortSignal; resolve: (items: Batch[]) => void; reject: (error: unknown) => void };

function harness() {
  const pending: Pending[] = [];
  const views: HistoryView<Batch>[] = [];
  const errors: string[] = [];
  const loader = createHistoryLoader<Batch>(
    (scopeId, signal) => new Promise<Batch[]>((resolve, reject) => pending.push({ scopeId, signal, resolve, reject })),
    (view) => views.push(view),
    (scopeId) => errors.push(scopeId),
  );
  const shown = () => views[views.length - 1];
  return { loader, pending, views, errors, shown };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const personal = [{ id: "synthetic-personal-batch" }];
const business = [{ id: "synthetic-business-batch" }];

test("a slow Personal response arriving after switching to Business is ignored", async () => {
  const { loader, pending, shown } = harness();
  const first = loader.switchScope("default-personal");
  const second = loader.switchScope("default-business");
  pending[1].resolve(business);
  await second;
  pending[0].resolve(personal);
  await first;
  await settle();
  assert.deepEqual(shown(), { scopeId: "default-business", items: business, loading: false });
});

test("switching scope clears the previous scope's list before the new request settles", async () => {
  const { loader, pending, shown } = harness();
  const load = loader.switchScope("default-personal");
  pending[0].resolve(personal);
  await load;
  assert.deepEqual(shown().items, personal);
  void loader.switchScope("default-business");
  assert.deepEqual(shown(), { scopeId: "default-business", items: [], loading: true });
});

test("an older refresh in the same scope cannot overwrite a newer one", async () => {
  const { loader, pending, shown } = harness();
  void loader.switchScope("default-business");
  const older = loader.load();
  const newer = loader.load();
  const newest = [{ id: "synthetic-newer" }];
  pending[2].resolve(newest);
  await newer;
  pending[1].resolve([{ id: "synthetic-older" }]);
  await older;
  pending[0].resolve([{ id: "synthetic-oldest" }]);
  await settle();
  assert.deepEqual(shown().items, newest);
});

test("an error from the previous scope neither shows old data nor disturbs the new scope", async () => {
  const { loader, pending, shown, errors } = harness();
  const old = loader.switchScope("default-personal");
  const current = loader.switchScope("default-business");
  pending[1].resolve(business);
  await current;
  pending[0].reject(new Error("synthetic network failure"));
  await old;
  await settle();
  assert.deepEqual(shown(), { scopeId: "default-business", items: business, loading: false });
  assert.deepEqual(errors, []);
});

test("superseded requests are aborted and current-scope errors are reported", async () => {
  const { loader, pending, errors } = harness();
  void loader.switchScope("default-personal");
  const current = loader.switchScope("default-business");
  assert.equal(pending[0].signal.aborted, true);
  assert.equal(pending[1].signal.aborted, false);
  pending[1].reject(new Error("synthetic failure"));
  await current;
  assert.deepEqual(errors, ["default-business"]);
});
