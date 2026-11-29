/** The read-only reports of posted transactions: Category summary and Period summary. Both follow one date range
 * (ReportRange, shared on the Reports page) and load as soon as it changes; the app bumps ``refreshKey`` when the
 * ledger changes. */
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { FetchJson } from "./api";
import { PRESETS, localToday, presetRange, type Preset } from "./dateRanges";
import {
  PERIOD_COLUMNS, SUMMARY_COLUMNS, candidateNotice, createSummaryLoader, periodLabel, periodSummaryPath, rangeLabel, rangeProblem, summaryCategoryLabel,
  summaryPath, summaryStatus, toSummaryRow, type CategorySummary, type DateRange, type Period, type PeriodRange, type PeriodSummary,
  type SummaryLoader, type SummaryView,
} from "./reports";

type PanelProps = { scopeId: string; online: boolean; refreshKey: number; fetchJson: FetchJson; range: DateRange; help?: ReactNode };

/** The shared date range: presets, or two dates when Custom is chosen. */
export function ReportRange({ preset, range, onChange }: { preset: Preset; range: DateRange; onChange: (preset: Preset, range: DateRange) => void }) {
  return (
    <div className="report-range" role="group" aria-label="Date range">
      <div className="segmented">
        {PRESETS.map((item) => (
          <button key={item.id} type="button" className={preset === item.id ? "active" : ""} aria-pressed={preset === item.id}
            onClick={() => onChange(item.id, presetRange(item.id, localToday()) ?? range)}>{item.label}</button>
        ))}
      </div>
      {preset === "custom" && <>
        <label>From<input type="date" aria-label="Report from date" value={range.from} onChange={(e) => onChange("custom", { ...range, from: e.target.value })} /></label>
        <label>To<input type="date" aria-label="Report to date" value={range.to} onChange={(e) => onChange("custom", { ...range, to: e.target.value })} /></label>
      </>}
    </div>
  );
}

/** A summary loader that follows the selected scope and reloads when ``refreshKey`` changes (not on first render). */
function useSummary<T extends CategorySummary | PeriodSummary, Q extends DateRange>(
  scopeId: string, refreshKey: number, fetchJson: FetchJson, path: (scope: string, range: Q) => string, initial: Q,
) {
  const [view, setView] = useState<SummaryView<T, Q>>({ scopeId: "", range: initial, data: null, loading: false, error: "" });
  const range = initial;
  const fetchRef = useRef(fetchJson);
  fetchRef.current = fetchJson;
  const loader = useRef<SummaryLoader<Q> | null>(null);
  if (!loader.current) {
    // Read-only: GET requests only. Late answers for another scope or an older range are dropped.
    loader.current = createSummaryLoader<T, Q>((scope, value, signal) => fetchRef.current<T>(path(scope, value), { signal }), setView, initial);
  }
  useEffect(() => {
    if (!scopeId) return;
    void loader.current?.switchScope(scopeId);
  }, [scopeId]);
  // A new range (or grouping) loads at once; an incomplete custom range waits.
  const key = JSON.stringify(range);
  const firstRange = useRef(key);
  useEffect(() => {
    if (key === firstRange.current) return;
    firstRange.current = key;
    if (!rangeProblem(range)) void loader.current?.show(range);
  }, [key]);
  const firstKey = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey !== firstKey.current) void loader.current?.reload();
  }, [refreshKey]);
  const visible: SummaryView<T, Q> = view.scopeId === scopeId ? view : { scopeId, range: initial, data: null, loading: true, error: "" };
  return { visible, loader: loader.current, problem: rangeProblem(range) };
}

function Rows({ cells }: { cells: string[] }) {
  return <>{cells.map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</>;
}


export function CategorySummaryPanel({ scopeId, online, refreshKey, fetchJson, range, help }: PanelProps) {
  const { visible, loader, problem } = useSummary<CategorySummary, DateRange>(scopeId, refreshKey, fetchJson, summaryPath, range);
  const message = online ? summaryStatus(visible) : "Connect to the local service to see the summary.";
  return (
    <section className="register-section" id="category-summary">
      <div className="section-heading-row">
        <h2>Category summary {help}</h2>
        <button className="subtle-button reload-button" onClick={() => void loader.reload()} disabled={!online || visible.loading} aria-label="Reload" title="Reload">↻</button>
      </div>
      {problem && <div className="detail-empty register-error">{problem}</div>}
      {message && <div className={`detail-empty ${visible.error ? "register-error" : ""}`}>{message}</div>}
      {!!visible.data?.transaction_count && (
        <div className="summary-meta">{`Showing ${rangeLabel(visible.data)} · ${visible.data.transaction_count} posted transactions${visible.data.amount_unknown_count ? ` · ${visible.data.amount_unknown_count} without a recorded amount (not included in totals)` : ""}`}</div>
      )}
      {!!visible.data && !!candidateNotice(visible.data) && <div className="detail-empty summary-notice">{candidateNotice(visible.data)}</div>}
      {visible.data?.currencies.map((group) => (
        <div className="register-scroll summary-block" role="region" aria-label={`Category summary ${group.currency}`} tabIndex={0} key={group.currency}>
          <table className="register-table summary-table">
            <caption>{group.currency}</caption>
            <thead><tr>{SUMMARY_COLUMNS.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
            <tbody>
              {group.categories.map((category) => (
                <tr key={category.category_id ?? "uncategorized"}><Rows cells={toSummaryRow(category, group.currency, summaryCategoryLabel(category))} /></tr>
              ))}
              {group.transfers && <tr className="summary-transfers"><Rows cells={toSummaryRow(group.transfers, group.currency, "Confirmed transfers")} /></tr>}
              <tr className="summary-total"><Rows cells={toSummaryRow(group.totals, group.currency, "Total")} /></tr>
            </tbody>
          </table>
        </div>
      ))}
    </section>
  );
}

export function PeriodSummaryPanel({ scopeId, online, refreshKey, fetchJson, range: dates, help }: PanelProps) {
  const [period, setPeriod] = useState<Period>("month");
  const range: PeriodRange = { ...dates, period };
  const { visible, problem } = useSummary<PeriodSummary, PeriodRange>(scopeId, refreshKey, fetchJson, periodSummaryPath, range);
  const message = online ? summaryStatus(visible) : "Connect to the local service to see the period summary.";
  return (
    <section className="register-section" id="period-summary">
      <div className="section-heading-row">
        <h2>Period summary {help}</h2>
        <div className="segmented" role="group" aria-label="Group by">
          <button type="button" className={period === "month" ? "active" : ""} aria-pressed={period === "month"} onClick={() => setPeriod("month")}>By month</button>
          <button type="button" className={period === "year" ? "active" : ""} aria-pressed={period === "year"} onClick={() => setPeriod("year")}>By year</button>
        </div>
      </div>
      {problem && <div className="detail-empty register-error">{problem}</div>}
      {message && <div className={`detail-empty ${visible.error ? "register-error" : ""}`}>{message}</div>}
      {!!visible.data?.transaction_count && (
        <div className="summary-meta">{`Showing ${visible.data.period === "year" ? "years" : "months"} · ${rangeLabel(visible.data)} · ${visible.data.transaction_count} posted transactions${visible.data.amount_unknown_count ? ` · ${visible.data.amount_unknown_count} without a recorded amount (not included in totals)` : ""}`}</div>
      )}
      {!!visible.data && !!candidateNotice(visible.data, "period rows") && <div className="detail-empty summary-notice">{candidateNotice(visible.data, "period rows")}</div>}
      {visible.data?.currencies.map((group) => (
        <div className="register-scroll summary-block" role="region" aria-label={`Period summary ${group.currency}`} tabIndex={0} key={group.currency}>
          <table className="register-table summary-table">
            <caption>{group.currency}</caption>
            <thead><tr>{PERIOD_COLUMNS.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
            <tbody>
              {group.periods.map((row) => (
                <tr key={row.period ?? "no-date"}><Rows cells={toSummaryRow(row, group.currency, periodLabel(row.period))} /></tr>
              ))}
              {group.transfers && <tr className="summary-transfers"><Rows cells={toSummaryRow(group.transfers, group.currency, "Confirmed transfers")} /></tr>}
              <tr className="summary-total"><Rows cells={toSummaryRow(group.totals, group.currency, "Total")} /></tr>
            </tbody>
          </table>
        </div>
      ))}
    </section>
  );
}
