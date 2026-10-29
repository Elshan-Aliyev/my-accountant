/** Navigation between the workspace and the Settings page (accounts, categories, tax categories, preferences). */

export type SettingsTab = "accounts" | "categories" | "tax" | "preferences";
export type AppView = { view: "workspace"; tab: null; anchor: string | null } | { view: "settings"; tab: SettingsTab; anchor: null };

export const SETTINGS_TABS: { id: SettingsTab; label: string }[] = [
  { id: "accounts", label: "Accounts" },
  { id: "categories", label: "Categories and rules" },
  { id: "tax", label: "Tax categories" },
  { id: "preferences", label: "Preferences" },
];

export function settingsHash(tab: SettingsTab): string {
  return `#settings/${tab}`;
}

/** `#settings/<tab>` opens that Settings tab (the first one when unknown); any other hash is a workspace anchor. */
export function viewFromHash(hash: string): AppView {
  const value = hash.replace(/^#/, "");
  if (value === "settings" || value.startsWith("settings/")) {
    const wanted = value.slice("settings/".length);
    const tab = SETTINGS_TABS.find((item) => item.id === wanted)?.id ?? SETTINGS_TABS[0].id;
    return { view: "settings", tab, anchor: null };
  }
  return { view: "workspace", tab: null, anchor: value || null };
}
