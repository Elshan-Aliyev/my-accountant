/** Help bubbles (the "?" next to complex buttons) and first-use tips (shown until a feature is used or dismissed).
 * Tips seen are remembered per computer in browser storage; losing that only shows the tips again. */

export type HelpEntry = { title: string; text: string };

export const HELP = {
  imports: { title: "Importing statements", text: "Choose a folder with your statements (CSV, Excel, PDF or photos). Every file is checked and a verified copy is kept on this computer. Rows are read but nothing reaches your ledger until you review and post them." },
  todo: { title: "To do", text: "Everything waiting for you in this scope, most urgent first. Each button takes you straight to the work, already filtered. When the list is empty you are caught up." },
  register: { title: "Transactions", text: "Posted transactions exactly as stored, newest first; click a column heading to sort, again to reverse. Filters apply as you type and the totals cover every match. “—” means a value has not been established; HST is never estimated. Change a category in its cell, or tick rows (or Select all) and set one category for all of them; nothing is saved until you click Save changes. ✎ corrects a date, description or amount (the values as posted are kept). B/P and ⚑ save at once." },
  categorySummary: { title: "Category summary", text: "Totals of posted transactions by expense category. Money out and in are the amounts as posted (including any HST). HST and before-HST totals include only transactions whose tax treatment is known; undetermined tax is counted separately and never treated as zero. Confirmed transfers have their own row; unconfirmed ones stay in the category rows, so these are cash-flow totals, not income or expenses. Nothing here decides whether HST is recoverable." },
  periodSummary: { title: "Period summary", text: "The Category summary's figures by calendar month or year of the transaction date. Confirmed transfers have their own row and HST totals include only transactions whose tax is known. Months or years with no posted transactions are not listed." },
  merchantList: { title: "Merchant list", text: "A built-in list of well-known Canadian merchants (gas stations, grocers, restaurants, phone companies…) mapped to the starter categories. Give any of them another category, switch one off, or add your own. When the list is on, money-out rows from these merchants get that category, after your own choices and vendor rules. Stores that sell everything (Costco, Walmart, Amazon, Canadian Tire), transfers, card payments and income are not on it. It never sets tax treatment." },
  applyRules: { title: "Apply rules to uncategorized", text: "Your vendor rules fill in categories for uncategorized transactions they recognise. Nothing is saved until you check the highlighted rows and click Save changes." },
  duplicates: { title: "Find duplicates", text: "Lists transactions that look like the same one posted twice: same amount and direction, close dates, similar description, from different files. Likely copies are ticked; the copy marked Keep stays. Removed copies can be restored with Show removed." },
  showRemoved: { title: "Show removed", text: "Shows the duplicate copies you removed instead of the ledger, each with a Restore button. Removed copies are not counted anywhere." },
  tools: { title: "B/P · Review", text: "B/P marks a transaction as business or personal (a label for filtering; it stays in this ledger). ⚑ flags it for a second look. ✎ corrects its date, description or amount; the values as posted are kept." },
  colours: { title: "Category colours", text: "The category cell shows who set it: blue = you, orange = a vendor rule, purple = the merchant list. No colour = uncategorized." },
  remember: { title: "Use for future imports", text: "Saves a vendor rule for each merchant you categorized, so its next transactions get the same category automatically. You can edit or stop rules in Settings → Categories and rules." },
  transfers: { title: "Transfers", text: "Money moving between your own accounts is not spending or income. Confirm a suggested pair so reports show it as a transfer; dismiss it if it is not one." },
  ruleCheck: { title: "Rule check", text: "Definitive checks of your rules: rules that do nothing, rules your own choices keep overriding, rules for a deactivated category, merchant-list entries a rule always overrides, and rules that can be combined into one. Each fix shows before → after; untick what you do not want, then Apply." },
  aiCheck: { title: "AI check (local)", text: "A language model running in Ollama on this computer reads your category names, rule merchants and uncategorized merchant names (never amounts or dates) and suggests new rules and rules to align. Code checks every suggestion first; nothing changes until you apply it. A pattern you accept 3 times becomes part of the rule check above, without the AI. On a laptop a run takes about half an hour for 60 merchants; keep using the app meanwhile (closing it stops the run). The next run takes the next merchants." },
  charts: { title: "Charts & trends", text: "Compares a year with the year before over the same dates: while a year is still running, both years are cut at its latest transaction, so a partial year is never set against a full one. Confirmed transfers and removed duplicates are left out. Amounts are as posted (including any HST); categorize more transactions for a clearer picture." },
  rules: { title: "Vendor rules", text: "A rule gives every transaction whose description starts with its words the same category. Your own choices always win over rules, and rules win over the built-in merchant list." },
} satisfies Record<string, HelpEntry>;
export type HelpId = keyof typeof HELP;

export const TIPS_KEY = "accounting.tips.seen";

export function parseSeen(raw: string | null): Set<string> {
  try {
    const value: unknown = JSON.parse(raw ?? "[]");
    return new Set(Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []);
  } catch {
    return new Set();
  }
}

export function serializeSeen(seen: ReadonlySet<string>): string {
  return JSON.stringify([...seen]);
}

/** The same set when already seen (so React state does not change), else a new one with ``id``. */
export function markSeen(seen: Set<string>, id: string): Set<string> {
  return seen.has(id) ? seen : new Set([...seen, id]);
}
