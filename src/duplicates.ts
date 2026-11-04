/** Finding transactions posted twice: groups suggested by the server, which copies are ticked for removal, and texts.
 * Removing hides a copy from the ledger (it stays in the history and can be restored); see backend duplicates.py. */

export type DuplicateItem = {
  id: string; transaction_date: string | null; description: string; account_name: string | null; currency: string;
  direction: "debit" | "credit"; amount_minor: number; category: string | null; category_source: string | null; in_transfer: boolean;
};
export type DuplicateGroup = {
  confidence: "likely" | "possible"; similarity: number; keep_id: string; remove_ids: string[]; items: DuplicateItem[];
};
export type DuplicateResult = { scope_id: string; total: number; groups: DuplicateGroup[] };

const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export function duplicatesPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/duplicates`;
}

export function dismissPath(scopeId: string): string {
  return `${duplicatesPath(scopeId)}/dismiss`;
}

export function removePath(scopeId: string, restore = false): string {
  return `/scopes/${encodeURIComponent(scopeId)}/transactions/${restore ? "restore" : "remove"}`;
}

export function initialTicks(groups: DuplicateGroup[]): Set<string> {
  return new Set(groups.flatMap((group) => group.remove_ids));
}

/** Tick every copy in the group except the kept one and any in a confirmed transfer. */
export function tickExtras(ticks: ReadonlySet<string>, group: DuplicateGroup): Set<string> {
  const next = new Set(ticks);
  for (const item of group.items) if (item.id !== group.keep_id && !item.in_transfer) next.add(item.id);
  return next;
}

export function removeProblem(groups: DuplicateGroup[], ticks: ReadonlySet<string>): string {
  if (!ticks.size) return "Tick the copies to remove first.";
  if (groups.some((group) => group.items.every((item) => ticks.has(item.id)))) return "Every copy in a group is ticked. Keep at least one in each group.";
  return "";
}

export function untickedGroups(groups: DuplicateGroup[], ticks: ReadonlySet<string>): DuplicateGroup[] {
  return groups.filter((group) => !group.items.some((item) => ticks.has(item.id)));
}

export function summaryText(groups: DuplicateGroup[], ticks: ReadonlySet<string>): string {
  if (!groups.length) return "No duplicates found.";
  const likely = groups.filter((group) => group.confidence === "likely").length;
  const possible = groups.length - likely;
  return `${likely} likely and ${plural(possible, "possible group")} · ${plural(ticks.size, "copy", "copies")} ticked for removal`;
}

export function removeConfirmText(count: number): string {
  return `Remove ${plural(count, "duplicate copy", "duplicate copies")} from the ledger? They are kept in the history and can be restored with Show removed.`;
}

export function removedResultText(count: number): string {
  return `${plural(count, "duplicate copy", "duplicate copies")} removed. ${count === 1 ? "It" : "They"} can be restored with Show removed.`;
}

export function dismissUntickedText(count: number): string {
  return `Mark the ${plural(count, "group")} with nothing ticked as not duplicates? ${count === 1 ? "It" : "They"} will not be suggested again.`;
}
