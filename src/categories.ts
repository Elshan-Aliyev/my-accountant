/** Expense categories and exact vendor rules, owned by one accounting scope. */
import type { HistoryView } from "./historyLoader.ts";

export type Category = { id: string; scope_id: string; name: string; is_active: boolean };
export type VendorRule = {
  id: string;
  scope_id: string;
  /** The normalized description the rule matches exactly. */
  match_text: string;
  category_id: string;
  category_name: string;
  category_active: boolean;
  is_active: boolean;
  updated_at: string;
};
/** A row's effective category: its own choice ("user"), an exact vendor rule ("rule"), or none. */
export type CategoryRef = { id: string | null; name: string | null; source: "user" | "rule" | null; rule_id: string | null };

const NAME_RULE = "Enter a category name of 1 to 80 characters.";

export function validateCategoryName(name: string): string | null {
  const cleaned = name.split(/\s+/).filter(Boolean).join(" ");
  // eslint-disable-next-line no-control-regex
  if (cleaned.length < 1 || cleaned.length > 80 || /[\u0000-\u001f\u007f]/.test(name)) return NAME_RULE;
  return null;
}

export function categoryLabel(category: CategoryRef): string {
  if (!category.id || !category.name) return "Uncategorized";
  return category.source === "rule" ? `${category.name} (vendor rule)` : category.name;
}

const sortKey = (category: Category) => `${category.is_active ? 0 : 1}\u0000${category.name.toLowerCase()}`;

/** Put a created or changed category into the shown list, but only if it belongs to that list's scope. */
export function applyCategoryChange(view: HistoryView<Category>, changed: Category): HistoryView<Category> {
  if (changed.scope_id !== view.scopeId) return view;
  const items = [...view.items.filter((item) => item.id !== changed.id), changed];
  items.sort((a, b) => (sortKey(a) < sortKey(b) ? -1 : sortKey(a) > sortKey(b) ? 1 : 0));
  return { ...view, items };
}
