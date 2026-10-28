// Run with: npm run test:frontend  (Node's built-in test runner; no extra dependencies)
import assert from "node:assert/strict";
import { test } from "node:test";

import { confirmAction } from "../../src/confirm.ts";

test("in the desktop app the question is asked with a native dialog and its answer is used", async () => {
  const asked: { message: string; options: unknown }[] = [];
  for (const answer of [true, false]) {
    const result = await confirmAction("Post 3 rows?", {
      inDesktop: () => true,
      native: async (message, options) => { asked.push({ message, options }); return answer; },
      browser: () => { throw new Error("window.confirm must not be used in the desktop app"); },
    });
    assert.equal(result, answer);
  }
  assert.equal(asked.length, 2);
  assert.equal(asked[0].message, "Post 3 rows?");
  assert.deepEqual(asked[0].options, { title: "Accounting Intelligence", kind: "warning", okLabel: "Continue", cancelLabel: "Cancel" });
});

test("if the native dialog cannot be shown, the action is cancelled (never assumed confirmed)", async () => {
  const result = await confirmAction("Deactivate?", {
    inDesktop: () => true,
    native: async () => { throw new Error("dialog permission missing"); },
    browser: () => true,
  });
  assert.equal(result, false);
});

test("outside the desktop app the browser's own confirm is used", async () => {
  assert.equal(await confirmAction("Deactivate?", { inDesktop: () => false, native: async () => true, browser: () => false }), false);
});
