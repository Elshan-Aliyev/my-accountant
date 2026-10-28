/** Asking the user to confirm a consequential action (posting, deactivating an account). */

type ConfirmOptions = { title: string; kind: "warning"; okLabel: string; cancelLabel: string };
type Dependencies = {
  inDesktop: () => boolean;
  native: (message: string, options: ConfirmOptions) => Promise<boolean>;
  browser: (message: string) => boolean;
};

/**
 * In the installed desktop app, ``window.confirm`` returns true without showing anything (observed in Increment 9
 * acceptance), so the native dialog plugin asks instead. If that dialog cannot be shown, the action is cancelled.
 */
export async function confirmAction(message: string, deps: Dependencies): Promise<boolean> {
  if (!deps.inDesktop()) return deps.browser(message);
  try {
    return await deps.native(message, { title: "Accounting Intelligence", kind: "warning", okLabel: "Continue", cancelLabel: "Cancel" });
  } catch {
    return false;
  }
}
