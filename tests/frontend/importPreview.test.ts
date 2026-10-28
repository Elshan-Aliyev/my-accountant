// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { canStartImport, describePreview, previewProblem, scanRequestBody, type ImportPreview } from "../../src/importPreview.ts";

const preview: ImportPreview = {
  scope_id: "default-business", folder: "C:\\Users\\tester\\AppData\\Local\\Acceptance\\synthetic-case-c", file_count: 1,
  supported_count: 1, total_bytes: 290, large_folder: false, preview_token: "a".repeat(64),
};

test("Start Import needs a current, valid preview and is never automatic", () => {
  assert.equal(canStartImport(preview, "default-business", false, false), true);
  assert.equal(canStartImport(null, "default-business", false, false), false); // nothing chosen and previewed yet
  assert.equal(canStartImport(preview, "default-business", true, false), false); // already starting: no double submit
  assert.equal(canStartImport(preview, "default-personal", false, false), false); // a stale preview from another scope
  assert.equal(canStartImport({ ...preview, supported_count: 0 }, "default-business", false, false), false);
});

test("a large folder needs an extra acknowledgement before Start Import", () => {
  const large = { ...preview, file_count: 2760, supported_count: 1900, large_folder: true };
  assert.equal(canStartImport(large, "default-business", false, false), false);
  assert.equal(canStartImport(large, "default-business", false, true), true);
});

test("the import starts from the previewed real folder and its token, not from the picker's text", () => {
  assert.deepEqual(scanRequestBody(preview), { selected_folder: preview.folder, preview_token: preview.preview_token });
});

test("the confirmation states the folder's contents in plain words", () => {
  assert.equal(describePreview(preview), "1 file (1 supported statement file), 290 bytes");
  assert.equal(describePreview({ ...preview, file_count: 2760, supported_count: 1900, total_bytes: 111_003_864_326 }),
    "2760 files (1900 supported statement files), 103.4 GB");
  assert.equal(previewProblem(preview), null);
  assert.equal(previewProblem({ ...preview, file_count: 3, supported_count: 0 }), "No supported statement files were found in this folder.");
});
