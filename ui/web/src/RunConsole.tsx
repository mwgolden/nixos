// The run console: a drawer at the bottom of every page with a tab per
// run started from here, streaming each run's output as it comes (GET
// /api/runs/{id}/stream). Output keeps Ansible's colours by line, PLAY
// RECAP becomes a row per host (a click shows only that host's lines),
// and the log can be followed, searched, copied and downloaded. The run
// page (#/runs/<id>) shows the same run with its task grid.
//
// The console also says which hosts its runs are touching, for the
// topology: running, then ok or failed when the host's recap arrives.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type Run, type RunEvent } from "./api";
import { useCan } from "./Role";

export type HostActivity = "running" | "ok" | "failed";

/** One run, streamed. */
export function useRunStream(id: string) {
  const [run, setRun] = useState<Run | null>(null);
  const [output, setOutput] = useState("");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [error, setError] = useState<Error | null>(null);
  useEffect(() => {
    setRun(null);
    setOutput("");
    setEvents([]);
    setError(null);
    api.run(id).then(setRun).catch(setError);
    const source = new EventSource(api.streamUrl(id));
    source.addEventListener("update", (msg) => {
      const data = JSON.parse((msg as MessageEvent).data);
      if (data.output) setOutput((o) => o + data.output);
      if (data.events?.length) setEvents((ev) => ev.concat(data.events));
      if (data.run) setRun(data.run);
    });
    source.addEventListener("end", () => source.close());
    source.onerror = () => {
      // The browser retries on its own; once the run is over there's nothing more.
      api.run(id).then((r) => {
        setRun(r);
        if (r.finished) source.close();
      }).catch((e) => {
        setError(e);
        source.close();
      });
    };
    return () => source.close();
  }, [id]);
  return { run, output, events, error, setRun };
}

export function duration(r: Run) {
  const end = r.finished ? new Date(r.finished).getTime() : Date.now();
  const s = Math.max(0, Math.round((end - new Date(r.started).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

const going = (r: Run | null) => r?.status === "running" || r?.status === "cancelling";

/** Each host's state in a run, from its events: running until its recap, then ok or failed. */
export function activityOf(events: RunEvent[], run: Run | null): Map<string, HostActivity> {
  const out = new Map<string, HostActivity>();
  for (const e of events) {
    if (e.host && (e.type === "start" || e.type === "result")) {
      if (out.get(e.host) !== "failed") out.set(e.host, e.type === "result" && (e.status === "failed" || e.status === "unreachable") && !e.ignored ? "failed" : "running");
    }
    if (e.type === "stats" && e.hosts) {
      for (const [h, s] of Object.entries(e.hosts)) out.set(h, (s.failures || s.unreachable) ? "failed" : "ok");
    }
  }
  if (run && !going(run)) {
    // Cut off before the recap: a host still "running" didn't finish.
    for (const [h, a] of out) if (a === "running") out.set(h, run.status === "succeeded" ? "ok" : "failed");
  }
  return out;
}

// The output, by line.

type Kind = "ok" | "changed" | "failed" | "skipped" | "head" | "recap" | "muted" | "plain";
interface Line { text: string; kind: Kind; host: string | null }
interface Block { head: Line | null; lines: Line[] }

const RESULT = /^(ok|changed|fatal|failed|skipping|unreachable|included)(:| \[)\s*\[?([^\]\s:]+)\]?/;

function classify(text: string): Line {
  const m = RESULT.exec(text);
  if (m) {
    const kind: Kind = m[1] === "ok" || m[1] === "included" ? "ok" : m[1] === "changed" ? "changed" : m[1] === "skipping" ? "skipped" : "failed";
    return { text, kind, host: m[3] };
  }
  if (/^(PLAY|TASK|RUNNING HANDLER) \[/.test(text) || text.startsWith("PLAY RECAP")) return { text, kind: "head", host: null };
  const recap = /^(\S+)\s+:\s+ok=\d+/.exec(text);
  if (recap) return { text, kind: /(failed|unreachable)=[1-9]/.test(text) ? "failed" : /changed=[1-9]/.test(text) ? "changed" : "recap", host: recap[1] };
  if (/^\.\.\.ignoring|^\[WARNING\]|^\[DEPRECATION/.test(text)) return { text, kind: "muted", host: null };
  if (/^(ERROR!|\[ERROR\])/.test(text)) return { text, kind: "failed", host: null };
  return { text, kind: "plain", host: null };
}

/** Lines grouped under their PLAY or TASK header; a result's following lines (its JSON) take its host. */
function blocks(output: string): Block[] {
  const out: Block[] = [{ head: null, lines: [] }];
  let last: Line | null = null;
  for (const raw of output.split("\n")) {
    const line = classify(raw);
    if (line.kind === "head") {
      out.push({ head: line, lines: [] });
      last = null;
    } else {
      if (line.kind === "plain" && last && raw.trim() !== "") {
        line.host = last.host;
        if (last.kind === "failed") line.kind = "failed";
      }
      if (line.host && line.kind !== "plain") last = line;
      out[out.length - 1].lines.push(line);
    }
  }
  return out;
}

function Output({ output, host, search, follow, placeholder }: {
  output: string; host: string | null; search: string; follow: boolean; placeholder: string;
}) {
  const ref = useRef<HTMLPreElement>(null);
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    const lines: Line[] = [];
    for (const b of blocks(output)) {
      const keep = b.lines.filter((l) => (!host || l.host === host) && (!q || l.text.toLowerCase().includes(q)));
      const headHit = !!b.head && !!q && !host && b.head.text.toLowerCase().includes(q);
      if (b.head && (keep.length || headHit || (!host && !q))) lines.push(b.head);
      lines.push(...keep);
    }
    return lines;
  }, [output, host, search]);
  useEffect(() => {
    const el = ref.current;
    if (el && follow) el.scrollTop = el.scrollHeight;
  }, [shown, follow]);
  const q = search.trim();
  const mark = (text: string) => {
    if (!q) return text;
    const i = text.toLowerCase().indexOf(q.toLowerCase());
    return i < 0 ? text : <>{text.slice(0, i)}<mark>{text.slice(i, i + q.length)}</mark>{text.slice(i + q.length)}</>;
  };
  return (
    <pre className="run-log" ref={ref} tabIndex={0} aria-label="Run output">
      {output === "" ? <span className="muted">{placeholder}</span>
        : shown.length === 0 ? <span className="muted">No lines match.</span>
        : shown.map((l, i) => <span key={i} className={`l-${l.kind}`}>{mark(l.text)}{"\n"}</span>)}
    </pre>
  );
}

/** PLAY RECAP as a row per host. */
function Recap({ events, host, onHost }: { events: RunEvent[]; host: string | null; onHost: (h: string | null) => void }) {
  const stats = [...events].reverse().find((e) => e.type === "stats")?.hosts;
  if (!stats || !Object.keys(stats).length) return null;
  const cols = ["ok", "changed", "unreachable", "failures", "skipped"] as const;
  return (
    <div className="table-wrap recap">
      <table>
        <thead><tr><th>Host</th>{cols.map((c) => <th key={c} className="num">{c === "failures" ? "failed" : c}</th>)}</tr></thead>
        <tbody>
          {Object.entries(stats).map(([h, s]) => (
            <tr key={h} className={host === h ? "selected" : undefined} onClick={() => onHost(host === h ? null : h)}
                tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter") onHost(host === h ? null : h); }}
                aria-label={`Show only ${h}'s lines`}>
              <td><code>{h}</code></td>
              {cols.map((c) => (
                <td key={c} className={`num${(s[c] ?? 0) > 0 && (c === "failures" || c === "unreachable") ? " bad" : (s[c] ?? 0) > 0 && c === "changed" ? " changed" : ""}`}>
                  {s[c] ?? 0}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** What a deploy changed in each host's application settings (docs/plans/completed/APP-SETTINGS.md), from the run's events. */
function AppSettingsChanges({ events, host }: { events: RunEvent[]; host: string | null }) {
  const byHost = new Map<string, string[]>();
  for (const e of events) {
    const c = e.app_settings;
    if (c?.changed && (!host || c.host === host)) byHost.set(c.host, c.lines);
  }
  if (!byHost.size) return null;
  return (
    <div className="app-settings-changes">
      {[...byHost].map(([h, lines]) => (
        <details key={h} className="small" open={byHost.size === 1}>
          <summary><code>{h}</code>: application settings, {lines.length} change{lines.length === 1 ? "" : "s"}</summary>
          <pre className="app-settings-diff">{lines.join("\n")}</pre>
        </details>
      ))}
    </div>
  );
}

/** One run in full, streamed: for the console. */
export function RunView({ id, compact, onActivity }: {
  id: string; compact?: boolean; onActivity?: (id: string, a: Map<string, HostActivity>, run: Run | null) => void;
}) {
  const stream = useRunStream(id);
  const { run, events, error } = stream;
  // Report which hosts this run touches whenever its events or state change.
  useEffect(() => { onActivity?.(id, activityOf(events, run), run); }, [id, events, run, onActivity]);
  if (error) return <div className="notice error" role="alert">{error.message}</div>;
  if (!run) return <p className="muted">Loading…</p>;
  return <RunDetails {...stream} run={run} compact={compact} />;
}

/** A run's header, recap, log and the log's tools. Used by the console and the run page. */
export function RunDetails({ run, output, events, setRun, compact, head = true }: {
  run: Run; output: string; events: RunEvent[]; setRun: (r: Run) => void; compact?: boolean; head?: boolean;
}) {
  const [host, setHost] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [follow, setFollow] = useState(true);
  const [stopError, setStopError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [, tick] = useState(0);
  const canOperate = useCan("operator");
  const live = going(run);
  // While it runs, redraw each second for the elapsed time.
  useEffect(() => {
    if (!live) return;
    const t = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => window.clearInterval(t);
  }, [live]);

  const hosts = [...new Set(events.filter((e) => e.host).map((e) => e.host!))];
  const stop = () => {
    setStopError(null);
    api.cancelRun(run.id).then(setRun).catch((e: Error) => setStopError(e.message));
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([output], { type: "text/plain" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `${run.id}.txt` });
    a.click();
    URL.revokeObjectURL(url);
  };
  const copy = () => navigator.clipboard?.writeText(output).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });

  return (
    <div className={`run-view${compact ? " compact" : ""}`}>
      {head && (
        <div className="run-head">
          <div className="muted small">
            <code>{run.playbook}</code> · {live ? "running for" : "took"} {duration(run)}
            {run.user && <> · by {run.user}</>}
            {hosts.length > 0 && <> · {hosts.length} host{hosts.length === 1 ? "" : "s"}</>}
            {run.release && <> · release <code>{run.release.tag}</code> (<code>{run.release.commit.slice(0, 12)}</code>)</>}
            {run.rc !== null && <> · exit {run.rc}</>}
          </div>
          <div className="muted small run-command"><code title="The command line, with no secrets in it">{run.command.join(" ")}</code></div>
          {live && canOperate && (
            <button className="small-button danger" onClick={stop} disabled={run.status === "cancelling"}
                    title="Interrupts the run after the task it's on">
              {run.status === "cancelling" ? "Stopping…" : "Stop"}
            </button>
          )}
        </div>
      )}
      {stopError && <div className="notice error" role="alert">{stopError}</div>}
      {head && run.hint && <div className="notice error" role="alert">{run.hint.message}</div>}
      {run.then && (
        <div className={`notice small ${run.then_error ? "error" : run.then_result ? (run.status === "succeeded" ? "ok-notice" : "warn") : "warn"}`}>
          Then: {run.then}. {run.then_error ? `It failed: ${run.then_error}` : run.then_result ?? "Waits for the run to succeed."}
        </div>
      )}
      <Recap events={events} host={host} onHost={setHost} />
      <AppSettingsChanges events={events} host={host} />
      <div className="log-tools">
        <label className="check small"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow</label>
        <input type="search" placeholder="Search the output" value={search} onChange={(e) => setSearch(e.target.value)}
               aria-label="Search the output" />
        {host && <span className="badge run">only {host} <button className="link-button" onClick={() => setHost(null)} aria-label="Show every host">×</button></span>}
        <span className="spacer" />
        <button className="small-button" onClick={copy} disabled={!output}>{copied ? "Copied" : "Copy"}</button>
        <button className="small-button" onClick={download} disabled={!output}>Download .txt</button>
      </div>
      <Output output={output} host={host} search={search} follow={follow}
              placeholder={live ? "Starting…" : "(no output)"} />
    </div>
  );
}

// The drawer.

interface Console {
  open: (id: string) => void;
  finished: number; // how many of the console's runs have finished: a page can reload when it changes
  activity: Map<string, HostActivity>; // by host id (<network>.<host>), newest run last
}

export const RunConsoleContext = createContext<Console | null>(null);
export const useRunConsole = () => useContext(RunConsoleContext);

const HEIGHT_KEY = "nixlab.consoleHeight";

export function RunConsoleProvider({ children }: { children: ReactNode }) {
  const [tabs, setTabs] = useState<string[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [full, setFull] = useState(false);
  const [height, setHeight] = useState(() => Number(localStorage.getItem(HEIGHT_KEY)) || 340);
  const [runs, setRuns] = useState<Record<string, { act: Map<string, HostActivity>; run: Run | null }>>({});

  const open = useCallback((id: string) => {
    setTabs((t) => (t.includes(id) ? t : [...t, id]));
    setActive(id);
    setCollapsed(false);
  }, []);
  const close = (id: string) => {
    setTabs((t) => {
      const next = t.filter((x) => x !== id);
      if (active === id) setActive(next[next.length - 1] ?? null);
      return next;
    });
    setRuns(({ [id]: _, ...rest }) => rest);
  };
  const onActivity = useCallback((id: string, act: Map<string, HostActivity>, run: Run | null) => {
    setRuns((r) => ({ ...r, [id]: { act, run } }));
  }, []);
  const activity = useMemo(() => {
    const out = new Map<string, HostActivity>();
    for (const id of tabs) for (const [h, a] of runs[id]?.act ?? []) out.set(h, a);
    return out;
  }, [tabs, runs]);
  const finished = useMemo(() => tabs.filter((id) => runs[id]?.run?.finished).length, [tabs, runs]);
  const value = useMemo(() => ({ open, activity, finished }), [open, activity, finished]);

  const startResize = (e: React.PointerEvent) => {
    e.preventDefault();
    const y0 = e.clientY, h0 = height;
    const move = (ev: PointerEvent) => setHeight(Math.max(160, Math.min(window.innerHeight - 80, h0 + y0 - ev.clientY)));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setHeight((h) => { localStorage.setItem(HEIGHT_KEY, String(h)); return h; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const shown = tabs.length > 0;
  const space = !shown ? 0 : collapsed ? 44 : full ? 0 : height;
  return (
    <RunConsoleContext.Provider value={value}>
      <div style={{ paddingBottom: space }}>{children}</div>
      {shown && (
        <section className={`run-console${collapsed ? " collapsed" : ""}${full ? " full" : ""}`}
                 style={full || collapsed ? undefined : { height }} aria-label="Run console">
          {!collapsed && !full && (
            <div className="console-resize" role="separator" aria-orientation="horizontal" aria-label="Resize the console"
                 onPointerDown={startResize} />
          )}
          <div className="console-bar">
            <div className="console-tabs" role="tablist">
              {tabs.map((id) => {
                const r = runs[id]?.run;
                return (
                  <span key={id} className="console-tab" role="presentation">
                    <button role="tab" aria-selected={id === active} onClick={() => { setActive(id); setCollapsed(false); }}>
                      <span className={`dot ${r ? `run-${r.status}` : ""}`} aria-hidden />
                      {r ? consoleTitle(r) : "Run"}
                      {r && <span className="visually-hidden"> ({r.status})</span>}
                    </button>
                    <button className="tab-close" onClick={() => close(id)} aria-label="Close this run's tab"
                            disabled={!!r && going(r)} title={r && going(r) ? "It's still running; stop it first or wait" : "Close"}>×</button>
                  </span>
                );
              })}
            </div>
            <span className="spacer" />
            {active && <a className="small" href={`#/runs/${active}`}>Run page</a>}
            <button className="small-button" onClick={() => setFull(!full)} aria-pressed={full}>{full ? "Dock" : "Full screen"}</button>
            <button className="small-button" onClick={() => setCollapsed(!collapsed)} aria-expanded={!collapsed}>
              {collapsed ? "Show" : "Hide"}
            </button>
          </div>
          {tabs.map((id) => (
            <div key={id} className="console-body" hidden={collapsed || id !== active}>
              <RunView id={id} compact onActivity={onActivity} />
            </div>
          ))}
        </section>
      )}
    </RunConsoleContext.Provider>
  );
}

const consoleTitle = (r: Run) => {
  const what = r.action.replace(/-/g, " ");
  return [what, r.host ?? r.network].filter(Boolean).join(" · ");
};
