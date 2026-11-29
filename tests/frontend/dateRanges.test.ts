// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import { PRESETS, presetRange } from "../../src/dateRanges.ts";

const today = "2026-11-29";

test("each preset is a range of whole days ending no later than today", () => {
  assert.deepEqual(presetRange("all", today), { from: "", to: "" });
  assert.deepEqual(presetRange("ytd", today), { from: "2026-01-01", to: "2026-11-29" });
  assert.deepEqual(presetRange("this-month", today), { from: "2026-11-01", to: "2026-11-29" });
  assert.deepEqual(presetRange("last-month", today), { from: "2026-10-01", to: "2026-10-31" });
  assert.deepEqual(presetRange("last-year", today), { from: "2025-01-01", to: "2025-12-31" });
});

test("last month crosses the year and knows month lengths, including leap years", () => {
  assert.deepEqual(presetRange("last-month", "2026-01-15"), { from: "2025-12-01", to: "2025-12-31" });
  assert.deepEqual(presetRange("last-month", "2024-03-31"), { from: "2024-02-01", to: "2024-02-29" });
  assert.deepEqual(presetRange("last-month", "2025-03-01"), { from: "2025-02-01", to: "2025-02-28" });
});

test("every preset has a label; custom keeps whatever range was typed", () => {
  assert.deepEqual(PRESETS.map((preset) => preset.id), ["ytd", "this-month", "last-month", "last-year", "all", "custom"]);
  assert.ok(PRESETS.every((preset) => preset.label));
  assert.equal(presetRange("custom", today), null);
});
