/** Date range presets shared by the reports. Dates are "YYYY-MM-DD" text, worked out without time zones. */
import type { DateRange } from "./reports.ts";

export type Preset = "ytd" | "this-month" | "last-month" | "last-year" | "all" | "custom";

export const PRESETS: { id: Preset; label: string }[] = [
  { id: "ytd", label: "Year to date" },
  { id: "this-month", label: "This month" },
  { id: "last-month", label: "Last month" },
  { id: "last-year", label: "Last year" },
  { id: "all", label: "All dates" },
  { id: "custom", label: "Custom" },
];

const pad = (value: number) => String(value).padStart(2, "0");

function daysIn(year: number, month: number): number {
  return [31, year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
}

/** The range a preset stands for on ``today``; null for "custom" (the typed dates stay). */
export function presetRange(preset: Preset, today: string): DateRange | null {
  const year = Number(today.slice(0, 4));
  const month = Number(today.slice(5, 7));
  switch (preset) {
    case "all": return { from: "", to: "" };
    case "ytd": return { from: `${year}-01-01`, to: today };
    case "this-month": return { from: `${year}-${pad(month)}-01`, to: today };
    case "last-month": {
      const y = month === 1 ? year - 1 : year;
      const m = month === 1 ? 12 : month - 1;
      return { from: `${y}-${pad(m)}-01`, to: `${y}-${pad(m)}-${daysIn(y, m)}` };
    }
    case "last-year": return { from: `${year - 1}-01-01`, to: `${year - 1}-12-31` };
    case "custom": return null;
  }
}

/** Today's date on this computer as "YYYY-MM-DD". */
export function localToday(now = new Date()): string {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
