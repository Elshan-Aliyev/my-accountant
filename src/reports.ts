/** Read-only category summary of one scope's posted ledger (exact integer cents; unknown stays unknown). */

import { formatSignedMinor } from "./register.ts";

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
export type SummaryView = { scopeId: string; range: DateRange; data: CategorySummary | null; loading: boolean; error: string };

export const SUMMARY_COLUMNS = [
  "Expense Category", "Transactions", "Money out", "Money in", "Net cash flow", "HST (known)", "Before HST (known)",
  "Tax undetermined", "Undetermined cash flow",
] as const;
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
  return minor === null ? UNKNOWN : `${formatSignedMinor(minor)} ${currency}`;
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

export function candidateNotice(data: CategorySummary): string {
  const n = data.transfer_candidate_count;
  if (!n) return "";
  return `${n} possible transfer${n === 1 ? "" : "s"} await${n === 1 ? "s" : ""} review in Transfers; until confirmed, ${n === 1 ? "it stays" : "they stay"} in the category rows below.`;
}

export function rangeLabel(data: CategorySummary): string {
  if (data.date_from && data.date_to) return `${data.date_from} to ${data.date_to}`;
  if (data.date_from) return `from ${data.date_from}`;
  if (data.date_to) return `up to ${data.date_to}`;
  return "all dates";
}

export function summaryStatus(view: SummaryView): string {
  if (view.error) return `The summary could not be loaded: ${view.error}`;
  if (view.loading || !view.data) return "Loading summary…";
  return view.data.transaction_count === 0 ? `No posted transactions for ${rangeLabel(view.data)}.` : "";
}

export type SummaryLoader = {
  /** Show an empty, loading summary for the new scope at once (all dates), then load it. */
  switchScope: (scopeId: string) => Promise<void>;
  /** Load the current scope for a date range that has already passed ``rangeProblem``. */
  show: (range: DateRange) => Promise<void>;
  reload: () => Promise<void>;
};

/** Only the newest request for the selected scope is shown; late answers for another scope or range are dropped. */
export function createSummaryLoader(
  fetchSummary: (scopeId: string, range: DateRange, signal: AbortSignal) => Promise<CategorySummary>,
  show: (view: SummaryView) => void,
): SummaryLoader {
  let view: SummaryView = { scopeId: "", range: { from: "", to: "" }, data: null, loading: false, error: "" };
  let latest = 0;
  let controller: AbortController | null = null;
  const update = (next: SummaryView) => {
    view = next;
    show(next);
  };

  const load = async (range: DateRange) => {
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
      const range = { from: "", to: "" };
      update({ scopeId, range, data: null, loading: true, error: "" });
      return load(range);
    },
    show: (range: DateRange) => load(range),
    reload: () => load(view.range),
  };
}
