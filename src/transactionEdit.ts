/** Editing one posted transaction (date, description, amount, money in/out), its review flag and its B/P use, and how
 * the register shows who set each category. The server keeps the values as posted beside an edited transaction. */

import { moneyText } from "./format.ts";
import { formatSignedMinor, parseAmount, type RegisterItem } from "./register.ts";

export type EditDraft = { transaction_date: string; description: string; amount: string; direction: string };
export type EditBody = Partial<{ transaction_date: string; description: string; amount_minor: number; direction: string }>;
type Source = NonNullable<RegisterItem["category_source"]>;

const SOURCES: Record<Source, { className: string; title: string }> = {
  user: { className: "source-user", title: "Category chosen by you" },
  rule: { className: "source-rule", title: "Category set automatically by a vendor rule" },
  builtin: { className: "source-builtin", title: "Category set automatically by the merchant list" },
};

export function categorySource(source: RegisterItem["category_source"]): { className: string; title: string } | null {
  return source ? SOURCES[source] ?? null : null;
}

export function useLabel(use: "business" | "personal"): { letter: string; title: string; next: "business" | "personal" } {
  return use === "business"
    ? { letter: "B", title: "Business. Click to mark as personal.", next: "personal" }
    : { letter: "P", title: "Personal. Click to mark as business.", next: "business" };
}

function amountOf(item: RegisterItem, direction: string): number | null {
  const value = item.cells[direction === "credit" ? 6 : 5];
  return typeof value === "number" ? value : null;
}

function directionOf(item: RegisterItem): string {
  if (item.direction === "debit" || item.direction === "credit") return item.direction;
  return Number(item.cells[6] ?? 0) > 0 ? "credit" : "debit";
}

export function editDraft(item: RegisterItem): EditDraft {
  const direction = directionOf(item);
  const amount = amountOf(item, direction);
  return { transaction_date: String(item.cells[0] ?? ""), description: String(item.cells[2] ?? ""),
    amount: amount === null ? "" : formatSignedMinor(amount), direction };
}

/** The fields that differ from the row as shown, or why the form cannot be saved. */
export function editBody(item: RegisterItem, draft: EditDraft): { body: EditBody } | { problem: string } {
  if (!draft.transaction_date) return { problem: "Choose a date." };
  const description = draft.description.trim();
  if (!description) return { problem: "The description cannot be empty." };
  const amount = parseAmount(draft.amount);
  if (amount === null || amount === "invalid" || amount <= 0) return { problem: "The amount must be more than zero, like 45.20." };
  const current = editDraft(item);
  const body: EditBody = {};
  if (draft.transaction_date !== current.transaction_date) body.transaction_date = draft.transaction_date;
  if (description !== current.description) body.description = description;
  if (amount !== parseAmount(current.amount)) body.amount_minor = amount;
  if (draft.direction !== current.direction) body.direction = draft.direction;
  return Object.keys(body).length ? { body } : { problem: "Nothing has changed." };
}

export function asPostedText(item: RegisterItem): string {
  const posted = item.as_posted;
  if (!item.edited || !posted) return "";
  const amount = posted.amount_minor === null ? "—" : moneyText(posted.amount_minor, item.currency);
  return `Edited. As posted: ${posted.transaction_date ?? "—"} · ${posted.description ?? "—"} · money ${posted.direction === "credit" ? "in" : "out"} ${amount}`;
}

export function editPath(scopeId: string, transactionId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/transactions/${encodeURIComponent(transactionId)}`;
}
