/** 12-column transaction register for one accounting scope (values exactly as stored in the ledger), with search and
 * category filters and category changes. Editing one transaction, its flag and its B/P use: see transactionEdit.ts. */
import { dateText, moneyText } from "./format.ts";

export const REGISTER_COLUMNS = [
  "Date", "Payment Source", "Description", "Expense Category", "Tax category", "Withdrawal (HST)", "Deposit (HST)",
  "Withdrawal (-HST)", "Deposit (-HST)", "HST Amount $", "HST", "Net Amount",
] as const;

type Cell = string | number | null;
export type RegisterItem = {
  id: string;
  /** In REGISTER_COLUMNS order; amounts are integer cents in ``currency``, null when not established. */
  cells: Cell[];
  currency: string;
  category_id?: string | null;
  account_id: string | null;
  account_name: string | null;
  source_record_id: string | null;
  /** debit (money out) or credit (money in). */
  direction?: string | null;
  /** Who set the category: "user", "rule", "builtin" (the merchant list); null when uncategorized. */
  category_source?: "user" | "rule" | "builtin" | null;
  use_type?: "business" | "personal";
  flagged?: boolean;
  flag_note?: string | null;
  edited?: boolean;
  /** The values as posted, once the transaction has been edited. */
  as_posted?: { transaction_date: string | null; description: string | null; amount_minor: number | null; direction: string | null } | null;
};
/** Totals of every match in one currency (not just the page). */
export type CurrencyTotals = { currency: string; count: number; money_out_minor: number; money_in_minor: number; amount_unknown_count: number };
export type RegisterPage = {
  scope_id: string; columns: string[]; page: number; page_size: number; total: number; totals?: CurrencyTotals[]; items: RegisterItem[];
};
/** One match from the matching-IDs list: enough to stage a category and total a selection. */
export type MatchItem = { id: string; category_id: string | null; currency: string; withdrawal_minor: number | null; deposit_minor: number | null };
export type KnownAmounts = Pick<MatchItem, "currency" | "withdrawal_minor" | "deposit_minor">;
export type SortKey = "date" | "source" | "description" | "category" | "withdrawal" | "deposit";
/** Register column index -> its sort key (the columns that can be sorted). */
export const SORTABLE_COLUMNS: Partial<Record<number, SortKey>> = { 0: "date", 1: "source", 2: "description", 3: "category", 5: "withdrawal", 6: "deposit" };
export const PAGE_SIZES = [50, 200, 1000] as const;
/** What the register shows, as typed: ``search`` (description, or an amount as shown), ``category`` ("" all, "none"
 * uncategorized, or an ID), ``account``, inclusive ISO dates, ``direction`` ("" both, "out", "in"), amounts as typed
 * (dollars), only flagged rows, business or personal use, removed (duplicate) rows instead of the ledger, the sort
 * and the page size. */
export type RegisterFilter = {
  search: string; category: string; account: string; dateFrom: string; dateTo: string; direction: "" | "out" | "in";
  amountMin: string; amountMax: string; flagged: boolean; use: "" | "business" | "personal"; removed: boolean; sort: SortKey; dir: "asc" | "desc"; pageSize: number;
};
export const NO_FILTER: RegisterFilter = {
  search: "", category: "", account: "", dateFrom: "", dateTo: "", direction: "", amountMin: "", amountMax: "", flagged: false, use: "", removed: false, sort: "date", dir: "desc", pageSize: 50,
};
export type RegisterView = { scopeId: string; page: number; data: RegisterPage | null; loading: boolean; error: string; filter: RegisterFilter };
export type CategoryChangeResult = { changed: number; unchanged: number; rules_saved: number; also_applied?: number };

export const REGISTER_PAGE_SIZE = 50;
const AMOUNT_COLUMNS = new Set([5, 6, 7, 8, 9, 11]);
const HST_LABELS: Record<string, string> = {
  undetermined: "Undetermined", included: "Included", additional: "Additional", exempt: "Exempt", zero_rated: "Zero-rated",
};
const UNKNOWN = "—";

/** Integer cents to a decimal string without floating point; negatives use a minus sign. */
export function formatSignedMinor(minor: number): string {
  const magnitude = Math.abs(minor);
  const text = `${Math.floor(magnitude / 100)}.${String(magnitude % 100).padStart(2, "0")}`;
  return minor < 0 ? `−${text}` : text;
}

/** Display text for the twelve cells. Unknown stays "—" (never 0); a missing category reads "Uncategorized". */
export function toRegisterRow(item: RegisterItem): string[] {
  return item.cells.map((value, index) => {
    if (index === 3) return value === null ? "Uncategorized" : String(value);
    if (index === 10) return value === null ? UNKNOWN : HST_LABELS[String(value)] ?? String(value);
    if (value === null || value === "") return UNKNOWN;
    if (AMOUNT_COLUMNS.has(index)) return moneyText(Number(value), item.currency);
    if (index === 0) return dateText(String(value));
    return String(value);
  });
}

/** The statement amount as signed cash flow (in positive, out negative), from the gross pair, which is always stored;
 * null when neither side is known. Unlike Net Amount it does not wait for the HST treatment. */
export function signedAmountMinor(item: RegisterItem): number | null {
  const out = item.cells[5], into = item.cells[6];
  if ((out === null || out === "") && (into === null || into === "")) return null;
  return Number(into || 0) - Number(out || 0);
}

export function registerAmountText(item: RegisterItem): string {
  const minor = signedAmountMinor(item);
  return minor === null ? UNKNOWN : moneyText(minor, item.currency);
}

export function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

/** Dollars as typed ("$1,800.00", "45.2") to exact cents; null when empty, "invalid" otherwise. */
export function parseAmount(text: string): number | null | "invalid" {
  const plain = text.replace(/[\s$,]/g, "");
  if (!plain) return null;
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(plain);
  if (!match) return "invalid";
  return Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
}

/** Why the typed filter cannot be applied ("" when it can). */
export function filterProblem(filter: RegisterFilter): string {
  const min = parseAmount(filter.amountMin);
  const max = parseAmount(filter.amountMax);
  if (min === "invalid" || max === "invalid") return "Amounts must be numbers like 45.20.";
  if (min !== null && max !== null && min > max) return "The minimum amount is above the maximum.";
  if (filter.dateFrom && filter.dateTo && filter.dateFrom > filter.dateTo) return "The start date is after the end date.";
  return "";
}

function filterParams(filter: RegisterFilter): URLSearchParams {
  const params = new URLSearchParams();
  const set = (name: string, value: string | number | null | "invalid") => {
    if (value !== null && value !== "" && value !== "invalid") params.set(name, String(value));
  };
  set("search", filter.search.trim());
  set("category", filter.category);
  set("account", filter.account);
  set("date_from", filter.dateFrom);
  set("date_to", filter.dateTo);
  set("direction", filter.direction);
  set("amount_min", parseAmount(filter.amountMin));
  set("amount_max", parseAmount(filter.amountMax));
  if (filter.flagged) params.set("flagged", "true");
  set("use", filter.use);
  if (filter.removed) params.set("removed", "true");
  return params;
}

function filterQuery(filter: RegisterFilter): string {
  const params = filterParams(filter);
  if (filter.sort !== NO_FILTER.sort || filter.dir !== NO_FILTER.dir) {
    params.set("sort", filter.sort);
    params.set("dir", filter.dir);
  }
  return params.toString();
}

/** True when rows are being left out (sorting and page size do not count). */
export function isFiltered(filter: RegisterFilter): boolean {
  return filterParams(filter).toString() !== "";
}

/** Sort by ``key``; the same key again reverses it. Text sorts A→Z first; dates and amounts largest first. */
export function sortedBy(filter: RegisterFilter, key: SortKey): RegisterFilter {
  if (filter.sort === key) return { ...filter, dir: filter.dir === "asc" ? "desc" : "asc" };
  return { ...filter, sort: key, dir: key === "source" || key === "description" || key === "category" ? "asc" : "desc" };
}

export function sortIndicator(filter: RegisterFilter, key: SortKey): string {
  if (filter.sort !== key) return "";
  return filter.dir === "asc" ? " ▲" : " ▼";
}

export function totalsText(totals: CurrencyTotals[]): string {
  return totals.map((group) => `${group.currency}: out ${moneyText(group.money_out_minor)}, in ${moneyText(group.money_in_minor)}`
    + (group.amount_unknown_count ? ` (${group.amount_unknown_count} without an amount)` : "")).join(" · ");
}

/** Totals of the selected rows, from the amounts the screen has loaded for them (every selected row has been loaded). */
export function selectionTotals(selected: ReadonlySet<string>, known: ReadonlyMap<string, KnownAmounts>): CurrencyTotals[] {
  const groups = new Map<string, CurrencyTotals>();
  for (const id of selected) {
    const row = known.get(id);
    if (!row) continue;
    const group = groups.get(row.currency) ?? { currency: row.currency, count: 0, money_out_minor: 0, money_in_minor: 0, amount_unknown_count: 0 };
    group.count += 1;
    group.money_out_minor += row.withdrawal_minor ?? 0;
    group.money_in_minor += row.deposit_minor ?? 0;
    if (row.withdrawal_minor === null && row.deposit_minor === null) group.amount_unknown_count += 1;
    groups.set(row.currency, group);
  }
  return [...groups.values()].sort((a, b) => a.currency.localeCompare(b.currency));
}

export function registerPath(scopeId: string, page: number, pageSize: number, filter: RegisterFilter = NO_FILTER): string {
  const query = filterQuery(filter);
  return `/scopes/${encodeURIComponent(scopeId)}/transactions?page=${page}&page_size=${pageSize}${query ? `&${query}` : ""}`;
}

/** Every transaction ID matching the filter, for "select all matching". */
export function matchingIdsPath(scopeId: string, filter: RegisterFilter): string {
  const query = filterQuery(filter);
  return `/scopes/${encodeURIComponent(scopeId)}/transactions/ids${query ? `?${query}` : ""}`;
}

export function categoryChangePath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/transactions/category`;
}

export function registerStatus(view: RegisterView): string {
  if (view.error) return `The register could not be loaded: ${view.error}`;
  if (view.loading || !view.data) return "Loading transactions…";
  if (view.data.total > 0) return "";
  return isFiltered(view.filter) ? "No posted transactions match this search or filter." : "No posted transactions in this scope yet.";
}

export function pageSelection(selected: ReadonlySet<string>, pageIds: string[]): "none" | "some" | "all" {
  const count = pageIds.filter((id) => selected.has(id)).length;
  if (!count) return "none";
  return count === pageIds.length ? "all" : "some";
}

/** A copy of ``selected`` with ``ids`` added (``on``) or removed. */
export function toggleIds(selected: ReadonlySet<string>, ids: string[], on: boolean): Set<string> {
  const next = new Set(selected);
  for (const id of ids) {
    if (on) next.add(id);
    else next.delete(id);
  }
  return next;
}

const transactions = (count: number) => `${count} transaction${count === 1 ? "" : "s"}`;
const postedTransactions = (count: number) => `${count} posted transaction${count === 1 ? "" : "s"}`;

export function selectionText(selectedCount: number, matchCount: number): string {
  if (!selectedCount) return "";
  if (selectedCount === matchCount && matchCount > 1) return `All ${matchCount} matching transactions selected`;
  return `${transactions(selectedCount)} selected`;
}

/** Unsaved category changes: transaction ID -> category ID ("" = uncategorized). Nothing is written until Save. */
export type PendingCategories = ReadonlyMap<string, string>;

/** Stage ``category`` for ``ids``. A change back to a row's saved category (from ``saved``) is dropped; a row whose
 * saved category is not known here is staged anyway (the save reports it as unchanged). */
export function stageCategory(pending: PendingCategories, ids: string[], category: string, saved: ReadonlyMap<string, string>): Map<string, string> {
  const next = new Map(pending);
  for (const id of ids) {
    if (saved.get(id) === category) next.delete(id);
    else next.set(id, category);
  }
  return next;
}

/** The category a row shows: its unsaved choice, else its saved one ("" = uncategorized). */
export function shownCategory(pending: PendingCategories, item: Pick<RegisterItem, "id" | "category_id">): string {
  return pending.get(item.id) ?? item.category_id ?? "";
}

/** ``applyToUncategorized``: every other uncategorized posted transaction of the same merchants gets the same category. */
export function saveBody(pending: PendingCategories, remember: boolean, applyToUncategorized: boolean) {
  return {
    changes: [...pending].map(([id, category]) => ({ transaction_id: id, category_id: category || null })), remember,
    apply_to_uncategorized: applyToUncategorized,
  };
}

export function ruleMatchesPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/transactions/rule-matches`;
}

/** Stage each rule match's category, except on rows the user has already changed themselves. */
export function stageMatches(pending: PendingCategories, matches: Pick<MatchItem, "id" | "category_id">[], saved: ReadonlyMap<string, string>): Map<string, string> {
  let next = new Map(pending);
  for (const match of matches) {
    if (!next.has(match.id)) next = stageCategory(next, [match.id], match.category_id ?? "", saved);
  }
  return next;
}

export function ruleMatchesText(count: number, keptOwn = 0): string {
  if (!count) return "No uncategorized transactions match your category rules.";
  const kept = keptOwn ? ` (${keptOwn} already had your own unsaved change)` : "";
  return count === 1
    ? `1 uncategorized transaction matches your category rules${kept}. It is highlighted; check it, then Save changes.`
    : `${count} uncategorized transactions match your category rules${kept}. They are highlighted; check them, then Save changes.`;
}

export function unsavedText(count: number): string {
  return count ? `${count} unsaved change${count === 1 ? "" : "s"}` : "";
}

export function saveConfirmText(count: number, remember: boolean, applyToUncategorized: boolean): string {
  const others = applyToUncategorized ? " Every other uncategorized transaction from the same merchants will get the same category too." : "";
  const future = remember ? " Future imports from the same merchants will also get these categories." : "";
  return `Save the category change${count === 1 ? "" : "s"} to ${postedTransactions(count)}? Amounts, dates and tax stay as posted.${others}${future}`;
}

export function saveResultText(result: CategoryChangeResult): string {
  const already = result.unchanged ? ` (${result.unchanged} already had their category)` : "";
  const also = result.also_applied
    ? ` Also set on ${result.also_applied} other uncategorized transaction${result.also_applied === 1 ? "" : "s"} from the same merchants.` : "";
  const rules = result.rules_saved ? ` Saved ${result.rules_saved} rule${result.rules_saved === 1 ? "" : "s"} for future imports.` : "";
  return `Saved: ${transactions(result.changed)} changed${already}.${also}${rules}`;
}

export type RegisterLoader = {
  /** Show an empty, loading register for the new scope at once (page 1, no filter), then load it. */
  switchScope: (scopeId: string) => Promise<void>;
  goTo: (page: number) => Promise<void>;
  /** Apply a search or category filter and show its page 1. */
  setFilter: (filter: RegisterFilter) => Promise<void>;
  /** Reload the current page, e.g. after posting or a category change. */
  reload: () => Promise<void>;
};

/** Same protection as the import-history loader: only the newest request for the selected scope is shown. */
export function createRegisterLoader(
  fetchPage: (scopeId: string, page: number, signal: AbortSignal, filter: RegisterFilter) => Promise<RegisterPage>,
  show: (view: RegisterView) => void,
): RegisterLoader {
  let view: RegisterView = { scopeId: "", page: 1, data: null, loading: false, error: "", filter: NO_FILTER };
  let latest = 0;
  let controller: AbortController | null = null;
  const update = (next: RegisterView) => {
    view = next;
    show(next);
  };

  const load = async (page: number) => {
    if (!view.scopeId) return;
    const { scopeId, filter } = view;
    const request = ++latest;
    controller?.abort();
    const own = new AbortController();
    controller = own;
    update({ ...view, page, loading: true, error: "" });
    const isCurrent = () => request === latest && scopeId === view.scopeId;
    try {
      const data = await fetchPage(scopeId, page, own.signal, filter);
      if (isCurrent() && data.scope_id === scopeId) update({ scopeId, page, data, loading: false, error: "", filter });
    } catch (error) {
      if (isCurrent()) update({ ...view, loading: false, error: error instanceof Error ? error.message : "Request failed." });
    }
  };

  return {
    switchScope(scopeId: string) {
      update({ scopeId, page: 1, data: null, loading: true, error: "", filter: NO_FILTER });
      return load(1);
    },
    goTo: (page: number) => load(Math.max(1, page)),
    setFilter(filter: RegisterFilter) {
      view = { ...view, filter };
      return load(1);
    },
    reload: () => load(view.page),
  };
}
