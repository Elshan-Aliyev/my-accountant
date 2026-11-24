/** Shapes of the import and staging data the backend returns. */
import type { ReviewedRecord } from "./staging";

export type Scope = { id: string; name: string; scope_type: "personal" | "business" };
export type ImportFile = {
  id: string;
  relative_path: string;
  detected_format: string | null;
  status: string;
  error_code: string | null;
  error_message: string | null;
  record_count: number;
  sha256: string | null;
};
export type ImportBatch = {
  id: string;
  scope_id: string;
  selected_folder: string;
  status: string;
  created_at: string;
  completed_at: string | null;
  scope_name?: string;
  file_count: number;
  record_count: number;
  overlap_candidate_count?: number;
  /** History list only: files of this import that had already been imported. */
  duplicate_count?: number;
  counts: Record<string, number>;
  retryable_file_count?: number;
  files?: ImportFile[];
};
export type StagedRecord = ReviewedRecord & {
  batch_file_id: string;
  document_id: string;
  file_name: string;
  sha256: string;
  source_locator: string;
  extracted_text: string;
  raw_source_values: unknown;
  extraction_method: string;
  /** The account number printed on the row's statement, if the importer found one. */
  account_identifier: string | null;
  review_reasons: string[];
  needs_review: boolean;
  /** How the importer read this row (inferred date order, statement layout and reconciliation, unread pages). */
  interpretation_notes?: string[];
  source_status: "available" | "missing" | "changed" | "unavailable";
};
export type RecordPage = { page: number; page_size: number; total: number; items: StagedRecord[] };
export type Overlap = {
  candidate_id: string;
  match_reason: string;
  record_id: string;
  record_locator: string;
  record_file_name: string;
  other_record_id: string;
  other_locator: string;
  other_file_name: string;
};
export type SourceDocument = {
  batch_file_id: string;
  relative_path: string;
  file_status: string;
  record_count: number;
  document_id: string | null;
  file_name: string | null;
  account_identifier: string | null;
  sha256: string | null;
  detected_format: string | null;
};
