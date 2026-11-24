/** Talking to the local backend: every call carries the per-launch token and goes only to the loopback address the
 * desktop shell handed over. */
import { errorDetailMessage } from "./accounts";

export type BackendConfig = { online: boolean; base_url: string | null; token: string | null; error: string | null };

/** A JSON call to the backend; a failed call throws with the server's readable message and its structured detail. */
export async function request<T>(config: BackendConfig, path: string, init?: RequestInit, invalidMessage?: string): Promise<T> {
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

/** A GET-style fetcher bound to the current backend config, for panels that load their own data. */
export type FetchJson = <T>(path: string, init?: RequestInit) => Promise<T>;

/** Development only (`python tools/demo.py`): a browser tab talks to a loopback backend given by the dev server.
 * Production builds have no such path: Vite replaces import.meta.env.DEV with false and drops this branch. */
export function devBackendConfig(): BackendConfig | null {
  const env = (import.meta as ImportMeta & { env?: Record<string, string | boolean | undefined> }).env;
  if (!env?.DEV || typeof env.VITE_BACKEND_URL !== "string" || typeof env.VITE_BACKEND_TOKEN !== "string") return null;
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(env.VITE_BACKEND_URL)) return null;  // loopback only
  return { online: true, base_url: env.VITE_BACKEND_URL, token: env.VITE_BACKEND_TOKEN, error: null };
}
