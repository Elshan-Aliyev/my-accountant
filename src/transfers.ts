/** Transfers between a scope's own accounts: deterministic suggestions that only the user can confirm or dismiss. */

import { formatSignedMinor } from "./register.ts";

export type TransferLeg = {
  transaction_id: string;
  date: string | null;
  account_id: string | null;
  account_name: string | null;
  description: string;
};
export type TransferCandidate = { out: TransferLeg; in: TransferLeg; amount_minor: number; currency: string; days_apart: number; ambiguous: boolean };
export type TransferLink = { id: string; status: "confirmed" | "dismissed" | "withdrawn"; out: TransferLeg; in: TransferLeg; amount_minor: number; currency: string; updated_at: string };
export type TransferList = { scope_id: string; window_days: number; candidates: TransferCandidate[]; confirmed: TransferLink[]; dismissed: TransferLink[] };
export type TransferView = { scopeId: string; data: TransferList | null; loading: boolean; error: string };
export type TransferDecision = "confirm" | "dismiss";

export function transfersPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/transfers`;
}

/** The POST for a decision on a candidate; the pair is always sent as (money out, money in). */
export function decisionRequest(scopeId: string, candidate: TransferCandidate, decision: TransferDecision): { path: string; body: string } {
  const path = transfersPath(scopeId) + (decision === "dismiss" ? "/dismissals" : "");
  return { path, body: JSON.stringify({ out_transaction_id: candidate.out.transaction_id, in_transaction_id: candidate.in.transaction_id }) };
}

export function undoPath(scopeId: string, linkId: string): string {
  return `${transfersPath(scopeId)}/${encodeURIComponent(linkId)}/undo`;
}

export function legText(leg: TransferLeg): string {
  return `${leg.date ?? "—"} · ${leg.account_name ?? "No account"} · ${leg.description || "—"}`;
}

export function amountText(item: { amount_minor: number; currency: string }): string {
  return `${formatSignedMinor(item.amount_minor)} ${item.currency}`;
}

export function gapText(days: number): string {
  return days === 0 ? "same day" : days === 1 ? "1 day apart" : `${days} days apart`;
}

export function transfersStatus(view: TransferView): string {
  if (view.error) return `Transfers could not be loaded: ${view.error}`;
  if (view.loading || !view.data) return "Loading transfers…";
  const { candidates, confirmed, dismissed } = view.data;
  if (!candidates.length && !confirmed.length && !dismissed.length) return "No possible transfers between this scope's accounts.";
  return candidates.length ? "" : "No possible transfers await review.";
}

export type TransferLoader = {
  /** Show an empty, loading view for the new scope at once, then load it. */
  switchScope: (scopeId: string) => Promise<void>;
  reload: () => Promise<void>;
};

/** Only the newest request for the selected scope is shown; a late answer for another scope is dropped. */
export function createTransferLoader(
  fetchTransfers: (scopeId: string, signal: AbortSignal) => Promise<TransferList>,
  show: (view: TransferView) => void,
): TransferLoader {
  let view: TransferView = { scopeId: "", data: null, loading: false, error: "" };
  let latest = 0;
  let controller: AbortController | null = null;
  const update = (next: TransferView) => {
    view = next;
    show(next);
  };

  const load = async () => {
    if (!view.scopeId) return;
    const scopeId = view.scopeId;
    const request = ++latest;
    controller?.abort();
    const own = new AbortController();
    controller = own;
    update({ ...view, loading: true, error: "" });
    const isCurrent = () => request === latest && scopeId === view.scopeId;
    try {
      const data = await fetchTransfers(scopeId, own.signal);
      if (isCurrent() && data.scope_id === scopeId) update({ scopeId, data, loading: false, error: "" });
    } catch (error) {
      if (isCurrent()) update({ ...view, loading: false, error: error instanceof Error ? error.message : "Request failed." });
    }
  };

  return {
    switchScope(scopeId: string) {
      update({ scopeId, data: null, loading: true, error: "" });
      return load();
    },
    reload: load,
  };
}
