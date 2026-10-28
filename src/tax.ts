/** Scope-owned tax categories and a row's tax choice. All amounts stay integer cents; rates are basis points. */
import type { HistoryView } from "./historyLoader.ts";

export type TaxTreatment = "included" | "zero_rated" | "exempt";
export type TaxCategory = {
  id: string;
  scope_id: string;
  name: string;
  treatment: TaxTreatment;
  /** Basis points (1300 = 13.00%); only for "included". */
  rate_bp: number | null;
  label: string;
  is_active: boolean;
};
export type TaxCalculation = {
  withdrawal_hst_minor: number;
  deposit_hst_minor: number;
  withdrawal_ex_hst_minor: number;
  deposit_ex_hst_minor: number;
  hst_amount_minor: number;
  net_amount_minor: number;
  hst_treatment: TaxTreatment;
  tax_rate_bp: number | null;
  method: "included_rate" | "no_tax";
};
/** A row's tax: only an explicit choice ("user"); otherwise undetermined with nothing calculated. */
export type TaxRef = {
  id: string | null;
  name: string | null;
  treatment: TaxTreatment | "undetermined";
  rate_bp: number | null;
  source: "user" | null;
  calculation: TaxCalculation | null;
  explanation: string;
};

export const TAX_TREATMENTS: { value: TaxTreatment; label: string }[] = [
  { value: "included", label: "HST included (enter the rate)" },
  { value: "zero_rated", label: "Zero-rated" },
  { value: "exempt", label: "Exempt" },
];

/** "13" or "13.5" percent to basis points, without floating point; 0.01% to 50.00%. */
export function parseRatePercent(text: string): number | "invalid" {
  const match = /^(\d{1,2})(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!match) return "invalid";
  const bp = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return bp >= 1 && bp <= 5000 ? bp : "invalid";
}

export function taxCategoryBody(name: string, treatment: TaxTreatment, ratePercent: string): { name: string; treatment: TaxTreatment; rate_bp?: number } {
  if (treatment !== "included") return { name, treatment };
  const rate = parseRatePercent(ratePercent);
  if (rate === "invalid") throw new Error("Enter the HST rate as a percentage between 0.01 and 50, with up to two decimals.");
  return { name, treatment, rate_bp: rate };
}

export function taxSummary(tax: TaxRef): string {
  return tax.id && tax.name ? tax.name : "Tax undetermined";
}

const sortKey = (item: TaxCategory) => `${item.is_active ? 0 : 1}\u0000${item.name.toLowerCase()}`;

export function applyTaxCategoryChange(view: HistoryView<TaxCategory>, changed: TaxCategory): HistoryView<TaxCategory> {
  if (changed.scope_id !== view.scopeId) return view;
  const items = [...view.items.filter((item) => item.id !== changed.id), changed];
  items.sort((a, b) => (sortKey(a) < sortKey(b) ? -1 : sortKey(a) > sortKey(b) ? 1 : 0));
  return { ...view, items };
}
