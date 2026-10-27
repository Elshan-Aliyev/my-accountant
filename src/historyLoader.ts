/** Import history for the selected accounting scope, ignoring any response that is no longer current. */
export type HistoryView<T> = { scopeId: string; items: T[]; loading: boolean };

export type HistoryLoader = {
  /** Show an empty, loading list for the new scope at once, then load its history. */
  switchScope: (scopeId: string) => Promise<void>;
  /** Reload the current scope's history. */
  load: () => Promise<void>;
};

export function createHistoryLoader<T>(
  fetchHistory: (scopeId: string, signal: AbortSignal) => Promise<T[]>,
  show: (view: HistoryView<T>) => void,
  reportError: (scopeId: string, error: unknown) => void = () => {},
): HistoryLoader {
  let currentScope = "";
  let latest = 0;
  let controller: AbortController | null = null;

  const load = async () => {
    if (!currentScope) return;
    const scopeId = currentScope;
    const request = ++latest;
    controller?.abort();
    const ownController = new AbortController();
    controller = ownController;
    // Only the most recent request for the still-selected scope may change what is shown;
    // aborting is best effort, because a response can already be on its way.
    const isCurrent = () => request === latest && scopeId === currentScope;
    try {
      const items = await fetchHistory(scopeId, ownController.signal);
      if (isCurrent()) show({ scopeId, items, loading: false });
    } catch (error) {
      if (isCurrent()) reportError(scopeId, error);
    }
  };

  return {
    switchScope(scopeId: string) {
      currentScope = scopeId;
      show({ scopeId, items: [], loading: true });
      return load();
    },
    load,
  };
}
