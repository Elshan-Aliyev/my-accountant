/** "Check for updates": the only time the app goes online, and only when the person clicks. The desktop shell fetches
 * the release manifest from GitHub, verifies the installer's signature against the key built into the app, stops the
 * local service and hands over to Windows Installer. This module holds the steps; the panel only shows them. */

export type UpdateState =
  | { kind: "idle" }
  | { kind: "checking" }
  | { kind: "current"; current: string }
  | { kind: "available"; current: string; version: string; notes: string | null }
  | { kind: "installing"; version: string }
  | { kind: "error"; message: string; retry?: UpdateState };

/** The desktop shell's commands (Tauri `invoke`). */
export type ShellCall = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

type UpdateInfo = { current: string; available: string | null; notes: string | null };

function message(reason: unknown, fallback: string): string {
  if (typeof reason === "string" && reason) return reason;  // the shell rejects with its own readable text
  if (reason instanceof Error && reason.message) return reason.message;
  return fallback;
}

export async function checkForUpdate(call: ShellCall): Promise<UpdateState> {
  try {
    const info = await call<UpdateInfo>("check_for_update");
    return info.available
      ? { kind: "available", current: info.current, version: info.available, notes: info.notes || null }
      : { kind: "current", current: info.current };
  } catch (reason) {
    return { kind: "error", message: message(reason, "The update check failed.") };
  }
}

export async function installUpdate(
  state: UpdateState,
  options: { call: ShellCall; confirm: (text: string) => Promise<boolean>; unsavedChanges: number },
): Promise<UpdateState> {
  if (state.kind !== "available") return state;
  const unsaved = options.unsavedChanges
    ? ` You have ${options.unsavedChanges} unsaved change${options.unsavedChanges === 1 ? "" : "s"} in the transaction register; they will be lost.`
    : "";
  const question = `Install version ${state.version}? The app will close, Windows will ask for permission, and the installer replaces the program. Your data stays where it is.${unsaved}`;
  if (!(await options.confirm(question))) return state;
  try {
    await options.call<void>("install_update", { version: state.version });
    return { kind: "installing", version: state.version };
  } catch (reason) {
    return { kind: "error", message: message(reason, "The update could not be installed."), retry: state };
  }
}

export function updateStatusText(state: UpdateState): string {
  switch (state.kind) {
    case "idle": return "The app never checks on its own. Checking contacts GitHub; nothing from your books is sent.";
    case "checking": return "Checking…";
    case "current": return `You have the latest version (${state.current}).`;
    case "available": return `Version ${state.version} is available (this is ${state.current}).`;
    case "installing": return `Installing ${state.version}. The app will close and Windows Installer will finish the update.`;
    case "error": return state.message;
  }
}
