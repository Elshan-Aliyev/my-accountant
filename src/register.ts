/** Read-only 12-column transaction register for one accounting scope (values exactly as stored in the ledger). */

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
  account_id: string | null;
  account_name: string | null;
  source_record_id: string | null;
};
export type RegisterPage = { scope_id: string; columns: string[]; page: number; page_size: number; total: number; items: RegisterItem[] };
export type RegisterView = { scopeId: string; page: number; data: RegisterPage | null; loading: boolean; error: string };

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

export function registerPath(scopeId: string, page: number, pageSize: number): string {
  return `/scopes/${encodeURIComponent(scopeId)}/transactions?page=${page}&page_size=${pageSize}`;
}

export function registerStatus(view: RegisterView): string {
  if (view.error) return `The register could not be loaded: ${view.error}`;
  if (view.loading || !view.data) return "Loading transactions…";
  return view.data.total === 0 ? "No posted transactions in this scope yet." : "";
}

export type RegisterLoader = {
  /** Show an empty, loading register for the new scope at once (page 1), then load it. */
  switchScope: (scopeId: string) => Promise<void>;
  goTo: (page: number) => Promise<void>;
  /** Reload the current page, e.g. after posting. */
  reload: () => Promise<void>;
};

/** Same protection as the import-history loader: only the newest request for the selected scope is shown. */
export function createRegisterLoader(
  fetchPage: (scopeId: string, page: number, signal: AbortSignal) => Promise<RegisterPage>,
  show: (view: RegisterView) => void,
): RegisterLoader {
  let view: RegisterView = { scopeId: "", page: 1, data: null, loading: false, error: "" };
  let latest = 0;
  let controller: AbortController | null = null;
  const update = (next: RegisterView) => {
    view = next;
    show(next);
  };

  const load = async (page: number) => {
    if (!view.scopeId) return;
    const scopeId = view.scopeId;
    const request = ++latest;
    controller?.abort();
    const own = new AbortController();
    controller = own;
    update({ ...view, page, loading: true, error: "" });
    const isCurrent = () => request === latest && scopeId === view.scopeId;
    try {
      const data = await fetchPage(scopeId, page, own.signal);
      if (isCurrent() && data.scope_id === scopeId) update({ scopeId, page, data, loading: false, error: "" });
    } catch (error) {
      if (isCurrent()) update({ ...view, loading: false, error: error instanceof Error ? error.message : "Request failed." });
    }
  };

  return {
    switchScope(scopeId: string) {
      update({ scopeId, page: 1, data: null, loading: true, error: "" });
      return load(1);
    },
    goTo: (page: number) => load(Math.max(1, page)),
    reload: () => load(view.page),
  };
}
