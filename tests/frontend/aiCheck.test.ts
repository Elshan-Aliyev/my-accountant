// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { aiCheckPath, isRunning, learnedText, progressText, type AiRun } from "../../src/aiCheck.ts";

function run(changes: Partial<AiRun>): AiRun {
  return { id: "r", model: "llama3.1:latest", status: "running", total_steps: 7, done_steps: 2, suggestion_count: 0, error: null,
    started_at: "2026-11-20T16:00:00Z", finished_at: null, ...changes };
}

test("progress reads plainly while running, when done and when it failed", () => {
  assert.equal(progressText(run({ total_steps: 0, done_steps: 0 })), "Starting the local AI…");
  assert.equal(progressText(run({})), "Checking with llama3.1:latest… step 3 of 7");
  assert.equal(progressText(run({ status: "done", done_steps: 7, suggestion_count: 12 })), "Finished: 12 suggestions to review.");
  assert.equal(progressText(run({ status: "done", done_steps: 7, suggestion_count: 0 })), "Finished: the AI found nothing new.");
  assert.equal(progressText(run({ status: "failed", error: "Ollama is not running." })), "The AI check stopped: Ollama is not running.");
  assert.equal(progressText(null), "");
  assert.equal(isRunning(run({})), true);
  assert.equal(isRunning(run({ status: "done" })), false);
});

test("learned patterns say how close they are to becoming a definitive check", () => {
  assert.equal(learnedText({ kind: "alias", pattern: "amzn ≈ amazon", accepted: 3, promoted: true }),
    "amzn ≈ amazon: accepted 3 times, now part of the rule check");
  assert.equal(learnedText({ kind: "prefix", pattern: "tim hortons … → Coffee", accepted: 1, promoted: false }),
    "tim hortons … → Coffee: accepted 1 of 3 times");
  assert.equal(aiCheckPath("a b", "/apply"), "/scopes/a%20b/ai-check/apply");
});
