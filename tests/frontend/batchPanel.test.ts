// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { batchPanelPaths, createLatestGuard } from "../../src/batchPanel.ts";

test("only the newest batch-panel load may update the screen", () => {
  const guard = createLatestGuard();
  const openA = guard.begin();
  const openB = guard.begin(); // the user opened another batch before A answered
  assert.equal(guard.isCurrent(openA), false);
  assert.equal(guard.isCurrent(openB), true);
  guard.invalidate(); // e.g. a scope switch
  assert.equal(guard.isCurrent(openB), false);
});

test("opening a batch loads its readiness; paging and filtering do not re-run validation", () => {
  const batch = { scope_id: "default-business", id: "b 1" };
  const base = "/scopes/default-business/imports/b%201";
  assert.deepEqual(batchPanelPaths(batch, 1, "all", true), {
    documents: `${base}/documents`, records: `${base}/records?page=1&page_size=25&review_status=all`,
    overlaps: `${base}/overlaps`, validation: `${base}/validation`,
  });
  assert.deepEqual(batchPanelPaths(batch, 3, "needs_review", false), {
    documents: `${base}/documents`, records: `${base}/records?page=3&page_size=25&review_status=needs_review`,
    overlaps: `${base}/overlaps`, validation: null,
  });
});
