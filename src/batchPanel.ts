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
    records: `${base}/records?page=${page}&page_size=25&review_status=${filter}`,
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
