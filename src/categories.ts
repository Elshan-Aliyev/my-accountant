/** Expense categories and vendor rules (merchant or exact description), owned by one accounting scope. */
import type { HistoryView } from "./historyLoader.ts";

export type Category = { id: string; scope_id: string; name: string; is_active: boolean };
export type VendorRule = {
  id: string;
  scope_id: string;
  /** The key the rule matches: a merchant name (store numbers and province removed) or a whole description. */
  match_text: string;
  match_kind: "merchant" | "exact";
  category_id: string;
  category_name: string;
  category_active: boolean;
  is_active: boolean;
  /** Unposted, included rows that currently take their category from this rule. */
  pending_matches: number;
  /** The key is only a bank's transaction-type code (e.g. "c-idp"), saved before those were recognised: it names no merchant. */
  prefix_only?: boolean;
  /** A shorter active rule that already gives these descriptions the same category: this rule is not needed. */
  covered_by?: string | null;
  updated_at: string;
};
/** A row's effective category: its own choice ("user"), a vendor rule ("rule"), the built-in merchant list ("builtin"), or none. */
export type CategoryRef = {
  id: string | null;
  name: string | null;
  source: "user" | "rule" | "builtin" | null;
  rule_id: string | null;
  rule_match?: string | null;
  /** For the row's own choice: the rule or list category it replaces on this row only (the rule itself is unchanged). */
  overrides?: { name: string; source: "rule" | "builtin"; match: string } | null;
};

const NAME_RULE = "Enter a category name of 1 to 80 characters.";

export function validateCategoryName(name: string): string | null {
  const cleaned = name.split(/\s+/).filter(Boolean).join(" ");
  // eslint-disable-next-line no-control-regex
  if (cleaned.length < 1 || cleaned.length > 80 || /[\u0000-\u001f\u007f]/.test(name)) return NAME_RULE;
  return null;
}

/** A merchant name typed for a rule or a list entry; the service also drops the bank's card code and store numbers. */
export function validateMerchantText(text: string): string | null {
  return (text.match(/\p{L}/gu) ?? []).length >= 3 ? null : "Enter a merchant name with at least 3 letters.";
}

export function categoryLabel(category: CategoryRef): string {
  if (!category.id || !category.name) return "Uncategorized";
  if (category.source === "rule") return `${category.name} (vendor rule)`;
  if (category.source === "user" && category.overrides) return `${category.name} (exception)`;
  return category.source === "builtin" ? `${category.name} (built-in list)` : category.name;
}

/**
 * Whether "Remember for this merchant" starts ticked: only for a row nothing categorized yet. When a rule or the
 * list already gave the row a category, a different choice is an exception for that row and must not change the rule.
 */
export function rememberDefault(category: CategoryRef): boolean {
  return category.source === null || (category.source === "user" && !category.overrides);
}

export function exceptionText(category: CategoryRef): string | null {
  const replaced = category.source === "user" ? category.overrides : null;
  if (!replaced) return null;
  const from = replaced.source === "rule" ? "your rule" : "the built-in list";
  return `Exception for this row only: ${from} (“${replaced.match}”) gives ${replaced.name}, and still does for other rows.`;
}

export function ruleSummary(rule: VendorRule): string {
  if (rule.prefix_only) {
    return `“${rule.match_text}” is only the bank's card-purchase code, not a merchant: this rule no longer matches anything. `
      + "Edit it to the merchant's name, or stop it.";
  }
  if (rule.covered_by && rule.category_active) return `Not needed: “${rule.covered_by}” already gives ${rule.category_name} to these descriptions.`;
  const match = rule.match_kind === "merchant" ? `Descriptions starting with “${rule.match_text}”` : `Exactly “${rule.match_text}”`;
  if (!rule.category_active) return `${match} → ${rule.category_name} (category inactive: rule not applied)`;
  return `${match} → ${rule.category_name} · ${rule.pending_matches} unposted ${rule.pending_matches === 1 ? "row" : "rows"}`;
}

export function coveredRulesText(count: number): string {
  return `Stop ${count} ${count === 1 ? "rule" : "rules"} a shorter rule already covers`;
}

const sortKey = (category: Category) => `${category.is_active ? 0 : 1}\u0000${category.name.toLowerCase()}`;

/** Put a created or changed category into the shown list, but only if it belongs to that list's scope. */
export function applyCategoryChange(view: HistoryView<Category>, changed: Category): HistoryView<Category> {
  if (changed.scope_id !== view.scopeId) return view;
  const items = [...view.items.filter((item) => item.id !== changed.id), changed];
  items.sort((a, b) => (sortKey(a) < sortKey(b) ? -1 : sortKey(a) > sortKey(b) ? 1 : 0));
  return { ...view, items };
}
