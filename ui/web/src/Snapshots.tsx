// The template moves' snapshots, on the Templates page (GET /api/snapshots,
// ui/server/template.py): each with its age, flagged once it's old;
// removing one, removing every one older than a number of days
// (playbooks/remove-snapshots.yaml), and rolling a host back to one
// (move-template.yaml -e rollback_snapshot=), which throws away what the VM
// wrote since. A move keeps its snapshot; nothing removes one automatically.

import { useContext, useEffect, useRef, useState } from "react";
import { api, type MoveSnapshot, type MoveSnapshots } from "./api";
import { DESTROY_OFF_TITLE, DestroyArmed } from "./Destroy";
import { useCan } from "./Role";
import { ConfirmDialog, useStartRun } from "./Runs";
import { ago, groupSnapshots } from "./templates";

const label = (s: MoveSnapshot) => (s.network ? `${s.network}.${s.host}` : s.host);
/** Copies a command, and says so. */
function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  const copy = () => navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false));
  return (
    <>
      <button className="small-button" onClick={copy} title={text}>{copied ? "Copied" : "Copy remove command"}</button>
      {copied === false && <div className="small"><code>{text}</code></div>}
    </>
  );
}

const days = (n: number | null) => (n === null ? "unknown" : n < 1 ? "less than a day" : `${Math.floor(n)} day${Math.floor(n) === 1 ? "" : "s"}`);

/** The snapshots, loaded by the Templates page so its tab can show their count. */
export function useSnapshots() {
  const [data, setData] = useState<MoveSnapshots | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  const load = () => {
    setLoading(true);
    api.snapshots().then((d) => { setData(d); setError(null); }).catch(setError).finally(() => setLoading(false));
  };
  useEffect(load, []);
  return { data, error, loading, load };
}

export function SnapshotsSection({ snapshots }: { snapshots: ReturnType<typeof useSnapshots> }) {
  const { data, error, loading, load } = snapshots;
  const [rollingBack, setRollingBack] = useState<MoveSnapshot | null>(null);
  const [pruning, setPruning] = useState(false);
  const { start, error: startError, starting } = useStartRun();
  const { armed, setArmed } = useContext(DestroyArmed);
  const isAdmin = useCan("admin");

  const remove = (s: MoveSnapshot) => {
    if (!window.confirm(`Remove ${s.name} from ${label(s)}? It can no longer be rolled back to that snapshot. The VM isn't changed.`)) return;
    start({ action: "snapshot-remove", network: s.network ?? undefined, host: s.host, snapshot: s.name });
  };

  return (
    <section>
      <div className="section-head">
        <h2>Move snapshots</h2>
        <div className="section-tools">
          {isAdmin && data && data.snapshots.some((s) => s.declared) && (
            <button onClick={() => setPruning(true)} disabled={starting}>Remove snapshots older than…</button>
          )}
          <button onClick={load} disabled={loading}>{loading ? "Reading…" : "Read again"}</button>
        </div>
      </div>
      <p className="muted small">
        Each move takes a snapshot of the VM's disks first and keeps it, so the host can be rolled back to how it was.
        Nothing removes them automatically. On LVM-thin storage a snapshot takes more of the pool as the VM writes, so
        remove them once a move has proved itself.
      </p>
      {error && <div className="notice error" role="alert">{error.message}</div>}
      {startError && <div className="notice error" role="alert">{startError}</div>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && !data.proxmox.available && <div className="notice warn">Proxmox can't be read: {data.proxmox.error}</div>}
      {data?.errors.map((m, i) => <div key={i} className="notice warn">{m}</div>)}
      {data && data.proxmox.available && isAdmin && !armed && data.snapshots.some((s) => s.declared) && (
        <p className="locked-note">Rolling back is locked. Turn on <strong>Allow destroy</strong>, at the top of the page, to
          use it.</p>
      )}
      {data && data.proxmox.available && (data.snapshots.length === 0 ? (
        <p>No move snapshots. A move or update takes one.</p>
      ) : (
        <div className="table-wrap">
          <table className="snapshots-table">
            <thead><tr><th>Host</th><th>Move</th><th>Generation</th><th>Taken</th><th>Actions</th></tr></thead>
            <tbody>
              {groupSnapshots(data.snapshots, label).map((s, i, all) => {
                const first = i === 0 || label(all[i - 1]) !== label(s);
                return (
                  <tr key={`${s.vmid}-${s.name}`} className={first ? "group-first" : "group-more"}>
                    <td>{first && <><code>{label(s)}</code><div className="muted small">VM {s.vmid}</div></>}</td>
                    <td className="wrap">
                      {s.to ? <>{!s.from ? "what it ran" : s.from === "its channel" ? "its channel" : <code>{s.from}</code>} to <code>{s.to}</code></> : <span className="muted">a move</span>}
                      <div className="muted small"><code>{s.name}</code></div>
                    </td>
                    <td className="num">{s.generation ?? <span className="muted">—</span>}</td>
                    <td>
                      {s.taken ? ago(s.taken * 1000, Date.now()) : "—"}
                      {s.old && <> <span className="badge warn" title={`Older than ${data.old_days} days`}>old</span></>}
                      {s.taken > 0 && <div className="muted small">{new Date(s.taken * 1000).toLocaleString()}</div>}
                    </td>
                    <td>
                      {isAdmin && s.declared ? (
                        <div className="snapshot-actions">
                          <button className="small-button" onClick={() => remove(s)} disabled={starting}>Remove</button>
                          <button className="small-button danger" onClick={() => setRollingBack(s)}
                                  disabled={starting || !armed} title={armed ? undefined : DESTROY_OFF_TITLE}>
                            Roll back…
                          </button>
                        </div>
                      ) : isAdmin ? (
                        <>
                          <CopyButton text={`qm delsnapshot ${s.vmid} ${s.name}`} />
                          <div className="muted small">Removed from a terminal</div>
                        </>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ))}
      {data && isAdmin && data.snapshots.some((s) => !s.declared) && (
        <p className="muted small">
          {[...new Set(data.snapshots.filter((s) => !s.declared).map(label))].map((n, i) => <span key={n}>{i > 0 && ", "}<code>{n}</code></span>)}{" "}
          isn't a host in the selected release's files, so its snapshots can't be removed here. Copy the command and run it on
          the Proxmox host.
        </p>
      )}

      {rollingBack && (
        <ConfirmDialog
          title={`Roll ${label(rollingBack)} back?`}
          name={rollingBack.host}
          action={`Roll back ${rollingBack.host}`}
          onClose={() => setRollingBack(null)}
          onConfirm={(typed, code) => {
            const s = rollingBack;
            setRollingBack(null);
            setArmed(false);
            start({ action: "snapshot-rollback", network: s.network ?? undefined, host: s.host, snapshot: s.name,
                    confirm: typed, code });
          }}
        >
          <p>
            This puts {rollingBack.host}'s disks back to <code>{rollingBack.name}</code>, taken{" "}
            {new Date(rollingBack.taken * 1000).toLocaleString()} ({ago(rollingBack.taken * 1000, Date.now())}).{" "}
            <strong>Everything it wrote since is lost</strong>, data included. Then its NixOS files and its record in
            Proxmox are put right, and it's checked. The snapshot is kept.
          </p>
        </ConfirmDialog>
      )}
      {pruning && data && (
        <PruneDialog data={data} onClose={() => setPruning(false)} onConfirm={async (olderThan, networks) => {
          setPruning(false);
          for (const network of networks) {
            await start({ action: "snapshot-remove-old", network, options: { older_than_days: olderThan } });
          }
        }} />
      )}
    </section>
  );
}

/** Asks for an age, shows the snapshots it would remove, then removes them: one run per network. */
function PruneDialog({ data, onClose, onConfirm }: {
  data: MoveSnapshots;
  onClose: () => void;
  onConfirm: (olderThan: number, networks: string[]) => void;
}) {
  const [text, setText] = useState(String(data.old_days));
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  const n = Number(text);
  const valid = Number.isInteger(n) && n >= 1 && n <= 3650;
  const matching = valid ? data.snapshots.filter((s) => s.age_days !== null && s.age_days >= n) : [];
  const chosen = matching.filter((s) => s.declared && s.network);
  const skipped = matching.filter((s) => !(s.declared && s.network));
  const networks = [...new Set(chosen.map((s) => s.network as string))].sort();

  return (
    <dialog ref={ref} className="confirm" onClose={onClose} onCancel={onClose}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (chosen.length) onConfirm(n, networks); }}>
        <h2>Remove snapshots older than…</h2>
        <label>
          Days
          <input value={text} onChange={(e) => setText(e.target.value)} inputMode="numeric" autoFocus />
        </label>
        {!valid ? <p className="muted small">A whole number of days, 1 or more.</p> : chosen.length === 0 ? (
          <p>No move snapshot is {n} days old or more.</p>
        ) : (
          <>
            <p>These go. Their hosts can no longer be rolled back to them; the VMs aren't changed.</p>
            <ul>{chosen.map((s) => <li key={`${s.vmid}-${s.name}`}><code>{label(s)}</code> <code>{s.name}</code>, {days(s.age_days)}</li>)}</ul>
            {networks.length > 1 && <p className="muted small">One run for each network: {networks.join(", ")}.</p>}
          </>
        )}
        {skipped.length > 0 && (
          <p className="muted small">
            Not removed from here, since the selected release's files don't declare their VMs:{" "}
            {skipped.map((s) => s.name).join(", ")}.
          </p>
        )}
        <div className="actions">
          <button type="button" onClick={onClose}>Keep them</button>
          <button type="submit" className="danger" disabled={chosen.length === 0}>
            Remove {chosen.length} snapshot{chosen.length === 1 ? "" : "s"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
