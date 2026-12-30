// Move to network…: a host's move to another network from the host panel
// (docs/plans/completed/MOVE-HOST.md, section 4). The dialog previews the change to
// the files (POST /api/networks/{src}/move/preview, ui/server/move.py): what
// is kept, changed and dropped, the rules it offers, logins that move to
// hand: keys, blockers, and checks as a whole. Review and save… shows every
// file's diff, then saves both files, the application settings file and the
// layout in one commit. Move now then starts move-host; where deploys use
// releases, it first makes a release of the commit and selects it. The
// follow-up deploys are offered as buttons afterwards.

import { useEffect, useMemo, useState } from "react";
import { api, type MoveChange, type MovePreview, type MoveSaved, type NetworkSummary } from "./api";
import { DiffView } from "./forms";
import { useStartRun } from "./Runs";

const GROUPS: [MoveChange["group"], string][] = [
  ["changed", "Changed"], ["dropped", "Dropped"], ["login", "Logins"], ["check", "Check by hand"], ["kept", "Kept"],
];

type Stage = "plan" | "review" | "saved";

export function NetworkMoveDialog({ network, host, type, releases, onClose, onSaved }: {
  network: string; // the network it is on
  host: string; // its name
  type: string;
  releases: boolean; // deploys use the selected release
  onClose: () => void;
  onSaved: (dst: string) => void; // saved: the host is on dst in the files
}) {
  const [networks, setNetworks] = useState<NetworkSummary[] | null>(null);
  const [target, setTarget] = useState("");
  const [zone, setZone] = useState("lan");
  const [ip, setIp] = useState("");
  const [gitea, setGitea] = useState("");
  const [declined, setDeclined] = useState<string[]>([]);
  const [preview, setPreview] = useState<MovePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [stage, setStage] = useState<Stage>("plan");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<MoveSaved | null>(null);
  const [moving, setMoving] = useState(false);
  const { start, error: runError, starting } = useStartRun();

  useEffect(() => {
    api.networks().then((o) => setNetworks(o.networks)).catch((e: Error) => setError(e.message));
  }, []);
  const choices = useMemo(() => (networks ?? []).filter((n) => n.name !== network), [networks, network]);
  const targetNet = choices.find((n) => n.name === target);

  // A new target starts with a suggested address and no declined offers.
  const chooseTarget = (name: string) => { setTarget(name); setIp(""); setDeclined([]); setPreview(null); };

  const body = { host, network: target, ip: ip || null, zone, gitea: gitea || null, declined };
  useEffect(() => {
    if (!target) return;
    let current = true;
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      api.movePreview(network, body)
        .then((p) => { if (!current) return; setPreview(p); if (!ip && p.plan.ip) setIp(p.plan.ip); })
        .catch((e: Error) => { if (current) setError(e.message); })
        .finally(() => { if (current) setLoading(false); });
    }, 300);
    return () => { current = false; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [network, host, target, ip, zone, gitea, declined.join(",")]);

  const plan = preview?.plan;
  const refused = plan?.refused ?? [];
  const canSave = !!preview && preview.valid && !refused.length && !preview.busy.length && !loading;
  const noVm = preview?.vm?.available && preview.vm.exists === false;

  const save = () => {
    if (!preview) return;
    setSaving(true);
    setError(null);
    api.moveSave(network, { ...body, ip: plan?.ip ?? null, hashes: preview.hashes })
      .then((r) => { setSaved(r); setStage("saved"); onSaved(r.plan.dst); })
      .catch((e: Error) => setError(e.message))
      .finally(() => setSaving(false));
  };

  // Move now: with releases, make one of the commit and select it first.
  const moveNow = async () => {
    if (!plan) return;
    setMoving(true);
    setError(null);
    try {
      if (releases) {
        const release = await api.makeRelease("", preview?.message ?? `Move ${host} from ${network} to ${plan.dst}`);
        await api.selectRelease(release.tag);
      }
      await start({ action: "move-host", network: plan.dst, host, source: network });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setMoving(false);
    }
  };

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-label={`Move ${host} to another network`}
         onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className="dialog-box move-dialog">
        <h2>Move {host} to another network</h2>
        {stage === "plan" && (
          <>
            <p className="muted small">
              The VM and its disks stay the same: its entry moves to the other network's file with the same VM ID, and
              the entries that name it are changed to match. Nothing on {network} is deleted, so moving back undoes it.
            </p>
            <div className="field-grid">
              <div className="field">
                <label htmlFor="move-target">network</label>
                <select id="move-target" value={target} onChange={(e) => chooseTarget(e.target.value)} autoFocus>
                  <option value="">Choose a network…</option>
                  {choices.map((n) => (
                    <option key={n.name} value={n.name} disabled={n.type === "transit" || !n.valid}
                            title={n.type === "transit" ? "A transit network holds only its gateway" : !n.valid ? "Its file has problems" : undefined}>
                      {n.name} ({n.type ?? "?"}){n.type === "transit" ? ", transit" : !n.valid ? ", has problems" : ""}
                    </option>
                  ))}
                </select>
                <small>Where the host goes.</small>
              </div>
              <div className="field">
                <label htmlFor="move-zone">zone</label>
                <select id="move-zone" value={zone} onChange={(e) => { setZone(e.target.value); setIp(""); }} disabled={!target}>
                  <option value="lan">lan</option>
                  <option value="dmz">dmz</option>
                </select>
                <small>dmz only if the network has one.</small>
              </div>
              <div className="field">
                <label htmlFor="move-ip">ip</label>
                <input id="move-ip" value={ip} onChange={(e) => setIp(e.target.value.trim())} spellCheck={false}
                       disabled={!target} placeholder={targetNet?.cidr ?? ""} />
                <small>A free address is suggested, outside DHCP.</small>
              </div>
              {type === "gitea_runner" && (
                <div className="field">
                  <label htmlFor="move-gitea">settings.gitea</label>
                  <input id="move-gitea" value={gitea} onChange={(e) => setGitea(e.target.value.trim())} spellCheck={false}
                         disabled={!target} />
                  <small>The gitea it registers with there, when the network has more than one.</small>
                </div>
              )}
            </div>
            {error && <div className="notice error" role="alert">{error}</div>}
            {target && !preview && loading && <p className="muted">Loading…</p>}
            {preview && plan && <PlanView preview={preview} declined={declined} setDeclined={setDeclined} />}
            {noVm && (
              <div className="notice warn">
                {host} has never been deployed (there is no VM with its ID and name), so this is only a change to the
                files. Deploy it on {plan?.dst} afterwards.
              </div>
            )}
            <div className="actions step-actions">
              <button onClick={onClose}>Cancel</button>
              <button className="primary" onClick={() => setStage("review")} disabled={!canSave}
                      title={!preview ? "Choose a network first" : refused.length ? "The move is refused"
                        : preview.busy.length ? "A run uses one of the networks" : !preview.valid ? "Fix the blockers and problems first" : undefined}>
                Review and save…
              </button>
            </div>
          </>
        )}
        {stage === "review" && preview && (
          <>
            <p>Saving writes these files and makes one commit:</p>
            <pre className="snippet">{preview.message}</pre>
            {Object.entries(preview.files).map(([path, f]) => (
              <details key={path} open={path.endsWith(".yaml") && !f.deleted}>
                <summary><code>{path}</code>{f.deleted ? " (removed)" : f.created ? " (new)" : ""}</summary>
                {f.diff ? <DiffView diff={f.diff} /> : <p className="muted small">{f.deleted ? "Moved with the host." : "Changed."}</p>}
              </details>
            ))}
            {error && <div className="notice error" role="alert">{error}</div>}
            <div className="actions step-actions">
              <button onClick={() => setStage("plan")}>Back</button>
              <button className="primary" onClick={save} disabled={saving}>{saving ? "Saving…" : `Save the move to ${plan?.dst}`}</button>
            </div>
          </>
        )}
        {stage === "saved" && saved && plan && (
          <>
            <div className={saved.commit_error || saved.push_error ? "notice warn" : "notice ok-notice"}>
              Saved{saved.commit ? <> and committed (<code>{saved.commit}</code>)</> : ""}: {host} is on {plan.dst} in the
              files. {saved.commit_error ?? ""} {saved.push_error ?? ""}
            </div>
            {noVm ? (
              <p>{host} has no VM yet: deploy it on {plan.dst} when you're ready.</p>
            ) : (
              <>
                <p>
                  Until it's moved, {host} shows as <strong>move pending</strong>: its VM is still on {network}. Move now
                  runs <code>move-host</code>, which checks it's a move, copies its secrets to {plan.dst} and moves the VM
                  {releases ? ", after making a release of this commit and selecting it" : ""}.
                </p>
                {(error || runError) && <div className="notice error" role="alert">{error ?? runError}</div>}
                <div className="actions">
                  <button className="primary" onClick={moveNow} disabled={moving || starting}>
                    {moving || starting ? "Starting…" : releases ? "Release and move now" : "Move now"}
                  </button>
                </div>
              </>
            )}
            {preview && preview.followups.length > 0 && (
              <>
                <h3>Then redeploy</h3>
                <p className="muted small">What the move touched, in this order, once the move has run.</p>
                <ul className="panel-list">
                  {preview.followups.map((f) => {
                    const [net, ...rest] = f.host.split(".");
                    return (
                      <li key={f.host}>
                        <button className="small-button" disabled={starting}
                                onClick={() => start({ action: "deploy-host", network: net, host: rest.join(".") })}>
                          Deploy {f.host}
                        </button>{" "}
                        <span className="muted small">{f.why}</span>
                      </li>
                    );
                  })}
                </ul>
              </>
            )}
            <div className="actions step-actions">
              <button onClick={onClose}>Close</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function PlanView({ preview, declined, setDeclined }: {
  preview: MovePreview; declined: string[]; setDeclined: (d: string[]) => void;
}) {
  const { plan } = preview;
  if (plan.refused.length) {
    return (
      <div className="notice error" role="alert">
        The move is refused:
        <ul>{plan.refused.map((m, i) => <li key={i}>{m}</li>)}</ul>
      </div>
    );
  }
  const toggle = (id: string) => setDeclined(declined.includes(id) ? declined.filter((d) => d !== id) : [...declined, id]);
  return (
    <>
      <p className="small">
        As <code>{plan.new_id}</code> at <code>{plan.ip}</code> ({plan.zone})
        {preview.vm?.exists && <> · VM on {preview.vm.networks.join(", ") || "no network tag"}</>}
        {preview.vm && !preview.vm.available && <> · <span className="muted">Proxmox couldn't be read: {preview.vm.error}</span></>}
      </p>
      {preview.busy.map((b, i) => <div key={i} className="notice warn">{b}</div>)}
      {plan.blockers.length > 0 && (
        <div className="notice error">
          Not saved until these are fixed:
          <ul>{plan.blockers.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </div>
      )}
      {preview.errors.length > 0 && (
        <div className="notice error">
          The files would have problems:
          <ul>{preview.errors.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </div>
      )}
      {plan.offers.length > 0 && (
        <div className="group-card">
          <div className="group-head"><h3>Rules to open its uses</h3>
            <p className="muted small flush">After the move these uses would be left unopened. Untick one to leave it out.</p></div>
          {plan.offers.map((o) => (
            <label key={o.id} className="group-row move-offer">
              <span><input type="checkbox" checked={!declined.includes(o.id)} onChange={() => toggle(o.id)} /> {o.text}</span>
              <span className="muted small"><code>{o.where}</code></span>
            </label>
          ))}
        </div>
      )}
      {GROUPS.map(([group, title]) => {
        const items = plan.changes.filter((c) => c.group === group);
        if (!items.length) return null;
        return (
          <details key={group} className="move-group" open={group !== "kept"}>
            <summary>{title} ({items.length})</summary>
            <ul className="panel-list">
              {items.map((c, i) => <li key={i}><code>{c.where}</code>: {c.text}</li>)}
            </ul>
          </details>
        );
      })}
      {preview.warnings.length > 0 && (
        <details className="move-group">
          <summary>Warnings ({preview.warnings.length})</summary>
          <ul className="panel-list">{preview.warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </details>
      )}
    </>
  );
}
