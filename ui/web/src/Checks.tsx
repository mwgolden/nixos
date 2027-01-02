// What the server's checks found (ui/server/checks.py;
// docs/plans/SCHEDULED-CHECKS.md): one read of GET /api/checks a minute,
// shared by every component through ChecksProvider and useChecks, and the
// header's "Needs attention" list. Reading the record runs no check.

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type CheckItem, type ChecksView, type SiteResult } from "./api";
import { attention, bySubject, countText, seenAgo } from "./checks";
import { useCan } from "./Role";

const POLL_MS = 60_000;

interface Checks {
  view: ChecksView | null;
  error: string | null;
  reload: () => void;
  set: (view: ChecksView) => void; // a POST's answer, the new state
}

const ChecksContext = createContext<Checks>({ view: null, error: null, reload: () => undefined, set: () => undefined });

export function ChecksProvider({ children }: { children: React.ReactNode }) {
  const [view, setView] = useState<ChecksView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    const read = () => api.checks()
      .then((v) => { if (alive) { setView(v); setError(null); } })
      .catch((e) => { if (alive) setError(e.message); });
    read();
    const timer = window.setInterval(read, POLL_MS);
    return () => { alive = false; window.clearInterval(timer); };
  }, [tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return <ChecksContext.Provider value={{ view, error, reload, set: setView }}>{children}</ChecksContext.Provider>;
}

export const useChecks = () => useContext(ChecksContext);

/** The header's count of what needs attention, opening the list grouped by subject. */
export function HeaderChecks() {
  const { view, error, set } = useChecks();
  const canDismiss = useCan("operator");
  const [failed, setFailed] = useState<string | null>(null);
  if (error && !view) return <span className="muted small" title={error}>Checks couldn't be read</span>;
  const items = attention(view);
  if (!view || !items.length) return null;
  const now = view.now;
  const dismiss = (check: string, id: string) =>
    api.dismissCheckItem(check, id).then((v) => { set(v); setFailed(null); }).catch((e) => setFailed(e.message));
  const worst = items.some((i) => i.severity === "bad") ? "bad" : "warn";
  return (
    <details className={`check-attention ${worst}`}>
      <summary>Needs attention: {countText(items)}</summary>
      <div className="check-list" role="region" aria-label="What needs attention">
        {failed && <p className="notice error flush" role="alert">{failed}</p>}
        {bySubject(items).map((g) => (
          <section key={g.subject}>
            <h4>{g.label}</h4>
            <ul>
              {g.items.map((i) => (
                <li key={`${i.check}:${i.id}`} className={`check-item ${i.severity}`}>
                  <span className={`badge ${i.severity}`}>{i.severity === "bad" ? "problem" : "warning"}</span>
                  <span className="check-text">
                    {i.link ? <a href={i.link}>{i.text}</a> : i.text}
                    <span className="muted small"> · seen {seenAgo(i.since, now)}
                      {i.stale_from !== undefined && <>, from the check's last good run {seenAgo(i.stale_from, now)}</>}</span>
                  </span>
                  {canDismiss && !i.id.endsWith(":overdue") && (
                    <button className="small-button" onClick={() => dismiss(i.check, i.id)}
                            title="Hide it while it says the same; it shows again if it changes">Dismiss</button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))}
        <p className="muted small flush"><a href="#/admin/checks">Every check, and what's dismissed</a></p>
      </div>
    </details>
  );
}

/** The checks' items about one thing (a host, in its panel), each with its
 * severity, when it was first seen, and Dismiss for operators. Nothing when
 * there are none. */
export function CheckNotes({ items, className = "" }: { items: CheckItem[]; className?: string }) {
  const { view, set } = useChecks();
  const canDismiss = useCan("operator");
  const [failed, setFailed] = useState<string | null>(null);
  if (!items.length || !view) return null;
  const worst = items.some((i) => i.severity === "bad") ? "error" : items.some((i) => i.severity === "warn") ? "warn" : "";
  return (
    <div className={`notice ${worst} check-notes ${className}`}>
      <ul>
        {items.map((i) => (
          <li key={`${i.check}:${i.id}`}>
            {i.text} <span className="muted small">Seen {seenAgo(i.since, view.now)}.</span>
            {canDismiss && !i.id.endsWith(":overdue") && (
              <> <button className="small-button" onClick={() => api.dismissCheckItem(i.check, i.id)
                .then((v) => { set(v); setFailed(null); }).catch((e) => setFailed(e.message))}
                          title="Hide it while it says the same; it shows again if it changes">Dismiss</button></>
            )}
          </li>
        ))}
      </ul>
      {failed && <p className="flush" role="alert">{failed}</p>}
    </div>
  );
}

/** Each proxy site's last result, read again whenever the sites check has run. */
export function useSiteResults(): Record<string, SiteResult> {
  const { view } = useChecks();
  const ranAt = view?.checks.find((c) => c.name === "sites")?.ran_at ?? null;
  const [sites, setSites] = useState<Record<string, SiteResult>>({});
  useEffect(() => {
    let alive = true;
    api.checkSites().then((r) => { if (alive) setSites(r.sites); }).catch(() => undefined);
    return () => { alive = false; };
  }, [ranAt]);
  return sites;
}
