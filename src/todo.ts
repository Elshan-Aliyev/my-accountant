/** The To do list at the top of the workspace: what is waiting, most urgent first, each with one button to it. */

import type { RegisterFilter } from "./register.ts";

export type Todo = {
  scope_id: string;
  getting_started: { has_account: boolean; has_import: boolean; has_posted: boolean };
  counts: {
    rows_to_review: number; imports_to_finish: number; uncategorized: number; rule_fillable: number; flagged: number;
    likely_duplicates: number; possible_duplicates: number; transfer_candidates: number; rule_findings: number;
  };
};
/** What the item's button does: go somewhere, show the register filtered, open the duplicate check, or fill by rules. */
export type TodoAction = { kind: "go"; href: string } | { kind: "register"; filter: Partial<RegisterFilter> } | { kind: "duplicates" } | { kind: "rules" };
export type TodoItem = { id: keyof Todo["counts"]; count: number; text: string; hint: string; button: string; action: TodoAction };
export type Step = { id: "account" | "import" | "post"; done: boolean; title: string; text: string; href: string };

const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export function todoPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/todo`;
}

export function todoItems(todo: Todo): TodoItem[] {
  const c = todo.counts;
  const items: (TodoItem | false)[] = [
    c.rows_to_review > 0 && { id: "rows_to_review", count: c.rows_to_review, button: "Review imports", action: { kind: "go", href: "#imports" },
      text: `${plural(c.rows_to_review, "imported row")} to review in ${plural(c.imports_to_finish, "import")}`,
      hint: "Rows read from your statements wait here until you post them to the ledger or exclude them." },
    c.likely_duplicates > 0 && { id: "likely_duplicates", count: c.likely_duplicates, button: "Check duplicates", action: { kind: "duplicates" },
      text: plural(c.likely_duplicates, "likely duplicate group"), hint: "The same transaction seems to be in the ledger twice. The extra copies are ticked for you." },
    c.rule_fillable > 0 && { id: "rule_fillable", count: c.rule_fillable, button: "Fill in by rules", action: { kind: "rules" },
      text: `${plural(c.rule_fillable, "uncategorized transaction")} your rules can fill in`,
      hint: "Your saved rules already know these merchants. The categories are filled in for you to check and save." },
    c.uncategorized > 0 && { id: "uncategorized", count: c.uncategorized, button: "Show them", action: { kind: "register", filter: { category: "none" } },
      text: `${plural(c.uncategorized, "transaction")} without a category`, hint: "Pick a category in the Expense Category cell, or tick many rows and set one category for all." },
    c.flagged > 0 && { id: "flagged", count: c.flagged, button: "Show them", action: { kind: "register", filter: { flagged: true } },
      text: plural(c.flagged, "flagged transaction"), hint: "Transactions you flagged with ⚑ for a second look." },
    c.transfer_candidates > 0 && { id: "transfer_candidates", count: c.transfer_candidates, button: "Review transfers", action: { kind: "go", href: "#transfers" },
      text: plural(c.transfer_candidates, "possible transfer"), hint: "Money that left one of your accounts and arrived in another. Confirm them so they are not counted as spending." },
    c.rule_findings > 0 && { id: "rule_findings", count: c.rule_findings, button: "Check rules", action: { kind: "go", href: "#settings/categories" },
      text: plural(c.rule_findings, "rule to tidy", "rules to tidy"), hint: "Rules that do nothing, disagree with your own choices, clash with the merchant list or can be combined. Each shows before and after." },
    c.possible_duplicates > 0 && { id: "possible_duplicates", count: c.possible_duplicates, button: "Check duplicates", action: { kind: "duplicates" },
      text: plural(c.possible_duplicates, "possible duplicate group"), hint: "Same amount, same day, same account, worded differently. Most alike first; mark the rest as not duplicates." },
  ];
  return items.filter((item): item is TodoItem => !!item);
}

/** The three first steps, shown until the scope has posted transactions. */
export function gettingStartedSteps(todo: Todo): Step[] {
  const g = todo.getting_started;
  if (g.has_posted) return [];
  return [
    { id: "account", done: g.has_account, title: "Add your accounts", href: "#settings/accounts",
      text: "Register the bank accounts and credit cards your statements are for." },
    { id: "import", done: g.has_import, title: "Import your statements", href: "#imports",
      text: "Choose a folder with CSV, Excel, PDF or photographed statements. Nothing leaves this computer." },
    { id: "post", done: g.has_posted, title: "Review and post", href: "#imports",
      text: "Check the rows that were read, pick categories, and post them to your ledger." },
  ];
}
