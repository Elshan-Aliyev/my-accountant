/** Read-only category summary of one scope's posted ledger (exact integer cents; unknown stays unknown). */

import { dateText, moneyText } from "./format.ts";

export type SummaryFigures = {
  transaction_count: number;
  money_out_minor: number;
  money_in_minor: number;
  net_cash_flow_minor: number;
  tax_known_count: number;
  /** Null when no transaction in the group has an established tax treatment (unknown, not zero). */
  hst_amount_minor: number | null;
  before_hst_net_minor: number | null;
  tax_undetermined_count: number;
  tax_undetermined_cash_flow_minor: number;
};
export type SummaryCategory = SummaryFigures & { category_id: string | null; category: string | null };
/** ``transfers``: transactions in user-confirmed transfers (excluded from the category rows); ``totals`` cover everything. */
export type SummaryCurrency = { currency: string; categories: SummaryCategory[]; transfers: SummaryFigures | null; totals: SummaryFigures };
export type CategorySummary = {
  scope_id: string;
  date_from: string | null;
  date_to: string | null;
  transaction_count: number;
  amount_unknown_count: number;
  /** Possible transfers still awaiting the user's review (all dates); they stay in their categories until confirmed. */
  transfer_candidate_count: number;
  currencies: SummaryCurrency[];
};
export type DateRange = { from: string; to: string };
/** What every summary response shares (used by the shared loader and status text). */
export type ReportBase = { scope_id: string; date_from: string | null; date_to: string | null; transaction_count: number; transfer_candidate_count: number };
export type SummaryView<T extends ReportBase = CategorySummary, Q extends DateRange = DateRange> = {
  scopeId: string; range: Q; data: T | null; loading: boolean; error: string;
};

export type Period = "month" | "year";
/** A month (YYYY-MM) or year (YYYY); null = transactions without a valid date. */
export type SummaryPeriod = SummaryFigures & { period: string | null };
export type PeriodCurrency = { currency: string; periods: SummaryPeriod[]; transfers: SummaryFigures | null; totals: SummaryFigures };
export type PeriodSummary = ReportBase & { period: Period; amount_unknown_count: number; currencies: PeriodCurrency[] };
export type PeriodRange = DateRange & { period: Period };
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export const SUMMARY_COLUMNS = [
  "Expense Category", "Transactions", "Money out", "Money in", "Net cash flow", "HST (known)", "Before HST (known)",
  "Tax undetermined", "Undetermined cash flow",
] as const;
export const PERIOD_COLUMNS = ["Period", ...SUMMARY_COLUMNS.slice(1)] as const;
const UNKNOWN = "—";
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function isDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

/** "" when the range can be requested; both ends are optional and inclusive. */
export function rangeProblem(range: DateRange): string {
  if (range.from && !isDate(range.from)) return "Enter the start date as YYYY-MM-DD.";
  if (range.to && !isDate(range.to)) return "Enter the end date as YYYY-MM-DD.";
  if (range.from && range.to && range.from > range.to) return "The start date must not be after the end date.";
  return "";
}

export function summaryPath(scopeId: string, range: DateRange): string {
  const params = new URLSearchParams();
  if (range.from) params.set("date_from", range.from);
  if (range.to) params.set("date_to", range.to);
  const query = params.toString();
  return `/scopes/${encodeURIComponent(scopeId)}/reports/category-summary${query ? `?${query}` : ""}`;
}

function money(minor: number | null, currency: string): string {
  return minor === null ? UNKNOWN : moneyText(minor);  // the table caption names the currency
}

/** Display cells in SUMMARY_COLUMNS order; ``label`` names the row (a category, "Uncategorized" or "Total"). */
export function toSummaryRow(figures: SummaryFigures, currency: string, label: string): string[] {
  return [
    label, String(figures.transaction_count), money(figures.money_out_minor, currency), money(figures.money_in_minor, currency),
    money(figures.net_cash_flow_minor, currency), money(figures.hst_amount_minor, currency),
    money(figures.before_hst_net_minor, currency), String(figures.tax_undetermined_count),
    money(figures.tax_undetermined_cash_flow_minor, currency),
  ];
}

export function summaryCategoryLabel(category: SummaryCategory): string {
  return category.category ?? "Uncategorized";
}

export function candidateNotice(data: ReportBase, rows = "category rows"): string {
  const n = data.transfer_candidate_count;
  if (!n) return "";
  return `${n} possible transfer${n === 1 ? "" : "s"} await${n === 1 ? "s" : ""} review in Transfers; until confirmed, ${n === 1 ? "it stays" : "they stay"} in the ${rows} below.`;
}

export function periodSummaryPath(scopeId: string, range: PeriodRange): string {
  const params = new URLSearchParams({ period: range.period });
  if (range.from) params.set("date_from", range.from);
  if (range.to) params.set("date_to", range.to);
  return `/scopes/${encodeURIComponent(scopeId)}/reports/period-summary?${params.toString()}`;
}

/** "2026-05" -> "May 2026", "2026" -> "2026", null -> "No date". */
export function periodLabel(period: string | null): string {
  if (period === null) return "No date";
  const match = /^(\d{4})-(\d{2})$/.exec(period);
  return match ? `${MONTHS[Number(match[2]) - 1]} ${match[1]}` : period;
}

export function rangeLabel(data: ReportBase): string {
  if (data.date_from && data.date_to) return `${dateText(data.date_from)} to ${dateText(data.date_to)}`;
  if (data.date_from) return `from ${dateText(data.date_from)}`;
  if (data.date_to) return `up to ${dateText(data.date_to)}`;
  return "all dates";
}

export function summaryStatus<T extends ReportBase, Q extends DateRange>(view: SummaryView<T, Q>): string {
  if (view.error) return `The summary could not be loaded: ${view.error}`;
  if (view.loading || !view.data) return "Loading summary…";
  return view.data.transaction_count === 0 ? `No posted transactions for ${rangeLabel(view.data)}.` : "";
}

export type SummaryLoader<Q extends DateRange = DateRange> = {
  /** Show an empty, loading summary for the new scope at once (the initial selection), then load it. */
  switchScope: (scopeId: string) => Promise<void>;
  /** Load the current scope for a selection that has already passed ``rangeProblem``. */
  show: (range: Q) => Promise<void>;
  reload: () => Promise<void>;
};

/** Only the newest request for the selected scope is shown; late answers for another scope or selection are dropped. */
export function createSummaryLoader<T extends ReportBase = CategorySummary, Q extends DateRange = DateRange>(
  fetchSummary: (scopeId: string, range: Q, signal: AbortSignal) => Promise<T>,
  show: (view: SummaryView<T, Q>) => void,
  initial: Q = { from: "", to: "" } as Q,
): SummaryLoader<Q> {
  let view: SummaryView<T, Q> = { scopeId: "", range: initial, data: null, loading: false, error: "" };
  let latest = 0;
  let controller: AbortController | null = null;
  const update = (next: SummaryView<T, Q>) => {
    view = next;
    show(next);
  };

  const load = async (range: Q) => {
    if (!view.scopeId) return;
    const scopeId = view.scopeId;
    const request = ++latest;
    controller?.abort();
    const own = new AbortController();
    controller = own;
    update({ ...view, range, loading: true, error: "" });
    const isCurrent = () => request === latest && scopeId === view.scopeId;
    try {
      const data = await fetchSummary(scopeId, range, own.signal);
      if (isCurrent() && data.scope_id === scopeId) update({ scopeId, range, data, loading: false, error: "" });
    } catch (error) {
      if (isCurrent()) update({ ...view, loading: false, error: error instanceof Error ? error.message : "Request failed." });
    }
  };

  return {
    switchScope(scopeId: string) {
      update({ scopeId, range: initial, data: null, loading: true, error: "" });
      return load(initial);
    },
    show: (range: Q) => load(range),
    reload: () => load(view.range),
  };
}
