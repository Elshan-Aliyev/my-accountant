// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  canPost, confirmPostingText, postingFailureMessage, problemRows, resultIsShown, summarizePosting, type PostingResult,
} from "../../src/posting.ts";
import { summarizeValidation, type ValidationResult } from "../../src/staging.ts";
import { errorDetailMessage } from "../../src/accounts.ts";

const posting: PostingResult = {
  batch_id: "b1", scope_id: "default-personal", status: "posted", already_posted: false, posted_count: 3, excluded_count: 1,
  posted_at: "2026-10-28T10:00:00.000Z", transaction_ids: ["t1", "t2", "t3"],
};

function validation(overrides: Partial<ValidationResult> = {}): ValidationResult {
  return {
    batch_id: "b1", ready: true, counts: { rows: 4, excluded: 1, posted: 0, ready: 3, needs_attention: 0 },
    batch_findings: [], rows: [], rows_truncated: false, posting: null, ...overrides,
  };
}

test("posting is offered when ready rows exist, even if other rows need attention", () => {
  assert.equal(canPost(validation(), false), true);
  assert.equal(canPost(validation(), true), false); // a request is already in flight
  assert.equal(canPost(validation({ ready: false }), false), false);
  assert.equal(canPost(validation({ ready: false, ready_for_posting: true }), false), true);
  assert.equal(canPost(validation({ ready: false, posting }), false), false);
  assert.equal(canPost(null, false), false);
});

test("the confirmation says exactly what will be written, including excluded rows", () => {
  assert.equal(confirmPostingText(validation()),
    "Post the 3 ready rows as ledger transactions? 1 excluded row will not be posted. This cannot be undone from this screen.");
  assert.equal(confirmPostingText(validation({ counts: { rows: 1, excluded: 0, posted: 0, ready: 1, needs_attention: 0 } })),
    "Post the 1 ready row as a ledger transaction? This cannot be undone from this screen.");
  assert.equal(confirmPostingText(validation({ counts: { rows: 4, excluded: 0, posted: 0, ready: 2, needs_attention: 2 } })),
    "Post the 2 ready rows as ledger transactions? 2 unresolved rows will remain staged. This cannot be undone from this screen.");
});

test("a first posting and a repeated one are reported differently, never as two sets", () => {
  assert.equal(summarizePosting(posting), "Posted 3 transactions (1 excluded row not posted).");
  assert.equal(summarizePosting({ ...posting, already_posted: true }),
    "This import was already posted: 3 transactions (1 excluded row not posted). No new transactions were created.");
  assert.equal(summarizePosting({ ...posting, posted_count: 1, excluded_count: 0, transaction_ids: ["t1"] }), "Posted 1 transaction.");
  assert.equal(summarizePosting({ ...posting, status: "partial", posted_count: 2, remaining_count: 4 }),
    "Posted 2 ready rows. 4 rows remain staged for review.");
});

test("a posted batch reads as posted, not as ready or blocked", () => {
  const posted = validation({ ready: false, posting, batch_findings: [{ code: "already_posted", message: "This import has been posted." }] });
  assert.equal(summarizeValidation(posted), "Posted: 3 transactions (1 excluded row not posted).");
});

test("failures explain themselves; a lost response is not reported as a failure to post", () => {
  const blocked = Object.assign(new Error("This import is not ready to post. Nothing was posted; resolve the listed rows first."), {
    detail: { code: "batch_not_ready", message: "This import is not ready to post. Nothing was posted; resolve the listed rows first.", rows: [], batch_findings: [] },
  });
  assert.equal(postingFailureMessage(blocked), "This import is not ready to post. Nothing was posted; resolve the listed rows first.");
  assert.equal(postingFailureMessage(new TypeError("Failed to fetch")),
    "No answer was received, so it is not yet known whether the import was posted. Checking now; posting again never creates a second set of transactions.");
});

test("rows named in a refusal are listed by their source location", () => {
  const error = Object.assign(new Error("x"), {
    detail: { code: "evidence_unavailable", message: "x", batch_findings: [], rows: [
      { record_id: "r1", source_locator: "row:2", findings: [{ code: "evidence_unverified", field: "source", message: "The saved copy of this row's source file could not be verified." }] },
    ] },
  });
  assert.deepEqual(problemRows(error), [{ record_id: "r1", source_locator: "row:2", text: "The saved copy of this row's source file could not be verified." }]);
  assert.deepEqual(problemRows(new Error("plain")), []);
});

test("a result is applied only while its own scope and batch are on screen", () => {
  assert.equal(resultIsShown(posting, "default-personal", "b1"), true);
  assert.equal(resultIsShown(posting, "default-business", "b1"), false);
  assert.equal(resultIsShown(posting, "default-personal", "b2"), false);
  assert.equal(resultIsShown(posting, "default-personal", ""), false);
});

test("structured error bodies become their message", () => {
  assert.equal(errorDetailMessage({ code: "posting_failed", message: "Posting could not be completed." }, 500), "Posting could not be completed.");
  assert.equal(errorDetailMessage("Plain detail", 409), "Plain detail");
  assert.equal(errorDetailMessage([{ msg: "bad" }], 422), "Please check the entered values.");
  // The server's own sentences from field validators are shown as they are.
  assert.equal(errorDetailMessage([{ loc: ["body", "transaction_date"], msg: "Value error, Enter the date as YYYY-MM-DD.", type: "value_error" }], 422),
    "Enter the date as YYYY-MM-DD.");
});
