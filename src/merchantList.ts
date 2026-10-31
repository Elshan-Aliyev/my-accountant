/** The merchant list as one scope sees it: on or off, merchants it switched off, recategorized or added. */

export type MerchantEntry = {
  key: string;
  /** The category the entry gives in this scope. */
  category: string;
  /** The built-in list's own category; null for a merchant the user added. */
  default_category: string | null;
  /** The category the user chose for this entry (recategorized or own merchant); null while it uses the built-in one. */
  category_id: string | null;
  custom: boolean;
  match: "prefix" | "exact";
  /** The scope has an active category with this name, so the entry can apply. */
  category_available: boolean;
  excluded: boolean;
  /** Unposted, included money-out rows that currently take their category from this entry. */
  pending_matches: number;
};
export type MerchantListState = {
  scope_id: string;
  enabled: boolean;
  version: string;
  entry_count: number;
  entries_without_category: number;
  entries: MerchantEntry[];
};

export function filterEntries(entries: MerchantEntry[], query: string): MerchantEntry[] {
  const wanted = query.trim().toLowerCase();
  if (!wanted) return entries;
  return entries.filter((entry) => entry.key.includes(wanted) || entry.category.toLowerCase().includes(wanted));
}

const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

export function entryDetail(entry: MerchantEntry, enabled: boolean): string {
  let text = `→ ${entry.category}`;
  if (!entry.category_available) text += entry.custom || entry.category_id ? " (no such active category in this scope)" : " (no such category in this scope)";
  if (!entry.custom && entry.category_id) text += ` (built-in: ${entry.default_category})`;
  if (entry.custom) text += " · your merchant";
  if (entry.match === "exact") text += " · exact name only";
  if (enabled && entry.pending_matches) text += ` · ${plural(entry.pending_matches, "unposted row", "unposted rows")}`;
  return text;
}

export function merchantListSummary(state: MerchantListState): string {
  if (!state.enabled) return `Off in this scope. ${plural(state.entry_count, "merchant is", "merchants are")} listed; nothing is categorized by the list.`;
  const rows = state.entries.reduce((sum, entry) => sum + entry.pending_matches, 0);
  const off = state.entries.filter((entry) => entry.excluded).length;
  const parts = [`On: ${plural(rows, "unposted row is", "unposted rows are")} categorized by the list.`];
  if (off) parts.push(`${plural(off, "merchant", "merchants")} switched off.`);
  const own = state.entries.filter((entry) => entry.custom).length;
  const changed = state.entries.filter((entry) => !entry.custom && entry.category_id).length;
  const mine = [own && plural(own, "merchant of your own", "merchants of your own"),
    changed && plural(changed, "built-in merchant with your category", "built-in merchants with your category")].filter(Boolean);
  if (mine.length) parts.push(`${mine.join(", ")}.`);
  if (state.entries_without_category) parts.push(`${plural(state.entries_without_category, "merchant has", "merchants have")} no matching category in this scope (add the starter categories).`);
  return parts.join(" ");
}
