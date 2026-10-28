/** Choosing a folder only previews it; files are read and copied only after the user confirms Start Import. */

export type ImportPreview = {
  scope_id: string;
  /** The real, normalized folder the server will read (links resolved). */
  folder: string;
  file_count: number;
  supported_count: number;
  total_bytes: number;
  large_folder: boolean;
  /** Binds the confirmation to this scope, folder and exact file inventory. */
  preview_token: string;
};

const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

function formatBytes(bytes: number): string {
  if (bytes < 1024) return plural(bytes, "byte", "bytes");
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

export function describePreview(preview: ImportPreview): string {
  return `${plural(preview.file_count, "file", "files")} (${plural(preview.supported_count, "supported statement file", "supported statement files")}), ${formatBytes(preview.total_bytes)}`;
}

export function previewProblem(preview: ImportPreview): string | null {
  return preview.supported_count === 0 ? "No supported statement files were found in this folder." : null;
}

export function canStartImport(preview: ImportPreview | null, currentScope: string, busy: boolean, acknowledgedLarge: boolean): boolean {
  if (!preview || busy || preview.scope_id !== currentScope || previewProblem(preview)) return false;
  return !preview.large_folder || acknowledgedLarge;
}

export function scanRequestBody(preview: ImportPreview): { selected_folder: string; preview_token: string } {
  return { selected_folder: preview.folder, preview_token: preview.preview_token };
}
