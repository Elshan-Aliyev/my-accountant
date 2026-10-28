/** Financial accounts registered within one accounting scope. */
import type { HistoryView } from "./historyLoader.ts";

export type AccountType = "chequing" | "savings" | "credit_card" | "cash" | "other";
export type Account = {
  id: string;
  scope_id: string;
  name: string;
  account_type: AccountType;
  account_type_label: string;
  currency: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
};

export const ACCOUNT_TYPES: { value: AccountType; label: string }[] = [
  { value: "chequing", label: "Chequing" },
  { value: "savings", label: "Savings" },
  { value: "credit_card", label: "Credit card" },
  { value: "cash", label: "Cash" },
  { value: "other", label: "Other" },
];
export const CURRENCIES = ["CAD", "USD", "EUR", "GBP", "AUD", "NZD", "JPY"];

const NAME_RULE = "Enter an account name of 1 to 80 characters.";

/** Same rule as the server: 1–80 characters after collapsing spaces, no control characters. */
export function validateAccountName(name: string): string | null {
  const cleaned = name.split(/\s+/).filter(Boolean).join(" ");
  // eslint-disable-next-line no-control-regex
  if (cleaned.length < 1 || cleaned.length > 80 || /[\u0000-\u001f\u007f]/.test(name)) return NAME_RULE;
  return null;
}

function sortKey(account: Account): string {
  return `${account.is_active ? 0 : 1}\u0000${account.name.split(/\s+/).filter(Boolean).join(" ").toLowerCase()}`;
}

/** Put a created or changed account into the shown list, but only if it belongs to that list's scope. */
export function applyAccountChange(view: HistoryView<Account>, changed: Account): HistoryView<Account> {
  if (changed.scope_id !== view.scopeId) return view;
  const items = [...view.items.filter((item) => item.id !== changed.id), changed];
  items.sort((a, b) => (sortKey(a) < sortKey(b) ? -1 : sortKey(a) > sortKey(b) ? 1 : 0));
  return { ...view, items };
}

export const ACCOUNT_INVALID = "Please check the account name, type and currency.";
const VALUE_ERROR = "Value error, ";

/**
 * A readable message for an API error body. A field validator's own sentence ("Value error, ...") is shown as is;
 * other structured validation errors become ``invalidMessage``.
 */
export function errorDetailMessage(detail: unknown, status: number, invalidMessage = "Please check the entered values."): string {
  if (typeof detail === "string" && detail) return detail;
  const message = (detail as { message?: unknown } | null)?.message;
  if (typeof message === "string" && message) return message;
  if (status === 422) {
    const own = Array.isArray(detail)
      ? detail.map((item) => (item as { msg?: unknown })?.msg).find((msg) => typeof msg === "string" && msg.startsWith(VALUE_ERROR))
      : undefined;
    return typeof own === "string" ? own.slice(VALUE_ERROR.length) : invalidMessage;
  }
  return `Request failed (${status})`;
}
