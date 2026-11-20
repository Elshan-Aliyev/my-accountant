// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { HELP, markSeen, parseSeen, serializeSeen } from "../../src/help.ts";
import { gettingStartedSteps, todoItems, todoPath, type Todo } from "../../src/todo.ts";

const NONE: Todo["counts"] = { rows_to_review: 0, imports_to_finish: 0, uncategorized: 0, rule_fillable: 0, flagged: 0,
  likely_duplicates: 0, possible_duplicates: 0, transfer_candidates: 0, redundant_rules: 0 };
const STARTED = { has_account: true, has_import: true, has_posted: true };

function todo(counts: Partial<Todo["counts"]>, started = STARTED): Todo {
  return { scope_id: "s", getting_started: started, counts: { ...NONE, ...counts } };
}

test("only waiting work is listed, most urgent first, each with what to do", () => {
  const items = todoItems(todo({ uncategorized: 574, rows_to_review: 1708, imports_to_finish: 6, likely_duplicates: 5, possible_duplicates: 93,
    rule_fillable: 0, flagged: 1, transfer_candidates: 2, redundant_rules: 15 }));
  assert.deepEqual(items.map((item) => item.id), ["rows_to_review", "likely_duplicates", "uncategorized", "flagged", "transfer_candidates",
    "redundant_rules", "possible_duplicates"]);
  assert.equal(items[0].text, "1708 imported rows to review in 6 imports");
  assert.deepEqual(items[0].action, { kind: "go", href: "#imports" });
  assert.equal(items[1].text, "5 likely duplicate groups");
  assert.deepEqual(items[1].action, { kind: "duplicates" });
  assert.deepEqual(items[2].action, { kind: "register", filter: { category: "none" } });
  assert.equal(items[3].text, "1 flagged transaction");
  assert.deepEqual(items[3].action, { kind: "register", filter: { flagged: true } });
  assert.deepEqual(items[5].action, { kind: "go", href: "#settings/categories" });
  assert.deepEqual(todoItems(todo({})), []);
});

test("uncategorized ones a rule covers are offered first, as a one-click fill", () => {
  const items = todoItems(todo({ uncategorized: 10, rule_fillable: 4 }));
  assert.deepEqual(items.map((item) => item.id), ["rule_fillable", "uncategorized"]);
  assert.equal(items[0].text, "4 uncategorized transactions your rules can fill in");
  assert.deepEqual(items[0].action, { kind: "rules" });
});

test("getting started lists the three steps until something is posted", () => {
  const steps = gettingStartedSteps(todo({}, { has_account: true, has_import: false, has_posted: false }));
  assert.deepEqual(steps.map((step) => [step.id, step.done]), [["account", true], ["import", false], ["post", false]]);
  assert.equal(steps[1].href, "#imports");
  assert.deepEqual(gettingStartedSteps(todo({})), []);
});

test("first-use tips remember what was seen, and survive bad stored data", () => {
  assert.deepEqual([...parseSeen(null)], []);
  assert.deepEqual([...parseSeen("not json")], []);
  assert.deepEqual([...parseSeen('["a", 3, "b"]')], ["a", "b"]);
  const seen = markSeen(new Set(["a"]), "b");
  assert.equal(serializeSeen(seen), '["a","b"]');
  assert.equal(markSeen(seen, "a"), seen);
});

test("every help entry has a title and an explanation", () => {
  for (const [id, entry] of Object.entries(HELP)) {
    assert.ok(entry.title && entry.text.length > 20, id);
  }
  assert.equal(todoPath("a b"), "/scopes/a%20b/todo");
});
