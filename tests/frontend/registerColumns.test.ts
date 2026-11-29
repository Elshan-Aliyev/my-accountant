// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import { COLUMN_CHOICES, DEFAULT_COLUMNS, columnLabel, parseColumns, serializeColumns, toggleColumn } from "../../src/registerColumns.ts";

test("by default the register shows date, description, category and the signed amount", () => {
  assert.deepEqual(DEFAULT_COLUMNS, [0, 2, 3, 11]);
  assert.deepEqual(DEFAULT_COLUMNS.map(columnLabel), ["Date", "Description", "Category", "Amount"]);
});

test("every one of the twelve columns can be chosen; date, description and category always stay", () => {
  assert.deepEqual(COLUMN_CHOICES.map((choice) => choice.index), [1, 4, 5, 6, 7, 8, 9, 10, 11]);
  assert.deepEqual(toggleColumn(DEFAULT_COLUMNS, 1), [0, 1, 2, 3, 11]);  // kept in register order
  assert.deepEqual(toggleColumn([0, 1, 2, 3, 11], 1), [0, 2, 3, 11]);
  assert.deepEqual(toggleColumn(DEFAULT_COLUMNS, 2), DEFAULT_COLUMNS);   // description can't be hidden
});

test("the choice is remembered; anything unreadable falls back to the default", () => {
  assert.deepEqual(parseColumns(serializeColumns([0, 2, 3, 5, 6])), [0, 2, 3, 5, 6]);
  assert.deepEqual(parseColumns(null), DEFAULT_COLUMNS);
  assert.deepEqual(parseColumns("not json"), DEFAULT_COLUMNS);
  assert.deepEqual(parseColumns("[99, -1, \"x\"]"), DEFAULT_COLUMNS);
  assert.deepEqual(parseColumns("[11, 4]"), [0, 2, 3, 4, 11]);  // the fixed columns come back, in order
});
