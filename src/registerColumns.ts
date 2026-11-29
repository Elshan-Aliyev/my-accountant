/** Which of the register's twelve columns are shown. Date, description and category always are; the rest can be
 * switched on from the Columns menu and the choice is remembered on this computer. */
import { REGISTER_COLUMNS } from "./register.ts";

export const COLUMNS_KEY = "accounting.register.columns";
const FIXED = [0, 2, 3];
export const DEFAULT_COLUMNS = [0, 2, 3, 11];

const LABELS: Record<number, string> = { 3: "Category", 11: "Amount" };

export function columnLabel(index: number): string {
  return LABELS[index] ?? REGISTER_COLUMNS[index];
}

export const COLUMN_CHOICES = REGISTER_COLUMNS.map((_, index) => index)
  .filter((index) => !FIXED.includes(index))
  .map((index) => ({ index, label: index === 11 ? "Amount (net cash flow)" : columnLabel(index) }));

function normalized(indexes: number[]): number[] {
  return [...new Set([...FIXED, ...indexes])].filter((index) => index >= 0 && index < REGISTER_COLUMNS.length).sort((a, b) => a - b);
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
    const valid = value.filter((item): item is number => Number.isInteger(item) && item >= 0 && item < REGISTER_COLUMNS.length);
    return valid.length ? normalized(valid) : DEFAULT_COLUMNS;
  } catch {
    return DEFAULT_COLUMNS;
  }
}
