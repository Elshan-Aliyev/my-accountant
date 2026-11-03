/** Posting a ready import batch into the ledger: what to confirm, and how to report the outcome. */
import type { Finding, ValidationResult } from "./staging.ts";

export type PostingResult = {
  batch_id: string;
  scope_id: string;
  status: "posted" | "partial";
  already_posted?: boolean;
  posted_count: number;
  excluded_count: number;
  posted_at: string;
  transaction_ids: string[];
  remaining_count?: number;
  remaining_files?: number;
  posted_this_pass?: number;
};
type ProblemRow = { record_id: string; source_locator: string; findings: Finding[] };
type PostingDetail = { code: string; message: string; rows: ProblemRow[]; batch_findings: { code: string; message: string }[] };

const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

/** The button is enabled only from a current "ready" check and while no posting request is in flight. */
export function canPost(validation: ValidationResult | null, inFlight: boolean): boolean {
  return !!validation && (validation.ready_for_posting ?? validation.ready) && !validation.posting && !inFlight;
}

export function confirmPostingText(validation: ValidationResult): string {
  const { ready, excluded } = validation.counts;
  if (!ready && validation.partial_posting) {
    return "Finish this import? All remaining rows are already posted or excluded. No new transactions will be created.";
  }
  const what = ready === 1 ? "the 1 ready row as a ledger transaction" : `the ${ready} ready rows as ledger transactions`;
  const pending = validation.counts.needs_attention ? ` ${validation.counts.needs_attention} unresolved ${validation.counts.needs_attention === 1 ? "row will remain staged" : "rows will remain staged"}.` : "";
  const skipped = excluded ? ` ${plural(excluded, "excluded row", "excluded rows")} will not be posted.` : "";
  return `Post ${what}?${pending}${skipped} This cannot be undone from this screen.`;
}

export function postedCounts(result: PostingResult): string {
  const excluded = result.excluded_count ? ` (${plural(result.excluded_count, "excluded row", "excluded rows")} not posted)` : "";
  return `${plural(result.posted_count, "transaction", "transactions")}${excluded}`;
}

export function summarizePosting(result: PostingResult): string {
  if (result.already_posted) return `This import was already posted: ${postedCounts(result)}. No new transactions were created.`;
  if (result.status === "partial") {
    const files = result.remaining_files ? ` ${result.remaining_files} failed ${result.remaining_files === 1 ? "file remains" : "files remain"} retryable.` : "";
    return `Posted ${result.posted_count} ready ${result.posted_count === 1 ? "row" : "rows"}. ${result.remaining_count ?? 0} rows remain staged for review.${files}`;
  }
  return `Posted ${postedCounts(result)}.`;
}

/** A refusal carries its own message; a lost response is reported as unknown, never as "not posted". */
export function postingFailureMessage(reason: unknown): string {
  if (reason instanceof TypeError) {
    return "No answer was received, so it is not yet known whether the import was posted. Checking now; posting again never creates a second set of transactions.";
  }
  return reason instanceof Error ? reason.message : "Posting could not be completed.";
}

export function problemRows(reason: unknown): { record_id: string; source_locator: string; text: string }[] {
  const detail = (reason as { detail?: PostingDetail } | null)?.detail;
  if (!detail || !Array.isArray(detail.rows)) return [];
  return detail.rows.map((row) => ({
    record_id: row.record_id, source_locator: row.source_locator, text: row.findings.map((finding) => finding.message).join(" "),
  }));
}

export function resultIsShown(result: { scope_id: string; batch_id: string }, currentScope: string, currentBatch: string): boolean {
  return result.scope_id === currentScope && result.batch_id === currentBatch;
}
