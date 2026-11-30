// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import { AMOUNT, COLUMN_CHOICES, COLUMNS_KEY, DEFAULT_COLUMNS, columnLabel, parseColumns, serializeColumns, toggleColumn } from "../../src/registerColumns.ts";

test("by default the register shows date, description, category and the statement amount", () => {
  assert.equal(AMOUNT, 12);
  assert.deepEqual(DEFAULT_COLUMNS, [0, 2, 3, AMOUNT]);
  assert.deepEqual(DEFAULT_COLUMNS.map(columnLabel), ["Date", "Description", "Category", "Amount"]);
});

test("net amount is labelled as before HST, so it is not mistaken for the amount", () => {
  assert.equal(columnLabel(11), "Net amount (before HST)");
});

test("every column can be chosen; date, description and category always stay", () => {
  assert.deepEqual(COLUMN_CHOICES.map((choice) => choice.index), [1, 4, 5, 6, 7, 8, 9, 10, 11, AMOUNT]);
  assert.deepEqual(toggleColumn(DEFAULT_COLUMNS, 1), [0, 1, 2, 3, AMOUNT]);  // kept in register order
  assert.deepEqual(toggleColumn([0, 1, 2, 3, AMOUNT], 1), [0, 2, 3, AMOUNT]);
  assert.deepEqual(toggleColumn(DEFAULT_COLUMNS, 2), DEFAULT_COLUMNS);   // description can't be hidden
});

test("the choice is remembered under a new key, so the old default (net amount) is not carried over", () => {
  assert.equal(COLUMNS_KEY, "accounting.register.columns.v2");
  assert.deepEqual(parseColumns(serializeColumns([0, 2, 3, 5, 6])), [0, 2, 3, 5, 6]);
  assert.deepEqual(parseColumns(null), DEFAULT_COLUMNS);
  assert.deepEqual(parseColumns("not json"), DEFAULT_COLUMNS);
  assert.deepEqual(parseColumns("[99, -1, \"x\"]"), DEFAULT_COLUMNS);
  assert.deepEqual(parseColumns("[12, 4]"), [0, 2, 3, 4, AMOUNT]);  // the fixed columns come back, in order
});
