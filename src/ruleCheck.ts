/** The rule check in Settings → Categories and rules: definitive findings about vendor rules, each shown as
 * before → after; the user ticks the fixes to apply (all start ticked) and applies them together. */

export type RuleFinding = {
  id: string; kind: "redundant" | "disagrees" | "inactive_category" | "merchant_clash" | "combine" | "bank_words" | "learned";
  title: string; detail: string; before: string[]; after: string[];
};

export const KIND_LABELS: Record<RuleFinding["kind"], string> = {
  redundant: "do nothing extra", disagrees: "disagree with your choices", inactive_category: "use a deactivated category",
  merchant_clash: "clash with the merchant list", combine: "can be combined", bank_words: "name bank wording, not a merchant",
  learned: "new from learned patterns",
};

const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export function checkPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/rules/check`;
}

export function tidyPath(scopeId: string): string {
  return `/scopes/${encodeURIComponent(scopeId)}/rules/tidy`;
}

export function findingsSummary(findings: RuleFinding[]): string {
  if (!findings.length) return "Your rules are tidy. Nothing to fix.";
  const counts = new Map<RuleFinding["kind"], number>();
  for (const finding of findings) counts.set(finding.kind, (counts.get(finding.kind) ?? 0) + 1);
  const parts = [...counts].sort((a, b) => b[1] - a[1]).map(([kind, count]) => `${count} ${KIND_LABELS[kind]}`);
  return `${plural(findings.length, "rule to tidy", "rules to tidy")}: ${parts.join(", ")}`;
}

export function applyConfirmText(count: number): string {
  return `Apply ${plural(count, "fix", "fixes")} to your rules? Rules that are replaced are stopped, not deleted, and stay in the history.`;
}

export function appliedText(count: number): string {
  return `${plural(count, "fix", "fixes")} applied.`;
}
