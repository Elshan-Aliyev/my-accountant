/** Loading the selected batch's panel without letting an older selection's answers through. */

/** Each load takes a token; only the newest token may change the screen. */
export function createLatestGuard() {
  let latest = 0;
  return {
    begin: () => ++latest,
    isCurrent: (token: number) => token === latest,
    /** Make every in-flight load stale (for example on a scope switch). */
    invalidate: () => {
      latest += 1;
    },
  };
}

/** The panel's requests. Readiness runs the whole batch's validation, so only opening a batch asks for it. */
export function batchPanelPaths(batch: { scope_id: string; id: string }, page: number, filter: string, withReadiness: boolean) {
  const base = `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}`;
  return {
    documents: `${base}/documents`,
    records: `${base}/records?page=${page}&page_size=100&review_status=${filter}`,
    overlaps: `${base}/overlaps`,
    validation: withReadiness ? `${base}/validation` : null,
  };
}

type HistorySummary = { status: string; file_count: number; duplicate_count?: number; record_count?: number };

/** The card's status pill: an import whose every file was already imported says so instead of "completed". */
export function historyStatus(batch: HistorySummary): { label: string; className: string } {
  if (batch.file_count > 0 && batch.duplicate_count === batch.file_count) return { label: "Already imported", className: "status-duplicate" };
  return { label: batch.status, className: `status-${batch.status}` };
}

export function historyCountText(batch: HistorySummary): string {
  const files = `${batch.file_count} ${batch.file_count === 1 ? "file" : "files"}`;
  return batch.record_count === undefined ? files : `${files} · ${batch.record_count} ${batch.record_count === 1 ? "row" : "rows"}`;
}

type BatchRef = { scope_id: string; id: string };

export function excludeNonTransactionsPath(batch: BatchRef): string {
  return `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}/exclude-non-transactions`;
}

export function excludeDuplicateRowsPath(batch: BatchRef): string {
  return `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}/exclude-duplicates`;
}

export function rereadPath(batch: BatchRef): string {
  return `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}/reread`;
}

export function excludeNonTransactionsLabel(count: number): string {
  return count === 1 ? "Exclude the 1 row that is not a transaction" : `Exclude all ${count} rows that are not transactions`;
}

export function excludedResultText(count: number): string {
  if (!count) return "No rows needed excluding.";
  return `Excluded ${count} ${count === 1 ? "row that is not a transaction" : "rows that are not transactions"}.`;
}

export function excludeDuplicateRowsLabel(count: number): string {
  return count === 1 ? "Exclude the 1 exact duplicate row" : `Exclude all ${count} exact duplicate rows`;
}

export function duplicateRowsResultText(count: number): string {
  if (!count) return "No exact duplicate rows needed excluding.";
  return `Excluded ${count} exact ${count === 1 ? "duplicate row" : "duplicate rows"}.`;
}

export function rereadConfirmText(): string {
  return "Read this import's files again with the current importer? Its rows are replaced by a fresh read, so changes you made to them "
    + "(accounts, categories, exclusions, corrections) are cleared. Nothing has been posted from this import.";
}

export function rereadResultText(result: { files_reread: number; rows_before: number; rows_after: number }): string {
  if (!result.files_reread) return "There were no files to read again in this import.";
  return `Read ${result.files_reread} ${result.files_reread === 1 ? "file" : "files"} again: ${result.rows_after} rows (before: ${result.rows_before}).`;
}
