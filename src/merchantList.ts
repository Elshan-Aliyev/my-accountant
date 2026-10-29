/** The built-in Canadian merchant list as one scope sees it: on or off, and which merchants it switched off. */

export type MerchantEntry = {
  key: string;
  category: string;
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

export function merchantListSummary(state: MerchantListState): string {
  if (!state.enabled) return `Off in this scope. ${plural(state.entry_count, "merchant is", "merchants are")} listed; nothing is categorized by the list.`;
  const rows = state.entries.reduce((sum, entry) => sum + entry.pending_matches, 0);
  const off = state.entries.filter((entry) => entry.excluded).length;
  const parts = [`On: ${plural(rows, "unposted row is", "unposted rows are")} categorized by the list.`];
  if (off) parts.push(`${plural(off, "merchant", "merchants")} switched off.`);
  if (state.entries_without_category) parts.push(`${plural(state.entries_without_category, "merchant has", "merchants have")} no matching category in this scope (add the starter categories).`);
  return parts.join(" ");
}
