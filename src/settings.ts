/** Navigation: five pages, some with tabs, addressed by the URL hash (#reports/period). Links from earlier versions,
 * when everything was one long page (#transaction-register, #charts…), still lead to the right place. */

export type PageId = "inbox" | "transactions" | "reports" | "rules" | "settings";
export type SettingsTab = "accounts" | "categories" | "tax" | "preferences";
export type AppView = { page: PageId; tab: string | null; anchor: string | null };

export const PAGES: { id: PageId; label: string }[] = [
  { id: "inbox", label: "Inbox" },
  { id: "transactions", label: "Transactions" },
  { id: "reports", label: "Reports" },
  { id: "rules", label: "Rules" },
  { id: "settings", label: "Settings" },
];

export const TABS: Partial<Record<PageId, { id: string; label: string }[]>> = {
  reports: [
    { id: "overview", label: "Overview" },
    { id: "category", label: "By category" },
    { id: "period", label: "By period" },
    { id: "transfers", label: "Transfers" },
  ],
  rules: [
    { id: "rules", label: "Vendor rules" },
    { id: "merchants", label: "Merchant list" },
  ],
  settings: [
    { id: "accounts", label: "Accounts" },
    { id: "categories", label: "Categories" },
    { id: "tax", label: "Tax categories" },
    { id: "preferences", label: "Preferences" },
  ] satisfies { id: SettingsTab; label: string }[],
};

const LEGACY: Record<string, string> = {
  todo: "inbox", "transaction-register": "transactions", transfers: "reports/transfers", charts: "reports/overview",
  "category-summary": "reports/category", "period-summary": "reports/period",
};

export function pageHash(page: PageId, tab?: string): string {
  return tab ? `#${page}/${tab}` : `#${page}`;
}

export function settingsHash(tab: SettingsTab): string {
  return pageHash("settings", tab);
}

export function viewFromHash(hash: string): AppView {
  let value = hash.replace(/^#/, "");
  if (value === "imports") return { page: "inbox", tab: null, anchor: "imports" };
  value = LEGACY[value] ?? value;
  const [first, wanted] = value.split("/", 2);
  const page = PAGES.find((item) => item.id === first)?.id ?? "inbox";
  const tabs = TABS[page];
  const tab = tabs ? (tabs.find((item) => item.id === wanted)?.id ?? tabs[0].id) : null;
  return { page, tab, anchor: null };
}
