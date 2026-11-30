/** Which register columns are shown. Date, description and category always are; the rest can be switched on from
 * the Columns menu and the choice is remembered on this computer. Columns 0-11 are the ledger's twelve; AMOUNT (12)
 * is shown only here: the statement amount as signed cash flow, known even while HST is undetermined. */
import { REGISTER_COLUMNS } from "./register.ts";

/** ".v2": the first version defaulted to Net Amount, which stays empty until HST is set; old choices are not reused. */
export const COLUMNS_KEY = "accounting.register.columns.v2";
export const AMOUNT = REGISTER_COLUMNS.length;
const COUNT = REGISTER_COLUMNS.length + 1;
const FIXED = [0, 2, 3];
export const DEFAULT_COLUMNS = [0, 2, 3, AMOUNT];

const LABELS: Record<number, string> = { 3: "Category", 11: "Net amount (before HST)", [AMOUNT]: "Amount" };

export function columnLabel(index: number): string {
  return LABELS[index] ?? REGISTER_COLUMNS[index];
}

export const COLUMN_CHOICES = Array.from({ length: COUNT }, (_, index) => index)
  .filter((index) => !FIXED.includes(index))
  .map((index) => ({ index, label: columnLabel(index) }));

function normalized(indexes: number[]): number[] {
  return [...new Set([...FIXED, ...indexes])].filter((index) => index >= 0 && index < COUNT).sort((a, b) => a - b);
}

export function toggleColumn(shown: number[], index: number): number[] {
  if (FIXED.includes(index)) return shown;
  return normalized(shown.includes(index) ? shown.filter((item) => item !== index) : [...shown, index]);
}

export function serializeColumns(shown: number[]): string {
  return JSON.stringify(shown);
}

export function parseColumns(text: string | null): number[] {
  try {
    const value: unknown = text ? JSON.parse(text) : null;
    if (!Array.isArray(value)) return DEFAULT_COLUMNS;
    const valid = value.filter((item): item is number => Number.isInteger(item) && item >= 0 && item < COUNT);
    return valid.length ? normalized(valid) : DEFAULT_COLUMNS;
  } catch {
    return DEFAULT_COLUMNS;
  }
}
