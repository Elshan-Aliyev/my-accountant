/** The read-only reports of posted transactions: Category summary and Period summary. Each panel owns its range,
 * loader and view; the app only says which scope is selected and bumps ``refreshKey`` when the ledger changes. */
import { useEffect, useRef, useState } from "react";
import type { FetchJson } from "./api";
import {
  PERIOD_COLUMNS, SUMMARY_COLUMNS, candidateNotice, createSummaryLoader, periodLabel, periodSummaryPath, rangeLabel, rangeProblem, summaryCategoryLabel,
  summaryPath, summaryStatus, toSummaryRow, type CategorySummary, type DateRange, type Period, type PeriodRange, type PeriodSummary,
  type SummaryLoader, type SummaryView,
} from "./reports";

type PanelProps = { scopeId: string; scopeName: string; online: boolean; refreshKey: number; fetchJson: FetchJson };

/** A summary loader that follows the selected scope and reloads when ``refreshKey`` changes (not on first render). */
function useSummary<T extends CategorySummary | PeriodSummary, Q extends DateRange>(
  scopeId: string, refreshKey: number, fetchJson: FetchJson, path: (scope: string, range: Q) => string, initial: Q,
) {
  const [view, setView] = useState<SummaryView<T, Q>>({ scopeId: "", range: initial, data: null, loading: false, error: "" });
  const [range, setRange] = useState<Q>(initial);
  const fetchRef = useRef(fetchJson);
  fetchRef.current = fetchJson;
  const loader = useRef<SummaryLoader<Q> | null>(null);
  if (!loader.current) {
    // Read-only: GET requests only. Late answers for another scope or an older range are dropped.
    loader.current = createSummaryLoader<T, Q>((scope, value, signal) => fetchRef.current<T>(path(scope, value), { signal }), setView, initial);
  }
  useEffect(() => {
    if (!scopeId) return;
    setRange(initial);
    void loader.current?.switchScope(scopeId);
  }, [scopeId]);
  const firstKey = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey !== firstKey.current) void loader.current?.reload();
  }, [refreshKey]);
  const visible: SummaryView<T, Q> = view.scopeId === scopeId ? view : { scopeId, range: initial, data: null, loading: true, error: "" };
  return { visible, range, setRange, loader: loader.current, problem: rangeProblem(range) };
}

function Rows({ cells }: { cells: string[] }) {
  return <>{cells.map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</>;
}

const NO_RANGE: DateRange = { from: "", to: "" };
const MONTHS: PeriodRange = { from: "", to: "", period: "month" };

export function CategorySummaryPanel({ scopeId, scopeName, online, refreshKey, fetchJson }: PanelProps) {
  const { visible, range, setRange, loader, problem } = useSummary<CategorySummary, DateRange>(scopeId, refreshKey, fetchJson, summaryPath, NO_RANGE);
  const message = online ? summaryStatus(visible) : "Connect to the local service to see the summary.";
  return (
    <section className="register-section" id="category-summary">
      <div className="section-heading-row">
        <div><span className="eyebrow">{scopeName.toUpperCase()} · POSTED LEDGER · REPORT</span><h2>Category summary</h2></div>
        <button className="subtle-button" onClick={() => void loader.reload()} disabled={!online || visible.loading}>Refresh <span>↻</span></button>
      </div>
      <p className="accounts-intro">Read-only totals of posted transactions by expense category. Money out and money in are the amounts as posted (including any HST). HST and before-HST totals include only transactions whose tax treatment is known; transactions with undetermined tax are counted separately and never treated as zero. Transfers you have confirmed are shown on their own row; transfers that are unconfirmed, or to accounts you have not registered, stay in the category rows, so these remain cash-flow totals, not income or expenses. Nothing here decides whether HST is recoverable.</p>
      <div className="summary-filter">
        <label>From<input type="date" aria-label="Summary from date" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} /></label>
        <label>To<input type="date" aria-label="Summary to date" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} /></label>
        <button className="primary-button" onClick={() => void loader.show(range)} disabled={!online || visible.loading || !!problem}>Show summary</button>
        <button className="subtle-button" onClick={() => { setRange(NO_RANGE); void loader.show(NO_RANGE); }} disabled={!online || visible.loading}>All dates</button>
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

export function PeriodSummaryPanel({ scopeId, scopeName, online, refreshKey, fetchJson }: PanelProps) {
  const { visible, range, setRange, loader, problem } = useSummary<PeriodSummary, PeriodRange>(scopeId, refreshKey, fetchJson, periodSummaryPath, MONTHS);
  const message = online ? summaryStatus(visible) : "Connect to the local service to see the period summary.";
  return (
    <section className="register-section" id="period-summary">
      <div className="section-heading-row">
        <div><span className="eyebrow">{scopeName.toUpperCase()} · POSTED LEDGER · REPORT</span><h2>Period summary</h2></div>
        <button className="subtle-button" onClick={() => void loader.reload()} disabled={!online || visible.loading}>Refresh <span>↻</span></button>
      </div>
      <p className="accounts-intro">The Category summary's figures by calendar month or year of the transaction date. Confirmed transfers are shown on their own row, and HST totals include only transactions whose tax is known. Unconfirmed transfers stay in their periods, so these remain cash-flow totals, not income or expenses. Months or years with no posted transactions are not listed.</p>
      <div className="summary-filter">
        <label>Group by<select aria-label="Group by" value={range.period} onChange={(e) => setRange({ ...range, period: e.target.value as Period })}>
          <option value="month">Month</option>
          <option value="year">Year</option>
        </select></label>
        <label>From<input type="date" aria-label="Period from date" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} /></label>
        <label>To<input type="date" aria-label="Period to date" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} /></label>
        <button className="primary-button" onClick={() => void loader.show(range)} disabled={!online || visible.loading || !!problem}>Show periods</button>
        <button className="subtle-button" aria-label="Period summary: all dates" onClick={() => { const all = { ...range, from: "", to: "" }; setRange(all); void loader.show(all); }} disabled={!online || visible.loading}>All dates</button>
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
