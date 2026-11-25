// Run with: npm run test:frontend
import assert from "node:assert/strict";
import { test } from "node:test";

import { checkForUpdate, installUpdate, updateStatusText, type UpdateState } from "../../src/updates.ts";

type Call = { command: string; args?: Record<string, unknown> };

function recorder(answer: (command: string) => unknown) {
  const calls: Call[] = [];
  const call = async <T,>(command: string, args?: Record<string, unknown>): Promise<T> => {
    calls.push({ command, args });
    const result = answer(command);
    if (result instanceof Error) throw result;
    return result as T;
  };
  return { calls, call };
}

test("a newer published version is offered with its notes", async () => {
  const { calls, call } = recorder(() => ({ current: "0.5.0", available: "0.5.1", notes: "- Fix: dates" }));
  const state = await checkForUpdate(call);
  assert.deepEqual(calls, [{ command: "check_for_update", args: undefined }]);
  assert.deepEqual(state, { kind: "available", current: "0.5.0", version: "0.5.1", notes: "- Fix: dates" });
  assert.equal(updateStatusText(state), "Version 0.5.1 is available (this is 0.5.0).");
});

test("no newer version means up to date", async () => {
  const { call } = recorder(() => ({ current: "0.5.0", available: null, notes: null }));
  const state = await checkForUpdate(call);
  assert.deepEqual(state, { kind: "current", current: "0.5.0" });
  assert.equal(updateStatusText(state), "You have the latest version (0.5.0).");
});

test("the desktop shell's refusal text is shown as it is (Tauri rejects with a string)", async () => {
  const { call } = recorder(() => { throw "The update server could not be reached. Check the internet connection and try again."; });
  const state = await checkForUpdate(call);
  assert.deepEqual(state, { kind: "error", message: "The update server could not be reached. Check the internet connection and try again." });
});

const available: UpdateState = { kind: "available", current: "0.5.0", version: "0.5.1", notes: null };

test("installing asks first, names the version and says the app will close; cancelling changes nothing", async () => {
  const { calls, call } = recorder(() => undefined);
  const questions: string[] = [];
  const state = await installUpdate(available, { call, confirm: async (text) => { questions.push(text); return false; }, unsavedChanges: 0 });
  assert.equal(calls.length, 0);
  assert.deepEqual(state, available);
  assert.equal(questions.length, 1);
  assert.match(questions[0], /0\.5\.1/);
  assert.match(questions[0], /close/i);
  assert.match(questions[0], /data stays/i);
});

test("a confirmed install asks the shell for exactly the version that was shown", async () => {
  const { calls, call } = recorder(() => undefined);
  const state = await installUpdate(available, { call, confirm: async () => true, unsavedChanges: 0 });
  assert.deepEqual(calls, [{ command: "install_update", args: { version: "0.5.1" } }]);
  assert.deepEqual(state, { kind: "installing", version: "0.5.1" });
});

test("unsaved register changes are named in the question, because the app closes to install", async () => {
  const { call } = recorder(() => undefined);
  let question = "";
  await installUpdate(available, { call, confirm: async (text) => { question = text; return false; }, unsavedChanges: 2 });
  assert.match(question, /2 unsaved/);
});

test("a failed install is reported and the update stays on offer", async () => {
  const { call } = recorder(() => new Error("The update was refused: its signature does not match this app's key."));
  const state = await installUpdate(available, { call, confirm: async () => true, unsavedChanges: 0 });
  assert.deepEqual(state, { kind: "error", message: "The update was refused: its signature does not match this app's key.", retry: available });
});

test("only an offered update can be installed", async () => {
  const { calls, call } = recorder(() => undefined);
  const idle: UpdateState = { kind: "idle" };
  assert.deepEqual(await installUpdate(idle, { call, confirm: async () => true, unsavedChanges: 0 }), idle);
  assert.equal(calls.length, 0);
});
