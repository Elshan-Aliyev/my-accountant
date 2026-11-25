import { invoke } from "@tauri-apps/api/core";
import { useState } from "react";
import { checkForUpdate, installUpdate, updateStatusText, type UpdateState } from "./updates";

/** Preferences → Updates. Nothing happens until the person clicks; the check is the app's only network request. */
export function UpdatesPanel({ inDesktop, unsavedChanges, confirm }: {
  inDesktop: boolean;
  unsavedChanges: number;
  confirm: (text: string) => Promise<boolean>;
}) {
  const [state, setState] = useState<UpdateState>({ kind: "idle" });
  const busy = state.kind === "checking" || state.kind === "installing";
  const offered = state.kind === "available" ? state : state.kind === "error" && state.retry?.kind === "available" ? state.retry : null;

  const check = async () => {
    setState({ kind: "checking" });
    setState(await checkForUpdate(invoke));
  };
  const install = async () => {
    if (!offered) return;
    setState(await installUpdate(offered, { call: invoke, confirm, unsavedChanges }));
  };

  return (
    <div className="account-form updates-panel">
      <h3>Updates</h3>
      {inDesktop ? <>
        <p className={`review-hint ${state.kind === "error" ? "register-error" : ""}`} role="status">{updateStatusText(state)}</p>
        {offered?.notes && <pre className="update-notes">{offered.notes}</pre>}
        <div className="button-row">
          <button type="button" className="subtle-button" onClick={() => void check()} disabled={busy}>Check for updates</button>
          {offered && <button type="button" className="primary-button" onClick={() => void install()} disabled={busy}>Install {offered.version}</button>}
        </div>
        <p className="review-hint">Updates are signed; the app refuses an installer that was not signed with its release key.</p>
      </> : <p className="review-hint">Updates are installed from the Windows desktop app.</p>}
    </div>
  );
}
