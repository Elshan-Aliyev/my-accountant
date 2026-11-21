import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  MONTH_SHORT, axisScale, changeText, comparisonPath, compactAmount, deltaTone, groupCategories, moneyText, spanText,
  type CompareTotals, type YearComparison,
} from "./charts";

type Props = {
  scopeId: string;
  scopeName: string;
  online: boolean;
  /** Changes whenever the ledger changes (posting, edits, removals), so the charts reload. */
  refreshKey: number;
  fetchComparison: (path: string) => Promise<YearComparison>;
  help: ReactNode;
};
type Measure = "out" | "in";

// Chart geometry (SVG user units; the chart scales to the section width).
const W = 760, H = 250, LEFT = 54, RIGHT = 8, TOP = 12, BOTTOM = 26;
const PLOT_W = W - LEFT - RIGHT, PLOT_H = H - TOP - BOTTOM, BAND = PLOT_W / 12;
const BAR = Math.min(18, BAND * 0.3), GAP = 2;
const CATEGORY_LIMIT = 8;

/** A column with a 4px rounded data-end, square at the baseline. */
function barPath(x: number, y: number, w: number, h: number): string {
  if (h <= 0) return "";
  const r = Math.min(4, h, w / 2);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function Tile({ label, kind, current, previous, currency, versus }: { label: string; kind: "out" | "in" | "net"; current: number; previous: number; currency: string; versus: string }) {
  const tone = deltaTone(kind, current, previous);
  const change = kind === "net" ? moneyText(current - previous, currency) : changeText(current, previous);
  return (
    <div className="ch-tile">
      <span className="ch-tile-label">{label}</span>
      <strong className="ch-tile-value">{moneyText(current, currency)}</strong>
      <span className={`ch-delta ${tone}`}>
        <span aria-hidden="true">{current > previous ? "▲" : current < previous ? "▼" : "•"}</span>
        {kind === "net" && current > previous ? "+" : ""}{change} <span className="ch-versus">vs {versus}</span>
      </span>
    </div>
  );
}

export function ChartsPanel({ scopeId, scopeName, online, refreshKey, fetchComparison, help }: Props) {
  const [data, setData] = useState<YearComparison | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [year, setYear] = useState<number | undefined>();
  const [currency, setCurrency] = useState<string | undefined>();
  const [measure, setMeasure] = useState<Measure>("out");
  const [hoverMonth, setHoverMonth] = useState<number | null>(null);
  const latest = useRef(0);

  useEffect(() => { setYear(undefined); setCurrency(undefined); setData(null); }, [scopeId]);
  useEffect(() => {
    if (!online || !scopeId) return;
    const request = ++latest.current;
    setLoading(true);
    setError("");
    fetchComparison(comparisonPath(scopeId, year, currency))
      .then((next) => { if (request === latest.current && next.scope_id === scopeId) setData(next); })
      .catch((reason) => { if (request === latest.current) setError(reason instanceof Error ? reason.message : "The charts could not be loaded."); })
      .finally(() => { if (request === latest.current) setLoading(false); });
  }, [online, scopeId, year, currency, refreshKey, fetchComparison]);

  const shown = data?.scope_id === scopeId ? data : null;
  const ready = shown && shown.totals && shown.year !== null && shown.currency !== null;

  return (
    <section className="register-section" id="charts">
      <div className="section-heading-row">
        <div><span className="eyebrow">{scopeName.toUpperCase()} · POSTED LEDGER · CHARTS</span><h2>Charts &amp; trends {help}</h2></div>
        {loading && <span className="ch-loading"><span className="spinner" /> Loading…</span>}
      </div>
      {error && <div className="detail-empty register-error">The charts could not be loaded: {error}</div>}
      {!error && shown && !ready && <div className="detail-empty">No posted transactions yet. Charts appear once you post your first statement.</div>}
      {ready && <Charts data={shown} measure={measure} setMeasure={setMeasure} hoverMonth={hoverMonth} setHoverMonth={setHoverMonth}
        setYear={setYear} setCurrency={setCurrency} disabled={!online || loading} />}
    </section>
  );
}

function Charts({ data, measure, setMeasure, hoverMonth, setHoverMonth, setYear, setCurrency, disabled }: {
  data: YearComparison; measure: Measure; setMeasure: (m: Measure) => void; hoverMonth: number | null; setHoverMonth: (m: number | null) => void;
  setYear: (y: number) => void; setCurrency: (c: string) => void; disabled: boolean;
}) {
  const year = data.year!, previous = data.previous_year!, currency = data.currency!;
  const totals = data.totals!;
  const span = spanText(year, data.through);
  const versus = data.through ? `${span}, ${previous}` : String(previous);
  const values = data.months.map((m) => measure === "out"
    ? { month: m.month, current: m.current_out_minor, previous: m.previous_out_minor }
    : { month: m.month, current: m.current_in_minor, previous: m.previous_in_minor });
  const scale = axisScale(Math.max(0, ...values.flatMap((v) => [v.current ?? 0, v.previous ?? 0])));
  const y = (minor: number) => TOP + PLOT_H - (minor / scale.max) * PLOT_H;
  const rows = groupCategories(data.categories, CATEGORY_LIMIT);
  const categoryMax = Math.max(1, ...rows.flatMap((r) => [r.current_out_minor, r.previous_out_minor]));
  const hovered = hoverMonth === null ? null : values[hoverMonth];
  const net = (t: CompareTotals) => t.money_in_minor - t.money_out_minor;
  const noPrevious = !totals.previous.transaction_count;
  const uncategorized = totals.current.uncategorized_out_minor;

  return (
    <>
      <div className="summary-filter">
        <label>Year<select aria-label="Chart year" value={year} disabled={disabled} onChange={(e) => setYear(Number(e.target.value))}>
          {data.years.map((y) => <option key={y} value={y}>{y}</option>)}
        </select></label>
        {data.currencies.length > 1 && <label>Currency<select aria-label="Chart currency" value={currency} disabled={disabled} onChange={(e) => setCurrency(e.target.value)}>
          {data.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
        </select></label>}
        <span className="ch-span">{data.through ? `Comparing ${span} of ${year} with ${span} of ${previous}` : `Comparing ${year} with ${previous}`} · {currency} · transfers left out</span>
      </div>
      {noPrevious && <div className="detail-empty summary-notice">No posted transactions in {previous} to compare with. Import last year's statements to see the change.</div>}

      <div className="ch-tiles">
        <Tile label="Money out" kind="out" current={totals.current.money_out_minor} previous={totals.previous.money_out_minor} currency={currency} versus={versus} />
        <Tile label="Money in" kind="in" current={totals.current.money_in_minor} previous={totals.previous.money_in_minor} currency={currency} versus={versus} />
        <Tile label="Net cash flow" kind="net" current={net(totals.current)} previous={net(totals.previous)} currency={currency} versus={versus} />
      </div>
      {!!uncategorized && totals.current.money_out_minor > 0 && (
        <div className="detail-empty summary-notice">{Math.round((uncategorized / totals.current.money_out_minor) * 100)}% of {year}'s money out ({moneyText(uncategorized, currency)}) is uncategorized. Categorize it in the register for a clearer picture by category.</div>
      )}

      <div className="ch-card">
        <div className="ch-card-head">
          <strong>By month</strong>
          <div className="ch-legend" aria-hidden="true">
            <span><i className="ch-swatch previous" />{previous}</span>
            <span><i className="ch-swatch current" />{year}</span>
          </div>
          <div className="ch-toggle" role="group" aria-label="Measure">
            <button type="button" aria-pressed={measure === "out"} className={measure === "out" ? "active" : ""} onClick={() => setMeasure("out")}>Money out</button>
            <button type="button" aria-pressed={measure === "in"} className={measure === "in" ? "active" : ""} onClick={() => setMeasure("in")}>Money in</button>
          </div>
        </div>
        <div className="ch-plot" onMouseLeave={() => setHoverMonth(null)}>
          <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${measure === "out" ? "Money out" : "Money in"} by month, ${year} against ${previous}, in ${currency}`}>
            {scale.ticks.map((tick) => (
              <g key={tick}>
                <line className="ch-grid" x1={LEFT} x2={W - RIGHT} y1={y(tick)} y2={y(tick)} />
                <text className="ch-axis" x={LEFT - 8} y={y(tick) + 3} textAnchor="end">{compactAmount(tick)}</text>
              </g>
            ))}
            {values.map((v, i) => {
              const center = LEFT + BAND * i + BAND / 2;
              const future = v.current === null;
              return (
                <g key={v.month}>
                  {hoverMonth === i && <rect className="ch-band" x={LEFT + BAND * i + 2} y={TOP} width={BAND - 4} height={PLOT_H} rx={4} />}
                  {v.previous !== null && <path className="ch-bar previous" d={barPath(center - BAR - GAP / 2, y(v.previous), BAR, TOP + PLOT_H - y(v.previous))} />}
                  {v.current !== null && <path className="ch-bar current" d={barPath(center + GAP / 2, y(v.current), BAR, TOP + PLOT_H - y(v.current))} />}
                  <text className={`ch-axis ${future ? "future" : ""}`} x={center} y={H - 8} textAnchor="middle">{MONTH_SHORT[i]}</text>
                  {!future && <rect className="ch-hit" x={LEFT + BAND * i} y={TOP} width={BAND} height={PLOT_H + BOTTOM}
                    onMouseEnter={() => setHoverMonth(i)} onFocus={() => setHoverMonth(i)} onBlur={() => setHoverMonth(null)} tabIndex={0}
                    aria-label={`${MONTH_SHORT[i]}: ${year} ${moneyText(v.current, currency)}, ${previous} ${moneyText(v.previous, currency)}`} />}
                </g>
              );
            })}
            <line className="ch-baseline" x1={LEFT} x2={W - RIGHT} y1={TOP + PLOT_H} y2={TOP + PLOT_H} />
          </svg>
          {hovered && hovered.current !== null && (
            <div className="ch-tooltip" style={{ left: `${((LEFT + BAND * hoverMonth! + BAND / 2) / W) * 100}%` }} role="status">
              <strong>{MONTH_SHORT[hoverMonth!]}{data.through && hoverMonth === Number(data.through.slice(0, 2)) - 1 ? ` 1–${Number(data.through.slice(3))}` : ""}</strong>
              <span><i className="ch-swatch current" />{year}<b>{moneyText(hovered.current, currency)}</b></span>
              <span><i className="ch-swatch previous" />{previous}<b>{moneyText(hovered.previous, currency)}</b></span>
              <span className="ch-muted">Change<b>{changeText(hovered.current, hovered.previous ?? 0)}</b></span>
            </div>
          )}
        </div>
        <details className="ch-numbers">
          <summary>Show the numbers</summary>
          <table className="register-table summary-table ch-table">
            <thead><tr><th scope="col">Month</th><th scope="col">{year} out</th><th scope="col">{previous} out</th><th scope="col">{year} in</th><th scope="col">{previous} in</th></tr></thead>
            <tbody>{data.months.filter((m) => m.current_out_minor !== null).map((m) => (
              <tr key={m.month}><td>{MONTH_SHORT[m.month - 1]}</td><td className="amount">{moneyText(m.current_out_minor, currency)}</td><td className="amount">{moneyText(m.previous_out_minor, currency)}</td>
                <td className="amount">{moneyText(m.current_in_minor, currency)}</td><td className="amount">{moneyText(m.previous_in_minor, currency)}</td></tr>
            ))}</tbody>
          </table>
        </details>
      </div>

      <div className="ch-card">
        <div className="ch-card-head">
          <strong>Money out by category</strong>
          <div className="ch-legend" aria-hidden="true">
            <span><i className="ch-swatch current" />{year}</span>
            <span><i className="ch-swatch previous" />{previous}</span>
          </div>
        </div>
        {!rows.length && <div className="detail-empty">No money out in either year.</div>}
        <div className="ch-categories" role="table" aria-label={`Money out by category, ${year} against ${previous}`}>
          {rows.map((row) => (
            <div className="ch-cat-row" role="row" key={row.key}>
              <span className="ch-cat-name" role="rowheader" title={row.label}>{row.label}</span>
              <span className="ch-cat-bars" role="cell">
                <span className="ch-hbar current" style={{ width: `${(row.current_out_minor / categoryMax) * 100}%` }} title={`${year}: ${moneyText(row.current_out_minor, currency)}`} />
                <span className="ch-hbar previous" style={{ width: `${(row.previous_out_minor / categoryMax) * 100}%` }} title={`${previous}: ${moneyText(row.previous_out_minor, currency)}`} />
              </span>
              <span className="ch-cat-values" role="cell"><b>{moneyText(row.current_out_minor, currency)}</b><small>{moneyText(row.previous_out_minor, currency)}</small></span>
              <span className={`ch-change ${deltaTone("out", row.current_out_minor, row.previous_out_minor)}`} role="cell">{changeText(row.current_out_minor, row.previous_out_minor)}</span>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
