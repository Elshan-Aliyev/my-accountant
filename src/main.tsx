import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { confirm as nativeConfirm, open, save } from "@tauri-apps/plugin-dialog";
import { confirmAction } from "./confirm";
import { createHistoryLoader, type HistoryLoader, type HistoryView } from "./historyLoader";
import { ACCOUNT_INVALID, ACCOUNT_TYPES, CURRENCIES, accountWithNumber, applyAccountChange, errorDetailMessage, validateAccountName, validateAccountNumber, type Account, type AccountType } from "./accounts";
import { SETTINGS_TABS, settingsHash, viewFromHash, type AppView } from "./settings";
import { entryDetail, filterEntries, merchantListSummary, type MerchantEntry, type MerchantListState } from "./merchantList";
import { accountSourceText, applyRecordUpdate, buildReviewPatch, currencySourceText, parserWarningText, rememberWanted, formatMinor, reviewFormFrom, summarizeValidation, type ReviewedRecord, type ReviewForm, type ValidationResult } from "./staging";
import { defaultFileName, exportBody, exportCurrency, exportPath, exportPreviewPath, previewText, resultText, type ExportPreview, type ExportResult } from "./exports";
import packageJson from "../package.json";
import { amountText, createTransferLoader, decisionRequest, gapText, legText, transfersPath, transfersStatus, undoPath, type TransferCandidate, type TransferDecision, type TransferLink, type TransferList, type TransferLoader, type TransferView } from "./transfers";
import { PERIOD_COLUMNS, periodLabel, periodSummaryPath, type Period, type PeriodRange, type PeriodSummary } from "./reports";
import { SUMMARY_COLUMNS, candidateNotice, createSummaryLoader, rangeLabel, rangeProblem, summaryPath, summaryCategoryLabel, summaryStatus, toSummaryRow, type CategorySummary, type DateRange, type SummaryLoader, type SummaryView } from "./reports";
import { NO_FILTER, PAGE_SIZES, REGISTER_COLUMNS, SORTABLE_COLUMNS, categoryChangePath, createRegisterLoader, filterProblem, formatSignedMinor, isFiltered, matchingIdsPath, pageCount, pageSelection, registerPath, registerStatus, ruleMatchesPath, ruleMatchesText, saveBody, saveConfirmText, saveResultText, selectionText, selectionTotals, shownCategory, sortIndicator, sortedBy, stageCategory, stageMatches, toRegisterRow, toggleIds, totalsText, unsavedText, type CategoryChangeResult, type KnownAmounts, type MatchItem, type RegisterFilter, type RegisterLoader, type RegisterPage, type RegisterView } from "./register";
import { ChartsPanel } from "./ChartsPanel";
import type { YearComparison } from "./charts";
import { aiCheckPath, isRunning, learnedText, progressText, type AiModels, type AiState } from "./aiCheck";
import { appliedText, applyConfirmText, checkPath, findingsSummary, tidyPath, type RuleFinding } from "./ruleCheck";
import { HELP, TIPS_KEY, markSeen, parseSeen, serializeSeen, type HelpId } from "./help";
import { gettingStartedSteps, todoItems, todoPath, type Todo, type TodoItem } from "./todo";
import { dismissPath, dismissUntickedText, duplicatesPath, initialTicks, removeConfirmText, removePath, removeProblem, removedResultText, summaryText, tickExtras, untickedGroups, type DuplicateGroup, type DuplicateResult } from "./duplicates";
import { asPostedText, categorySource, editBody, editDraft as transactionDraft, editPath, useLabel, type EditBody, type EditDraft } from "./transactionEdit";
import { batchPanelPaths, createLatestGuard, duplicateRowsResultText, excludeDuplicateRowsLabel, excludeDuplicateRowsPath, excludeNonTransactionsLabel, excludeNonTransactionsPath, excludedResultText, historyCountText, historyStatus, rereadConfirmText, rereadPath, rereadResultText } from "./batchPanel";
import { applyCategoryChange, categoryLabel, exceptionText, rememberDefault, ruleSummary, validateCategoryName, validateMerchantText, type Category, type VendorRule } from "./categories";
import { TAX_TREATMENTS, applyTaxCategoryChange, taxCategoryBody, taxSummary, type TaxCategory, type TaxTreatment } from "./tax";
import { canStartImport, describePreview, previewProblem, scanRequestBody, type ImportPreview } from "./importPreview";
import { canPost, confirmPostingText, postingFailureMessage, problemRows, resultIsShown, summarizePosting, type PostingResult } from "./posting";
import "./styles.css";

type Scope = { id: string; name: string; scope_type: "personal" | "business" };
type BackendConfig = { online: boolean; base_url: string | null; token: string | null; error: string | null };
type ImportFile = {
  id: string;
  relative_path: string;
  detected_format: string | null;
  status: string;
  error_code: string | null;
  error_message: string | null;
  record_count: number;
  sha256: string | null;
};
type ImportBatch = {
  id: string;
  scope_id: string;
  selected_folder: string;
  status: string;
  created_at: string;
  completed_at: string | null;
  scope_name?: string;
  file_count: number;
  record_count: number;
  overlap_candidate_count?: number;
  /** History list only: files of this import that had already been imported. */
  duplicate_count?: number;
  counts: Record<string, number>;
  retryable_file_count?: number;
  files?: ImportFile[];
};
type StagedRecord = ReviewedRecord & {
  batch_file_id: string;
  document_id: string;
  file_name: string;
  sha256: string;
  source_locator: string;
  extracted_text: string;
  raw_source_values: unknown;
  extraction_method: string;
  /** The account number printed on the row's statement, if the importer found one. */
  account_identifier: string | null;
  review_reasons: string[];
  needs_review: boolean;
  /** How the importer read this row (inferred date order, statement layout and reconciliation, unread pages). */
  interpretation_notes?: string[];
  source_status: "available" | "missing" | "changed" | "unavailable";
};
type RecordPage = { page: number; page_size: number; total: number; items: StagedRecord[] };
type Overlap = {
  candidate_id: string;
  match_reason: string;
  record_id: string;
  record_locator: string;
  record_file_name: string;
  other_record_id: string;
  other_locator: string;
  other_file_name: string;
};
type SourceDocument = {
  batch_file_id: string;
  relative_path: string;
  file_status: string;
  record_count: number;
  document_id: string | null;
  file_name: string | null;
  account_identifier: string | null;
  sha256: string | null;
  detected_format: string | null;
};

const ask = (message: string) => confirmAction(message, { inDesktop: isTauri, native: nativeConfirm, browser: (text) => window.confirm(text) });

/** A "?" next to a complex control: click it to read what the control does; click again, elsewhere or Esc to close. */
function HelpTip({ id }: { id: HelpId }) {
  const [open, setOpen] = useState(false);
  const entry = HELP[id];
  useEffect(() => {
    if (!open) return;
    const close = (event: Event) => { if (!(event instanceof KeyboardEvent) || event.key === "Escape") setOpen(false); };
    const timer = window.setTimeout(() => document.addEventListener("click", close), 0);
    document.addEventListener("keydown", close);
    return () => { window.clearTimeout(timer); document.removeEventListener("click", close); document.removeEventListener("keydown", close); };
  }, [open]);
  return (
    <span className="help-tip">
      <button type="button" className="help-button" aria-label={`Help: ${entry.title}`} aria-expanded={open} onClick={(event) => { event.stopPropagation(); setOpen(!open); }}>?</button>
      {open && <span className="help-bubble" role="tooltip" onClick={(event) => event.stopPropagation()}><strong>{entry.title}</strong>{entry.text}</span>}
    </span>
  );
}

/** A first-use tip: shown beside a feature until it is used once or the tip is dismissed. */
function FirstUseTip({ id, seen, onSeen }: { id: HelpId; seen: ReadonlySet<string>; onSeen: (id: string) => void }) {
  if (seen.has(id)) return null;
  return (
    <div className="first-use-tip" role="note">
      <span className="tip-badge">New</span>
      <span><strong>{HELP[id].title}.</strong> {HELP[id].text}</span>
      <button type="button" className="subtle-button" onClick={() => onSeen(id)}>Got it</button>
    </div>
  );
}

function folderName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? "Selected folder";
}

async function request<T>(config: BackendConfig, path: string, init?: RequestInit, invalidMessage?: string): Promise<T> {
  if (!config.online || !config.base_url || !config.token) throw new Error(config.error ?? "Local accounting service is unavailable.");
  const response = await fetch(`${config.base_url}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${config.token}`, ...init?.headers },
  });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    let detail: unknown;
    try {
      const body = await response.json();
      detail = body.detail;
      message = errorDetailMessage(detail, response.status, invalidMessage);
    } catch {
      // Keep the transport message when the response has no JSON body.
    }
    // The structured detail stays on the error so a refusal can list the rows it names.
    throw Object.assign(new Error(message), { detail });
  }
  return response.json() as Promise<T>;
}

function App() {
  const [scopes, setScopes] = useState<Scope[]>([]);
  const [scopeId, setScopeId] = useState("");
  const [history, setHistory] = useState<HistoryView<ImportBatch>>({ scopeId: "", items: [], loading: false });
  const [activeBatch, setActiveBatch] = useState<ImportBatch | null>(null);
  const [serviceOnline, setServiceOnline] = useState(false);
  const [backendConfig, setBackendConfig] = useState<BackendConfig>({ online: false, base_url: null, token: null, error: "Waiting for the local service." });
  const [documents, setDocuments] = useState<SourceDocument[]>([]);
  const [fileAccountSelections, setFileAccountSelections] = useState<Record<string, string>>({});
  const [fileAccountBusy, setFileAccountBusy] = useState("");
  const [fileAccountMessage, setFileAccountMessage] = useState("");
  const [recordPage, setRecordPage] = useState<RecordPage | null>(null);
  const [recordPageNumber, setRecordPageNumber] = useState(1);
  const [reviewFilter, setReviewFilter] = useState("all");
  const [selectedStagedIds, setSelectedStagedIds] = useState<Set<string>>(new Set());
  const [overlaps, setOverlaps] = useState<Overlap[]>([]);
  const [selectedRecord, setSelectedRecord] = useState<StagedRecord | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const configRef = useRef(backendConfig);
  configRef.current = backendConfig;
  const historyLoader = useRef<HistoryLoader | null>(null);
  if (!historyLoader.current) {
    // Responses for a scope that is no longer selected, or from a superseded request, are dropped.
    historyLoader.current = createHistoryLoader<ImportBatch>(
      (scope, signal) => request<ImportBatch[]>(configRef.current, `/scopes/${encodeURIComponent(scope)}/imports`, { signal }),
      setHistory,
    );
  }
  const [accounts, setAccounts] = useState<HistoryView<Account>>({ scopeId: "", items: [], loading: false });
  const [newAccount, setNewAccount] = useState<{ name: string; account_type: AccountType; currency: string; account_number: string }>({ name: "", account_type: "chequing", currency: "CAD", account_number: "" });
  const [editing, setEditing] = useState<{ id: string; name: string; account_type: AccountType; account_number: string } | null>(null);
  // Fallback currency for rows whose file states none and whose account is unknown ("" = none: always ask).
  const [defaultCurrency, setDefaultCurrency] = useState("");
  // Registering (or numbering) the account printed on the selected staged row.
  const [rowAccount, setRowAccount] = useState<{ name: string; account_type: AccountType; currency: string; link_to: string }>({ name: "", account_type: "credit_card", currency: "CAD", link_to: "" });
  const [accountMessage, setAccountMessage] = useState("");
  const [accountBusy, setAccountBusy] = useState(false);
  // Workspace or Settings page, from the address hash (#settings/<tab>), so sidebar links and Back work.
  const [appView, setAppView] = useState<AppView>(() => viewFromHash(window.location.hash));
  const [reviewForm, setReviewForm] = useState<ReviewForm | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewMessage, setReviewMessage] = useState("");
  const [validation, setValidation] = useState<ValidationResult | null>(null);
  // A chosen folder is only previewed; nothing is read or copied until the user confirms Start Import.
  const [importPreview, setImportPreview] = useState<ImportPreview | null>(null);
  const [largeFolderAcknowledged, setLargeFolderAcknowledged] = useState(false);
  const [postingInFlight, setPostingInFlight] = useState(false);
  const [postingMessage, setPostingMessage] = useState("");
  const [postingProblems, setPostingProblems] = useState<ReturnType<typeof problemRows>>([]);
  // What is on screen right now; responses for anything else are dropped.
  const shown = useRef({ scope: "", batch: "" });
  // Opening batch A and then B: the slower answers for A must not replace the panel for B.
  const panelGuard = useRef(createLatestGuard());
  const [registerView, setRegisterView] = useState<RegisterView>({ scopeId: "", page: 1, data: null, loading: false, error: "", filter: NO_FILTER });
  const registerLoader = useRef<RegisterLoader | null>(null);
  if (!registerLoader.current) {
    // GET requests only. Late answers for another scope, an older page or an older filter are dropped.
    registerLoader.current = createRegisterLoader(
      (scope, page, signal, filter) => request<RegisterPage>(configRef.current, registerPath(scope, page, filter.pageSize, filter), { signal })
        .then((data) => {
          data.items.forEach((item) => {
            savedCategories.current.set(item.id, item.category_id ?? "");
            knownAmounts.current.set(item.id, { currency: item.currency, withdrawal_minor: item.cells[5] as number | null, deposit_minor: item.cells[6] as number | null });
          });
          return data;
        }),
      setRegisterView,
    );
  }
  // The register's filters, sort and page size as typed (applied after a short pause), and the selection a category
  // is applied to (kept across pages and sorting, cleared when the filters change).
  const [registerDraft, setRegisterDraft] = useState<RegisterFilter>(NO_FILTER);
  const editDraft = (changes: Partial<RegisterFilter>) => setRegisterDraft((current) => ({ ...current, ...changes }));
  // Amounts of every row loaded (pages and "select all"), to total a selection that spans pages.
  const knownAmounts = useRef(new Map<string, KnownAmounts>());
  const [ledgerSelection, setLedgerSelection] = useState<Set<string>>(new Set());
  const [ledgerCategory, setLedgerCategory] = useState("");
  const [ledgerRemember, setLedgerRemember] = useState(false);
  const [ledgerApplyAll, setLedgerApplyAll] = useState(false);
  // Category changes made in the register but not saved yet; saved categories of rows seen, to drop no-op changes.
  const [pendingCategories, setPendingCategories] = useState<Map<string, string>>(new Map());
  const savedCategories = useRef(new Map<string, string>());
  const [ledgerBusy, setLedgerBusy] = useState(false);
  const [ledgerMessage, setLedgerMessage] = useState("");
  // The one transaction open for editing (its values as typed and its review note); saved straight away, not staged.
  const [editingTx, setEditingTx] = useState<{ id: string; draft: EditDraft; note: string } | null>(null);
  // The duplicate check: groups found for one scope (null = panel closed) and the copies ticked for removal.
  const [duplicates, setDuplicates] = useState<{ scopeId: string; groups: DuplicateGroup[] } | null>(null);
  const [duplicateTicks, setDuplicateTicks] = useState<Set<string>>(new Set());
  // The rule check (Settings → Categories and rules) and the fixes ticked to apply.
  const [ruleCheck, setRuleCheck] = useState<{ scopeId: string; findings: RuleFinding[] | null; error: string }>({ scopeId: "", findings: null, error: "" });
  const [ruleTicks, setRuleTicks] = useState<Set<string>>(new Set());
  // The AI check: models in the local Ollama, the chosen one, the scope's latest run and suggestions, and ticks.
  const [aiModels, setAiModels] = useState<AiModels | null>(null);
  const [aiModel, setAiModel] = useState("");
  const [aiState, setAiState] = useState<AiState | null>(null);
  const [aiTicks, setAiTicks] = useState<Set<string>>(new Set());
  // Charts & trends reload whenever the ledger changes (the same moments the summaries reload).
  const [chartsKey, setChartsKey] = useState(0);
  const fetchComparison = useCallback((path: string) => request<YearComparison>(configRef.current, path), []);
  // What is waiting in the selected scope (the To do list), and the first-use tips already seen on this computer.
  const [todoView, setTodoView] = useState<{ scopeId: string; data: Todo | null; error: string }>({ scopeId: "", data: null, error: "" });
  const [tipsSeen, setTipsSeen] = useState<Set<string>>(() => {
    try { return parseSeen(window.localStorage.getItem(TIPS_KEY)); } catch { return new Set(); }
  });
  const seeTip = useCallback((id: string) => setTipsSeen((current) => {
    const next = markSeen(current, id);
    if (next !== current) {
      try { window.localStorage.setItem(TIPS_KEY, serializeSeen(next)); } catch { /* tips just show again next time */ }
    }
    return next;
  }), []);
  const [summaryView, setSummaryView] = useState<SummaryView>({ scopeId: "", range: { from: "", to: "" }, data: null, loading: false, error: "" });
  const [summaryRange, setSummaryRange] = useState<DateRange>({ from: "", to: "" });
  const summaryLoader = useRef<SummaryLoader | null>(null);
  if (!summaryLoader.current) {
    // Read-only: GET requests only. Late answers for another scope or an older range are dropped.
    summaryLoader.current = createSummaryLoader(
      (scope, range, signal) => request<CategorySummary>(configRef.current, summaryPath(scope, range), { signal }),
      setSummaryView,
    );
  }
  const [periodView, setPeriodView] = useState<SummaryView<PeriodSummary, PeriodRange>>({ scopeId: "", range: { from: "", to: "", period: "month" }, data: null, loading: false, error: "" });
  const [periodRange, setPeriodRange] = useState<PeriodRange>({ from: "", to: "", period: "month" });
  const periodLoader = useRef<SummaryLoader<PeriodRange> | null>(null);
  if (!periodLoader.current) {
    // Read-only: GET requests only. Late answers for another scope, range or grouping are dropped.
    periodLoader.current = createSummaryLoader<PeriodSummary, PeriodRange>(
      (scope, range, signal) => request<PeriodSummary>(configRef.current, periodSummaryPath(scope, range), { signal }),
      setPeriodView, { from: "", to: "", period: "month" },
    );
  }
  const [exportRange, setExportRange] = useState<DateRange>({ from: "", to: "" });
  const [exportPreview, setExportPreview] = useState<{ key: string; data: ExportPreview | null; error: string }>({ key: "", data: null, error: "" });
  const [exportChosenCurrency, setExportChosenCurrency] = useState("");
  const [exportBusy, setExportBusy] = useState(false);
  const [exportMessage, setExportMessage] = useState("");
  const exportPreviewRequest = useRef(0);
  const [transferView, setTransferView] = useState<TransferView>({ scopeId: "", data: null, loading: false, error: "" });
  const [transferBusy, setTransferBusy] = useState(false);
  const [transferMessage, setTransferMessage] = useState("");
  const transferLoader = useRef<TransferLoader | null>(null);
  if (!transferLoader.current) {
    // Suggestions are read with GET; nothing is classified until the user confirms a pair.
    transferLoader.current = createTransferLoader(
      (scope, signal) => request<TransferList>(configRef.current, transfersPath(scope), { signal }),
      setTransferView,
    );
  }
  const [categories, setCategories] = useState<HistoryView<Category>>({ scopeId: "", items: [], loading: false });
  const [vendorRules, setVendorRules] = useState<HistoryView<VendorRule>>({ scopeId: "", items: [], loading: false });
  const [newCategoryName, setNewCategoryName] = useState("");
  const [editingCategory, setEditingCategory] = useState<{ id: string; name: string } | null>(null);
  // Shown next to the form it is about: the categories form, the rules form or the merchant-list form.
  const [categoryNotice, setCategoryNotice] = useState<{ text: string; area: "categories" | "rules" | "merchants" }>({ text: "", area: "categories" });
  const setCategoryMessage = (text: string, area: "categories" | "rules" | "merchants" = "categories") => setCategoryNotice({ text, area });
  const [categoryBusy, setCategoryBusy] = useState(false);
  // The built-in merchant list as the selected scope uses it (loaded while Settings → Categories is open).
  const [merchantList, setMerchantList] = useState<{ scopeId: string; data: MerchantListState | null; error: string }>({ scopeId: "", data: null, error: "" });
  const [merchantQuery, setMerchantQuery] = useState("");
  // Typed in Settings: a new rule, a rule's new merchant name, a merchant added to the list.
  const [newRule, setNewRule] = useState({ text: "", categoryId: "" });
  const [editingRule, setEditingRule] = useState<{ id: string; text: string } | null>(null);
  const [newMerchant, setNewMerchant] = useState({ text: "", categoryId: "" });
  const [rememberCategory, setRememberCategory] = useState(true);
  const [taxCategories, setTaxCategories] = useState<HistoryView<TaxCategory>>({ scopeId: "", items: [], loading: false });
  const [newTax, setNewTax] = useState<{ name: string; treatment: TaxTreatment; rate: string }>({ name: "", treatment: "included", rate: "" });
  const [editingTax, setEditingTax] = useState<{ id: string; name: string } | null>(null);
  const [taxMessage, setTaxMessage] = useState("");
  const [taxBusy, setTaxBusy] = useState(false);
  const taxLoader = useRef<HistoryLoader | null>(null);
  if (!taxLoader.current) {
    taxLoader.current = createHistoryLoader<TaxCategory>(
      (scope, signal) => request<TaxCategory[]>(configRef.current, `/scopes/${encodeURIComponent(scope)}/tax-categories`, { signal }),
      setTaxCategories,
    );
  }
  const categoriesLoader = useRef<HistoryLoader | null>(null);
  if (!categoriesLoader.current) {
    categoriesLoader.current = createHistoryLoader<Category>(
      (scope, signal) => request<Category[]>(configRef.current, `/scopes/${encodeURIComponent(scope)}/categories`, { signal }),
      setCategories,
    );
  }
  const rulesLoader = useRef<HistoryLoader | null>(null);
  if (!rulesLoader.current) {
    rulesLoader.current = createHistoryLoader<VendorRule>(
      (scope, signal) => request<VendorRule[]>(configRef.current, `/scopes/${encodeURIComponent(scope)}/vendor-rules`, { signal }),
      setVendorRules,
    );
  }
  const accountsLoader = useRef<HistoryLoader | null>(null);
  if (!accountsLoader.current) {
    // Same stale-response protection as import history: only the current scope's newest list is shown.
    accountsLoader.current = createHistoryLoader<Account>(
      (scope, signal) => request<Account[]>(configRef.current, `/scopes/${encodeURIComponent(scope)}/accounts`, { signal }),
      setAccounts,
    );
  }

  const refresh = useCallback(async () => {
    if (!isTauri()) {
      const message = "Open the Windows desktop app to connect to its managed local service.";
      setServiceOnline(false);
      setBackendConfig({ online: false, base_url: null, token: null, error: message });
      return;
    }
    try {
      const config = await invoke<BackendConfig>("backend_config");
      configRef.current = config;
      setBackendConfig(config);
      if (!config.online) throw new Error(config.error ?? "Local accounting service is unavailable.");
      const scopeRows = await request<Scope[]>(config, "/scopes");
      setScopes(scopeRows);
      setScopeId((current) => current || scopeRows[0]?.id || "");
      setServiceOnline(true);
      void request<{ default_currency: string | null }>(config, "/settings").then((settings) => setDefaultCurrency(settings.default_currency ?? ""), () => undefined);
      await Promise.all([historyLoader.current?.load(), accountsLoader.current?.load(), categoriesLoader.current?.load(), rulesLoader.current?.load(), taxLoader.current?.load()]);
    } catch (reason) {
      setServiceOnline(false);
      if (reason instanceof Error) setBackendConfig((current) => ({ ...current, online: false, error: reason.message }));
    }
  }, []);

  useEffect(() => {
    const follow = () => setAppView(viewFromHash(window.location.hash));
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  useEffect(() => {
    // A workspace anchor (e.g. #transfers) may only exist after leaving Settings: scroll once it is rendered.
    if (appView.view === "workspace" && appView.anchor) document.getElementById(appView.anchor)?.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [appView]);

  const loadMerchantList = useCallback(async (scope: string) => {
    if (!scope || !configRef.current.online) return;
    try {
      const data = await request<MerchantListState>(configRef.current, `/scopes/${encodeURIComponent(scope)}/merchant-list`);
      setMerchantList((current) => (shown.current.scope === scope || !current.scopeId ? { scopeId: scope, data, error: "" } : current));
    } catch (reason) {
      setMerchantList({ scopeId: scope, data: null, error: reason instanceof Error ? reason.message : "The merchant list could not be loaded." });
    }
  }, []);

  useEffect(() => {
    if (appView.view === "settings" && appView.tab === "categories" && serviceOnline) void loadMerchantList(scopeId);
  }, [appView, scopeId, serviceOnline, loadMerchantList]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    if (scopeId) {
      void historyLoader.current?.switchScope(scopeId);
      void accountsLoader.current?.switchScope(scopeId);
      void categoriesLoader.current?.switchScope(scopeId);
      void rulesLoader.current?.switchScope(scopeId);
      void taxLoader.current?.switchScope(scopeId);
      setRegisterDraft(NO_FILTER);
      setLedgerSelection(new Set());
      setPendingCategories(new Map());
      savedCategories.current = new Map();
      knownAmounts.current = new Map();
      setLedgerCategory("");
      setLedgerMessage("");
      void registerLoader.current?.switchScope(scopeId);
      setSummaryRange({ from: "", to: "" });
      void summaryLoader.current?.switchScope(scopeId);
      setPeriodRange({ from: "", to: "", period: "month" });
      void periodLoader.current?.switchScope(scopeId);
      setTransferMessage("");
      void transferLoader.current?.switchScope(scopeId);
      setExportRange({ from: "", to: "" });
      setExportChosenCurrency("");
      setExportMessage("");
    }
  }, [scopeId]);

  const runAccountAction = async (action: () => Promise<Account>, done: string) => {
    setAccountBusy(true);
    setAccountMessage("");
    try {
      const changed = await action();
      // Applied only if the result belongs to the list currently shown (the user may have switched scope).
      setAccounts((current) => applyAccountChange(current, changed));
      setAccountMessage(done);
      return true;
    } catch (reason) {
      setAccountMessage(reason instanceof Error ? reason.message : "The account could not be saved.");
      return false;
    } finally {
      setAccountBusy(false);
    }
  };

  const registerAccount = async () => {
    const invalid = validateAccountName(newAccount.name) ?? validateAccountNumber(newAccount.account_number);
    if (invalid) return setAccountMessage(invalid);
    const scope = scopeId;
    const body = { ...newAccount, account_number: newAccount.account_number.trim() || null };
    const saved = await runAccountAction(
      () => request<Account>(backendConfig, `/scopes/${encodeURIComponent(scope)}/accounts`, { method: "POST", body: JSON.stringify(body) }, ACCOUNT_INVALID),
      "Account registered.",
    );
    if (saved) setNewAccount({ name: "", account_type: newAccount.account_type, currency: newAccount.currency, account_number: "" });
  };

  const changeDefaultCurrency = async (currency: string) => {
    const previous = defaultCurrency;
    setDefaultCurrency(currency);
    setAccountMessage("");
    try {
      const saved = await request<{ default_currency: string | null }>(backendConfig, "/settings", { method: "PATCH", body: JSON.stringify({ default_currency: currency || null }) });
      setDefaultCurrency(saved.default_currency ?? "");
      setAccountMessage(saved.default_currency ? `Default currency set to ${saved.default_currency}. Rows that state no currency and have no account use it.` : "Default currency removed. Rows that state no currency need one chosen.");
      if (activeBatch) void refreshShownRows();
    } catch (reason) {
      setDefaultCurrency(previous);
      setAccountMessage(reason instanceof Error ? reason.message : "The default currency could not be saved.");
    }
  };

  const saveAccountEdit = async () => {
    if (!editing) return;
    const invalid = validateAccountName(editing.name) ?? validateAccountNumber(editing.account_number);
    if (invalid) return setAccountMessage(invalid);
    const { id, name, account_type } = editing;
    const account_number = editing.account_number.trim() || null;
    const scope = scopeId;
    const saved = await runAccountAction(
      () => request<Account>(backendConfig, `/scopes/${encodeURIComponent(scope)}/accounts/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ name, account_type, account_number }) }, ACCOUNT_INVALID),
      "Account updated.",
    );
    if (saved) setEditing(null);
    if (saved && activeBatch) void refreshShownRows();
  };

  const deactivateAccount = async (account: Account) => {
    if (!(await ask(`Deactivate “${account.name}”? It stays on record but cannot be used for new transactions.`))) return;
    const scope = scopeId;
    await runAccountAction(
      () => request<Account>(backendConfig, `/scopes/${encodeURIComponent(scope)}/accounts/${encodeURIComponent(account.id)}/deactivate`, { method: "POST" }),
      "Account deactivated.",
    );
  };

  const deleteAccount = async (account: Account) => {
    if (!(await ask(`Permanently delete “${account.name}”? Accounts linked to staged or posted transactions cannot be deleted; deactivate those instead.`))) return;
    const scope = scopeId;
    setAccountBusy(true);
    setAccountMessage("");
    try {
      await request<{ id: string; scope_id: string; deleted: boolean }>(
        backendConfig,
        `/scopes/${encodeURIComponent(scope)}/accounts/${encodeURIComponent(account.id)}`,
        { method: "DELETE" },
      );
      setAccounts((current) => current.scopeId === scope
        ? { ...current, items: current.items.filter((item) => item.id !== account.id) }
        : current);
      setAccountMessage("Account deleted.");
    } catch (reason) {
      setAccountMessage(reason instanceof Error ? reason.message : "The account could not be deleted.");
    } finally {
      setAccountBusy(false);
    }
  };

  /** Load the batch panel. Readiness (a whole-batch validation) is only fetched on opening and after posting. */
  const runCategoryAction = async (action: () => Promise<Category>, done: string) => {
    setCategoryBusy(true);
    setCategoryMessage("");
    try {
      const changed = await action();
      // Applied only to the list of the category's own scope (the user may have switched scope meanwhile).
      setCategories((current) => applyCategoryChange(current, changed));
      setCategoryMessage(done);
      void rulesLoader.current?.load();
      return true;
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The category could not be saved.");
      return false;
    } finally {
      setCategoryBusy(false);
    }
  };

  const addCategory = async () => {
    const invalid = validateCategoryName(newCategoryName);
    if (invalid) return setCategoryMessage(invalid);
    const scope = scopeId;
    const saved = await runCategoryAction(
      () => request<Category>(backendConfig, `/scopes/${encodeURIComponent(scope)}/categories`, { method: "POST", body: JSON.stringify({ name: newCategoryName }) }),
      "Category added.",
    );
    if (saved) setNewCategoryName("");
  };

  const saveCategoryName = async () => {
    if (!editingCategory) return;
    const invalid = validateCategoryName(editingCategory.name);
    if (invalid) return setCategoryMessage(invalid);
    const { id, name } = editingCategory;
    const scope = scopeId;
    const saved = await runCategoryAction(
      () => request<Category>(backendConfig, `/scopes/${encodeURIComponent(scope)}/categories/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ name }) }),
      "Category renamed.",
    );
    if (saved) setEditingCategory(null);
  };

  const retireCategory = async (item: Category) => {
    if (!(await ask(`Deactivate the category “${item.name}”? Rows already posted keep it; it can no longer be chosen, and its vendor rules stop applying.`))) return;
    const scope = scopeId;
    await runCategoryAction(
      () => request<Category>(backendConfig, `/scopes/${encodeURIComponent(scope)}/categories/${encodeURIComponent(item.id)}/deactivate`, { method: "POST" }),
      "Category deactivated.",
    );
  };

  const addStarterCategories = async () => {
    if (!(await ask("Add the starter expense categories to this scope? Names you already have (active or not) are skipped and nothing is renamed. Categories never set tax treatment."))) return;
    const scope = scopeId;
    setCategoryBusy(true);
    setCategoryMessage("");
    try {
      const result = await request<{ created: number; skipped: number; categories: Category[] }>(backendConfig, `/scopes/${encodeURIComponent(scope)}/categories/starter`, { method: "POST" });
      if (shown.current.scope !== scope) return;
      setCategories((current) => (current.scopeId === scope ? { ...current, items: result.categories } : current));
      void loadMerchantList(scope);
      if (activeBatch) void refreshShownRows();
      setCategoryMessage(result.created ? `Added ${result.created} starter ${result.created === 1 ? "category" : "categories"}${result.skipped ? `; ${result.skipped} already existed` : ""}.` : "All starter categories already exist in this scope.");
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The starter categories could not be added.");
    } finally {
      setCategoryBusy(false);
    }
  };

  /** Create or change a vendor rule; true when it was saved. */
  const writeRule = async (path: string, method: "POST" | "PATCH", body: object, done: string) => {
    const scope = scopeId;
    setCategoryBusy(true);
    setCategoryMessage("", "rules");
    try {
      await request<VendorRule>(backendConfig, `/scopes/${encodeURIComponent(scope)}/vendor-rules${path}`, { method, body: JSON.stringify(body) });
      setCategoryMessage(done, "rules");
      await rulesLoader.current?.load();
      if (activeBatch) void refreshShownRows();
      void loadMerchantList(scope); // a rule comes before the list, so the list's counts may change
      return true;
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The rule could not be saved.", "rules");
      return false;
    } finally {
      setCategoryBusy(false);
    }
  };

  const changeRuleCategory = (rule: VendorRule, categoryId: string) => {
    if (!categoryId || categoryId === rule.category_id) return;
    void writeRule(`/${encodeURIComponent(rule.id)}`, "PATCH", { category_id: categoryId },
      "Rule changed. Unposted rows that use it now get the new category; posted transactions are not changed.");
  };

  const addRule = async () => {
    const problem = validateMerchantText(newRule.text) ?? (newRule.categoryId ? null : "Choose a category for the rule.");
    if (problem) return setCategoryMessage(problem, "rules");
    if (await writeRule("", "POST", { match_text: newRule.text, category_id: newRule.categoryId },
      "Rule added. Unposted rows whose merchant starts with it now get its category. Posted transactions are not changed: use Apply rules to uncategorized in Transactions.")) {
      setNewRule({ text: "", categoryId: newRule.categoryId });
    }
  };

  const saveRuleText = async (rule: VendorRule) => {
    if (!editingRule) return;
    const problem = validateMerchantText(editingRule.text);
    if (problem) return setCategoryMessage(problem, "rules");
    if (await writeRule(`/${encodeURIComponent(rule.id)}`, "PATCH", { match_text: editingRule.text },
      "Rule changed. The old rule is stopped and kept in history; unposted rows follow the new one.")) setEditingRule(null);
  };

  type MerchantChange = { method: "PATCH" | "PUT" | "POST"; path: "" | "/entry" | "/entries" | "/entries/remove"; body: object };
  const changeMerchantList = async ({ method, path, body }: MerchantChange, done: string) => {
    const scope = scopeId;
    setCategoryBusy(true);
    setCategoryMessage("", "merchants");
    try {
      const data = await request<MerchantListState>(backendConfig, `/scopes/${encodeURIComponent(scope)}/merchant-list${path}`, { method, body: JSON.stringify(body) });
      if (shown.current.scope !== scope) return;
      setMerchantList({ scopeId: scope, data, error: "" });
      setCategoryMessage(done, "merchants");
      if (activeBatch) void refreshShownRows();
      return true;
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The merchant list could not be changed.", "merchants");
      return false;
    } finally {
      setCategoryBusy(false);
    }
  };

  const toggleMerchantList = (enabled: boolean) => changeMerchantList({ method: "PATCH", path: "", body: { enabled } }, enabled
    ? "Built-in merchant list on. Money-out rows from listed merchants get a category unless you chose one or have a rule for them."
    : "Built-in merchant list off. Rows categorized only by the list are uncategorized again; posted transactions are not changed.");

  const toggleMerchantEntry = (entry: MerchantEntry) => changeMerchantList({ method: "PATCH", path: "/entry", body: { merchant_key: entry.key, excluded: !entry.excluded } },
    entry.excluded ? `“${entry.key}” is used again.` : `“${entry.key}” is switched off in this scope.`);

  const addMerchant = async () => {
    const problem = validateMerchantText(newMerchant.text) ?? (newMerchant.categoryId ? null : "Choose a category for the merchant.");
    if (problem) return setCategoryMessage(problem, "merchants");
    const listOn = merchantList.scopeId === scopeId && merchantList.data?.enabled;
    if (await changeMerchantList({ method: "PUT", path: "/entries", body: { merchant: newMerchant.text, category_id: newMerchant.categoryId } },
      "Merchant saved to the list. Money-out rows whose merchant starts with it get its category, after your rules."
        + (listOn ? "" : " The list is off in this scope: turn it on to use it."))) {
      setNewMerchant({ text: "", categoryId: newMerchant.categoryId });
      setMerchantQuery("");
    }
  };

  const changeMerchantCategory = (entry: MerchantEntry, categoryId: string) => {
    if (!categoryId) return;
    void changeMerchantList({ method: "PUT", path: "/entries", body: { merchant: entry.key, category_id: categoryId } },
      `“${entry.key}” now gives the category you chose, in this scope.`);
  };

  const removeMerchantEntry = async (entry: MerchantEntry) => {
    if (entry.custom && !(await ask(`Remove your merchant “${entry.key}” from the list? Posted transactions are not changed.`))) return;
    void changeMerchantList({ method: "POST", path: "/entries/remove", body: { merchant: entry.key } },
      entry.custom ? `“${entry.key}” removed from the list.` : `“${entry.key}” is back to its built-in category (${entry.default_category}).`);
  };

  /** Run the rule check; every fix starts ticked. Nothing changes until Apply. */
  const loadRuleCheck = useCallback(async (scope: string) => {
    if (!scope || !configRef.current.online) return;
    try {
      const result = await request<{ findings: RuleFinding[] }>(configRef.current, checkPath(scope));
      setRuleCheck({ scopeId: scope, findings: result.findings, error: "" });
      setRuleTicks(new Set(result.findings.map((finding) => finding.id)));
    } catch (reason) {
      setRuleCheck({ scopeId: scope, findings: [], error: reason instanceof Error ? reason.message : "The rules could not be checked." });
    }
  }, []);

  const loadAi = useCallback(async (scope: string) => {
    if (!scope || !configRef.current.online) return;
    try {
      const next = await request<AiState>(configRef.current, aiCheckPath(scope));
      setAiState((current) => {
        const known = new Set(current?.suggestions.map((item) => item.id));
        // New suggestions start ticked; the user's ticks on ones already shown are kept.
        setAiTicks((ticks) => new Set(next.suggestions.filter((item) => !known.has(item.id) || ticks.has(item.id)).map((item) => item.id)));
        return next;
      });
    } catch {
      setAiState(null);
    }
  }, []);

  const loadAiModels = useCallback(async () => {
    if (!configRef.current.online) return;
    try {
      const models = await request<AiModels>(configRef.current, "/ai/models");
      setAiModels(models);
      setAiModel((current) => (current && models.models.includes(current) ? current : models.default ?? ""));
    } catch {
      setAiModels({ available: false, models: [], default: null });
    }
  }, []);

  const runAiCheck = async () => {
    setCategoryBusy(true);
    setCategoryMessage("", "rules");
    try {
      await request(backendConfig, aiCheckPath(scopeId, "/run"), { method: "POST", body: JSON.stringify({ model: aiModel }) });
      await loadAi(scopeId);
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The AI check could not start.", "rules");
    } finally {
      setCategoryBusy(false);
    }
  };

  const decideAi = async (ids: string[], accept: boolean) => {
    if (!ids.length) return;
    if (accept && !(await ask(`Apply ${ids.length} AI suggestion${ids.length === 1 ? "" : "s"} to your rules?`))) return;
    setCategoryBusy(true);
    setCategoryMessage("", "rules");
    try {
      await request(backendConfig, aiCheckPath(scopeId, accept ? "/apply" : "/reject"), { method: "POST", body: JSON.stringify({ suggestion_ids: ids }) });
      setCategoryMessage(accept ? `${ids.length} AI suggestion${ids.length === 1 ? "" : "s"} applied.` : `${ids.length} suggestion${ids.length === 1 ? "" : "s"} rejected; ${ids.length === 1 ? "it" : "they"} will not be suggested again.`, "rules");
      if (accept) await rulesLoader.current?.load();
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The suggestions could not be saved.", "rules");
    } finally {
      setCategoryBusy(false);
    }
    await loadAi(scopeId);
  };

  const applyRuleFixes = async () => {
    const ids = (ruleCheck.findings ?? []).filter((finding) => ruleTicks.has(finding.id)).map((finding) => finding.id);
    if (!ids.length || !(await ask(applyConfirmText(ids.length)))) return;
    const scope = scopeId;
    setCategoryBusy(true);
    setCategoryMessage("", "rules");
    try {
      const result = await request<{ applied: number }>(backendConfig, tidyPath(scope), { method: "POST", body: JSON.stringify({ finding_ids: ids }) });
      setCategoryMessage(appliedText(result.applied), "rules");
      await rulesLoader.current?.load();
      void loadMerchantList(scope);
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The fixes could not be applied.", "rules");
    } finally {
      setCategoryBusy(false);
    }
    await loadRuleCheck(scope);
  };

  const retireRule = async (rule: VendorRule) => {
    if (!(await ask(`Stop suggesting “${rule.category_name}” for “${rule.match_text}”? Rows you already categorized yourself are not changed.`))) return;
    const scope = scopeId;
    setCategoryBusy(true);
    setCategoryMessage("", "rules");
    try {
      await request<VendorRule>(backendConfig, `/scopes/${encodeURIComponent(scope)}/vendor-rules/${encodeURIComponent(rule.id)}/deactivate`, { method: "POST" });
      setCategoryMessage("Vendor rule stopped.", "rules");
      await rulesLoader.current?.load();
    } catch (reason) {
      setCategoryMessage(reason instanceof Error ? reason.message : "The vendor rule could not be changed.", "rules");
    } finally {
      setCategoryBusy(false);
    }
  };

  const runTaxAction = async (action: () => Promise<TaxCategory>, done: string) => {
    setTaxBusy(true);
    setTaxMessage("");
    try {
      const changed = await action();
      setTaxCategories((current) => applyTaxCategoryChange(current, changed));
      setTaxMessage(done);
      return true;
    } catch (reason) {
      setTaxMessage(reason instanceof Error ? reason.message : "The tax category could not be saved.");
      return false;
    } finally {
      setTaxBusy(false);
    }
  };

  const runTransferAction = async (action: () => Promise<TransferLink>, done: string) => {
    const scope = scopeId;
    setTransferBusy(true);
    setTransferMessage("");
    try {
      await action();
      if (scope === shown.current.scope) setTransferMessage(done);
    } catch (reason) {
      if (scope === shown.current.scope) setTransferMessage(reason instanceof Error ? reason.message : "The transfer decision could not be saved.");
    } finally {
      setTransferBusy(false);
      void transferLoader.current?.reload();
      void summaryLoader.current?.reload();
      void periodLoader.current?.reload(); setChartsKey((key) => key + 1);
    }
  };

  const decideTransfer = (candidate: TransferCandidate, decision: TransferDecision) => {
    const { path, body } = decisionRequest(scopeId, candidate, decision);
    return runTransferAction(() => request<TransferLink>(backendConfig, path, { method: "POST", body }),
      decision === "confirm" ? "Transfer confirmed. Both transactions now appear under Confirmed transfers in the Category summary." : "Marked as not a transfer.");
  };

  const undoTransfer = (link: TransferLink) =>
    runTransferAction(() => request<TransferLink>(backendConfig, undoPath(scopeId, link.id), { method: "POST" }), "Decision undone.");

  const addTaxCategory = async () => {
    const invalid = validateCategoryName(newTax.name);
    if (invalid) return setTaxMessage(invalid.replace("category", "tax category"));
    let body;
    try {
      body = taxCategoryBody(newTax.name, newTax.treatment, newTax.rate);
    } catch (reason) {
      return setTaxMessage(reason instanceof Error ? reason.message : "Check the rate.");
    }
    const scope = scopeId;
    const saved = await runTaxAction(
      () => request<TaxCategory>(backendConfig, `/scopes/${encodeURIComponent(scope)}/tax-categories`, { method: "POST", body: JSON.stringify(body) }),
      "Tax category added.",
    );
    if (saved) setNewTax({ ...newTax, name: "", rate: "" });
  };

  const saveTaxName = async () => {
    if (!editingTax) return;
    const invalid = validateCategoryName(editingTax.name);
    if (invalid) return setTaxMessage(invalid.replace("category", "tax category"));
    const { id, name } = editingTax;
    const scope = scopeId;
    const saved = await runTaxAction(
      () => request<TaxCategory>(backendConfig, `/scopes/${encodeURIComponent(scope)}/tax-categories/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ name }) }),
      "Tax category renamed.",
    );
    if (saved) setEditingTax(null);
  };

  const retireTaxCategory = async (item: TaxCategory) => {
    if (!(await ask(`Deactivate the tax category “${item.name}”? Posted transactions keep it; it can no longer be chosen.`))) return;
    const scope = scopeId;
    await runTaxAction(
      () => request<TaxCategory>(backendConfig, `/scopes/${encodeURIComponent(scope)}/tax-categories/${encodeURIComponent(item.id)}/deactivate`, { method: "POST" }),
      "Tax category deactivated.",
    );
  };

  const loadBatchPanel = async (batch: ImportBatch, page: number, filter: string, config: BackendConfig, withReadiness = false) => {
    const token = panelGuard.current.begin();
    const paths = batchPanelPaths(batch, page, filter, withReadiness);
    const [documentRows, pageData, overlapRows, readiness] = await Promise.all([
      request<SourceDocument[]>(config, paths.documents),
      request<RecordPage>(config, paths.records),
      request<Overlap[]>(config, paths.overlaps),
      paths.validation ? request<ValidationResult>(config, paths.validation) : Promise.resolve(null),
    ]);
    if (!panelGuard.current.isCurrent(token) || shown.current.scope !== batch.scope_id) return false;
    setDocuments(documentRows);
    setRecordPage(pageData);
    setRecordPageNumber(page);
    setOverlaps(overlapRows);
    setSelectedRecord(null);
    setReviewForm(null);
    setReviewMessage("");
    if (paths.validation) {
      setValidation(readiness);
      setPostingMessage("");
      setPostingProblems([]);
    }
    return true;
  };

  const postBatch = async () => {
    if (!activeBatch || !validation || !canPost(validation, postingInFlight)) return;
    if (!(await ask(confirmPostingText(validation)))) return;
    const batch = activeBatch;
    const isShown = () => shown.current.scope === batch.scope_id && shown.current.batch === batch.id;
    setPostingInFlight(true);
    setPostingMessage("");
    setPostingProblems([]);
    try {
      const result = await request<PostingResult>(backendConfig,
        `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}/post`, { method: "POST" });
      if (!resultIsShown(result, shown.current.scope, shown.current.batch)) return;
      if (await loadBatchPanel(batch, recordPageNumber, reviewFilter, backendConfig, true)) setPostingMessage(summarizePosting(result));
      void registerLoader.current?.reload();
      void summaryLoader.current?.reload();
      void periodLoader.current?.reload(); setChartsKey((key) => key + 1);
      void transferLoader.current?.reload();
    } catch (reason) {
      if (!isShown()) return;
      setPostingMessage(postingFailureMessage(reason));
      setPostingProblems(problemRows(reason));
      // Whatever happened (a refusal or a lost response), show the batch's real state from the server.
      await checkReadiness();
    } finally {
      setPostingInFlight(false);
    }
  };

  const checkReadiness = async () => {
    if (!activeBatch) return;
    const { scope_id: scope, id: batch } = activeBatch;
    try {
      const result = await request<ValidationResult>(backendConfig, `/scopes/${encodeURIComponent(scope)}/imports/${encodeURIComponent(batch)}/validation`);
      if (shown.current.scope === scope && shown.current.batch === batch) setValidation(result);
    } catch (reason) {
      if (shown.current.scope === scope && shown.current.batch === batch) setReviewMessage(reason instanceof Error ? reason.message : "Readiness could not be checked.");
    }
  };

  const saveReview = async (extra: Record<string, boolean> = {}) => {
    if (!activeBatch || !selectedRecord || !reviewForm) return;
    let patch: Record<string, string | number | boolean | null>;
    try {
      patch = { ...buildReviewPatch(selectedRecord, reviewForm), ...extra };
      if (rememberWanted(patch, rememberCategory) && !("excluded" in extra)) patch.remember_category = true;
    } catch (reason) {
      return setReviewMessage(reason instanceof Error ? reason.message : "Check the entered values.");
    }
    if (!Object.keys(patch).length) return setReviewMessage("No changes to save.");
    const { scope_id: scope, id: batch } = activeBatch;
    setReviewBusy(true);
    setReviewMessage("");
    try {
      const saved = await request<StagedRecord>(backendConfig,
        `/scopes/${encodeURIComponent(scope)}/imports/records/${encodeURIComponent(selectedRecord.id)}/review`,
        { method: "PATCH", body: JSON.stringify(patch) });
      if (shown.current.scope !== scope || shown.current.batch !== batch) return;
      setSelectedRecord(saved);
      setReviewForm(reviewFormFrom(saved));
      setRememberCategory(rememberDefault(saved.category));
      setRecordPage((page) => applyRecordUpdate(page, saved, scope, batch));
      setReviewMessage(saved.eligible ? "Saved. This row is ready." : "Saved. See what still needs attention.");
      if ("category_id" in patch && !patch.remember_category && saved.category.overrides) {
        setReviewMessage(`Saved as an exception for this row only. Other rows still get ${saved.category.overrides.name}.`);
      }
      if (patch.remember_category) {
        setReviewMessage("Saved. Other rows from the same merchant now use this category unless you choose another (see Settings → Categories and rules).");
        void rulesLoader.current?.load();
        const rows = await request<RecordPage>(backendConfig, batchPanelPaths(activeBatch, recordPageNumber, reviewFilter, false).records);
        if (shown.current.scope === scope && shown.current.batch === batch) setRecordPage(rows);
      }
      void rulesLoader.current?.load(); // a rule's count of unposted rows may have changed
      if (validation) await checkReadiness();
    } catch (reason) {
      setReviewMessage(reason instanceof Error ? reason.message : "The row could not be saved.");
    } finally {
      setReviewBusy(false);
    }
  };

  const restartBackend = async () => {
    setError("");
    setBusy(true);
    try {
      const config = await invoke<BackendConfig>("restart_backend");
      setBackendConfig(config);
      if (!config.online) throw new Error(config.error ?? "The local service could not be restarted.");
      await refresh();
      setNotice("Local accounting service is ready.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The local service could not be restarted.");
    } finally {
      setBusy(false);
    }
  };

  // What an export of the current selection would hold; only the newest answer for the shown scope and range is kept.
  const exportKey = `${scopeId}|${exportRange.from}|${exportRange.to}`;
  useEffect(() => {
    if (!scopeId || !serviceOnline || rangeProblem(exportRange)) return;
    const ticket = ++exportPreviewRequest.current;
    const key = exportKey;
    request<ExportPreview>(backendConfig, exportPreviewPath(scopeId, exportRange))
      .then((data) => { if (ticket === exportPreviewRequest.current) setExportPreview({ key, data, error: "" }); })
      .catch((reason) => { if (ticket === exportPreviewRequest.current) setExportPreview({ key, data: null, error: reason instanceof Error ? reason.message : "Request failed." }); });
  }, [exportKey, serviceOnline, backendConfig, registerView.data?.total]);

  const exportCsv = async () => {
    setExportMessage("");
    if (!isTauri()) {
      setExportMessage("Saving an export file is available in the Windows desktop app.");
      return;
    }
    const scope = scopeId;
    const currency = exportCurrency(visibleExportPreview, exportChosenCurrency);
    if (!currency) return;
    setExportBusy(true);
    try {
      const path = await save({
        title: "Export the posted register as CSV",
        defaultPath: defaultFileName(selectedScope?.name ?? scope, currency, exportRange),
        filters: [{ name: "CSV (comma-separated values)", extensions: ["csv"] }],
      });
      if (typeof path !== "string") {
        if (scope === shown.current.scope) setExportMessage("Export cancelled; nothing was written.");
        return;
      }
      const result = await request<ExportResult>(backendConfig, exportPath(scope), { method: "POST", body: exportBody(path, exportRange, currency) });
      if (scope === shown.current.scope) setExportMessage(resultText(result));
    } catch (reason) {
      if (scope === shown.current.scope) setExportMessage(reason instanceof Error ? reason.message : "The export could not be written.");
    } finally {
      setExportBusy(false);
    }
  };

  const chooseFolder = async () => {
    setError("");
    if (!isTauri()) {
      setError("Folder selection is available in the Windows desktop app.");
      return;
    }
    try {
      const selected = await open({
        title: "Choose a folder containing statements",
        directory: true,
        multiple: false,
      });
      if (typeof selected === "string") await previewFolder(selected);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not open the folder picker.");
    }
  };

  const previewFolder = async (folder: string) => {
    if (!scopeId) return;
    const scope = scopeId;
    setImportPreview(null);
    setLargeFolderAcknowledged(false);
    setBusy(true);
    setNotice("");
    try {
      const preview = await request<ImportPreview>(backendConfig, `/scopes/${encodeURIComponent(scope)}/imports/preview`, {
        method: "POST",
        body: JSON.stringify({ selected_folder: folder }),
      });
      // Shown only if the user is still in the scope it was made for.
      if (shown.current.scope === scope && preview.scope_id === scope) setImportPreview(preview);
    } catch (reason) {
      if (shown.current.scope === scope) setError(reason instanceof Error ? reason.message : "The folder could not be checked.");
    } finally {
      setBusy(false);
    }
  };

  const cancelImport = () => {
    setImportPreview(null);
    setLargeFolderAcknowledged(false);
    setNotice("Import cancelled. Nothing was read or saved.");
  };

  const startImport = async () => {
    const preview = importPreview;
    if (!preview || !canStartImport(preview, scopeId, busy, largeFolderAcknowledged)) return;
    setBusy(true);
    setError("");
    setNotice("Scanning the confirmed folder and hashing supported documents…");
    try {
      const scopePath = `/scopes/${encodeURIComponent(preview.scope_id)}/imports`;
      const batch = await request<ImportBatch>(backendConfig, `${scopePath}/scan`, {
        method: "POST",
        body: JSON.stringify(scanRequestBody(preview)),
      });
      setImportPreview(null);
      setNotice(`Found ${batch.file_count} files. Parsing supported, non-duplicate documents…`);
      const processed = await request<ImportBatch>(backendConfig, `${scopePath}/${encodeURIComponent(batch.id)}/process`, { method: "POST" });
      setActiveBatch(processed);
      await loadBatchPanel(processed, 1, reviewFilter, backendConfig, true);
      setNotice(`Import finished: ${processed.record_count} staged extraction rows; ${processed.overlap_candidate_count ?? 0} possible overlaps flagged for review. Nothing is posted until you choose “Post to ledger”.`);
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The folder could not be imported.");
      setNotice("");
      setImportPreview(null);
    } finally {
      setBusy(false);
    }
  };

  const openBatch = async (id: string) => {
    const token = panelGuard.current.begin();
    try {
      const batch = await request<ImportBatch>(backendConfig, `/scopes/${encodeURIComponent(scopeId)}/imports/${encodeURIComponent(id)}`);
      if (!panelGuard.current.isCurrent(token) || shown.current.scope !== batch.scope_id) return;
      setActiveBatch(batch);
      setReviewFilter("all");
      setSelectedStagedIds(new Set());
      // Cleared until this batch's own readiness arrives, so the previous batch's never shows here.
      setValidation(null);
      await loadBatchPanel(batch, 1, "all", backendConfig, true);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Import details could not be loaded.");
    }
  };

  const changeReviewFilter = async (filter: string) => {
    setReviewFilter(filter);
    setSelectedStagedIds(new Set());
    if (!activeBatch) return;
    try {
      await loadBatchPanel(activeBatch, 1, filter, backendConfig);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Records could not be loaded.");
    }
  };

  const changeRecordPage = async (page: number) => {
    if (!activeBatch) return;
    setSelectedStagedIds(new Set());
    try {
      await loadBatchPanel(activeBatch, page, reviewFilter, backendConfig);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Records could not be loaded.");
    }
  };

  /** After an account or setting change: matches and currencies may have changed for the shown rows. */
  const refreshShownRows = async () => {
    if (!activeBatch) return;
    const batch = activeBatch;
    try {
      const rows = await request<RecordPage>(backendConfig, batchPanelPaths(batch, recordPageNumber, reviewFilter, false).records);
      if (shown.current.scope !== batch.scope_id || shown.current.batch !== batch.id) return;
      setRecordPage(rows);
      if (selectedRecord) await openRecord(selectedRecord.id);
      if (validation) await checkReadiness();
    } catch (reason) {
      setReviewMessage(reason instanceof Error ? reason.message : "The rows could not be refreshed.");
    }
  };

  /** Register the account printed on the selected row, or give that number to an existing account. */
  const saveRowAccount = async () => {
    if (!selectedRecord?.account_identifier) return;
    const number = selectedRecord.account_identifier;
    const scope = scopeId;
    let action: () => Promise<Account>;
    if (rowAccount.link_to) {
      action = () => request<Account>(backendConfig, `/scopes/${encodeURIComponent(scope)}/accounts/${encodeURIComponent(rowAccount.link_to)}`, { method: "PATCH", body: JSON.stringify({ account_number: number }) }, ACCOUNT_INVALID);
    } else {
      const invalid = validateAccountName(rowAccount.name) ?? validateAccountNumber(number);
      if (invalid) return setReviewMessage(invalid);
      const body = { name: rowAccount.name, account_type: rowAccount.account_type, currency: rowAccount.currency, account_number: number };
      action = () => request<Account>(backendConfig, `/scopes/${encodeURIComponent(scope)}/accounts`, { method: "POST", body: JSON.stringify(body) }, ACCOUNT_INVALID);
    }
    setReviewBusy(true);
    setReviewMessage("");
    try {
      const saved = await action();
      setAccounts((current) => applyAccountChange(current, saved));
      setRowAccount({ ...rowAccount, name: "", link_to: "" });
      await refreshShownRows();
      setReviewMessage(`Rows printed with this account number now belong to ${saved.name}.`);
    } catch (reason) {
      setReviewMessage(reason instanceof Error ? reason.message : "The account could not be saved.");
    } finally {
      setReviewBusy(false);
    }
  };

  const openRecord = async (id: string) => {
    if (!activeBatch) return;
    try {
      const record = await request<StagedRecord>(
        backendConfig,
        `/scopes/${encodeURIComponent(activeBatch.scope_id)}/imports/records/${encodeURIComponent(id)}`,
      );
      if (shown.current.scope !== activeBatch.scope_id || shown.current.batch !== activeBatch.id) return;
      setSelectedRecord(record);
      setRememberCategory(rememberDefault(record.category));
      setReviewForm(reviewFormFrom(record));
      setReviewMessage("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Evidence could not be loaded.");
    }
  };

  const retryFailedFiles = async () => {
    if (!activeBatch) return;
    setBusy(true);
    setError("");
    try {
      const processed = await request<ImportBatch>(
        backendConfig,
        `/scopes/${encodeURIComponent(activeBatch.scope_id)}/imports/${encodeURIComponent(activeBatch.id)}/process`,
        { method: "POST" },
      );
      setActiveBatch(processed);
      await loadBatchPanel(processed, 1, reviewFilter, backendConfig, true);
      setNotice("Eligible failed files were retried. Review the updated file statuses below.");
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The failed files could not be retried.");
    } finally {
      setBusy(false);
    }
  };

  /** Read the shown, unposted import again with the current importer (its rows are replaced). */
  const rereadImport = async () => {
    if (!activeBatch || !(await ask(rereadConfirmText()))) return;
    setBusy(true);
    setError("");
    try {
      const result = await request<{ batch: ImportBatch; files_reread: number; rows_before: number; rows_after: number }>(
        backendConfig, rereadPath(activeBatch), { method: "POST" });
      setActiveBatch(result.batch);
      if (await loadBatchPanel(result.batch, 1, reviewFilter, backendConfig, true)) setPostingMessage(rereadResultText(result));
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The import could not be read again.");
    } finally {
      setBusy(false);
    }
  };

  /** Exclude every row of the shown import that is not a transaction, in one step. */
  const excludeAllNonTransactions = async () => {
    if (!activeBatch) return;
    const batch = activeBatch;
    setBusy(true);
    try {
      const result = await request<{ excluded: number }>(backendConfig, excludeNonTransactionsPath(batch), { method: "POST" });
      if (await loadBatchPanel(batch, recordPageNumber, reviewFilter, backendConfig, true)) setPostingMessage(excludedResultText(result.excluded));
    } catch (reason) {
      setPostingMessage(`Nothing was excluded: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setBusy(false);
    }
  };

  const excludeAllDuplicateRows = async () => {
    if (!activeBatch || !activeBatch.overlap_candidate_count) return;
    const count = activeBatch.overlap_candidate_count;
    if (!(await ask(`Exclude ${count} exact duplicate ${count === 1 ? "row" : "rows"} from this import? The matching rows in earlier imports are unchanged. This import remains in history, and nothing is posted.`))) return;
    const batch = activeBatch;
    setBusy(true);
    try {
      const result = await request<{ excluded: number }>(backendConfig, excludeDuplicateRowsPath(batch), { method: "POST" });
      if (await loadBatchPanel(batch, recordPageNumber, reviewFilter, backendConfig, true)) setPostingMessage(duplicateRowsResultText(result.excluded));
      await refresh();
    } catch (reason) {
      setPostingMessage(`No duplicates were excluded: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setBusy(false);
    }
  };

  const bulkReviewSelection = async () => {
    if (!activeBatch || !selectedStagedIds.size) return;
    const selected = (recordPage?.items ?? []).filter((row) => selectedStagedIds.has(row.id));
    const include = selected.length > 0 && selected.every((row) => row.review.status === "excluded");
    const ids = [...selectedStagedIds];
    if (!(await ask(`${include ? "Include" : "Exclude"} ${ids.length} selected staged ${ids.length === 1 ? "row" : "rows"}? This only changes whether those rows are posted; their extracted values remain in history.`))) return;
    const batch = activeBatch;
    setBusy(true);
    try {
      const result = await request<{ changed: number; excluded: boolean }>(
        backendConfig,
        `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}/records/bulk-review`,
        { method: "PATCH", body: JSON.stringify({ record_ids: ids, excluded: !include }) },
      );
      setSelectedStagedIds(new Set());
      if (await loadBatchPanel(batch, recordPageNumber, reviewFilter, backendConfig, true)) {
        setPostingMessage(`${include ? "Included" : "Excluded"} ${result.changed} selected ${result.changed === 1 ? "row" : "rows"}.`);
      }
    } catch (reason) {
      setPostingMessage(`No selected rows were changed: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setBusy(false);
    }
  };

  const assignFileAccount = async (file: ImportFile) => {
    if (!activeBatch) return;
    const accountId = fileAccountSelections[file.id];
    const account = visibleAccounts.find((item) => item.id === accountId && item.is_active);
    if (!account) return setFileAccountMessage("Choose an active account first.");
    if (!(await ask(`Assign ${account.name} to all ${file.record_count} rows from ${file.relative_path}? Existing account choices for those rows will be replaced. Excluded rows stay excluded. Nothing will be posted.`))) return;
    const batch = activeBatch;
    setFileAccountBusy(file.id);
    setFileAccountMessage("");
    try {
      const result = await request<{ assigned: number }>(backendConfig,
        `/scopes/${encodeURIComponent(batch.scope_id)}/imports/${encodeURIComponent(batch.id)}/files/${encodeURIComponent(file.id)}/account`,
        { method: "PATCH", body: JSON.stringify({ account_id: account.id }) });
      if (shown.current.scope !== batch.scope_id || shown.current.batch !== batch.id) return;
      await loadBatchPanel(batch, recordPageNumber, reviewFilter, backendConfig, true);
      setFileAccountMessage(`Assigned ${account.name} to ${result.assigned} rows from ${file.relative_path}.`);
    } catch (reason) {
      setFileAccountMessage(`No rows were changed: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setFileAccountBusy("");
    }
  };

  const changeScope = (nextScope: string) => {
    // Nothing from the previous scope stays on screen; the history loader reloads for the new scope.
    panelGuard.current.invalidate();
    setImportPreview(null);
    setLargeFolderAcknowledged(false);
    setScopeId(nextScope);
    setActiveBatch(null);
    setDocuments([]);
    setRecordPage(null);
    setOverlaps([]);
    setSelectedRecord(null);
    setSelectedStagedIds(new Set());
    setNotice("");
    setError("");
    setEditing(null);
    setAccountMessage("");
    setEditingCategory(null);
    setCategoryMessage("");
    setEditingTax(null);
    setTaxMessage("");
    setRememberCategory(true);
    setReviewForm(null);
    setReviewMessage("");
    setValidation(null);
    setPostingMessage("");
    setPostingProblems([]);
  };

  shown.current = { scope: scopeId, batch: activeBatch?.scope_id === scopeId ? activeBatch.id : "" };
  const selectedScope = scopes.find((scope) => scope.id === scopeId);
  // Render-time guard: a list is only shown for the scope it was loaded for.
  const visibleHistory = history.scopeId === scopeId ? history.items : [];
  const historyLoading = history.scopeId !== scopeId || history.loading;
  const visibleAccounts = accounts.scopeId === scopeId ? accounts.items : [];
  const accountsLoading = accounts.scopeId !== scopeId || accounts.loading;
  const visibleCategories = categories.scopeId === scopeId ? categories.items : [];
  const categoriesLoading = categories.scopeId !== scopeId || categories.loading;
  const visibleRules = vendorRules.scopeId === scopeId ? vendorRules.items : [];
  const activeCategoryOptions = visibleCategories.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name}</option>);
  const visibleTaxCategories = taxCategories.scopeId === scopeId ? taxCategories.items : [];
  const taxLoading = taxCategories.scopeId !== scopeId || taxCategories.loading;
  // Render-time guard: register rows are only shown for the scope they were loaded for.
  const visibleTodo = todoView.scopeId === scopeId ? todoView : null;
  const visibleTodoItems = visibleTodo?.data ? todoItems(visibleTodo.data) : [];
  const startSteps = visibleTodo?.data ? gettingStartedSteps(visibleTodo.data) : [];
  const visibleRegister: RegisterView = registerView.scopeId === scopeId ? registerView : { scopeId, page: 1, data: null, loading: true, error: "", filter: NO_FILTER };
  const registerMessage = serviceOnline ? registerStatus(visibleRegister) : "Connect to the local service to see transactions.";
  const registerPages = pageCount(visibleRegister.data?.total ?? 0, visibleRegister.data?.page_size ?? visibleRegister.filter.pageSize);
  const registerPageIds = visibleRegister.data?.items.map((item) => item.id) ?? [];
  const registerPageSelection = pageSelection(ledgerSelection, registerPageIds);
  const activeCategories = visibleCategories.filter((item) => item.is_active);
  const registerFilterProblem = filterProblem(registerDraft);
  const registerTotals = visibleRegister.data?.totals ?? [];
  const selectedTotals = selectionTotals(ledgerSelection, knownAmounts.current);

  // Filters apply as you type (after a short pause), like a spreadsheet filter; sorting and page size at once.
  useEffect(() => {
    if (!scopeId || registerView.scopeId !== scopeId || filterProblem(registerDraft)) return;
    const applied = registerView.filter;
    if (JSON.stringify(registerDraft) === JSON.stringify(applied)) return;
    const rowsChange = (filter: RegisterFilter) => JSON.stringify({ ...filter, sort: "", dir: "", pageSize: 0 });
    const filtersChanged = rowsChange(registerDraft) !== rowsChange(applied);
    const timer = window.setTimeout(() => {
      if (filtersChanged) setLedgerSelection(new Set());
      void registerLoader.current?.setFilter(registerDraft);
    }, filtersChanged ? 350 : 0);
    return () => window.clearTimeout(timer);
  }, [registerDraft, scopeId, registerView]);

  const selectAllMatching = async () => {
    setLedgerBusy(true);
    setLedgerMessage("");
    try {
      const result = await request<{ total: number; items: MatchItem[] }>(backendConfig, matchingIdsPath(scopeId, visibleRegister.filter));
      for (const item of result.items) {
        savedCategories.current.set(item.id, item.category_id ?? "");
        knownAmounts.current.set(item.id, item);
      }
      setLedgerSelection(new Set(result.items.map((item) => item.id)));
      if (result.total > result.items.length) setLedgerMessage(`Only the first ${result.items.length} of ${result.total} matches were selected. Narrow the search to change the rest.`);
    } catch (reason) {
      setLedgerMessage(`The matching transactions could not be selected: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setLedgerBusy(false);
    }
  };

  /** Run ``next`` (e.g. switching scope) only after the user agrees to drop unsaved category changes. */
  const leaveUnsaved = async (next: () => void) => {
    if (pendingCategories.size && !(await ask(`Discard ${unsavedText(pendingCategories.size)} in the transaction register? They have not been saved.`))) return;
    next();
  };

  /** Stage ``categoryId`` ("" = uncategorized) on transactions. Nothing is written until Save. */
  const stageLedgerCategory = (ids: string[], categoryId: string) => {
    setPendingCategories((current) => stageCategory(current, ids, categoryId, savedCategories.current));
    setLedgerMessage("");
  };

  /** Stage the category rules' suggestions for uncategorized posted transactions; nothing is written until Save. */
  const applyRulesToUncategorized = async () => {
    setLedgerBusy(true);
    setLedgerMessage("");
    try {
      const result = await request<{ total: number; items: MatchItem[] }>(backendConfig, ruleMatchesPath(scopeId));
      for (const item of result.items) {
        savedCategories.current.set(item.id, "");
        knownAmounts.current.set(item.id, item);
      }
      const keptOwn = result.items.filter((item) => pendingCategories.has(item.id)).length;
      setPendingCategories((current) => stageMatches(current, result.items, savedCategories.current));
      setLedgerMessage(ruleMatchesText(result.total, keptOwn));
      if (result.total) editDraft({ category: "none" });
    } catch (reason) {
      setLedgerMessage(`The category rules could not be checked: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setLedgerBusy(false);
    }
  };

  /** Save one change to one posted transaction right away (an edit, its flag, its B/P use), then show the register again. */
  const patchTransaction = async (id: string, body: EditBody | { flagged?: boolean; flag_note?: string | null; use_type?: string }, done: string) => {
    seeTip("tools");
    setLedgerBusy(true);
    setLedgerMessage("");
    try {
      await request(backendConfig, editPath(scopeId, id), { method: "PATCH", body: JSON.stringify(body) });
      setLedgerMessage(done);
      if (editingTx?.id === id && !("flagged" in body) && !("use_type" in body)) setEditingTx(null);
      void registerLoader.current?.reload();
      if ("amount_minor" in body || "direction" in body || "transaction_date" in body) {
        void summaryLoader.current?.reload();
        void periodLoader.current?.reload(); setChartsKey((key) => key + 1);
      }
    } catch (reason) {
      setLedgerMessage(`Nothing was changed: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setLedgerBusy(false);
    }
  };

  /** Run the duplicate check; the suggested extra copies start ticked. Nothing changes until Remove ticked. */
  const findDuplicates = async (keepMessage = false) => {
    const scope = scopeId;
    setLedgerBusy(true);
    if (!keepMessage) setLedgerMessage("");
    try {
      const result = await request<DuplicateResult>(backendConfig, duplicatesPath(scope));
      setDuplicates({ scopeId: scope, groups: result.groups });
      setDuplicateTicks(initialTicks(result.groups));
    } catch (reason) {
      setLedgerMessage(`The duplicate check could not run: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setLedgerBusy(false);
    }
  };

  /** Remove (or restore) transactions, then refresh the register, the summaries and, when open, the duplicate check. */
  const changeRemoved = async (ids: string[], restore: boolean, done: string) => {
    setLedgerBusy(true);
    setLedgerMessage("");
    try {
      await request(backendConfig, removePath(scopeId, restore), { method: "POST", body: JSON.stringify({ transaction_ids: ids }) });
      setLedgerMessage(done);
      setLedgerSelection(new Set());
      void registerLoader.current?.reload();
      void summaryLoader.current?.reload();
      void periodLoader.current?.reload(); setChartsKey((key) => key + 1);
    } catch (reason) {
      setLedgerMessage(`Nothing was changed: ${reason instanceof Error ? reason.message : "request failed"}`);
      return;
    } finally {
      setLedgerBusy(false);
    }
    if (duplicates) await findDuplicates(true);
  };

  const removeTicked = async () => {
    const groups = duplicates?.groups ?? [];
    const problem = removeProblem(groups, duplicateTicks);
    if (problem) {
      setLedgerMessage(problem);
      return;
    }
    if (!(await ask(removeConfirmText(duplicateTicks.size)))) return;
    await changeRemoved([...duplicateTicks], false, removedResultText(duplicateTicks.size));
  };

  /** Mark groups as not duplicates so they are not suggested again. */
  const dismissGroups = async (groups: DuplicateGroup[]) => {
    setLedgerBusy(true);
    setLedgerMessage("");
    try {
      for (const group of groups) {
        await request(backendConfig, dismissPath(scopeId), { method: "POST", body: JSON.stringify({ transaction_ids: group.items.map((item) => item.id) }) });
      }
      setLedgerMessage(`${groups.length} group${groups.length === 1 ? "" : "s"} marked as not duplicates.`);
    } catch (reason) {
      setLedgerMessage(`Not every group could be marked: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setLedgerBusy(false);
    }
    await findDuplicates(true);
  };

  const loadTodo = useCallback(async (scope: string) => {
    if (!scope || !configRef.current.online) return;
    try {
      const data = await request<Todo>(configRef.current, todoPath(scope));
      setTodoView({ scopeId: scope, data, error: "" });
    } catch (reason) {
      setTodoView({ scopeId: scope, data: null, error: reason instanceof Error ? reason.message : "The To do list could not be loaded." });
    }
  }, []);
  useEffect(() => { void loadTodo(scopeId); }, [loadTodo, scopeId, serviceOnline, registerView.data, transferView.data, history.items, vendorRules.items, accounts.items]);

  useEffect(() => {
    if (appView.view === "settings" && appView.tab === "categories") {
      void loadAi(scopeId);
      void loadAiModels();
    }
  }, [appView, loadAi, loadAiModels, scopeId, serviceOnline]);
  // While a check runs, ask for its progress every few seconds.
  const aiRunning = isRunning(aiState?.scope_id === scopeId ? aiState.run : null);
  useEffect(() => {
    if (!aiRunning) return;
    const timer = window.setInterval(() => void loadAi(scopeId), 3000);
    return () => window.clearInterval(timer);
  }, [aiRunning, loadAi, scopeId]);

  useEffect(() => {
    if (appView.view === "settings" && appView.tab === "categories") void loadRuleCheck(scopeId);
  }, [appView, loadRuleCheck, scopeId, serviceOnline, vendorRules.items, merchantList.data, categories.items]);

  /** Go to a place in the app, scrolling even when the address already points there. */
  const goTo = (href: string) => {
    if (window.location.hash === href) setAppView(viewFromHash(href));
    else window.location.hash = href;
  };

  const followTodo = async (item: TodoItem) => {
    const action = item.action;
    if (action.kind === "go") return goTo(action.href);
    if (action.kind === "register") {
      setRegisterDraft({ ...NO_FILTER, sort: registerDraft.sort, dir: registerDraft.dir, pageSize: registerDraft.pageSize, ...action.filter });
    } else if (action.kind === "duplicates") {
      seeTip("duplicates");
      await findDuplicates();
    } else {
      seeTip("applyRules");
      await applyRulesToUncategorized();
    }
    goTo("#transaction-register");
  };

  const saveEdit = async (item: RegisterPage["items"][number]) => {
    if (!editingTx) return;
    const result = editBody(item, editingTx.draft);
    if ("problem" in result) {
      setLedgerMessage(result.problem);
      return;
    }
    await patchTransaction(item.id, result.body, "Transaction saved. Its values as posted are kept.");
  };

  const saveLedgerChanges = async () => {
    if (!pendingCategories.size) return;
    const scope = scopeId;
    if (!(await ask(saveConfirmText(pendingCategories.size, ledgerRemember, ledgerApplyAll)))) return;
    setLedgerBusy(true);
    setLedgerMessage("");
    try {
      const result = await request<CategoryChangeResult>(backendConfig, categoryChangePath(scope),
        { method: "POST", body: JSON.stringify(saveBody(pendingCategories, ledgerRemember, ledgerApplyAll)) });
      setLedgerMessage(saveResultText(result));
      setPendingCategories(new Map());
      setLedgerApplyAll(false);
      setLedgerSelection(new Set());
      void registerLoader.current?.reload();
      void summaryLoader.current?.reload();
      void periodLoader.current?.reload(); setChartsKey((key) => key + 1);
      if (result.rules_saved) void rulesLoader.current?.load();
    } catch (reason) {
      // Nothing was saved (a save is all or nothing); the unsaved changes stay so they can be fixed and saved again.
      setLedgerMessage(`Nothing was saved: ${reason instanceof Error ? reason.message : "request failed"}`);
    } finally {
      setLedgerBusy(false);
    }
  };
  const visibleSummary = summaryView.scopeId === scopeId ? summaryView : { scopeId, range: { from: "", to: "" }, data: null, loading: true, error: "" };
  const summaryRangeProblem = rangeProblem(summaryRange);
  const exportRangeProblem = rangeProblem(exportRange);
  const visiblePeriod: SummaryView<PeriodSummary, PeriodRange> = periodView.scopeId === scopeId ? periodView : { scopeId, range: { from: "", to: "", period: "month" }, data: null, loading: true, error: "" };
  const periodRangeProblem = rangeProblem(periodRange);
  const periodMessage = serviceOnline ? summaryStatus(visiblePeriod) : "Connect to the local service to see the period summary.";
  const visibleExportPreview = exportPreview.key === exportKey ? exportPreview.data : null;

  const visibleTransfers = transferView.scopeId === scopeId ? transferView : { scopeId, data: null, loading: true, error: "" };
  const transferStatusText = serviceOnline ? transfersStatus(visibleTransfers) : "Connect to the local service to see transfers.";
  const summaryMessage = serviceOnline ? summaryStatus(visibleSummary) : "Connect to the local service to see the summary.";
  const appVersion = `v${packageJson.version}`;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-mark" aria-hidden="true"><span>A</span></div>
        <div className="brand-copy">
          <span className="eyebrow">ACCOUNTING</span>
          <div className="brand-title-row">
            <strong>Intelligence</strong>
            <span className="version-pill">{appVersion}</span>
          </div>
        </div>
        <div className="sidebar-rule" />
        <div className="nav-label">WORKSPACE</div>
        <a className={`nav-item ${appView.view === "workspace" ? "active" : ""}`} href="#todo"><span className="nav-icon">✓</span> To do{!!visibleTodoItems.length && <span className="nav-count">{visibleTodoItems.length}</span>}</a>
        <a className="nav-item" href="#imports"><span className="nav-icon">↥</span> Statement imports</a>
        <a className="nav-item" href="#transaction-register"><span className="nav-icon">≡</span> Transaction register</a>
        <a className="nav-item" href="#transfers"><span className="nav-icon">⇄</span> Transfers</a>
        <a className="nav-item" href="#charts"><span className="nav-icon">◔</span> Charts &amp; trends</a>
        <a className="nav-item" href="#category-summary"><span className="nav-icon">Σ</span> Category summary</a>
        <a className="nav-item" href="#period-summary"><span className="nav-icon">▦</span> Period summary</a>
        <div className="nav-label">SETTINGS</div>
        {SETTINGS_TABS.map((tab) => <a key={tab.id} className={`nav-item ${appView.view === "settings" && appView.tab === tab.id ? "active" : ""}`} href={settingsHash(tab.id)}><span className="nav-icon">⚙</span> {tab.label}</a>)}
        <div className="sidebar-bottom">
          <span className={`service-dot ${serviceOnline ? "online" : ""}`} />
          <span>{serviceOnline ? "Local service connected" : "Local service offline"}</span>
          <button className="icon-button" onClick={() => void refresh()} aria-label="Refresh service status">↻</button>
        </div>
      </aside>

      <main className="main-content">
        <header className="topbar">
          <div><span className="eyebrow">DOCUMENT CENTER</span><span className="breadcrumb"> / {appView.view === "settings" ? "Settings" : "Workspace"}</span></div>
          <div className="local-badge"><span className="lock-icon">▣</span> Stored locally</div>
        </header>

        <section className="page-heading">
          <div>
            {appView.view === "settings" ? <>
              <span className="section-kicker">SETTINGS · {selectedScope?.name?.toUpperCase() ?? "SCOPE"}</span>
              <h1>Settings</h1>
              <p>Accounts, categories, vendor rules, tax categories and preferences. Everything except Preferences belongs to the selected accounting scope.</p>
            </> : <>
              <span className="section-kicker">WORKSPACE</span>
              <h1>Your books</h1>
              <p>Start with To do: it lists what is waiting. Import statements, review and post them, then check the register and reports. Click ? next to a button to see what it does.</p>
            </>}
          </div>
          <div className="scope-control">
            <label htmlFor="scope">ACCOUNTING SCOPE</label>
            <select id="scope" value={scopeId} onChange={(event) => void leaveUnsaved(() => changeScope(event.target.value))} disabled={!scopes.length || busy}>
              {scopes.map((scope) => <option key={scope.id} value={scope.id}>{scope.name}</option>)}
            </select>
          </div>
        </section>

        {!serviceOnline && (
          <section className="service-callout">
            <div className="callout-icon">i</div>
            <div className="callout-copy"><strong>Local accounting service unavailable</strong><p>{backendConfig.error ?? "The bundled service has not reported ready."}</p></div>
            {isTauri() && <button className="subtle-button" onClick={() => void restartBackend()} disabled={busy}>Restart service</button>}
          </section>
        )}

        {appView.view === "settings" && <>
          <nav className="settings-tabs" aria-label="Settings">
            {SETTINGS_TABS.map((tab) => <a key={tab.id} className={appView.tab === tab.id ? "active" : ""} aria-current={appView.tab === tab.id ? "page" : undefined} href={settingsHash(tab.id)}>{tab.label}</a>)}
          </nav>
          {appView.tab === "accounts" && <>
          <section className="accounts-section">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · FINANCIAL ACCOUNTS</span><h2>Accounts</h2></div>
            </div>
            <p className="accounts-intro">Register the chequing, savings, credit-card and cash accounts this scope uses. Transactions will be posted to a registered, active account.</p>
            <div className="account-form">
              <label>Name<input value={newAccount.name} maxLength={80} placeholder="e.g. Main chequing" onChange={(event) => setNewAccount({ ...newAccount, name: event.target.value })} disabled={!serviceOnline || accountBusy} /></label>
              <label>Type<select value={newAccount.account_type} onChange={(event) => setNewAccount({ ...newAccount, account_type: event.target.value as AccountType })} disabled={!serviceOnline || accountBusy}>{ACCOUNT_TYPES.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}</select></label>
              <label>Currency<select value={newAccount.currency} onChange={(event) => setNewAccount({ ...newAccount, currency: event.target.value })} disabled={!serviceOnline || accountBusy}>{CURRENCIES.map((code) => <option key={code} value={code}>{code}</option>)}</select></label>
              <label>Account number on statements (optional)<input value={newAccount.account_number} maxLength={40} placeholder="e.g. 5446 12XX XXXX 0897" onChange={(event) => setNewAccount({ ...newAccount, account_number: event.target.value })} disabled={!serviceOnline || accountBusy} /></label>
              <button className="primary-button" onClick={() => void registerAccount()} disabled={!serviceOnline || accountBusy || !selectedScope}>Register account</button>
            </div>
            {accountMessage && <div className="notice account-notice">{accountMessage}</div>}
            <div className="account-list">
              {visibleAccounts.length === 0 ? (
                <div className="detail-empty">{accountsLoading && serviceOnline ? "Loading accounts…" : "No accounts registered in this scope yet."}</div>
              ) : visibleAccounts.map((account) => (
                <div className={`account-row ${account.is_active ? "" : "inactive"}`} key={account.id}>
                  {editing?.id === account.id ? (
                    <>
                      <input value={editing.name} maxLength={80} aria-label="Account name" onChange={(event) => setEditing({ ...editing, name: event.target.value })} />
                      <select value={editing.account_type} aria-label="Account type" onChange={(event) => setEditing({ ...editing, account_type: event.target.value as AccountType })}>{ACCOUNT_TYPES.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}</select>
                      <input value={editing.account_number} maxLength={40} aria-label="Account number on statements" placeholder="Account number (optional)" onChange={(event) => setEditing({ ...editing, account_number: event.target.value })} />
                      <button className="subtle-button" onClick={() => void saveAccountEdit()} disabled={accountBusy}>Save</button>
                      <button className="subtle-button" onClick={() => setEditing(null)} disabled={accountBusy}>Cancel</button>
                    </>
                  ) : (
                    <>
                      <span className="account-name"><strong>{account.name}</strong><small>{account.account_type_label} · {account.currency}{account.account_number ? ` · No. ${account.account_number}` : ""}</small></span>
                      <span className={`status-pill ${account.is_active ? "status-completed" : "status-rejected"}`}>{account.is_active ? "Active" : "Inactive"}</span>
                      {account.is_active && <button className="subtle-button" onClick={() => setEditing({ id: account.id, name: account.name, account_type: account.account_type, account_number: account.account_number ?? "" })} disabled={accountBusy}>Edit</button>}
                      {account.is_active && <button className="subtle-button" onClick={() => void deactivateAccount(account)} disabled={accountBusy}>Deactivate</button>}
                      <button className="subtle-button" onClick={() => void deleteAccount(account)} disabled={accountBusy}>Delete</button>
                    </>
                  )}
                </div>
              ))}
            </div>
          </section>
          </>}
          {appView.tab === "categories" && <>
          <section className="accounts-section categories-section">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · EXPENSE CATEGORIES</span><h2>Categories <HelpTip id="rules" /></h2></div>
            </div>
            <p className="accounts-intro">Choose a category while reviewing a row. "Remember for this merchant" (on by default) saves a vendor rule, so other rows from the same merchant get the same category, whatever the store number or town. Your own choice on a row always wins. Tax treatment is not set by categories.</p>
            <div className="account-form">
              <label>Name<input value={newCategoryName} maxLength={80} placeholder="e.g. Office supplies" onChange={(event) => setNewCategoryName(event.target.value)} disabled={!serviceOnline || categoryBusy} /></label>
              <button className="primary-button" onClick={() => void addCategory()} disabled={!serviceOnline || categoryBusy || !selectedScope}>Add category</button>
              <button className="subtle-button" onClick={() => void addStarterCategories()} disabled={!serviceOnline || categoryBusy || !selectedScope}>Add starter categories</button>
            </div>
            {categoryNotice.text && categoryNotice.area === "categories" && <div className="notice account-notice">{categoryNotice.text}</div>}
            <div className="account-list">
              {visibleCategories.length === 0 ? (
                <div className="detail-empty">{categoriesLoading && serviceOnline ? "Loading categories…" : "No categories in this scope yet."}</div>
              ) : visibleCategories.map((item) => (
                <div className={`account-row ${item.is_active ? "" : "inactive"}`} key={item.id}>
                  {editingCategory?.id === item.id ? (
                    <>
                      <input value={editingCategory.name} maxLength={80} aria-label="Category name" onChange={(event) => setEditingCategory({ ...editingCategory, name: event.target.value })} />
                      <button className="subtle-button" onClick={() => void saveCategoryName()} disabled={categoryBusy}>Save</button>
                      <button className="subtle-button" onClick={() => setEditingCategory(null)} disabled={categoryBusy}>Cancel</button>
                    </>
                  ) : (
                    <>
                      <span className="account-name"><strong>{item.name}</strong></span>
                      <span className={`status-pill ${item.is_active ? "status-completed" : "status-rejected"}`}>{item.is_active ? "Active" : "Inactive"}</span>
                      {item.is_active && <button className="subtle-button" onClick={() => setEditingCategory({ id: item.id, name: item.name })} disabled={categoryBusy}>Rename</button>}
                      {item.is_active && <button className="subtle-button" onClick={() => void retireCategory(item)} disabled={categoryBusy}>Deactivate</button>}
                    </>
                  )}
                </div>
              ))}
            </div>
            <div className="file-list-title">VENDOR RULES <span>{visibleRules.filter((rule) => rule.is_active).length}</span></div>
            <p className="accounts-intro">A rule gives its category to every description whose merchant name starts with its words, whatever the bank's card code, store number or town. Rules come before the merchant list; your own choice on a row always wins.</p>
            {ruleCheck.scopeId === scopeId && ruleCheck.findings && (
              <div className={`rule-check ${ruleCheck.findings.length ? "" : "tidy"}`} role="region" aria-label="Rule check">
                <div className="rule-check-head">
                  <strong>{findingsSummary(ruleCheck.findings)}</strong>
                  <HelpTip id="ruleCheck" />
                  <button className="subtle-button" onClick={() => void loadRuleCheck(scopeId)} disabled={!serviceOnline || categoryBusy}>Check again</button>
                </div>
                {ruleCheck.findings.map((finding) => (
                  <label className="rule-finding" key={finding.id}>
                    <input type="checkbox" checked={ruleTicks.has(finding.id)} disabled={categoryBusy}
                      onChange={(e) => setRuleTicks((current) => { const next = new Set(current); if (e.target.checked) next.add(finding.id); else next.delete(finding.id); return next; })} />
                    <span className="rule-finding-text"><strong>{finding.title}</strong><small>{finding.detail}</small></span>
                    <span className="rule-before">{finding.before.map((line) => <span key={line}>{line}</span>)}</span>
                    <span className="rule-arrow" aria-hidden="true">→</span>
                    <span className="rule-after">{finding.after.length ? finding.after.map((line) => <span key={line}>{line}</span>) : <em>rule stopped</em>}</span>
                  </label>
                ))}
                {!!ruleCheck.findings.length && (
                  <div className="duplicates-actions">
                    <button className="primary-button" onClick={() => void applyRuleFixes()} disabled={!serviceOnline || categoryBusy || !ruleTicks.size}>Apply {ruleTicks.size} ticked</button>
                    <button className="subtle-button" onClick={() => setRuleTicks(new Set())} disabled={categoryBusy || !ruleTicks.size}>Untick all</button>
                  </div>
                )}
              </div>
            )}
            {ruleCheck.scopeId === scopeId && ruleCheck.error && <div className="detail-empty register-error">{ruleCheck.error}</div>}
            <div className="ai-check" role="region" aria-label="AI check">
              <div className="rule-check-head">
                <strong>AI check · local</strong>
                <HelpTip id="aiCheck" />
                {aiModels?.available && (
                  <select aria-label="Local AI model" value={aiModel} onChange={(e) => setAiModel(e.target.value)} disabled={categoryBusy || aiRunning}>
                    {aiModels.models.map((name) => <option key={name} value={name}>{name}{name === aiModels.default ? " (recommended)" : ""}</option>)}
                  </select>
                )}
                <button className="primary-button" onClick={() => void runAiCheck()} disabled={!serviceOnline || categoryBusy || aiRunning || !aiModels?.available || !aiModel}>
                  {aiRunning ? <><span className="spinner" /> Checking…</> : "Run AI check"}</button>
              </div>
              {aiModels && !aiModels.available && <div className="detail-empty">The local AI (Ollama) is not running on this computer. Start Ollama, then <button className="link-button" onClick={() => void loadAiModels()}>check again</button>.</div>}
              {aiState?.scope_id === scopeId && aiState.run && (
                <div className={`ai-progress ${aiState.run.status}`}>
                  <span>{progressText(aiState.run)}</span>
                  {aiRunning && !!aiState.run.total_steps && <progress max={aiState.run.total_steps} value={aiState.run.done_steps} />}
                </div>
              )}
              {aiState?.scope_id === scopeId && aiState.suggestions.map((item) => (
                <div className="rule-finding" key={item.id}>
                  <input type="checkbox" aria-label={`Accept: ${item.after.join(", ")}`} checked={aiTicks.has(item.id)} disabled={categoryBusy}
                    onChange={(e) => setAiTicks((current) => { const next = new Set(current); if (e.target.checked) next.add(item.id); else next.delete(item.id); return next; })} />
                  <span className="rule-finding-text"><strong>{item.title}</strong><small>{item.detail}</small>
                    <button className="link-button" onClick={() => void decideAi([item.id], false)} disabled={categoryBusy}>Not this</button></span>
                  <span className={`rule-before ${item.kind === "ai_new_rule" ? "today" : ""}`}>{item.kind === "ai_new_rule" && <em>Today</em>}{item.before.map((line) => <span key={line}>{line}</span>)}</span>
                  <span className="rule-arrow" aria-hidden="true">→</span>
                  <span className="rule-after">{item.after.map((line) => <span key={line}>{line}</span>)}</span>
                </div>
              ))}
              {aiState?.scope_id === scopeId && !!aiState.suggestions.length && (
                <div className="duplicates-actions">
                  <button className="primary-button" onClick={() => void decideAi([...aiTicks], true)} disabled={categoryBusy || !aiTicks.size}>Apply {aiTicks.size} ticked</button>
                  <button className="subtle-button" onClick={() => void decideAi(aiState.suggestions.filter((item) => !aiTicks.has(item.id)).map((item) => item.id), false)}
                    disabled={categoryBusy || aiTicks.size === aiState.suggestions.length}>Reject the unticked</button>
                </div>
              )}
              {aiState?.scope_id === scopeId && !!aiState.learned.length && (
                <div className="ai-learned">
                  <span className="eyebrow">LEARNED FROM YOUR APPROVALS</span>
                  <ul>{aiState.learned.map((item) => <li key={`${item.kind}:${item.pattern}`} className={item.promoted ? "promoted" : ""}>{item.promoted ? "✓ " : ""}{learnedText(item)}</li>)}</ul>
                </div>
              )}
            </div>
            <div className="account-form">
              <label>Merchant name<input value={newRule.text} maxLength={200} placeholder="e.g. Tabriz Catering" onChange={(event) => setNewRule({ ...newRule, text: event.target.value })} onKeyDown={(event) => { if (event.key === "Enter") void addRule(); }} disabled={!serviceOnline || categoryBusy} /></label>
              <label>Category<select aria-label="Category for the new rule" value={newRule.categoryId} onChange={(event) => setNewRule({ ...newRule, categoryId: event.target.value })} disabled={!serviceOnline || categoryBusy}>
                <option value="">Choose…</option>
                {activeCategoryOptions}
              </select></label>
              <button className="primary-button" onClick={() => void addRule()} disabled={!serviceOnline || categoryBusy || !selectedScope}>Add rule</button>
            </div>
            {categoryNotice.text && categoryNotice.area === "rules" && <div className="notice account-notice">{categoryNotice.text}</div>}
            <div className="account-list">
              {visibleRules.filter((rule) => rule.is_active).length === 0 ? <div className="detail-empty">No vendor rules yet.</div> : visibleRules.filter((rule) => rule.is_active).map((rule) => (
                <div className={`account-row ${rule.prefix_only ? "rule-warning" : rule.covered_by ? "inactive" : ""}`} key={rule.id}>
                  {editingRule?.id === rule.id ? (
                    <input value={editingRule.text} maxLength={200} aria-label={`Merchant name for rule ${rule.match_text}`} autoFocus
                      onChange={(event) => setEditingRule({ ...editingRule, text: event.target.value })}
                      onKeyDown={(event) => { if (event.key === "Enter") void saveRuleText(rule); if (event.key === "Escape") setEditingRule(null); }} />
                  ) : (
                    <span className="account-name"><strong>{rule.prefix_only ? "⚠ " : ""}“{rule.match_text}”</strong><small>{ruleSummary(rule)}</small></span>
                  )}
                  <select aria-label={`Category for rule ${rule.match_text}`} value={rule.category_id} onChange={(event) => void changeRuleCategory(rule, event.target.value)} disabled={categoryBusy}>
                    {!visibleCategories.some((item) => item.id === rule.category_id && item.is_active) && <option value={rule.category_id}>{rule.category_name} (inactive)</option>}
                    {visibleCategories.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                  </select>
                  {editingRule?.id === rule.id ? <>
                    <button className="subtle-button" onClick={() => void saveRuleText(rule)} disabled={categoryBusy}>Save</button>
                    <button className="subtle-button" onClick={() => setEditingRule(null)} disabled={categoryBusy}>Cancel</button>
                  </> : <button className="subtle-button" onClick={() => setEditingRule({ id: rule.id, text: rule.match_text })} disabled={categoryBusy}>Edit name</button>}
                  <button className="subtle-button" onClick={() => void retireRule(rule)} disabled={categoryBusy}>Stop applying</button>
                </div>
              ))}
            </div>
            <div className="file-list-title">MERCHANT LIST <span>{merchantList.scopeId === scopeId && merchantList.data ? merchantList.data.entry_count : "…"}</span></div>
            <p className="accounts-intro">A built-in list of well-known Canadian merchants (gas stations, grocers, restaurants, phone companies…) mapped to the starter categories. You can give any of them another category and add merchants of your own. When the list is on, money-out rows from these merchants get that category, after your own choices and vendor rules. Stores that sell everything (Costco, Walmart, Amazon, Canadian Tire), transfers, card payments and income are not on it. It never sets tax treatment.</p>
            {merchantList.scopeId === scopeId && merchantList.error && <div className="notice error">{merchantList.error}</div>}
            {merchantList.scopeId === scopeId && merchantList.data && (() => {
              const data = merchantList.data;
              const shownEntries = filterEntries(data.entries, merchantQuery);
              return <>
                <label className="remember-category">
                  <input type="checkbox" checked={data.enabled} disabled={!serviceOnline || categoryBusy} onChange={(event) => void toggleMerchantList(event.target.checked)} />
                  Use the built-in merchant list in this scope
                </label>
                <p className="review-hint">{merchantListSummary(data)}</p>
                <div className="account-form">
                  <label>Add a merchant<input value={newMerchant.text} maxLength={100} placeholder="e.g. Khorak Market" onChange={(event) => setNewMerchant({ ...newMerchant, text: event.target.value })} onKeyDown={(event) => { if (event.key === "Enter") void addMerchant(); }} disabled={!serviceOnline || categoryBusy} /></label>
                  <label>Category<select aria-label="Category for the new merchant" value={newMerchant.categoryId} onChange={(event) => setNewMerchant({ ...newMerchant, categoryId: event.target.value })} disabled={!serviceOnline || categoryBusy}>
                    <option value="">Choose…</option>
                    {activeCategoryOptions}
                  </select></label>
                  <button className="primary-button" onClick={() => void addMerchant()} disabled={!serviceOnline || categoryBusy || !selectedScope}>Add merchant</button>
                </div>
                {categoryNotice.text && categoryNotice.area === "merchants" && <div className="notice account-notice">{categoryNotice.text}</div>}
                <div className="account-form">
                  <label>Search merchants<input value={merchantQuery} placeholder="e.g. esso or Fuel" onChange={(event) => setMerchantQuery(event.target.value)} /></label>
                </div>
                <div className="account-list merchant-list">
                  {shownEntries.slice(0, 50).map((entry) => {
                    const current = entry.category_id ?? visibleCategories.find((item) => item.is_active && item.name.toLowerCase() === entry.category.toLowerCase())?.id ?? "";
                    return (
                      <div className={`account-row ${entry.excluded || !entry.category_available ? "inactive" : ""}`} key={entry.key}>
                        <span className="account-name"><strong>{entry.key}</strong><small>{entryDetail(entry, data.enabled)}</small></span>
                        <select aria-label={`Category for merchant ${entry.key}`} value={current} onChange={(event) => changeMerchantCategory(entry, event.target.value)} disabled={categoryBusy}>
                          {!current && <option value="">{entry.category} (not in this scope)</option>}
                          {activeCategoryOptions}
                        </select>
                        {(entry.custom || entry.category_id) && <button className="subtle-button" onClick={() => void removeMerchantEntry(entry)} disabled={categoryBusy}>{entry.custom ? "Remove" : "Reset"}</button>}
                        {!entry.custom && <button className="subtle-button" onClick={() => void toggleMerchantEntry(entry)} disabled={categoryBusy}>{entry.excluded ? "Use again" : "Switch off"}</button>}
                      </div>
                    );
                  })}
                  {shownEntries.length > 50 && <div className="detail-empty">{shownEntries.length - 50} more: search to narrow the list.</div>}
                  {!shownEntries.length && <div className="detail-empty">No listed merchant matches this search.</div>}
                </div>
              </>;
            })()}
          </section>

          </>}
          {appView.tab === "tax" && <>
          <section className="accounts-section categories-section">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · TAX CATEGORIES</span><h2>Tax categories</h2></div>
            </div>
            <p className="accounts-intro">Choose a tax category while reviewing a row to calculate its HST. "HST included" splits the statement amount at the rate you enter here (no rate is assumed). Zero-rated and exempt mean no HST. Rows without a tax category stay undetermined; nothing is calculated for them.</p>
            <div className="account-form">
              <label>Name<input value={newTax.name} maxLength={80} placeholder="e.g. HST 13% (Ontario)" onChange={(event) => setNewTax({ ...newTax, name: event.target.value })} disabled={!serviceOnline || taxBusy} /></label>
              <label>Treatment<select value={newTax.treatment} onChange={(event) => setNewTax({ ...newTax, treatment: event.target.value as TaxTreatment })} disabled={!serviceOnline || taxBusy}>{TAX_TREATMENTS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
              <label>Rate %<input value={newTax.treatment === "included" ? newTax.rate : ""} inputMode="decimal" placeholder={newTax.treatment === "included" ? "e.g. 13" : "No rate"} onChange={(event) => setNewTax({ ...newTax, rate: event.target.value })} disabled={!serviceOnline || taxBusy || newTax.treatment !== "included"} /></label>
              <button className="primary-button" onClick={() => void addTaxCategory()} disabled={!serviceOnline || taxBusy || !selectedScope}>Add tax category</button>
            </div>
            {taxMessage && <div className="notice account-notice">{taxMessage}</div>}
            <div className="account-list">
              {visibleTaxCategories.length === 0 ? (
                <div className="detail-empty">{taxLoading && serviceOnline ? "Loading tax categories…" : "No tax categories in this scope yet."}</div>
              ) : visibleTaxCategories.map((item) => (
                <div className={`account-row ${item.is_active ? "" : "inactive"}`} key={item.id}>
                  {editingTax?.id === item.id ? (
                    <>
                      <input value={editingTax.name} maxLength={80} aria-label="Tax category name" onChange={(event) => setEditingTax({ ...editingTax, name: event.target.value })} />
                      <button className="subtle-button" onClick={() => void saveTaxName()} disabled={taxBusy}>Save</button>
                      <button className="subtle-button" onClick={() => setEditingTax(null)} disabled={taxBusy}>Cancel</button>
                    </>
                  ) : (
                    <>
                      <span className="account-name"><strong>{item.name}</strong><small>{item.label}</small></span>
                      <span className={`status-pill ${item.is_active ? "status-completed" : "status-rejected"}`}>{item.is_active ? "Active" : "Inactive"}</span>
                      {item.is_active && <button className="subtle-button" onClick={() => setEditingTax({ id: item.id, name: item.name })} disabled={taxBusy}>Rename</button>}
                      {item.is_active && <button className="subtle-button" onClick={() => void retireTaxCategory(item)} disabled={taxBusy}>Deactivate</button>}
                    </>
                  )}
                </div>
              ))}
            </div>
          </section>
          </>}
          {appView.tab === "preferences" && <>
          <section className="accounts-section">
            <div className="section-heading-row">
              <div><span className="eyebrow">ALL SCOPES · PREFERENCES</span><h2>Preferences</h2></div>
            </div>
            <div className="account-form default-currency">
              <label>Default currency<select aria-label="Default currency" value={defaultCurrency} onChange={(event) => void changeDefaultCurrency(event.target.value)} disabled={!serviceOnline}>
                <option value="">None (always ask)</option>
                {CURRENCIES.map((code) => <option key={code} value={code}>{code}</option>)}
              </select></label>
              <p className="review-hint">Used only when a statement shows no currency and the row has no account. A row's account currency comes first. Applies to all scopes; posted transactions never change.</p>
            </div>
            {accountMessage && <div className="notice account-notice">{accountMessage}</div>}
          </section>
          </>}
          {(notice || error) && <div className={`notice ${error ? "error" : ""}`}>{error || notice}</div>}
        </>}

        {appView.view === "workspace" && <>
          <section className="todo-section" id="todo">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · START HERE</span><h2>To do <HelpTip id="todo" /></h2></div>
              <button className="subtle-button" onClick={() => void loadTodo(scopeId)} disabled={!serviceOnline}>Refresh <span>↻</span></button>
            </div>
            {!serviceOnline && <div className="detail-empty">Connect to the local service to see what is waiting.</div>}
            {visibleTodo?.error && <div className="detail-empty register-error">{visibleTodo.error}</div>}
            {!!startSteps.length && (
              <ol className="start-steps">
                {startSteps.map((step, index) => (
                  <li key={step.id} className={step.done ? "done" : ""}>
                    <span className="step-number">{step.done ? "✓" : index + 1}</span>
                    <div><strong>{step.title}</strong><p>{step.text}</p></div>
                    {!step.done && <button className="primary-button" onClick={() => goTo(step.href)}>Start</button>}
                  </li>
                ))}
              </ol>
            )}
            {visibleTodo?.data && !startSteps.length && !visibleTodoItems.length && <div className="todo-done">✓ All caught up. Nothing is waiting in this scope.</div>}
            {!!visibleTodoItems.length && (
              <ul className="todo-list">
                {visibleTodoItems.map((item) => (
                  <li key={item.id}>
                    <span className="todo-count">{item.count}</span>
                    <div><strong>{item.text}</strong><p>{item.hint}</p></div>
                    <button className="subtle-button" onClick={() => void followTodo(item)} disabled={!serviceOnline || ledgerBusy}>{item.button} →</button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="import-panel" id="imports">
            <div className="panel-intro">
              <div className="upload-illustration"><span>↥</span><i>PDF</i><i>CSV</i></div>
              <div>
                <div className="panel-title-row"><h2>Import from a folder <HelpTip id="imports" /></h2><span className="private-label">PRIVATE BY DEFAULT</span></div>
                <p>Choose a folder. Supported files are inspected and hashed before parsing. Unsupported and executable files are rejected.</p>
                <div className="format-list"><span>CSV</span><span>XLS</span><span>XLSX</span><span>PDF</span><span>JPEG</span></div>
              </div>
            </div>
            <div className="panel-action">
              <button className="primary-button" onClick={() => { seeTip("imports"); void chooseFolder(); }} disabled={busy || !serviceOnline || !selectedScope}>
                {busy ? <><span className="spinner" /> Working…</> : <>Choose folder <span>→</span></>}
              </button>
              <small>Files remain on this computer.</small>
            </div>
          </section>

          {importPreview && importPreview.scope_id === scopeId && (
            <section className="import-confirm" aria-label="Confirm import">
              <span className="eyebrow">CONFIRM IMPORT · {selectedScope?.name?.toUpperCase() ?? "SCOPE"}</span>
              <h3>Import this folder?</h3>
              <div className="import-confirm-path"><span>Folder</span><code>{importPreview.folder}</code></div>
              <p>{describePreview(importPreview)}. Starting the import reads these files and keeps a verified copy of each supported file in this app's evidence storage. Nothing has been read or copied yet.</p>
              {previewProblem(importPreview) && <div className="notice error">{previewProblem(importPreview)}</div>}
              {importPreview.large_folder && (
                <label className="import-confirm-large">
                  <input type="checkbox" checked={largeFolderAcknowledged} onChange={(event) => setLargeFolderAcknowledged(event.target.checked)} />
                  This is a large folder ({importPreview.file_count} files). I checked that it is the folder I meant to import.
                </label>
              )}
              <div className="review-actions">
                <button className="primary-button" onClick={() => void startImport()} disabled={!canStartImport(importPreview, scopeId, busy, largeFolderAcknowledged)}>Start Import</button>
                <button className="subtle-button" onClick={cancelImport} disabled={busy}>Cancel</button>
              </div>
            </section>
          )}

          {(notice || error) && <div className={`notice ${error ? "error" : ""}`}>{error || notice}</div>}

          <section className="history-section">
            <div className="section-heading-row">
              <div><span className="eyebrow">ACTIVITY</span><h2>Import history</h2></div>
              <button className="subtle-button" onClick={() => void refresh()}>Refresh <span>↻</span></button>
            </div>
            <div className="history-layout">
              <div className="history-list">
                {visibleHistory.length === 0 && historyLoading && serviceOnline ? (
                  <div className="empty-state"><div className="empty-icon">▤</div><strong>Loading imports…</strong><span>Reading this scope's import history.</span></div>
                ) : visibleHistory.length === 0 ? (
                  <div className="empty-state"><div className="empty-icon">▤</div><strong>No imports yet</strong><span>Choose a statement folder to start a local import.</span></div>
                ) : visibleHistory.map((batch) => (
                  <button className={`history-card ${activeBatch?.id === batch.id ? "selected" : ""}`} key={batch.id} onClick={() => void openBatch(batch.id)}>
                    <span className="history-symbol">▤</span>
                    <span className="history-main"><strong>{folderName(batch.selected_folder)}</strong><small>{batch.scope_name ?? scopes.find((scope) => scope.id === batch.scope_id)?.name ?? "Accounting scope"} · {new Date(batch.created_at).toLocaleString()}</small></span>
                    <span className={`status-pill ${historyStatus(batch).className}`}>{historyStatus(batch).label}</span>
                    <span className="history-count">{historyCountText(batch)}</span>
                  </button>
                ))}
              </div>
              <div className="detail-panel">
                {activeBatch ? (
                  <>
                    <div className="detail-heading"><div><span className="eyebrow">BATCH DETAILS · {new Date(activeBatch.created_at).toLocaleString()}</span><h3>{folderName(activeBatch.selected_folder)}</h3></div><span className={`status-pill status-${activeBatch.status}`}>{activeBatch.status}</span></div>
                    <div className="summary-grid">
                      <div><strong>{activeBatch.file_count}</strong><span>Files scanned</span></div>
                      <div><strong>{(activeBatch.counts?.parsed ?? 0) + (activeBatch.counts?.review ?? 0)}</strong><span>Files processed</span></div>
                      <div><strong>{activeBatch.counts?.review ?? 0}</strong><span>Files needing review</span></div>
                      <div><strong>{activeBatch.record_count}</strong><span>Staged rows</span></div>
                      <div><strong>{activeBatch.counts?.duplicate ?? 0}</strong><span>Duplicates</span></div>
                      <div><strong>{activeBatch.overlap_candidate_count ?? 0}</strong><span>Possible overlaps</span></div>
                    </div>
                    {validation?.posting
                      ? <div className="staging-notice posted-notice"><span>✓</span> Posted to the ledger on {new Date(validation.posting.posted_at).toLocaleString()}: {validation.posting.posted_count} transactions{validation.posting.excluded_count ? `, ${validation.posting.excluded_count} excluded rows not posted` : ""}.</div>
                      : validation?.partial_posting
                        ? <div className="staging-notice"><span>◌</span> Partially posted: {validation.counts.posted} ready rows are in the ledger. Unresolved rows remain staged and editable.</div>
                      : <div className="staging-notice"><span>◌</span> Extraction candidates only. Nothing in this import has been posted to accounting transactions yet.</div>}
                    {validation && !validation.posting && !validation.partial_posting && (
                      <div className="retry-row"><span>Rows read badly? The importer may read these files better now; reading them again replaces this import's rows.</span><button className="subtle-button" onClick={() => void rereadImport()} disabled={busy || reviewBusy || postingInFlight}>Read this import again</button></div>
                    )}
                    {!!activeBatch.retryable_file_count && (
                      <div className="retry-row"><span>{activeBatch.retryable_file_count} failed file(s) can be retried.</span><button className="subtle-button" onClick={() => void retryFailedFiles()} disabled={busy}>Retry failed files</button></div>
                    )}
                    <div className="file-list-title">SOURCE DOCUMENTS <span>{documents.length}</span></div>
                    <div className="file-list">
                      {(activeBatch.files ?? []).map((file) => (
                        <div className="file-row" key={file.id}>
                          <span className="file-type">{file.detected_format?.toUpperCase() ?? "FILE"}</span>
                          <span className="file-name"><strong>{file.relative_path}</strong>{file.record_count > 0 && <small>{file.record_count} staged rows</small>}{documents.find((document) => document.batch_file_id === file.id)?.account_identifier && <small>Statement account: {documents.find((document) => document.batch_file_id === file.id)?.account_identifier}</small>}{documents.find((document) => document.batch_file_id === file.id)?.sha256 && <small>SHA-256: {documents.find((document) => document.batch_file_id === file.id)?.sha256}</small>}{file.error_code && <small className="file-error">{file.error_message ?? file.error_code.replace(/_/g, " ")}</small>}</span>
                          {file.record_count > 0 && !validation?.posting && <div className="file-account-assignment"><select aria-label={`Account for ${file.relative_path}`} value={fileAccountSelections[file.id] ?? ""} disabled={busy || reviewBusy || postingInFlight || !!fileAccountBusy || activeBatch.status === "processing"} onChange={(event) => setFileAccountSelections({ ...fileAccountSelections, [file.id]: event.target.value })}><option value="">Assign account to file…</option>{visibleAccounts.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name} ({item.currency})</option>)}</select><button className="subtle-button" onClick={() => void assignFileAccount(file)} disabled={!fileAccountSelections[file.id] || busy || reviewBusy || postingInFlight || !!fileAccountBusy || activeBatch.status === "processing"}>{fileAccountBusy === file.id ? "Assigning…" : "Apply to rows"}</button></div>}
                          <span className={`status-pill status-${file.status}`}>{file.status}</span>
                        </div>
                      ))}
                      {!activeBatch.files?.length && <div className="detail-empty">No document details available.</div>}
                    </div>
                    {fileAccountMessage && <div className="notice account-notice">{fileAccountMessage}</div>}
                    <div className="review-section">
                      <div className="review-section-heading"><div><span className="eyebrow">REVIEW QUEUE</span><h3>Staged extraction rows</h3></div><span className={validation?.posting ? "posted-pill" : "not-posted-pill"}>{validation?.posting ? "POSTED" : validation?.partial_posting ? "PARTIALLY POSTED" : "NOT POSTED"}</span></div>
                      <div className="review-toolbar"><label htmlFor="review-filter">Show rows</label><select id="review-filter" value={reviewFilter} onChange={(event) => void changeReviewFilter(event.target.value)}><option value="all">All rows</option><option value="ready">Ready to post</option><option value="attention">Needs attention</option><option value="duplicates">Exact duplicates</option><option value="excluded">Excluded</option><option value="posted">Posted</option><option value="needs_review">Parser warnings</option><option value="clear">No parser warnings</option></select><span>{recordPage?.total ?? 0} rows</span></div>
                      <div className="readiness-bar">
                        <button className="subtle-button" onClick={() => void checkReadiness()} disabled={busy || reviewBusy || postingInFlight}>Check readiness</button>
                        {!validation?.posting && <button className="primary-button" onClick={() => void postBatch()} disabled={busy || reviewBusy || !canPost(validation, postingInFlight)}>{postingInFlight ? <><span className="spinner" /> Posting…</> : validation?.counts.needs_attention ? `Post ${validation.counts.ready} ready rows` : validation?.partial_posting ? `Post ${validation.counts.ready} remaining rows` : "Post to ledger"}</button>}
                        {!validation?.posting && !!validation?.not_a_transaction_count && <button className="subtle-button" onClick={() => void excludeAllNonTransactions()} disabled={busy || reviewBusy || postingInFlight}>{excludeNonTransactionsLabel(validation.not_a_transaction_count)}</button>}
                        {!validation?.posting && !!activeBatch.overlap_candidate_count && <button className="subtle-button" onClick={() => void excludeAllDuplicateRows()} disabled={busy || reviewBusy || postingInFlight || activeBatch.status === "processing"}>{excludeDuplicateRowsLabel(activeBatch.overlap_candidate_count)}</button>}
                        {validation && <span className={validation.posting ? "readiness-posted" : validation.ready || validation.ready_for_posting ? "readiness-ok" : "readiness-blocked"}>{summarizeValidation(validation)}</span>}
                      </div>
                      {!!recordPage?.items.length && !validation?.posting && <div className="staged-selection-toolbar"><label><input type="checkbox" checked={recordPage.items.every((row) => selectedStagedIds.has(row.id))} onChange={(event) => setSelectedStagedIds((current) => { const next = new Set(current); for (const row of recordPage.items) event.target.checked ? next.add(row.id) : next.delete(row.id); return next; })} /> Select this page</label><span>{selectedStagedIds.size} selected</span><button className="subtle-button" onClick={() => void bulkReviewSelection()} disabled={!selectedStagedIds.size || busy || reviewBusy || postingInFlight}>{recordPage.items.filter((row) => selectedStagedIds.has(row.id)).length > 0 && recordPage.items.filter((row) => selectedStagedIds.has(row.id)).every((row) => row.review.status === "excluded") ? "Include selected" : "Exclude selected"}</button><button className="subtle-button" onClick={() => setSelectedStagedIds(new Set())} disabled={!selectedStagedIds.size}>Clear</button></div>}
                      {postingMessage && <div className="notice account-notice">{postingMessage}</div>}
                      {postingProblems.length > 0 && (
                        <ul className="readiness-list">
                          {postingProblems.slice(0, 5).map((row) => <li key={row.record_id}><button className="subtle-button" onClick={() => void openRecord(row.record_id)}>{row.source_locator}</button> {row.text}</li>)}
                          {postingProblems.length > 5 && <li>…and {postingProblems.length - 5} more rows.</li>}
                        </ul>
                      )}
                      {validation?.posting && (
                        <details className="posted-ids"><summary>Transaction IDs ({validation.posting.transaction_ids.length})</summary><code>{validation.posting.transaction_ids.join("\n")}</code></details>
                      )}
                      {validation && validation.rows.length > 0 && (
                        <ul className="readiness-list">
                          {validation.rows.slice(0, 5).map((row) => <li key={row.record_id}><button className="subtle-button" onClick={() => void openRecord(row.record_id)}>{row.source_locator}</button> {row.findings.map((finding) => finding.message).join(" ")}</li>)}
                          {validation.counts.needs_attention > 5 && <li>…and {validation.counts.needs_attention - 5} more rows.</li>}
                        </ul>
                      )}
                      <div className="record-list">
                        {(recordPage?.items ?? []).map((record) => {
                          const isDebit = record.debit_minor !== null;
                          const minor = record.debit_minor ?? record.credit_minor;
                          const amount = minor === null ? "Amount unresolved" : `${isDebit ? "−" : "+"}${(minor / 100).toFixed(2)} ${record.effective.currency ?? "currency unknown"}`;
                          return <div className={`staged-record-line ${selectedStagedIds.has(record.id) ? "selected" : ""}`} key={record.id}>
                            <input type="checkbox" aria-label={`Select staged row ${record.source_locator}`} checked={selectedStagedIds.has(record.id)} disabled={record.review.status === "posted" || busy || reviewBusy || postingInFlight} onChange={(event) => setSelectedStagedIds((current) => { const next = new Set(current); event.target.checked ? next.add(record.id) : next.delete(record.id); return next; })} />
                            <button className={`record-row ${selectedRecord?.id === record.id ? "selected" : ""}`} onClick={() => void openRecord(record.id)}>
                              <span className="record-date">{record.transaction_date ?? "Date unresolved"}</span>
                              <span className="record-description"><strong>{record.description ?? "Description unavailable"}</strong><small>{record.file_name} · {record.source_locator} · {record.review.account_name ?? "No account"} · {categoryLabel(record.category)} · {taxSummary(record.tax)}</small></span>
                              <span className="record-amount">{amount}</span>
                              <span className={`review-badge ${record.needs_review ? "needs-review" : "clear-review"}`}>{parserWarningText(record)}</span>
                              <span className={`review-badge ${record.review.status === "excluded" || record.review.status === "posted" || record.eligible ? "clear-review" : "needs-review"}`}>{record.review.status === "excluded" ? "Excluded" : record.review.status === "posted" ? "Posted" : record.eligible ? "Ready" : `${record.findings.length} to resolve`}</span>
                            </button>
                          </div>;
                        })}
                        {!recordPage?.items.length && <div className="detail-empty">No staged rows match this filter.</div>}
                      </div>
                      <div className="pagination-row"><span>Page {recordPage?.page ?? 1} of {Math.max(1, Math.ceil((recordPage?.total ?? 0) / (recordPage?.page_size ?? 25)))}</span><div><button className="subtle-button" onClick={() => void changeRecordPage(recordPageNumber - 1)} disabled={recordPageNumber <= 1}>Previous</button><button className="subtle-button" onClick={() => void changeRecordPage(recordPageNumber + 1)} disabled={!recordPage || recordPageNumber * recordPage.page_size >= recordPage.total}>Next</button></div></div>
                      {selectedRecord && <section className="evidence-card"><div className="evidence-heading"><div><span className="eyebrow">SOURCE EVIDENCE</span><h4>{selectedRecord.file_name} · {selectedRecord.source_locator}</h4></div><span className={`status-pill status-${selectedRecord.source_status}`}>{selectedRecord.source_status === "available" ? "Source hash verified" : `Source ${selectedRecord.source_status}`}</span></div><p className="evidence-text">{selectedRecord.extracted_text || "No source text was extracted for this record."}</p>{!!selectedRecord.interpretation_notes?.length && <ul className="interpretation-notes" aria-label="How this row was read">{selectedRecord.interpretation_notes.map((note) => <li key={note}>{note}</li>)}</ul>}<div className="evidence-meta"><span>Method: {selectedRecord.extraction_method}</span><span>SHA-256: {selectedRecord.sha256}</span><span>Document ID: {selectedRecord.document_id}</span></div><details><summary>Raw source values</summary><pre>{JSON.stringify(selectedRecord.raw_source_values, null, 2)}</pre></details></section>}
                      {selectedRecord && reviewForm && (() => {
                        const locked = selectedRecord.review.status === "posted" || !!validation?.posting || reviewBusy || postingInFlight;
                        const excluded = selectedRecord.review.status === "excluded";
                        const active = visibleAccounts.filter((item) => item.is_active);
                        const needsOverlap = selectedRecord.findings.some((f) => f.code === "overlap_unconfirmed") || selectedRecord.review.overlap_confirmed;
                        const needsCrossScope = selectedRecord.review_reasons.includes("cross_scope_duplicate");
                        const staged = selectedRecord.effective;
                        return <section className="review-card">
                          <div className="evidence-heading"><div><span className="eyebrow">REVIEW AND CORRECT</span><h4>{selectedRecord.review.status === "posted" ? "Posted to the ledger" : excluded ? "Excluded from posting" : selectedRecord.eligible ? "Ready for posting" : "Needs attention"}</h4></div><span className={selectedRecord.review.status === "posted" ? "posted-pill" : "not-posted-pill"}>{selectedRecord.review.status === "posted" ? "POSTED" : "NOT POSTED"}</span></div>
                          {selectedRecord.findings.length > 0 && <ul className="finding-list">{selectedRecord.findings.map((finding) => <li key={finding.code}>{finding.message}</li>)}</ul>}
                          <p className="review-hint">Leave a field empty to keep the value read from the file{staged.amount_minor !== null ? ` (amount ${formatMinor(staged.amount_minor)})` : ""}. The original extraction is never changed.</p>
                          <div className="account-form">
                            <label>Account<select value={reviewForm.account_id} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, account_id: event.target.value })}>
                              <option value="">{selectedRecord.review.account_source === "statement" ? `Matched by number: ${selectedRecord.review.account_name}` : "No account"}</option>
                              {active.map((item) => <option key={item.id} value={item.id}>{item.name} ({item.currency})</option>)}
                              {reviewForm.account_id && !active.some((item) => item.id === reviewForm.account_id) && <option value={reviewForm.account_id}>{selectedRecord.review.account_name ?? "Assigned account"} (inactive)</option>}
                            </select></label>
                            <label>Category<select value={reviewForm.category_id} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, category_id: event.target.value })}>
                              <option value="">{selectedRecord.category.source === "rule" ? `Vendor rule: ${selectedRecord.category.name}` : selectedRecord.category.source === "builtin" ? `Built-in list (${selectedRecord.category.rule_match}): ${selectedRecord.category.name}` : "Uncategorized"}</option>
                              {visibleCategories.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                              {reviewForm.category_id && !visibleCategories.some((item) => item.id === reviewForm.category_id && item.is_active) && <option value={reviewForm.category_id}>{selectedRecord.category.name ?? "Chosen category"} (inactive)</option>}
                            </select></label>
                            <label>Tax<select value={reviewForm.tax_category_id} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, tax_category_id: event.target.value })}>
                              <option value="">Undetermined (no HST calculated)</option>
                              {visibleTaxCategories.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name} — {item.label}</option>)}
                              {reviewForm.tax_category_id && !visibleTaxCategories.some((item) => item.id === reviewForm.tax_category_id && item.is_active) && <option value={reviewForm.tax_category_id}>{selectedRecord.tax.name ?? "Chosen tax category"} (inactive)</option>}
                            </select></label>
                            <label>Date<input value={reviewForm.transaction_date} placeholder={selectedRecord.transaction_date ?? "YYYY-MM-DD"} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, transaction_date: event.target.value })} /></label>
                            <label>Description<input value={reviewForm.description} placeholder={selectedRecord.description ?? ""} maxLength={500} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, description: event.target.value })} /></label>
                            <label>Direction<select value={reviewForm.direction} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, direction: event.target.value as ReviewForm["direction"] })}><option value="">From file{staged.direction ? ` (${staged.direction})` : ""}</option><option value="debit">Money out (debit)</option><option value="credit">Money in (credit)</option></select></label>
                            <label>Amount<input value={reviewForm.amount} placeholder={staged.amount_minor !== null ? formatMinor(staged.amount_minor) : "Not read"} inputMode="decimal" disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, amount: event.target.value })} /></label>
                            <label>Currency<select value={reviewForm.currency} disabled={locked} onChange={(event) => setReviewForm({ ...reviewForm, currency: event.target.value })}><option value="">{selectedRecord.currency ? `From file (${selectedRecord.currency})` : selectedRecord.currency_source === "account" ? `From account (${selectedRecord.effective.currency})` : selectedRecord.currency_source === "default" ? `Default (${selectedRecord.effective.currency})` : "Not stated"}</option>{CURRENCIES.map((code) => <option key={code} value={code}>{code}</option>)}</select></label>
                          </div>
                          {[accountSourceText(selectedRecord), currencySourceText(selectedRecord)].filter(Boolean).map((text) => <p className="review-hint" key={text}>{text}</p>)}
                          {selectedRecord.findings.some((finding) => finding.code === "currency_missing") && !defaultCurrency && <p className="review-hint">The file states no currency and the row has no account with one. Choose it here for this row, give the row an account (its currency is used), or <a href={settingsHash("preferences")}>set a default currency</a> for all such rows.</p>}
                          {selectedRecord.account_identifier && !selectedRecord.review.account_source && !locked && !accountWithNumber(visibleAccounts, selectedRecord.account_identifier) && (
                            <div className="row-account" role="group" aria-label="Account printed on this statement">
                              <p className="review-hint"><strong>Statement account: {selectedRecord.account_identifier}</strong>. This statement identifier does not exactly match a registered account number. Use the source-file account selector above to assign the correct account to its rows.</p>
                              <div className="account-form">
                                <label>Add to existing account<select value={rowAccount.link_to} onChange={(event) => setRowAccount({ ...rowAccount, link_to: event.target.value })}>
                                  <option value="">No, register a new account</option>
                                  {visibleAccounts.filter((item) => item.is_active && !item.account_number).map((item) => <option key={item.id} value={item.id}>{item.name} ({item.currency})</option>)}
                                </select></label>
                                {!rowAccount.link_to && <>
                                  <label>Name<input value={rowAccount.name} maxLength={80} placeholder="e.g. Mastercard" onChange={(event) => setRowAccount({ ...rowAccount, name: event.target.value })} /></label>
                                  <label>Type<select value={rowAccount.account_type} onChange={(event) => setRowAccount({ ...rowAccount, account_type: event.target.value as AccountType })}>{ACCOUNT_TYPES.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}</select></label>
                                  <label>Currency<select value={rowAccount.currency} onChange={(event) => setRowAccount({ ...rowAccount, currency: event.target.value })}>{CURRENCIES.map((code) => <option key={code} value={code}>{code}</option>)}</select></label>
                                </>}
                                <button className="primary-button" onClick={() => void saveRowAccount()} disabled={reviewBusy}>{rowAccount.link_to ? "Add number to account" : "Register account"}</button>
                              </div>
                            </div>
                          )}
                          <p className="review-hint tax-explanation">{selectedRecord.tax.explanation}</p>
                          <label className="remember-category">
                            <input type="checkbox" checked={rememberCategory} disabled={locked || !reviewForm.category_id} onChange={(event) => setRememberCategory(event.target.checked)} />
                            {selectedRecord.category.source === "rule" || selectedRecord.category.source === "builtin" || selectedRecord.category.overrides
                              ? "Also change the rule for this merchant (leave unticked to make this row an exception: other rows keep their category)"
                              : "Remember for this merchant (other rows from the same merchant, whatever the store number or town, get this category unless you choose another)"}
                          </label>
                          {exceptionText(selectedRecord.category) && <p className="review-hint">{exceptionText(selectedRecord.category)}</p>}
                          <p className="review-hint"><a href={settingsHash("categories")}>Manage categories and vendor rules in Settings</a></p>
                          <div className="review-actions">
                            <button className="primary-button" onClick={() => void saveReview()} disabled={locked}>Save</button>
                            {needsOverlap && !selectedRecord.review.overlap_confirmed && <button className="subtle-button" onClick={() => void saveReview({ overlap_confirmed: true })} disabled={locked}>Confirm it is a separate transaction</button>}
                            {needsCrossScope && !selectedRecord.review.cross_scope_confirmed && <button className="subtle-button" onClick={() => void saveReview({ cross_scope_confirmed: true })} disabled={locked}>Confirm it belongs to this scope</button>}
                            <button className="subtle-button" onClick={() => void saveReview({ excluded: !excluded })} disabled={locked}>{excluded ? "Include in posting" : "Exclude from posting"}</button>
                          </div>
                          {reviewMessage && <div className="notice account-notice">{reviewMessage}</div>}
                        </section>;
                      })()}
                    </div>
                    <div className="review-section overlap-section"><div className="review-section-heading"><div><span className="eyebrow">DUPLICATE REVIEW</span><h3>Possible overlapping transactions</h3></div><span>{overlaps.length} candidates</span></div>{overlaps.length ? overlaps.map((overlap) => <div className="overlap-row" key={overlap.candidate_id}><div><strong>{overlap.record_file_name} · {overlap.record_locator}</strong><small>Matches {overlap.other_file_name} · {overlap.other_locator}</small><small>{overlap.match_reason.replace(/_/g, " ")}</small></div><button className="subtle-button" onClick={() => void openRecord(overlap.record_id)}>Inspect first row</button><button className="subtle-button" onClick={() => void openRecord(overlap.other_record_id)}>Inspect match</button></div>) : <div className="detail-empty">No overlap candidates in this batch.</div>}</div>
                  </>
                ) : <div className="detail-empty detail-placeholder">Select an import to view its document status and extraction summary.</div>}
              </div>
            </div>
          </section>

          <section className="register-section" id="transaction-register">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · POSTED LEDGER</span><h2>Transaction register</h2></div>
              <button className="subtle-button" onClick={() => void registerLoader.current?.reload()} disabled={!serviceOnline || visibleRegister.loading}>Refresh <span>↻</span></button>
            </div>
            <p className="accounts-intro">Posted transactions exactly as stored, newest first; click a column heading to sort by it, again to reverse. Filters apply as you type and the totals cover every match. “—” means the value has not been established; HST is never estimated. Only the expense category can be changed here: pick it in a row's Expense Category cell, or search, tick the rows (or select all matches) and set one category for all of them. Category changes are kept on screen until you click Save changes. To correct a transaction's date, description or amount, click ✎ on its row; the values as posted are kept. B/P marks a transaction as business or personal, and ⚑ flags it for review; both save at once.</p>
            <div className="source-legend" aria-label="Category colours"><span className="source-swatch source-user" /> Chosen by you <span className="source-swatch source-rule" /> Set by a vendor rule <span className="source-swatch source-builtin" /> Set by the merchant list <HelpTip id="colours" /></div>
            <FirstUseTip id="duplicates" seen={tipsSeen} onSeen={seeTip} />
            <FirstUseTip id="tools" seen={tipsSeen} onSeen={seeTip} />
            <div className="register-toolbar">
              <input type="search" aria-label="Search descriptions" placeholder="Search descriptions or amounts, e.g. Khorak or 45.20" value={registerDraft.search} onChange={(e) => editDraft({ search: e.target.value })} disabled={!serviceOnline} />
              <select aria-label="Show category" value={registerDraft.category} onChange={(e) => editDraft({ category: e.target.value })} disabled={!serviceOnline}>
                <option value="">All categories</option>
                <option value="none">Uncategorized only</option>
                {visibleCategories.map((item) => <option key={item.id} value={item.id}>{item.name}{item.is_active ? "" : " (inactive)"}</option>)}
              </select>
              <select aria-label="Show account" value={registerDraft.account} onChange={(e) => editDraft({ account: e.target.value })} disabled={!serviceOnline}>
                <option value="">All accounts</option>
                {visibleAccounts.map((item) => <option key={item.id} value={item.id}>{item.name}{item.is_active ? "" : " (inactive)"}</option>)}
              </select>
              <button className="subtle-button" title="Find uncategorized transactions that your saved category rules cover, and fill them in for you to check and save" onClick={() => { seeTip("applyRules"); void applyRulesToUncategorized(); }} disabled={!serviceOnline || ledgerBusy}>Apply rules to uncategorized</button><HelpTip id="applyRules" />
              <button className="subtle-button" title="Find transactions that look like the same transaction posted twice" onClick={() => { seeTip("duplicates"); void findDuplicates(); }} disabled={!serviceOnline || ledgerBusy}>Find duplicates</button><HelpTip id="duplicates" />
            </div>
            <div className="register-toolbar register-filters">
              <label>From<input type="date" aria-label="Register from date" value={registerDraft.dateFrom} onChange={(e) => editDraft({ dateFrom: e.target.value })} disabled={!serviceOnline} /></label>
              <label>To<input type="date" aria-label="Register to date" value={registerDraft.dateTo} onChange={(e) => editDraft({ dateTo: e.target.value })} disabled={!serviceOnline} /></label>
              <select aria-label="Money in or out" value={registerDraft.direction} onChange={(e) => editDraft({ direction: e.target.value as RegisterFilter["direction"] })} disabled={!serviceOnline}>
                <option value="">Money in and out</option>
                <option value="out">Money out only</option>
                <option value="in">Money in only</option>
              </select>
              <label>Amount from<input inputMode="decimal" aria-label="Amount from" placeholder="0.00" value={registerDraft.amountMin} onChange={(e) => editDraft({ amountMin: e.target.value })} disabled={!serviceOnline} /></label>
              <label>to<input inputMode="decimal" aria-label="Amount to" placeholder="any" value={registerDraft.amountMax} onChange={(e) => editDraft({ amountMax: e.target.value })} disabled={!serviceOnline} /></label>
              <select aria-label="Business or personal" value={registerDraft.use} onChange={(e) => editDraft({ use: e.target.value as RegisterFilter["use"] })} disabled={!serviceOnline}>
                <option value="">Business and personal</option>
                <option value="business">Business only</option>
                <option value="personal">Personal only</option>
              </select>
              <label className="checkbox-label"><input type="checkbox" checked={registerDraft.flagged} onChange={(e) => editDraft({ flagged: e.target.checked })} disabled={!serviceOnline} /> Flagged only</label>
              <label className="checkbox-label" title="Show the duplicate copies you removed, to restore them"><input type="checkbox" checked={registerDraft.removed} onChange={(e) => editDraft({ removed: e.target.checked })} disabled={!serviceOnline} /> Show removed</label><HelpTip id="showRemoved" />
              <button className="subtle-button" onClick={() => setRegisterDraft({ ...NO_FILTER, sort: registerDraft.sort, dir: registerDraft.dir, pageSize: registerDraft.pageSize })} disabled={!isFiltered(registerDraft)}>Clear filters</button>
            </div>
            {registerFilterProblem && <div className="detail-empty register-error">{registerFilterProblem}</div>}
            {!!visibleRegister.data?.total && (
              <div className="register-totals">
                <span>{isFiltered(visibleRegister.filter) ? "Showing" : "All"} <strong>{visibleRegister.data.total}</strong> transaction{visibleRegister.data.total === 1 ? "" : "s"} · {totalsText(registerTotals)}</span>
                <button className="subtle-button" onClick={() => void selectAllMatching()} disabled={!serviceOnline || ledgerBusy || visibleRegister.loading}>Select all {visibleRegister.data.total} matching</button>
              </div>
            )}
            {ledgerSelection.size > 0 && (
              <div className="ledger-bulk-bar">
                <strong>{selectionText(ledgerSelection.size, visibleRegister.data?.total ?? 0)}</strong>
                <span className="selection-totals">{totalsText(selectedTotals)}</span>
                <select aria-label="Category for selected transactions" value={ledgerCategory} onChange={(e) => setLedgerCategory(e.target.value)} disabled={ledgerBusy}>
                  <option value="">Uncategorized</option>
                  {activeCategories.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                </select>
                <button className="subtle-button" onClick={() => stageLedgerCategory([...ledgerSelection], ledgerCategory)} disabled={ledgerBusy}>Set category</button>
                <button className="subtle-button" onClick={() => setLedgerSelection(new Set())} disabled={ledgerBusy}>Clear selection</button>
              </div>
            )}
            {pendingCategories.size > 0 && (
              <div className="ledger-save-bar" role="region" aria-label="Unsaved changes">
                <strong>{unsavedText(pendingCategories.size)}</strong>
                <span>Not saved yet. Changed rows are highlighted.</span>
                <label className="checkbox-label"><input type="checkbox" checked={ledgerRemember} disabled={ledgerBusy} onChange={(e) => setLedgerRemember(e.target.checked)} /> Also use for future imports from these merchants</label><HelpTip id="remember" />
                <label className="checkbox-label"><input type="checkbox" checked={ledgerApplyAll} disabled={ledgerBusy} onChange={(e) => setLedgerApplyAll(e.target.checked)} /> Apply to all other uncategorized transactions from these merchants</label>
                <button className="primary-button" onClick={() => void saveLedgerChanges()} disabled={ledgerBusy || !serviceOnline}>Save changes</button>
                <button className="subtle-button" onClick={() => void leaveUnsaved(() => { setPendingCategories(new Map()); setLedgerMessage("Unsaved changes discarded."); })} disabled={ledgerBusy}>Discard changes</button>
              </div>
            )}
            {ledgerMessage && <div className="detail-empty" role="status">{ledgerMessage}</div>}
            {duplicates && duplicates.scopeId === scopeId && (
              <div className="duplicates-panel" role="region" aria-label="Possible duplicates">
                <div className="duplicates-head">
                  <strong>{summaryText(duplicates.groups, duplicateTicks)}</strong>
                  <span>Likely copies are ticked for you; the copy marked Keep stays. Tick or untick, then remove them all at once.</span>
                </div>
                {duplicates.groups.map((group) => (
                  <div className={`duplicate-group ${group.confidence}`} key={group.keep_id}>
                    <div className="duplicate-group-head">
                      <span className={`confidence ${group.confidence}`}>{group.confidence === "likely" ? "Likely duplicate" : `Possible · ${group.similarity}% alike`}</span>
                      <button className="subtle-button" onClick={() => setDuplicateTicks(tickExtras(duplicateTicks, group))} disabled={ledgerBusy}>Tick extra copies</button>
                      <button className="subtle-button" onClick={() => void dismissGroups([group])} disabled={ledgerBusy}>Not duplicates</button>
                    </div>
                    {group.items.map((item) => (
                      <label className="duplicate-item" key={item.id}>
                        <input type="checkbox" checked={duplicateTicks.has(item.id)} disabled={ledgerBusy || item.in_transfer}
                          title={item.in_transfer ? "Part of a confirmed transfer, so it is kept" : "Remove this copy"}
                          onChange={(e) => setDuplicateTicks((current) => { const next = new Set(current); if (e.target.checked) next.add(item.id); else next.delete(item.id); return next; })} />
                        <span className="date-cell">{item.transaction_date ?? "—"}</span>
                        <span className="duplicate-description">{item.description}</span>
                        <span>{item.account_name ?? "—"}</span>
                        <span>{item.category ?? "Uncategorized"}</span>
                        <span className="amount">{item.direction === "debit" ? "out" : "in"} {formatSignedMinor(item.amount_minor)} {item.currency}</span>
                        {item.id === group.keep_id && <span className="keep-tag">Keep</span>}
                      </label>
                    ))}
                  </div>
                ))}
                <div className="duplicates-actions">
                  <button className="primary-button" onClick={() => void removeTicked()} disabled={ledgerBusy || !serviceOnline || !duplicateTicks.size}>Remove {duplicateTicks.size} ticked</button>
                  <button className="subtle-button" disabled={ledgerBusy || !serviceOnline || !untickedGroups(duplicates.groups, duplicateTicks).length}
                    onClick={() => { const groups = untickedGroups(duplicates.groups, duplicateTicks); void ask(dismissUntickedText(groups.length)).then((ok) => { if (ok) void dismissGroups(groups); }); }}>
                    Not duplicates: all groups with nothing ticked</button>
                  <button className="subtle-button" onClick={() => setDuplicates(null)} disabled={ledgerBusy}>Close</button>
                </div>
              </div>
            )}
            {!activeCategories.length && serviceOnline && !categoriesLoading && <div className="detail-empty">No active categories in this scope yet. Add them in <a href={settingsHash("categories")}>Settings → Categories and rules</a>.</div>}
            {registerMessage && <div className={`detail-empty ${visibleRegister.error ? "register-error" : ""}`}>{registerMessage}</div>}
            {!!visibleRegister.data?.items.length && (
              <div className="register-scroll" role="region" aria-label="Transaction register" tabIndex={0}>
                <table className="register-table">
                  <thead><tr>
                    <th scope="col" className="select-cell"><input type="checkbox" aria-label="Select all on this page" checked={registerPageSelection === "all"}
                      ref={(box) => { if (box) box.indeterminate = registerPageSelection === "some"; }}
                      onChange={(e) => setLedgerSelection(toggleIds(ledgerSelection, registerPageIds, e.target.checked))} disabled={ledgerBusy} /></th>
                    <th scope="col" className="tools-cell">B/P · Review <HelpTip id="tools" /></th>
                    {REGISTER_COLUMNS.map((column, index) => {
                      const key = SORTABLE_COLUMNS[index];
                      if (!key) return <th key={column} scope="col">{column}</th>;
                      const sorted = registerDraft.sort === key;
                      return <th key={column} scope="col" aria-sort={sorted ? (registerDraft.dir === "asc" ? "ascending" : "descending") : "none"}>
                        <button className="sort-button" title={`Sort by ${column}`} onClick={() => setRegisterDraft(sortedBy(registerDraft, key))}>{column}{sortIndicator(registerDraft, key)}</button>
                      </th>;
                    })}
                  </tr></thead>
                  <tbody>
                    {visibleRegister.data.items.map((item) => {
                      const cells = toRegisterRow(item);
                      const saved = item.category_id ?? "";
                      const current = shownCategory(pendingCategories, item);
                      const savedInactive = !!saved && !activeCategories.some((category) => category.id === saved);
                      const unsaved = pendingCategories.has(item.id) && current !== saved;
                      const source = unsaved ? null : categorySource(item.category_source);
                      const use = useLabel(item.use_type ?? "personal");
                      const posted = asPostedText(item);
                      const open = editingTx?.id === item.id ? editingTx : null;
                      return (
                        <Fragment key={item.id}>
                        <tr className={`${ledgerSelection.has(item.id) ? "selected-row" : ""} ${unsaved ? "unsaved-row" : ""} ${item.flagged ? "flagged-row" : ""}`}>
                          <td className="select-cell"><input type="checkbox" aria-label={`Select ${cells[0]} ${cells[2]}`} checked={ledgerSelection.has(item.id)} onChange={(e) => setLedgerSelection(toggleIds(ledgerSelection, [item.id], e.target.checked))} disabled={ledgerBusy} /></td>
                          <td className="tools-cell">
                            {visibleRegister.filter.removed
                              ? <button className="restore-button" title="Put this transaction back in the ledger" aria-label={`Restore ${cells[0]} ${cells[2]}`} disabled={ledgerBusy || !serviceOnline}
                                  onClick={() => void changeRemoved([item.id], true, "Transaction restored to the ledger.")}>Restore</button>
                              : <>
                            <button className={`use-pill use-${item.use_type ?? "personal"}`} title={use.title} aria-label={`${use.title} ${cells[0]} ${cells[2]}`} disabled={ledgerBusy || !serviceOnline}
                              onClick={() => void patchTransaction(item.id, { use_type: use.next }, `Marked as ${use.next}.`)}>{use.letter}</button>
                            <button className={`flag-button ${item.flagged ? "on" : ""}`} aria-pressed={!!item.flagged} disabled={ledgerBusy || !serviceOnline}
                              title={item.flagged ? `Flagged for review${item.flag_note ? `: ${item.flag_note}` : ""}. Click to clear.` : "Flag for review"}
                              aria-label={`${item.flagged ? "Clear review flag" : "Flag for review"} ${cells[0]} ${cells[2]}`}
                              onClick={() => void patchTransaction(item.id, { flagged: !item.flagged }, item.flagged ? "Review flag cleared." : "Flagged for review.")}>⚑</button>
                            <button className="edit-button" title="Edit this transaction" aria-label={`Edit ${cells[0]} ${cells[2]}`} aria-expanded={!!open} disabled={ledgerBusy || !serviceOnline}
                              onClick={() => setEditingTx(open ? null : { id: item.id, draft: transactionDraft(item), note: item.flag_note ?? "" })}>✎</button>
                              </>}
                          </td>
                          {cells.map((cell, index) => index === 3
                            ? <td key={index} className={`category-cell ${source?.className ?? ""}`} title={source?.title}>
                                <select aria-label={`Expense category for ${cells[0]} ${cells[2]}`} value={current} disabled={ledgerBusy || !serviceOnline}
                                  title={unsaved ? `Not saved yet. Saved category: ${cell}` : undefined}
                                  onChange={(e) => stageLedgerCategory([item.id], e.target.value)}>
                                  <option value="">Uncategorized</option>
                                  {savedInactive && <option value={saved}>{cell} (inactive)</option>}
                                  {activeCategories.map((category) => <option key={category.id} value={category.id}>{category.name}</option>)}
                                </select>
                              </td>
                            : index === 2
                              ? <td key={index}>{cell}{posted && <span className="edited-mark" title={posted} aria-label={posted}> ✎</span>}{item.flag_note && <span className="flag-note" title={item.flag_note}> · {item.flag_note}</span>}</td>
                              : <td key={index} className={index === 0 ? "date-cell" : index >= 5 && index !== 10 ? "amount" : ""}>{cell}</td>)}
                        </tr>
                        {open && (
                          <tr className="edit-row"><td colSpan={REGISTER_COLUMNS.length + 2}>
                            <div className="edit-form" role="group" aria-label={`Edit ${cells[0]} ${cells[2]}`}>
                              <label>Date<input type="date" value={open.draft.transaction_date} onChange={(e) => setEditingTx({ ...open, draft: { ...open.draft, transaction_date: e.target.value } })} disabled={ledgerBusy} /></label>
                              <label className="wide">Description<input value={open.draft.description} maxLength={500} onChange={(e) => setEditingTx({ ...open, draft: { ...open.draft, description: e.target.value } })} disabled={ledgerBusy} /></label>
                              <label>Amount ({item.currency})<input inputMode="decimal" value={open.draft.amount} onChange={(e) => setEditingTx({ ...open, draft: { ...open.draft, amount: e.target.value } })} disabled={ledgerBusy} /></label>
                              <label>Money<select value={open.draft.direction} onChange={(e) => setEditingTx({ ...open, draft: { ...open.draft, direction: e.target.value } })} disabled={ledgerBusy}>
                                <option value="debit">Out</option><option value="credit">In</option></select></label>
                              <button className="primary-button" onClick={() => void saveEdit(item)} disabled={ledgerBusy || !serviceOnline}>Save transaction</button>
                              <button className="subtle-button" onClick={() => setEditingTx(null)} disabled={ledgerBusy}>Cancel</button>
                            </div>
                            <div className="edit-form" role="group" aria-label="Review flag">
                              <label className="wide">Review note<input value={open.note} maxLength={500} placeholder="Why does this need a look?" onChange={(e) => setEditingTx({ ...open, note: e.target.value })} disabled={ledgerBusy} /></label>
                              <button className="subtle-button" disabled={ledgerBusy || !serviceOnline}
                                onClick={() => void patchTransaction(item.id, { flagged: true, flag_note: open.note.trim() || null }, "Flagged for review.")}>{item.flagged ? "Save note" : "Flag with this note"}</button>
                            </div>
                            <p className="review-hint">{posted || "Not edited since it was posted."} Tax is worked out again from this transaction's own tax setting; undetermined tax stays undetermined.</p>
                          </td></tr>
                        )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <div className="pagination-row"><span>Page {visibleRegister.page} of {registerPages} · {visibleRegister.data?.total ?? 0} transactions</span><div>
              <select aria-label="Rows per page" value={registerDraft.pageSize} onChange={(e) => editDraft({ pageSize: Number(e.target.value) })} disabled={!serviceOnline}>
                {PAGE_SIZES.map((size) => <option key={size} value={size}>{size.toLocaleString()} per page</option>)}
              </select><button className="subtle-button" onClick={() => void registerLoader.current?.goTo(visibleRegister.page - 1)} disabled={visibleRegister.loading || visibleRegister.page <= 1}>Previous</button><button className="subtle-button" onClick={() => void registerLoader.current?.goTo(visibleRegister.page + 1)} disabled={visibleRegister.loading || visibleRegister.page >= registerPages}>Next</button></div></div>
            <div className="export-panel">
              <h3 className="transfer-heading">Export CSV</h3>
              <p className="accounts-intro">Saves the posted register as a CSV file: the same 12 columns in the same order, oldest first, one currency per file. Amounts are exact; a value that has not been established is left empty, never written as 0. The same selection always produces the same file, and its SHA-256 is shown so the copy can be checked.</p>
              <div className="summary-filter">
                <label>From<input type="date" aria-label="Export from date" value={exportRange.from} onChange={(e) => setExportRange({ ...exportRange, from: e.target.value })} /></label>
                <label>To<input type="date" aria-label="Export to date" value={exportRange.to} onChange={(e) => setExportRange({ ...exportRange, to: e.target.value })} /></label>
                {(visibleExportPreview?.currencies.length ?? 0) > 1 && (
                  <label>Currency<select aria-label="Export currency" value={exportChosenCurrency} onChange={(e) => setExportChosenCurrency(e.target.value)}>
                    <option value="">Choose…</option>
                    {visibleExportPreview!.currencies.map((c) => <option key={c.currency} value={c.currency}>{`${c.currency} (${c.row_count})`}</option>)}
                  </select></label>
                )}
                <button className="primary-button" onClick={() => void exportCsv()} disabled={!serviceOnline || exportBusy || !!exportRangeProblem || !visibleExportPreview?.row_count || !exportCurrency(visibleExportPreview, exportChosenCurrency)}>Export CSV…</button>
              </div>
              {exportRangeProblem && <div className="detail-empty register-error">{exportRangeProblem}</div>}
              {!exportRangeProblem && serviceOnline && <div className={`detail-empty ${exportPreview.error && exportPreview.key === exportKey ? "register-error" : ""}`}>{exportPreview.error && exportPreview.key === exportKey ? `The export could not be checked: ${exportPreview.error}` : previewText(visibleExportPreview, exportCurrency(visibleExportPreview, exportChosenCurrency))}</div>}
              {exportMessage && <div className="detail-empty export-result">{exportMessage}</div>}
            </div>
          </section>

          <section className="register-section" id="transfers">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · POSTED LEDGER · REVIEW</span><h2>Transfers <HelpTip id="transfers" /></h2></div>
              <button className="subtle-button" onClick={() => void transferLoader.current?.reload()} disabled={!serviceOnline || visibleTransfers.loading}>Refresh <span>↻</span></button>
            </div>
            <p className="accounts-intro">Possible transfers between this scope's own accounts: a withdrawal and a deposit in different accounts with the same currency and exactly the same amount, at most {visibleTransfers.data?.window_days ?? 3} days apart. Descriptions are not used to match. These are suggestions only: nothing is treated as a transfer until you confirm it, and posted transactions are never changed.</p>
            {transferMessage && <div className="detail-empty">{transferMessage}</div>}
            {transferStatusText && <div className={`detail-empty ${visibleTransfers.error ? "register-error" : ""}`}>{transferStatusText}</div>}
            {!!visibleTransfers.data?.candidates.length && (
              <div className="transfer-list" role="list" aria-label="Possible transfers">
                {visibleTransfers.data.candidates.map((candidate) => (
                  <div className="transfer-row" role="listitem" key={`${candidate.out.transaction_id}:${candidate.in.transaction_id}`}>
                    <div className="transfer-legs">
                      <span>{`Out: ${legText(candidate.out)}`}</span>
                      <span>{`In: ${legText(candidate.in)}`}</span>
                    </div>
                    <div className="transfer-facts"><strong>{amountText(candidate)}</strong><small>{gapText(candidate.days_apart)}</small>{candidate.ambiguous && <span className="transfer-ambiguous">Ambiguous: another pair also matches</span>}</div>
                    <div className="transfer-actions">
                      <button className="primary-button" aria-label={`Confirm transfer ${candidate.out.description} to ${candidate.in.description}`} onClick={() => void decideTransfer(candidate, "confirm")} disabled={!serviceOnline || transferBusy}>Confirm transfer</button>
                      <button className="subtle-button" aria-label={`Not a transfer ${candidate.out.description} to ${candidate.in.description}`} onClick={() => void decideTransfer(candidate, "dismiss")} disabled={!serviceOnline || transferBusy}>Not a transfer</button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {([["Confirmed transfers", visibleTransfers.data?.confirmed ?? []], ["Marked as not a transfer", visibleTransfers.data?.dismissed ?? []]] as const).map(([title, links]) => links.length > 0 && (
              <div className="transfer-list" role="list" aria-label={title} key={title}>
                <h3 className="transfer-heading">{title}</h3>
                {links.map((link) => (
                  <div className="transfer-row" role="listitem" key={link.id}>
                    <div className="transfer-legs"><span>{`Out: ${legText(link.out)}`}</span><span>{`In: ${legText(link.in)}`}</span></div>
                    <div className="transfer-facts"><strong>{amountText(link)}</strong></div>
                    <div className="transfer-actions"><button className="subtle-button" aria-label={`Undo ${title} ${link.out.description} to ${link.in.description}`} onClick={() => void undoTransfer(link)} disabled={!serviceOnline || transferBusy}>Undo</button></div>
                  </div>
                ))}
              </div>
            ))}
          </section>

          <ChartsPanel scopeId={scopeId} scopeName={selectedScope?.name ?? "Scope"} online={serviceOnline} refreshKey={chartsKey}
            fetchComparison={fetchComparison} help={<HelpTip id="charts" />} />

          <section className="register-section" id="category-summary">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · POSTED LEDGER · REPORT</span><h2>Category summary</h2></div>
              <button className="subtle-button" onClick={() => void summaryLoader.current?.reload()} disabled={!serviceOnline || visibleSummary.loading}>Refresh <span>↻</span></button>
            </div>
            <p className="accounts-intro">Read-only totals of posted transactions by expense category. Money out and money in are the amounts as posted (including any HST). HST and before-HST totals include only transactions whose tax treatment is known; transactions with undetermined tax are counted separately and never treated as zero. Transfers you have confirmed are shown on their own row; transfers that are unconfirmed, or to accounts you have not registered, stay in the category rows, so these remain cash-flow totals, not income or expenses. Nothing here decides whether HST is recoverable.</p>
            <div className="summary-filter">
              <label>From<input type="date" aria-label="Summary from date" value={summaryRange.from} onChange={(e) => setSummaryRange({ ...summaryRange, from: e.target.value })} /></label>
              <label>To<input type="date" aria-label="Summary to date" value={summaryRange.to} onChange={(e) => setSummaryRange({ ...summaryRange, to: e.target.value })} /></label>
              <button className="primary-button" onClick={() => void summaryLoader.current?.show(summaryRange)} disabled={!serviceOnline || visibleSummary.loading || !!summaryRangeProblem}>Show summary</button>
              <button className="subtle-button" onClick={() => { setSummaryRange({ from: "", to: "" }); void summaryLoader.current?.show({ from: "", to: "" }); }} disabled={!serviceOnline || visibleSummary.loading}>All dates</button>
            </div>
            {summaryRangeProblem && <div className="detail-empty register-error">{summaryRangeProblem}</div>}
            {summaryMessage && <div className={`detail-empty ${visibleSummary.error ? "register-error" : ""}`}>{summaryMessage}</div>}
            {!!visibleSummary.data?.transaction_count && (
              <div className="summary-meta">{`Showing ${rangeLabel(visibleSummary.data)} · ${visibleSummary.data.transaction_count} posted transactions${visibleSummary.data.amount_unknown_count ? ` · ${visibleSummary.data.amount_unknown_count} without a recorded amount (not included in totals)` : ""}`}</div>
            )}
            {!!visibleSummary.data && !!candidateNotice(visibleSummary.data) && <div className="detail-empty summary-notice">{candidateNotice(visibleSummary.data)}</div>}
            {visibleSummary.data?.currencies.map((group) => (
              <div className="register-scroll summary-block" role="region" aria-label={`Category summary ${group.currency}`} tabIndex={0} key={group.currency}>
                <table className="register-table summary-table">
                  <caption>{group.currency}</caption>
                  <thead><tr>{SUMMARY_COLUMNS.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
                  <tbody>
                    {group.categories.map((category) => (
                      <tr key={category.category_id ?? "uncategorized"}>{toSummaryRow(category, group.currency, summaryCategoryLabel(category)).map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</tr>
                    ))}
                    {group.transfers && <tr className="summary-transfers">{toSummaryRow(group.transfers, group.currency, "Confirmed transfers").map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</tr>}
                    <tr className="summary-total">{toSummaryRow(group.totals, group.currency, "Total").map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</tr>
                  </tbody>
                </table>
              </div>
            ))}
          </section>

          <section className="register-section" id="period-summary">
            <div className="section-heading-row">
              <div><span className="eyebrow">{selectedScope?.name?.toUpperCase() ?? "SCOPE"} · POSTED LEDGER · REPORT</span><h2>Period summary</h2></div>
              <button className="subtle-button" onClick={() => void periodLoader.current?.reload()} disabled={!serviceOnline || visiblePeriod.loading}>Refresh <span>↻</span></button>
            </div>
            <p className="accounts-intro">The Category summary's figures by calendar month or year of the transaction date. Confirmed transfers are shown on their own row, and HST totals include only transactions whose tax is known. Unconfirmed transfers stay in their periods, so these remain cash-flow totals, not income or expenses. Months or years with no posted transactions are not listed.</p>
            <div className="summary-filter">
              <label>Group by<select aria-label="Group by" value={periodRange.period} onChange={(e) => setPeriodRange({ ...periodRange, period: e.target.value as Period })}>
                <option value="month">Month</option>
                <option value="year">Year</option>
              </select></label>
              <label>From<input type="date" aria-label="Period from date" value={periodRange.from} onChange={(e) => setPeriodRange({ ...periodRange, from: e.target.value })} /></label>
              <label>To<input type="date" aria-label="Period to date" value={periodRange.to} onChange={(e) => setPeriodRange({ ...periodRange, to: e.target.value })} /></label>
              <button className="primary-button" onClick={() => void periodLoader.current?.show(periodRange)} disabled={!serviceOnline || visiblePeriod.loading || !!periodRangeProblem}>Show periods</button>
              <button className="subtle-button" aria-label="Period summary: all dates" onClick={() => { const all = { ...periodRange, from: "", to: "" }; setPeriodRange(all); void periodLoader.current?.show(all); }} disabled={!serviceOnline || visiblePeriod.loading}>All dates</button>
            </div>
            {periodRangeProblem && <div className="detail-empty register-error">{periodRangeProblem}</div>}
            {periodMessage && <div className={`detail-empty ${visiblePeriod.error ? "register-error" : ""}`}>{periodMessage}</div>}
            {!!visiblePeriod.data?.transaction_count && (
              <div className="summary-meta">{`Showing ${visiblePeriod.data.period === "year" ? "years" : "months"} · ${rangeLabel(visiblePeriod.data)} · ${visiblePeriod.data.transaction_count} posted transactions${visiblePeriod.data.amount_unknown_count ? ` · ${visiblePeriod.data.amount_unknown_count} without a recorded amount (not included in totals)` : ""}`}</div>
            )}
            {!!visiblePeriod.data && !!candidateNotice(visiblePeriod.data, "period rows") && <div className="detail-empty summary-notice">{candidateNotice(visiblePeriod.data, "period rows")}</div>}
            {visiblePeriod.data?.currencies.map((group) => (
              <div className="register-scroll summary-block" role="region" aria-label={`Period summary ${group.currency}`} tabIndex={0} key={group.currency}>
                <table className="register-table summary-table">
                  <caption>{group.currency}</caption>
                  <thead><tr>{PERIOD_COLUMNS.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
                  <tbody>
                    {group.periods.map((row) => (
                      <tr key={row.period ?? "no-date"}>{toSummaryRow(row, group.currency, periodLabel(row.period)).map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</tr>
                    ))}
                    {group.transfers && <tr className="summary-transfers">{toSummaryRow(group.transfers, group.currency, "Confirmed transfers").map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</tr>}
                    <tr className="summary-total">{toSummaryRow(group.totals, group.currency, "Total").map((cell, index) => <td key={index} className={index >= 1 ? "amount" : ""}>{cell}</td>)}</tr>
                  </tbody>
                </table>
              </div>
            ))}
          </section>

          <footer className="safety-footer"><span className="shield">◆</span> Imported files are treated as data only and are never executed. Unreadable documents remain in the review queue.</footer>
        </>}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);

