/** The AI check in Settings → Categories and rules: a local model (Ollama on this computer) suggests new rules and
 * aligned categories; code checks every suggestion; the user accepts or rejects; patterns accepted 3 times become
 * part of the definitive rule check. */

export type AiRun = {
  id: string; model: string; status: "running" | "done" | "failed"; total_steps: number; done_steps: number;
  suggestion_count: number; error: string | null; started_at: string; finished_at: string | null;
};
export type AiSuggestion = { id: string; kind: "ai_new_rule" | "ai_align"; title: string; detail: string; before: string[]; after: string[] };
export type AiLearned = { kind: "alias" | "prefix"; pattern: string; accepted: number; promoted: boolean };
export type AiState = { scope_id: string; run: AiRun | null; suggestions: AiSuggestion[]; learned: AiLearned[] };
export type AiModels = { available: boolean; models: string[]; default: string | null };

export const PROMOTE_AFTER = 3;

export function aiCheckPath(scopeId: string, action = ""): string {
  return `/scopes/${encodeURIComponent(scopeId)}/ai-check${action}`;
}

export function isRunning(run: AiRun | null): boolean {
  return run?.status === "running";
}

export function progressText(run: AiRun | null): string {
  if (!run) return "";
  if (run.status === "failed") return `The AI check stopped: ${run.error ?? "unknown error"}`;
  if (run.status === "done") {
    return run.suggestion_count ? `Finished: ${run.suggestion_count} suggestion${run.suggestion_count === 1 ? "" : "s"} to review.` : "Finished: the AI found nothing new.";
  }
  if (!run.total_steps) return "Starting the local AI…";
  return `Checking with ${run.model}… step ${Math.min(run.done_steps + 1, run.total_steps)} of ${run.total_steps}`;
}

export function learnedText(item: AiLearned): string {
  return item.promoted ? `${item.pattern}: accepted ${item.accepted} times, now part of the rule check` : `${item.pattern}: accepted ${item.accepted} of ${PROMOTE_AFTER} times`;
}
