import { useEffect, useState } from "react";
import { HELP, type HelpId } from "./help";

/** A "?" next to a complex control: click it to read what the control does; click again, elsewhere or Esc to close. */
export function HelpTip({ id }: { id: HelpId }) {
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
export function FirstUseTip({ id, seen, onSeen }: { id: HelpId; seen: ReadonlySet<string>; onSeen: (id: string) => void }) {
  if (seen.has(id)) return null;
  return (
    <div className="first-use-tip" role="note">
      <span className="tip-badge">New</span>
      <span><strong>{HELP[id].title}.</strong> {HELP[id].text}</span>
      <button type="button" className="subtle-button" onClick={() => onSeen(id)}>Got it</button>
    </div>
  );
}
