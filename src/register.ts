/** 12-column transaction register for one accounting scope (values exactly as stored in the ledger), with search and
 * category filters and the one change posted transactions allow: their expense category. */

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
};
export type RegisterPage = { scope_id: string; columns: string[]; page: number; page_size: number; total: number; items: RegisterItem[] };
/** ``search``: the description contains it (any case); ``category``: "" for all, "none" for uncategorized, or a category ID. */
export type RegisterFilter = { search: string; category: string };
export const NO_FILTER: RegisterFilter = { search: "", category: "" };
export type RegisterView = { scopeId: string; page: number; data: RegisterPage | null; loading: boolean; error: string; filter: RegisterFilter };
export type CategoryChangeResult = { changed: number; unchanged: number; rules_saved: number };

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
    if (AMOUNT_COLUMNS.has(index)) return `${formatSignedMinor(Number(value))} ${item.currency}`;
    return String(value);
  });
}

export function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

function filterQuery(filter: RegisterFilter): string {
  const params = new URLSearchParams();
  if (filter.search.trim()) params.set("search", filter.search.trim());
  if (filter.category) params.set("category", filter.category);
  return params.toString();
}

export function isFiltered(filter: RegisterFilter): boolean {
  return filterQuery(filter) !== "";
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

export function saveBody(pending: PendingCategories, remember: boolean) {
  return { changes: [...pending].map(([id, category]) => ({ transaction_id: id, category_id: category || null })), remember };
}

export function unsavedText(count: number): string {
  return count ? `${count} unsaved change${count === 1 ? "" : "s"}` : "";
}

export function saveConfirmText(count: number, remember: boolean): string {
  const future = remember ? " Future imports from the same merchants will also get these categories." : "";
  return `Save the category change${count === 1 ? "" : "s"} to ${postedTransactions(count)}? Amounts, dates and tax stay as posted.${future}`;
}

export function saveResultText(result: CategoryChangeResult): string {
  const already = result.unchanged ? ` (${result.unchanged} already had their category)` : "";
  const rules = result.rules_saved ? ` Saved ${result.rules_saved} rule${result.rules_saved === 1 ? "" : "s"} for future imports.` : "";
  return `Saved: ${transactions(result.changed)} changed${already}.${rules}`;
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
