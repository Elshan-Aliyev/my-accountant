// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { batchPanelPaths, createLatestGuard, duplicateRowsResultText, excludeDuplicateRowsLabel, excludeDuplicateRowsPath, excludeNonTransactionsLabel, excludedResultText, historyCountText, historyStatus, rereadConfirmText, rereadResultText, rereadPath, excludeNonTransactionsPath } from "../../src/batchPanel.ts";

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
    documents: `${base}/documents`, records: `${base}/records?page=1&page_size=100&review_status=all`,
    overlaps: `${base}/overlaps`, validation: `${base}/validation`,
  });
  assert.deepEqual(batchPanelPaths(batch, 3, "needs_review", false), {
    documents: `${base}/documents`, records: `${base}/records?page=3&page_size=100&review_status=needs_review`,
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

test("excluding every non-transaction row is one action, labelled with its count", () => {
  assert.equal(excludeNonTransactionsLabel(1), "Exclude the 1 row that is not a transaction");
  assert.equal(excludeNonTransactionsLabel(6), "Exclude all 6 rows that are not transactions");
  assert.equal(excludeNonTransactionsPath({ scope_id: "a b", id: "x" }), "/scopes/a%20b/imports/x/exclude-non-transactions");
  assert.equal(excludedResultText(6), "Excluded 6 rows that are not transactions.");
  assert.equal(excludedResultText(0), "No rows needed excluding.");
});

test("exact duplicate rows have a scoped bulk-exclusion action", () => {
  assert.equal(excludeDuplicateRowsPath({ scope_id: "personal scope", id: "batch/one" }),
    "/scopes/personal%20scope/imports/batch%2Fone/exclude-duplicates");
  assert.equal(excludeDuplicateRowsLabel(1), "Exclude the 1 exact duplicate row");
  assert.equal(excludeDuplicateRowsLabel(4), "Exclude all 4 exact duplicate rows");
  assert.equal(duplicateRowsResultText(4), "Excluded 4 exact duplicate rows.");
  assert.equal(duplicateRowsResultText(0), "No exact duplicate rows needed excluding.");
});

test("reading an import again says what is replaced, and what came out", () => {
  assert.equal(rereadPath({ scope_id: "s", id: "b" }), "/scopes/s/imports/b/reread");
  assert.equal(rereadConfirmText(),
    "Read this import's files again with the current importer? Its rows are replaced by a fresh read, so changes you made to them "
    + "(accounts, categories, exclusions, corrections) are cleared. Nothing has been posted from this import.");
  assert.equal(rereadResultText({ files_reread: 12, rows_before: 737, rows_after: 745 }),
    "Read 12 files again: 745 rows (before: 737).");
  assert.equal(rereadResultText({ files_reread: 0, rows_before: 0, rows_after: 0 }), "There were no files to read again in this import.");
});
