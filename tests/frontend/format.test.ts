// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import { dateText, dateTimeText, moneyText } from "../../src/format.ts";

test("money has thousands separators, two decimals and a real minus sign; exact cents, no floating point", () => {
  assert.equal(moneyText(0), "0.00");
  assert.equal(moneyText(5), "0.05");
  assert.equal(moneyText(8_380_177), "83,801.77");
  assert.equal(moneyText(-123_456_789_01), "−123,456,789.01");
  assert.equal(moneyText(900_719_925_474_099), "9,007,199,254,740.99");
});

test("a currency code can follow the amount", () => {
  assert.equal(moneyText(11_287, "CAD"), "112.87 CAD");
});

test("dates read as Nov 20, 2026 and never shift a day with the time zone", () => {
  assert.equal(dateText("2026-11-20"), "Nov 20, 2026");
  assert.equal(dateText("2025-01-01"), "Jan 1, 2025");
  assert.equal(dateText("2024-02-29"), "Feb 29, 2024");
});

test("text that is not a date is shown as it is", () => {
  assert.equal(dateText(""), "");
  assert.equal(dateText("—"), "—");
  assert.equal(dateText("2026-13-01"), "2026-13-01");
});

test("a timestamp shows its local date and time", () => {
  const text = dateTimeText("2026-11-20T15:04:00Z");
  assert.match(text, /^[A-Z][a-z]{2} \d{1,2}, 2026, \d{1,2}:\d{2} [AP]M$/);
});
