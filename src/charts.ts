/** Charts & trends: a year against the year before over the same span of dates, by month and by category.
 * Read-only; the figures come from /reports/year-comparison (exact integer cents, confirmed transfers left out). */

export type CompareTotals = { money_out_minor: number; money_in_minor: number; transaction_count: number; uncategorized_out_minor: number };
/** A month after the compared span has null figures in both years (it has not happened yet). */
export type CompareMonth = { month: number; current_out_minor: number | null; previous_out_minor: number | null; current_in_minor: number | null; previous_in_minor: number | null };
export type CompareCategory = { category_id: string | null; category: string | null; current_out_minor: number; previous_out_minor: number; current_in_minor: number; previous_in_minor: number };
export type YearComparison = {
  scope_id: string; currency: string | null; currencies: string[]; years: number[]; year: number | null; previous_year: number | null;
  /** "MM-DD" when the year is still running and both years are cut at that day; null for the full year. */
  through: string | null;
  totals: { current: CompareTotals; previous: CompareTotals } | null; months: CompareMonth[]; categories: CompareCategory[];
};
export type CategoryRow = { key: string; label: string; current_out_minor: number; previous_out_minor: number };

export const MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function comparisonPath(scopeId: string, year?: number, currency?: string): string {
  const params = new URLSearchParams();
  if (year) params.set("year", String(year));
  if (currency) params.set("currency", currency);
  const query = params.toString();
  return `/scopes/${encodeURIComponent(scopeId)}/reports/year-comparison${query ? `?${query}` : ""}`;
}

/** A clean axis top and at most five ticks (0 included) for values up to ``maxMinor`` cents. */
export function axisScale(maxMinor: number): { max: number; ticks: number[] } {
  const value = Math.max(maxMinor, 100);
  for (let power = 10; ; power *= 10) {
    for (const factor of [1, 2, 2.5, 5]) {
      const step = factor * power;
      const count = Math.ceil(value / step);
      if (count <= 4) return { max: count * step, ticks: Array.from({ length: count + 1 }, (_, i) => i * step) };
    }
  }
}

function trim(value: number): string {
  return String(Number(value.toFixed(1)));
}

/** Axis labels: whole units below 1,000, then K and M (cents in, units out). */
export function compactAmount(minor: number): string {
  const units = minor / 100;
  if (Math.abs(units) < 1000) return String(Math.round(units));
  if (Math.abs(units) < 1_000_000) return `${trim(units / 1000)}K`;
  return `${trim(units / 1_000_000)}M`;
}

/** The exact amount with thousands separators, as in tooltips and tiles. */
export function moneyText(minor: number | null, currency: string): string {
  if (minor === null) return "—";
  const magnitude = Math.abs(minor);
  const whole = Math.floor(magnitude / 100).toLocaleString("en-US");
  return `${minor < 0 ? "−" : ""}${whole}.${String(magnitude % 100).padStart(2, "0")} ${currency}`;
}

export function changeText(current: number, previous: number): string {
  if (!previous) return current ? "new" : "—";
  const percent = Math.round(((current - previous) / previous) * 100);
  return percent > 0 ? `+${percent}%` : percent < 0 ? `−${-percent}%` : "0%";
}

/** Whether the change is good news: spending less, or receiving more. */
export function deltaTone(kind: "out" | "in" | "net", current: number, previous: number): "good" | "bad" | "flat" {
  if (current === previous) return "flat";
  const up = current > previous;
  return (kind === "out" ? !up : up) ? "good" : "bad";
}

export function spanText(year: number, through: string | null): string {
  if (!through) return "the full year";
  const [month, day] = through.split("-").map(Number);
  return `Jan 1 – ${MONTH_SHORT[month - 1]} ${day}`;
}

/** Spending categories (money out in either year), the biggest ``limit`` by name and the rest folded into one row. */
export function groupCategories(categories: CompareCategory[], limit: number): CategoryRow[] {
  const spending = categories.filter((c) => c.current_out_minor || c.previous_out_minor);
  const rows = spending.slice(0, limit).map((c) => ({ key: c.category_id ?? "uncategorized", label: c.category ?? "Uncategorized",
    current_out_minor: c.current_out_minor, previous_out_minor: c.previous_out_minor }));
  const rest = spending.slice(limit);
  if (rest.length === 1) {
    const c = rest[0];
    rows.push({ key: c.category_id ?? "uncategorized", label: c.category ?? "Uncategorized", current_out_minor: c.current_out_minor, previous_out_minor: c.previous_out_minor });
  } else if (rest.length) {
    rows.push({ key: "other", label: `${rest.length} other categories`, current_out_minor: rest.reduce((s, c) => s + c.current_out_minor, 0),
      previous_out_minor: rest.reduce((s, c) => s + c.previous_out_minor, 0) });
  }
  return rows;
}
