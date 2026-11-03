/** Review of staged rows: account assignment, corrections and posting readiness (nothing is posted here). */
import type { CategoryRef } from "./categories.ts";
import type { TaxRef } from "./tax.ts";
import { postedCounts, type PostingResult } from "./posting.ts";

export type Finding = { code: string; field: string; message: string };
export type Review = {
  /** The row's account: the user's choice, else the account whose number matches the one printed on the row. */
  account_id: string | null;
  account_name: string | null;
  account_source: "user" | "statement" | null;
  category_id: string | null;
  tax_category_id: string | null;
  transaction_date: string | null;
  description: string | null;
  direction: "debit" | "credit" | null;
  amount_minor: number | null;
  currency: string | null;
  overlap_confirmed: boolean;
  cross_scope_confirmed: boolean;
  status: "pending" | "excluded" | "posted";
};
export type Effective = {
  transaction_date: string | null;
  description: string | null;
  direction: "debit" | "credit" | null;
  amount_minor: number | null;
  currency: string | null;
};
export type ReviewedRecord = {
  id: string;
  batch_id: string;
  scope_id: string;
  transaction_date: string | null;
  description: string | null;
  debit_minor: number | null;
  credit_minor: number | null;
  currency: string | null;
  review: Review;
  effective: Effective;
  /** Where the effective currency came from: a correction, the file, the account, or the default currency setting. */
  currency_source: "review" | "file" | "account" | "default" | null;
  category: CategoryRef;
  tax: TaxRef;
  findings: Finding[];
  eligible: boolean;
};
export type ValidationResult = {
  batch_id: string;
  ready: boolean;
  ready_for_posting?: boolean;
  partial_posting?: boolean;
  counts: { rows: number; excluded: number; posted: number; ready: number; needs_attention: number };
  batch_findings: { code: string; message: string }[];
  rows: { record_id: string; source_locator: string; findings: Finding[] }[];
  rows_truncated: boolean;
  posting: PostingResult | null;
  /** Rows needing attention only because they are not transactions (one action excludes them all). */
  not_a_transaction_count?: number;
};
/** Form values are strings; an empty string means "no correction: use the staged value". */
export type ReviewForm = {
  account_id: string;
  /** The row's own category choice ("" = none; a vendor rule may still apply). */
  category_id: string;
  /** The row's own tax choice ("" = undetermined). */
  tax_category_id: string;
  transaction_date: string;
  description: string;
  direction: "" | "debit" | "credit";
  amount: string;
  currency: string;
};
export type RecordPageOf<T> = { page: number; page_size: number; total: number; items: T[] };

/** The server's upper limit for a corrected amount, in cents. */
const MAX_AMOUNT_MINOR = 10 ** 13;

/** A real calendar date written as YYYY-MM-DD (not merely shaped like one, e.g. not 2026-02-30). */
function isRealDate(value: string): boolean {
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

/** Dollars and cents to whole cents. Returns null for empty input and "invalid" for anything else unusable. */
export function parseAmountInput(text: string): number | null | "invalid" {
  const cleaned = text.trim().replace(/,/g, "");
  if (!cleaned) return null;
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(cleaned);
  if (!match) return "invalid";
  const minor = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return minor > 0 && minor <= MAX_AMOUNT_MINOR ? minor : "invalid";
}

export function formatMinor(minor: number): string {
  return `${Math.floor(minor / 100)}.${String(minor % 100).padStart(2, "0")}`;
}

export function reviewFormFrom(record: ReviewedRecord): ReviewForm {
  const review = record.review;
  return {
    account_id: review.account_source === "user" ? review.account_id ?? "" : "",
    category_id: review.category_id ?? "",
    tax_category_id: review.tax_category_id ?? "",
    transaction_date: review.transaction_date ?? "",
    description: review.description ?? "",
    direction: review.direction ?? "",
    amount: review.amount_minor === null ? "" : formatMinor(review.amount_minor),
    currency: review.currency ?? "",
  };
}

/** The changed fields only, as the API expects them. Throws a readable Error for invalid input. */
export function buildReviewPatch(record: ReviewedRecord, form: ReviewForm): Record<string, string | number | null> {
  const review = record.review;
  const patch: Record<string, string | number | null> = {};
  const text = (value: string) => (value.trim() === "" ? null : value.trim());
  if (form.transaction_date.trim() && !/^\d{4}-\d{2}-\d{2}$/.test(form.transaction_date.trim())) {
    throw new Error("Enter the date as YYYY-MM-DD.");
  }
  if (form.transaction_date.trim() && !isRealDate(form.transaction_date.trim())) {
    throw new Error("Enter a real date (YYYY-MM-DD); this day does not exist.");
  }
  const amount = parseAmountInput(form.amount);
  if (amount === "invalid") throw new Error("Enter the amount as a positive number with up to two decimals.");
  const wanted: Record<string, string | number | null> = {
    account_id: text(form.account_id),
    category_id: text(form.category_id),
    tax_category_id: text(form.tax_category_id),
    transaction_date: text(form.transaction_date),
    description: text(form.description),
    direction: form.direction === "" ? null : form.direction,
    amount_minor: amount,
    currency: text(form.currency),
  };
  // A statement match is not a choice: compare the account with what the user chose (nothing, in that case).
  const chosen = { ...review, account_id: review.account_source === "user" ? review.account_id : null };
  for (const [field, value] of Object.entries(wanted)) {
    if (value !== (chosen as unknown as Record<string, unknown>)[field]) patch[field] = value;
  }
  return patch;
}

/** Why the row has its account when the user did not choose one; null otherwise. */
export function accountSourceText(record: Pick<ReviewedRecord, "review">): string | null {
  return record.review.account_source === "statement"
    ? `Matched to ${record.review.account_name ?? "an account"} by the account number printed on the statement.`
    : null;
}

/** Why the row has its currency when neither the file nor the user stated one; null otherwise. */
export function currencySourceText(record: Pick<ReviewedRecord, "effective" | "currency_source">): string | null {
  const currency = record.effective.currency;
  if (record.currency_source === "account") return `The file states no currency, so ${currency} comes from the row's account.`;
  if (record.currency_source === "default") return `The file states no currency and the row has no account, so ${currency} comes from your default currency.`;
  return null;
}

/** Learn a vendor rule only when this save newly chooses a category (never on other edits, never on clearing). */
export function rememberWanted(patch: Record<string, unknown>, remember: boolean): boolean {
  return remember && typeof patch.category_id === "string" && patch.category_id !== "";
}

const RESOLVED_BY = { review: "chosen", account: "account", default: "default" } as const;

/**
 * The row's parser warnings as shown on its badge. The warnings record what the file said and never change; a
 * missing currency that the user, the account or the default currency has since supplied says how it was resolved.
 */
export function parserWarningText(record: Pick<ReviewedRecord, "effective" | "currency_source"> & { review_reasons: string[] }): string {
  if (!record.review_reasons.length) return "No parser warnings";
  return record.review_reasons.map((reason) => {
    const source = record.currency_source;
    if (reason === "missing_currency" && record.effective.currency && source && source in RESOLVED_BY) {
      return `no currency in file → ${record.effective.currency} (${RESOLVED_BY[source as keyof typeof RESOLVED_BY]})`;
    }
    return reason.replace(/_/g, " ");
  }).join(", ");
}

export function summarizeValidation(result: ValidationResult): string {
  const { counts } = result;
  if (result.posting) return `Posted: ${postedCounts(result.posting)}.`;
  const excluded = counts.excluded ? ` (${counts.excluded} excluded)` : "";
  const batchMessages = result.batch_findings.map((finding) => finding.message).join(" ");
  const attention = `${counts.needs_attention} ${counts.needs_attention === 1 ? "row needs" : "rows need"} attention`;
  if (result.partial_posting) return `${counts.posted} posted. ${counts.ready} ready to post; ${attention}${excluded}.${batchMessages ? ` ${batchMessages}` : ""}`;
  if (result.ready) return `Ready for posting: ${counts.ready} ${counts.ready === 1 ? "row" : "rows"}${excluded}.`;
  if (counts.ready) return `${counts.ready} ready to post; ${attention}${excluded}.${batchMessages ? ` ${batchMessages}` : ""}`;
  const parts = [];
  if (counts.needs_attention) parts.push(`${counts.needs_attention} ${counts.needs_attention === 1 ? "row needs" : "rows need"} attention.`);
  if (batchMessages) parts.push(batchMessages);
  return `Not ready: ${parts.join(" ")}`;
}

/** Replace a saved row in the shown page, unless the user has since switched scope or batch. */
export function applyRecordUpdate<T extends ReviewedRecord>(
  page: RecordPageOf<T> | null, saved: T, currentScope: string, currentBatch: string,
): RecordPageOf<T> | null {
  if (!page || saved.scope_id !== currentScope || saved.batch_id !== currentBatch) return page;
  if (!page.items.some((item) => item.id === saved.id)) return page;
  return { ...page, items: page.items.map((item) => (item.id === saved.id ? saved : item)) };
}
