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
