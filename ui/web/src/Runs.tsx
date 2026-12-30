// Runs: starting playbooks, the history, and one run as it goes.

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useAsksCode, useCan } from "./Role";
import { api, ApiError, type Run, type RunEvent, type RunRequest } from "./api";
import { duration, RunDetails, useRunConsole, useRunStream } from "./RunConsole";

export const ACTION_LABELS: Record<string, string> = {
  validate: "Validate",
  diagram: "Redraw diagram",
  verify: "Verify",
  "deploy-network": "Deploy network",
  "deploy-host": "Deploy host",
  "destroy-host": "Destroy host",
  "remove-data-disk": "Remove data disks",
  "destroy-network": "Destroy network",
  "template-build": "Build template",
  "template-check": "Check template",
  "iso-build": "Build ISO",
  "iso-upload": "Upload ISO",
  "template-move": "Move to template",
  "template-update": "Update hosts on template",
  "snapshot-remove": "Remove snapshot",
  "snapshot-remove-old": "Remove old snapshots",
  "snapshot-rollback": "Roll back to snapshot",
  "test-unit": "Unit tests",
  "test-flake": "Nix flake check",
  "test-eval": "Host types on each template",
};

// Started again only from where they were started, which asks for the typed name and a code again.
const DESTRUCTIVE = new Set(["destroy-host", "destroy-network", "remove-data-disk", "template-build", "template-move", "template-update",
                                    "snapshot-remove", "snapshot-remove-old", "snapshot-rollback"]);

export function runTitle(r: Pick<Run, "action" | "network" | "host" | "template" | "snapshot" | "iso">) {
  const what = ACTION_LABELS[r.action] ?? r.action;
  const target = [r.network, r.host, r.template, r.snapshot, r.iso].filter(Boolean).join(" / ");
  return target ? `${what} · ${target}` : what;
}

export function StatusBadge({ status }: { status: Run["status"] }) {
  const cls = { succeeded: "ok", failed: "bad", running: "run", cancelling: "warn", cancelled: "warn", interrupted: "warn" }[status];
  return <span className={`badge ${cls}`}>{status}</span>;
}

function when(iso: string | null) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** Starts a run and shows it in the run console (or its page, outside one); shows why if it can't start. */
export function useStartRun() {
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const runConsole = useRunConsole();
  // The run it started, or null when it was refused (error says why).
  const start = async (request: RunRequest): Promise<Run | null> => {
    setStarting(true);
    setError(null);
    try {
      const run = await api.startRun(request);
      if (runConsole) runConsole.open(run.id);
      else window.location.hash = `#/runs/${run.id}`;
      return run;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return null;
    } finally {
      setStarting(false);
    }
  };
  return { start, error, starting, clear: () => setError(null) };
}

/** Asks for the name of what's about to be destroyed, as GitHub does, and a
 * fresh code from the authenticator app when the session asks for one. */
export function ConfirmDialog({
  title,
  name,
  children,
  action,
  onConfirm,
  onClose,
  blocked = false,
  keep = "Keep it",
}: {
  title: string;
  name: string;
  children?: ReactNode;
  action: string;
  blocked?: boolean; // nothing to do yet, such as a plan still loading
  keep?: string;
  onConfirm: (typed: string, code: string) => void;
  onClose: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [code, setCode] = useState("");
  const asksCode = useAsksCode();
  const ready = !blocked && typed === name && (!asksCode || code.trim().length >= 6);
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return (
    <dialog ref={ref} className="confirm" onClose={onClose} onCancel={onClose}>
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) onConfirm(typed, code.trim());
        }}
      >
        <h2>{title}</h2>
        {children}
        <label>
          Type <code>{name}</code> to confirm
          <input autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} spellCheck={false} autoComplete="off" />
        </label>
        {asksCode && <label>
          A fresh code from your authenticator app
          <input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" maxLength={8}
                 autoComplete="one-time-code" />
        </label>}
        <div className="dialog-buttons">
          <button type="button" onClick={onClose}>{keep}</button>
          <button type="submit" className="danger" disabled={!ready}>{action}</button>
        </div>
      </form>
    </dialog>
  );
}

export function RunsPage() {
  const canOperate = useCan("operator");
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const { start, error: startError, starting } = useStartRun();
  useEffect(() => {
    let alive = true;
    const load = () =>
      api.runs().then((d) => alive && setRuns(d.runs)).catch((e) => alive && setError(e));
    load();
    const timer = window.setInterval(load, 3000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);
  return (
    <>
      <div className="page-head">
        <h1>Runs</h1>
        {canOperate && <button onClick={() => start({ action: "validate" })} disabled={starting}>Validate all networks</button>}
      </div>
      <p className="lede">Playbooks started from here, newest first. Runs from a terminal aren't listed, but they hold the same locks.</p>
      {startError && <div className="notice error" role="alert">{startError}</div>}
      {error && <div className="notice error" role="alert">{error.message}</div>}
      {runs && runs.length === 0 && <p>No runs yet.</p>}
      {runs && runs.length > 0 && <RunTable runs={runs} />}
    </>
  );
}

export function RunTable({ runs }: { runs: Run[] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Run</th><th>By</th><th>Started</th><th>Took</th><th>Status</th></tr></thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id}>
              <td><a href={`#/runs/${r.id}`}>{runTitle(r)}</a></td>
              <td>{r.user ?? <span className="muted">–</span>}</td>
              <td>{when(r.started)}</td>
              <td className="num">{duration(r)}</td>
              <td><StatusBadge status={r.status} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface Cell { status: string; changed: boolean; msg?: string | null; ignored?: boolean }

/** Tasks in order, hosts in order of first appearance, and each cell's latest result. */
function grid(events: RunEvent[]) {
  const tasks: { id: string; name: string; play: string }[] = [];
  const hosts: string[] = [];
  const cells = new Map<string, Cell>();
  let play = "";
  for (const e of events) {
    if (e.type === "play") play = e.play ?? "";
    if ((e.type === "task" || e.type === "start") && e.task_id && !tasks.some((t) => t.id === e.task_id)) {
      tasks.push({ id: e.task_id, name: e.task ?? "", play });
    }
    if (e.host && (e.type === "start" || e.type === "result") && !hosts.includes(e.host)) hosts.push(e.host);
    if (e.type === "start" && e.task_id && e.host) cells.set(`${e.task_id} ${e.host}`, { status: "running", changed: false });
    if (e.type === "result" && e.task_id && e.host) {
      cells.set(`${e.task_id} ${e.host}`, { status: e.status ?? "ok", changed: !!e.changed, msg: e.msg, ignored: e.ignored });
    }
  }
  // Tasks that ran on no host (all skipped by a condition before starting) stay out.
  const used = tasks.filter((t) => hosts.some((h) => cells.has(`${t.id} ${h}`)));
  return { tasks: used, hosts, cells };
}

export function RunPage({ id }: { id: string }) {
  const canOperate = useCan("operator");
  const { run, output, events, error, setRun } = useRunStream(id);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [showDone, setShowDone] = useState(false);
  const { start, error: startError, starting } = useStartRun();

  const g = useMemo(() => grid(events), [events]);
  const failures = events.filter((e) => e.type === "result" && (e.status === "failed" || e.status === "unreachable") && !e.ignored);
  const going = run?.status === "running" || run?.status === "cancelling";
  const rows = showDone || going ? g.tasks : g.tasks.filter((t) => g.hosts.some((h) => {
    const c = g.cells.get(`${t.id} ${h}`);
    return c && (c.changed || c.status === "failed" || c.status === "unreachable");
  }));

  if (error) {
    return <div className="notice error" role="alert">{error instanceof ApiError && error.status === 404 ? "There's no such run." : error.message}</div>;
  }
  if (!run) return <p className="muted">Loading…</p>;

  const cancel = async () => {
    setCancelError(null);
    try {
      setRun(await api.cancelRun(run.id));
    } catch (e) {
      setCancelError(e instanceof Error ? e.message : String(e));
    }
  };
  const again = () =>
    start({ action: run.action, network: run.network ?? undefined, host: run.host ?? undefined,
            template: run.template ?? undefined, iso: run.iso ?? undefined, options: run.options });

  return (
    <>
      <p className="crumbs">
        <a href="#/runs">Runs</a>
        {run.network && <> · <a href={`#/networks/${run.network}`}>{run.network}</a></>}
      </p>
      <div className="page-head">
        <h1>{runTitle(run)}</h1>
        <div className="section-tools">
          <StatusBadge status={run.status} />
          {going && canOperate && <button onClick={cancel} disabled={run.status === "cancelling"}>{run.status === "cancelling" ? "Stopping…" : "Cancel"}</button>}
          {!going && canOperate && !DESTRUCTIVE.has(run.action) && <button onClick={again} disabled={starting}>Run again</button>}
        </div>
      </div>
      <p className="muted small">
        <code>{run.command.join(" ")}</code>{run.user && <> · by {run.user}</>} · started {when(run.started)} · {going ? "running for" : "took"} {duration(run)}
        {run.rc !== null && <> · exit {run.rc}</>}
      </p>
      {(run.release || run.network_files) && (
        <p className="muted small">
          {run.release
            ? <>Network files: release <code>{run.release.tag}</code> <span className="code-name">{run.release.code_name}</span>{" "}
                (<code>{run.release.commit.slice(0, 12)}</code>) · code <code>{(run.code_commit ?? "").slice(0, 12)}</code>
                {run.code_dirty && " with uncommitted changes"}</>
            : <>Network files: <code>{run.network_files}</code>, not a repository</>}
        </p>
      )}
      {(run.warnings ?? []).map((w, i) => <div key={i} className="notice warn">{w}</div>)}
      {run.hint && <div className="notice error" role="alert">{run.hint.message}</div>}
      {startError && <div className="notice error" role="alert">{startError}</div>}
      {cancelError && <div className="notice error" role="alert">{cancelError}</div>}
      {(run.status === "cancelled" || run.status === "interrupted") && (
        <div className="notice warn">
          This run was {run.status === "cancelled" ? "cancelled" : "cut off when the server stopped"}. Ansible can't promise where it stopped, so
          some hosts may be half-changed. Running the same {DESTRUCTIVE.has(run.action) ? "action" : "deploy"} again converges them.
        </div>
      )}
      {failures.length > 0 && (
        <section className="messages error">
          <h3>Failed</h3>
          <ul>{failures.map((e) => <li key={e.seq}><strong>{e.host}</strong> · {e.task}: {e.msg ?? e.status}</li>)}</ul>
        </section>
      )}

      <section>
        <div className="section-head">
          <h2>Tasks</h2>
          {!going && g.tasks.length > 0 && (
            <label className="small muted check">
              <input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} /> Show unchanged tasks
            </label>
          )}
        </div>
        {g.tasks.length === 0 ? (
          <p className="muted">{going ? "Waiting for the first task…" : "No tasks ran."}</p>
        ) : rows.length === 0 ? (
          <p className="muted">Nothing changed and nothing failed ({g.tasks.length} tasks, with skipped ones).</p>
        ) : (
          <div className="table-wrap grid-wrap">
            <table className="run-grid">
              <thead><tr><th>Task</th>{g.hosts.map((h) => <th key={h} className="host">{h}</th>)}</tr></thead>
              <tbody>
                {rows.map((t, i) => (
                  <tr key={t.id}>
                    <td className="task">
                      {(i === 0 || rows[i - 1].play !== t.play) && <span className="play">{t.play}</span>}
                      {t.name}
                    </td>
                    {g.hosts.map((h) => {
                      const c = g.cells.get(`${t.id} ${h}`);
                      const cls = !c ? "none" : c.status === "ok" && c.changed ? "changed" : c.ignored ? "ignored" : c.status;
                      const label = !c ? "" : cls === "changed" ? "changed" : cls === "ignored" ? "failed, ignored" : c.status;
                      return <td key={h} className={`cell ${cls}`} title={c?.msg ?? label}>{label}</td>;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section>
        <h2>Output</h2>
        <RunDetails run={run} output={output} events={events} setRun={setRun} head={false} />
      </section>
    </>
  );
}
