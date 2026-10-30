// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { batchPanelPaths, createLatestGuard, historyCountText, historyStatus } from "../../src/batchPanel.ts";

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

test("history cards say when every file was already imported, and how many rows an import holds", () => {
  const base = { status: "completed", file_count: 3, duplicate_count: 0, record_count: 160 };
  assert.deepEqual(historyStatus(base), { label: "completed", className: "status-completed" });
  assert.deepEqual(historyStatus({ ...base, duplicate_count: 3, record_count: 0 }), { label: "Already imported", className: "status-duplicate" });
  assert.deepEqual(historyStatus({ ...base, status: "partial", duplicate_count: 1 }), { label: "partial", className: "status-partial" });
  assert.equal(historyCountText(base), "3 files · 160 rows");
  assert.equal(historyCountText({ ...base, file_count: 1, record_count: 1 }), "1 file · 1 row");
  assert.equal(historyCountText({ ...base, record_count: undefined }), "3 files");
});
