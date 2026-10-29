// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  defaultFileName, exportBody, exportCurrency, exportPath, exportPreviewPath, previewText, resultText, type ExportPreview,
} from "../../src/exports.ts";

const ALL = { from: "", to: "" };

function preview(currencies: ExportPreview["currencies"]): ExportPreview {
  return { scope_id: "s", date_from: null, date_to: null, row_count: currencies.reduce((n, c) => n + c.row_count, 0), currencies };
}

test("requests carry the scope, the inclusive range and one currency", () => {
  assert.equal(exportPreviewPath("a b", ALL), "/scopes/a%20b/exports/register/preview");
  assert.equal(exportPreviewPath("s", { from: "2026-05-01", to: "" }), "/scopes/s/exports/register/preview?date_from=2026-05-01");
  assert.equal(exportPath("s"), "/scopes/s/exports/register");
  assert.deepEqual(JSON.parse(exportBody("C:\\Exports\\r.csv", { from: "", to: "2026-05-31" }, "CAD")),
    { path: "C:\\Exports\\r.csv", date_from: null, date_to: "2026-05-31", currency: "CAD" });
});

test("one currency is chosen automatically; several need the user's choice", () => {
  assert.equal(exportCurrency(preview([{ currency: "CAD", row_count: 3 }]), ""), "CAD");
  const mixed = preview([{ currency: "CAD", row_count: 3 }, { currency: "USD", row_count: 1 }]);
  assert.equal(exportCurrency(mixed, ""), "");
  assert.equal(exportCurrency(mixed, "USD"), "USD");
  assert.equal(exportCurrency(mixed, "EUR"), "");
  assert.equal(exportCurrency(null, "CAD"), "");
});

test("preview and result text state exactly what is written", () => {
  assert.equal(previewText(null, ""), "Checking what would be exported…");
  assert.equal(previewText(preview([]), ""), "No posted transactions match this selection, so there is nothing to export.");
  assert.equal(previewText(preview([{ currency: "CAD", row_count: 1 }]), "CAD"),
    "1 posted transaction in CAD will be exported in the register's 12-column order, oldest first.");
  const mixed = preview([{ currency: "CAD", row_count: 3 }, { currency: "USD", row_count: 1 }]);
  assert.equal(previewText(mixed, ""), "This selection has transactions in CAD (3), USD (1). Choose one currency per file.");
  assert.equal(previewText(mixed, "USD"), "1 posted transaction in USD will be exported in the register's 12-column order, oldest first.");
  assert.equal(resultText({ file_name: "r.csv", path: "C:\\Exports\\r.csv", row_count: 7, currency: "CAD", date_from: null, date_to: null,
    size_bytes: 10, sha256: "ab12" }), "Exported 7 transactions (CAD) to C:\\Exports\\r.csv. SHA-256 ab12.");
});

test("the suggested file name names the scope, currency and range", () => {
  assert.equal(defaultFileName("Personal", "CAD", ALL), "register-personal-CAD-start-to-latest.csv");
  assert.equal(defaultFileName("My Business!", "USD", { from: "2026-05-01", to: "2026-05-31" }), "register-my-business-USD-2026-05-01-to-2026-05-31.csv");
});
