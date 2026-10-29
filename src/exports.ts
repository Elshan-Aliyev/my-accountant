/** CSV export of the posted register: the 12 register columns, one currency per file, written where the user chooses. */

import type { DateRange } from "./reports.ts";

export type ExportPreview = {
  scope_id: string;
  date_from: string | null;
  date_to: string | null;
  row_count: number;
  currencies: Array<{ currency: string; row_count: number }>;
};
export type ExportResult = {
  file_name: string;
  path: string;
  row_count: number;
  currency: string;
  date_from: string | null;
  date_to: string | null;
  size_bytes: number;
  sha256: string;
};

function rangeQuery(range: DateRange): string {
  const params = new URLSearchParams();
  if (range.from) params.set("date_from", range.from);
  if (range.to) params.set("date_to", range.to);
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function exportPreviewPath(scopeId: string, range: DateRange): string {
  return `/scopes/${encodeURIComponent(scopeId)}/exports/register/preview${rangeQuery(range)}`;
}

export function exportPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/exports/register`;
}

export function exportBody(path: string, range: DateRange, currency: string): string {
  return JSON.stringify({ path, date_from: range.from || null, date_to: range.to || null, currency: currency || null });
}

/** The currency to export: the only one present, or the user's choice when there are several ("" = must choose). */
export function exportCurrency(preview: ExportPreview | null, chosen: string): string {
  const available = preview?.currencies.map((c) => c.currency) ?? [];
  if (available.length === 1) return available[0];
  return available.includes(chosen) ? chosen : "";
}

/** A suggested file name; the user can change it in the save dialog. */
export function defaultFileName(scopeName: string, currency: string, range: DateRange): string {
  const scope = scopeName.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "scope";
  return `register-${scope}-${currency || "all"}-${range.from || "start"}-to-${range.to || "latest"}.csv`;
}

export function previewText(preview: ExportPreview | null, currency: string): string {
  if (!preview) return "Checking what would be exported…";
  if (!preview.row_count) return "No posted transactions match this selection, so there is nothing to export.";
  if (preview.currencies.length > 1 && !currency) {
    return `This selection has transactions in ${preview.currencies.map((c) => `${c.currency} (${c.row_count})`).join(", ")}. Choose one currency per file.`;
  }
  const count = preview.currencies.find((c) => c.currency === currency)?.row_count ?? preview.row_count;
  return `${count} posted transaction${count === 1 ? "" : "s"} in ${currency} will be exported in the register's 12-column order, oldest first.`;
}

export function resultText(result: ExportResult): string {
  const rows = `${result.row_count} transaction${result.row_count === 1 ? "" : "s"}`;
  return `Exported ${rows} (${result.currency}) to ${result.path}. SHA-256 ${result.sha256}.`;
}
