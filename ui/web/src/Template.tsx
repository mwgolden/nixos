// The Templates page (ui/server/template.py, docs/plans/completed/TEMPLATES-PAGE.md):
// four tabs, #/templates (Overview), #/templates/hosts, #/templates/snapshots
// and #/templates/build. Overview: one card per template in the selected
// release's site/templates.yaml, with its state, pin, Proxmox VM, the hosts
// that run it and the hosts whose files ask for it; building, checking and
// rebuilding each. Hosts: the hosts and their templates. Snapshots: the
// moves' snapshots (Snapshots.tsx). Build environment: bootstrap.sh's
// prerequisites, free space and the ISOs (Isos.tsx).

import { useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, type RunRequest, type TemplateCard, type TemplatesStatus, type UpdatePlan } from "./api";
import { DESTROY_OFF_TITLE, DestroyArmed } from "./Destroy";
import { useCan } from "./Role";
import { ConfirmDialog, useStartRun } from "./Runs";
import { BuildIsoButton, IsoList, IsoSection } from "./Isos";
import { EditTemplateDialog, NewTemplateDialog, UpdatePinDialog } from "./NewTemplate";
import { SnapshotsSection, useSnapshots } from "./Snapshots";
import { buildEnvironment, releaseKey, retireBlockers } from "./templates";
import { TemplateHostsTab } from "./TemplateHosts";
import { AttentionSection, TemplatesTable, type OverviewActions } from "./TemplateOverview";

export type TemplatesTab = "overview" | "hosts" | "snapshots" | "build";

/** The tab, and the query after "?" in the hash's last part: #/templates/hosts?filter=default. */
export function templatesRoute(route: string[]): { tab: TemplatesTab; query: URLSearchParams } {
  const [name, query = ""] = (route[0] ?? "").split("?");
  const tab = (["hosts", "snapshots", "build"] as const).find((t) => t === name) ?? "overview";
  return { tab, query: new URLSearchParams(query) };
}

const STATE_LABELS: Record<string, [string, string]> = {
  declared: ["not built", "plain"],
  failed: ["build stopped", "bad"],
  foreign: ["not ours", "bad"],
  unrecorded: ["not adopted", "warn"],
  built: ["not checked", "warn"],
  checked: ["checked", "ok"],
  stale: ["older pin", "warn"],
};

function hostName(h: { network: string | null; name: string }) {
  return h.network ? `${h.network}.${h.name}` : h.name;
}

function when(stamp: string) {
  if (!stamp || stamp === "unknown") return stamp || "—";
  const d = new Date(stamp);
  return Number.isNaN(d.getTime()) ? stamp : d.toLocaleString();
}

export function TemplatesPage({ route = [] }: { route?: string[] }) {
  const { tab, query } = templatesRoute(route);
  const snapshots = useSnapshots();
  const [data, setData] = useState<TemplatesStatus | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  // A rebuild, from a new ISO or from one in build/.
  const [rebuilding, setRebuilding] = useState<{ t: TemplateCard; iso?: string } | null>(null);
  const [updating, setUpdating] = useState<TemplateCard | null>(null);
  const [declaring, setDeclaring] = useState<{ resume?: string } | null>(null);
  const [editing, setEditing] = useState<TemplateCard | null>(null);
  const [pinning, setPinning] = useState<{ t: TemplateCard; fromDraft?: boolean } | null>(null);
  const [pinError, setPinError] = useState<string | null>(null);
  const [declared, setDeclared] = useState<string | null>(null);
  const [building, setBuilding] = useState(false);
  const isAdmin = useCan("admin");
  const { start, error: startError, starting } = useStartRun();
  const { setArmed } = useContext(DestroyArmed);
  // Move hosts… moves to the newest usable template.
  const newest = data ? [...data.templates].filter((t) => t.state?.usable)
    .sort((a, b) => (releaseKey(b.release) ?? 0) - (releaseKey(a.release) ?? 0))[0]?.name : undefined;

  const load = (refresh = false) => {
    setLoading(true);
    api.templates(refresh).then((d) => { setData(d); setError(null); }).catch(setError).finally(() => setLoading(false));
  };
  useEffect(() => load(), []);

  // Dismiss on a card's pin draft: the next daily check makes it again
  // while the pin is behind.
  const dismissDraft = async (t: TemplateCard) => {
    setDeclared(null); setPinError(null);
    try {
      const r = await api.dismissPinDraft(t.name);
      setDeclared(r.removed ? `Dismissed ${t.name}'s pin draft. The next daily check drafts it again while the pin is behind.`
        : `${t.name} had no pin draft left to dismiss.`);
    } catch (e) {
      setPinError(e instanceof Error ? e.message : String(e));
    }
    load();
  };

  const actions: OverviewActions = {
    isAdmin, starting,
    onNewTemplate: () => { setDeclared(null); setDeclaring({}); },
    onReviewDraft: (t) => { setDeclared(null); setPinning({ t, fromDraft: true }); },
    onDismissDraft: (t) => dismissDraft(t),
    onStep: (t, step) => {
      if (step === "build" || step === "build-again") start({ action: "template-build", template: t.name });
      else if (step === "check" || step === "check-adopt") {
        start({ action: "template-check", template: t.name, options: step === "check-adopt" ? { adopt: true } : {} });
      } else if (step === "review-pin") { setDeclared(null); setPinning({ t, fromDraft: true }); }
      else if (step === "update-hosts") setUpdating(t);
    },
    blocked: (_t, step) => {
      if (!data) return null;
      const gate = runGate(data);
      return (step === "build" || step === "build-again" ? gate.build
        : step === "check" || step === "check-adopt" || step === "update-hosts" ? gate.busy : undefined) ?? null;
    },
  };

  return (
    <>
      <div className="page-head">
        <h1>Templates</h1>
        <div className="actions">
          <button onClick={() => { load(true); snapshots.load(); }} disabled={loading}>{loading ? "Checking…" : "Check again"}</button>
          {isAdmin && <button onClick={() => { setDeclared(null); setDeclaring({}); }}>New template…</button>}
          {isAdmin && newest && <a className="button-link" href={`#/templates/move/${encodeURIComponent(newest)}`}>Move hosts…</a>}
          {isAdmin && data && data.templates.length > 0 && (
            <button className="primary" onClick={() => setBuilding(true)}>Build…</button>
          )}
        </div>
      </div>
      <TemplatesTabs tab={tab} data={data} snapshots={snapshots.data} />
      {error && <div className="notice error" role="alert">{error.message}</div>}
      {declared && <div className="notice ok-notice">{declared}</div>}
      {pinError && <div className="notice error" role="alert">{pinError}</div>}
      {pinning && (
        <UpdatePinDialog t={pinning.t} fromDraft={pinning.fromDraft} onClose={() => { setPinning(null); load(); }}
                         onSaved={(m) => { setPinning(null); setDeclared(m); load(); }} />
      )}
      {editing && (
        <EditTemplateDialog t={editing} onClose={() => setEditing(null)}
                            onSaved={(m) => { setEditing(null); setDeclared(m); load(); }} />
      )}
      {declaring && (
        <NewTemplateDialog resume={declaring.resume} onClose={() => setDeclaring(null)}
                           onSaved={(m) => { setDeclaring(null); setDeclared(m); load(); }} />
      )}
      {building && data && (
        <BuildDialog data={data} starting={starting} onClose={() => setBuilding(false)}
                     onRebuild={(t) => { setBuilding(false); setRebuilding({ t }); }}
                     start={(r) => { setBuilding(false); start(r); }} />
      )}
      {startError && <div className="notice error" role="alert">{startError}</div>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && (
        <>
          {!data.proxmox.available && <div className="notice warn">Proxmox can't be read, so the templates' states and
            the hosts on them aren't known: {data.proxmox.error}</div>}
          {data.busy && <div className="notice warn">{data.busy}</div>}
          {data.pin_draft_error && <div className="notice warn">{data.pin_draft_error}</div>}
          {tab === "overview" && <>
          {data.templates.length === 0 ? (
            <p>No templates are declared. Add one to <code>site/templates.yaml</code> with{" "}
              <code>scripts/template-pin</code>, or with <strong>New template…</strong>, then make and select a release.</p>
          ) : (
            <>
              <AttentionSection data={data} actions={actions} />
              <TemplatesTable data={data} actions={actions} />
              <div className="template-panels">
                {data.templates.map((t) => (
                  <TemplatePanel key={t.name} t={t} data={data} starting={starting}
                                 start={start} onRebuild={(iso) => setRebuilding({ t, iso })}
                                 onUpdate={() => setUpdating(t)}
                                 onEdit={() => { setDeclared(null); setEditing(t); }}
                                 onPin={() => { setDeclared(null); setPinning({ t }); }} />
                ))}
              </div>
            </>
          )}

          {data.undeclared.length > 0 && (
            <section>
              <h2>Templates no longer declared</h2>
              <ul>
                {data.undeclared.map((u) => (
                  <li key={u.name}>
                    <code>{u.name}</code>: {u.hosts.map((h) => `${h.name} (${h.vmid})`).join(", ")}
                  </li>
                ))}
              </ul>
            </section>
          )}

          </>}
          {tab === "hosts" && <TemplateHostsTab key={query.toString()} data={data} query={query} />}
          {tab === "snapshots" && <SnapshotsSection snapshots={snapshots} />}
          {tab === "build" && <>
            <IsoSection data={data} start={start} starting={starting} />
            <details className="template-panel prerequisites" open={!data.prerequisites.ok}>
              <summary>Prerequisites{" "}
                <span className={data.prerequisites.ok ? "ok-text" : "warn-text"}>
                  {data.prerequisites.items.filter((i) => i.ok).length} of {data.prerequisites.items.length} ready
                </span></summary>
              <ul className="checks">
                {data.prerequisites.items.map((i, n) => (
                  <li key={n} className={i.ok ? "ok" : "bad"}><span aria-hidden>{i.ok ? "✓" : "✗"}</span> {i.text}
                    {!i.ok && <span className="visually-hidden"> (missing)</span>}</li>
                ))}
              </ul>
            </details>
          </>}
        </>
      )}

      {updating && (
        <UpdateDialog t={updating} onClose={() => setUpdating(null)} onConfirm={async (networks, typed, code) => {
          const t = updating;
          setUpdating(null);
          for (const network of networks) {
            await start({ action: "template-update", network, template: t.name, confirm: typed, code });
          }
        }} />
      )}
      {rebuilding && (
        <ConfirmDialog
          title={`Rebuild ${rebuilding.t.name}?`}
          name={rebuilding.t.name}
          action="Rebuild template"
          onClose={() => setRebuilding(null)}
          onConfirm={(typed, code) => {
            const { t, iso } = rebuilding;
            setRebuilding(null);
            setArmed(false);
            start({ action: "template-build", template: t.name, confirm: typed, code, options: { rebuild: true },
                    ...(iso ? { iso } : {}) });
          }}
        >
          <p>
            This builds {rebuilding.t.name} again at the scratch ID and checks it, then replaces
            VM {rebuilding.t.vm_id} with it. If the build or check fails, VM {rebuilding.t.vm_id} is left as it is.
            Hosts cloned from it keep running.
          </p>
          {rebuilding.iso
            ? <p>It installs from <code>{rebuilding.iso}</code>, already built from the template's pin.</p>
            : <p>It builds a new installer ISO first.</p>}
        </ConfirmDialog>
      )}
    </>
  );
}

function TemplatesTabs({ tab, data, snapshots }: {
  tab: TemplatesTab;
  data: TemplatesStatus | null;
  snapshots: { snapshots: { old: boolean }[] } | null;
}) {
  const env = data ? buildEnvironment(data) : null;
  const old = snapshots?.snapshots.filter((s) => s.old).length ?? 0;
  const tabs: { id: TemplatesTab; label: string; href: string; extra?: ReactNode }[] = [
    { id: "overview", label: "Overview", href: "#/templates" },
    { id: "hosts", label: "Hosts", href: "#/templates/hosts", extra: data && <span className="muted">{data.hosts.length}</span> },
    { id: "snapshots", label: "Snapshots", href: "#/templates/snapshots",
      extra: snapshots && <span className="muted">{snapshots.snapshots.length}{old > 0 && <>, {old} old</>}</span> },
    { id: "build", label: "Build environment", href: "#/templates/build",
      extra: env && <span className={env.ok ? "ok-text" : "warn-text"}>{env.text}</span> },
  ];
  return (
    <div className="tabs templates-tabs" role="tablist">
      {tabs.map((t) => (
        <a key={t.id} role="tab" aria-selected={t.id === tab} href={t.href} className="tab-link">
          {t.label}{t.extra && <> {t.extra}</>}
        </a>
      ))}
    </div>
  );
}

/** Update all hosts on a template: the plan first, network by network, then one run per network. */
function UpdateDialog({ t, onClose, onConfirm }: {
  t: TemplateCard;
  onClose: () => void;
  onConfirm: (networks: string[], typed: string, code: string) => void;
}) {
  const [plan, setPlan] = useState<UpdatePlan | null>(null);
  const [error, setError] = useState<Error | null>(null);
  useEffect(() => { api.updatePlan(t.name).then(setPlan).catch(setError); }, [t.name]);
  const runnable = (plan?.networks ?? []).filter((n) => n.hosts.length > 0 && n.refused.length === 0);
  const count = runnable.reduce((sum, n) => sum + n.hosts.length, 0);
  return (
    <ConfirmDialog title={`Update the hosts on ${t.name}?`} name={t.name} keep="Not now"
                   action={count ? `Update ${count} host${count === 1 ? "" : "s"}` : "Nothing to update"}
                   blocked={!plan || !!plan.error || count === 0} onClose={onClose}
                   onConfirm={(typed, code) => onConfirm(runnable.map((n) => n.network), typed, code)}>
      <p>
        Each host still behind {t.name}'s pin (<code>{t.nixpkgs.rev?.slice(0, 12)}</code>) is updated to it in place,
        one at a time, each with its own snapshot, checks and rollback. A network's run stops at its first failure.
      </p>
      {error && <div className="notice error" role="alert">{error.message}</div>}
      {!plan && !error && <p className="muted">Working out the order…</p>}
      {plan?.error && <div className="notice error" role="alert">{plan.error}</div>}
      {plan && !plan.error && (plan.networks.length === 0 ? <p>No host's file asks for {t.name}.</p> : (
        <>
          {plan.release && <p className="muted small">From the selected release, {plan.release}.</p>}
          {plan.networks.map((n) => (
            <div key={n.network} className="update-network">
              <h3>{n.network}</h3>
              {n.refused.length > 0 ? (
                <div className="notice warn">Not updated: its run would refuse, since these are asked to move to another
                  release, which is one host at a time: <ul>{n.refused.map((m, i) => <li key={i}>{m}</li>)}</ul></div>
              ) : n.hosts.length > 0 ? (
                <ol>{n.hosts.map((h) => <li key={h}><code>{h}</code></li>)}</ol>
              ) : <p className="muted small">Nothing to update.</p>}
              {n.current.length > 0 && <p className="muted small">On the pin already: {n.current.join(", ")}.</p>}
              {n.skipped.map((m, i) => <p key={i} className="muted small">Left out: {m}</p>)}
            </div>
          ))}
          {runnable.length > 1 && <p className="muted small">One run per network: {runnable.map((n) => n.network).join(", ")}.</p>}
        </>
      ))}
    </ConfirmDialog>
  );
}
/** Why a template's build or check can't start now, or undefined (shared by the panel, the table and Build…). */
export function runGate(data: TemplatesStatus) {
  const busy = data.busy ?? (!data.proxmox.available ? "Proxmox can't be read." : undefined);
  const build = busy ?? (!data.prerequisites.ok ? "Fix the missing prerequisites on the Build environment tab first." : undefined);
  return { busy, build };
}

/** A template's details and other actions, under the Overview's table (docs/plans/completed/TEMPLATES-PAGE.md, 5). */
function TemplatePanel({ t, data, starting, start, onRebuild, onUpdate, onEdit, onPin }: {
  t: TemplateCard;
  data: TemplatesStatus;
  starting: boolean;
  start: (r: RunRequest) => void;
  onRebuild: (iso?: string) => void;
  onUpdate: () => void;
  onEdit: () => void;
  onPin: () => void;
}) {
  const f = t.freshness;
  const { armed } = useContext(DestroyArmed);
  const isAdmin = useCan("admin");
  const state = t.state?.state;
  const [label, tone] = state ? STATE_LABELS[state] : ["unknown", "plain"];
  const exists = state !== undefined && state !== "declared" && state !== "failed" && state !== "foreign";
  const gate = runGate(data);
  const rec = t.state?.record;
  const blockers = retireBlockers(data, t.name);
  // Open by itself when something is wrong with it.
  const open = state === "failed" || state === "declared" || state === "foreign" || !!t.error || t.drift.length > 0;

  return (
    <details className="template-panel" open={open} aria-labelledby={`tpl-${t.name}`}>
      <summary><span id={`tpl-${t.name}`}><code>{t.name}</code> details and actions</span>
        {state !== "checked" && <> <span className={`badge ${tone}`}>{label}</span></>}</summary>
      <dl className="facts panel-facts">
        <dt>VM</dt>
        <dd>
          <code>{t.vm_id}</code> {t.vm ? <>{t.vm.name}{!t.vm.template && <span className="muted"> (not a template)</span>}</>
            : <span className="muted">{t.state ? "doesn't exist yet" : "unknown without Proxmox"}</span>}
        </dd>
        <dt>Release</dt>
        <dd>NixOS {t.release}</dd>
        <dt>Built and checked</dt>
        <dd>
          {rec?.built ? when(rec.built) : <span className="muted">not built</span>}
          {rec?.rev && rec.rev !== t.nixpkgs.rev && <span className="muted"> from <code>{rec.rev.slice(0, 7)}</code></span>}
          {rec?.built && (rec.checked ? <div className="muted small">checked {when(rec.checked)}</div>
            : <div className="muted small">not checked</div>)}
        </dd>
        <dt>Pin</dt>
        <dd>
          {t.nixpkgs.rev ? <code title={t.nixpkgs.rev}>{t.nixpkgs.rev.slice(0, 12)}</code> : "none"}
          {t.nixpkgs.date && <span className="muted"> · {t.nixpkgs.date}</span>}
          {f?.checked && <div className="muted small">GitHub read {new Date(f.checked).toLocaleDateString()}
            {f.error && f.ahead_by !== null && <>, {f.error}: this is what it last knew</>}</div>}
        </dd>
      </dl>
      {t.state && state !== "checked" && <p className="muted small">{t.state.message}</p>}
      {t.error && <p className="card-note">{t.error}</p>}
      {f && f.reasons.length > 0 && (
        <div className="notice warn small" role="status">
          <ul className="flush">{f.reasons.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </div>
      )}
      {t.drift.length > 0 && (
        <div className="notice warn small">
          Rebuild to apply: {t.drift.map((d, i) => (
            <span key={d.key}>{i > 0 && ", "}<code>{d.key}</code> {String(d.vm)} → {String(d.file)}</span>
          ))}. The template VM was built with the first; its next build takes the second.
        </div>
      )}

      <div className="panel-columns">
        <div>
          <h3>Hosts running it</h3>
          {!t.state ? <p className="muted small">Unknown without Proxmox.</p> : t.hosts_on.length === 0 ? (
            <p className="muted small">None.</p>
          ) : (
            <ul className="template-hosts">
              {t.hosts_on.map((h) => (
                <li key={h.vmid}>
                  <code>{hostName(h)}</code> <span className="muted">({h.vmid})</span>
                  {h.asks && h.asks !== t.name && <> <span className="badge warn">move pending: {t.name} → {h.asks}</span></>}
                  {!h.asks && <span className="muted small"> not in the files</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h3>Undeployed hosts that name it: {blockers.undeployed.length === 0 ? "none" : blockers.undeployed.length}</h3>
          {blockers.undeployed.length > 0 && (
            <ul className="template-hosts">{blockers.undeployed.map((h) => <li key={h.id}><code>{h.id}</code></li>)}</ul>
          )}
          <p className="muted small">
            It can't be retired while a host that isn't created yet names it, while a VM runs it
            {blockers.isDefault && ", or while it's the default"}. Hosts that only take the default don't count.
          </p>
        </div>
      </div>

      <h3>Installer ISOs</h3>
      {t.isos.length === 0 ? <p className="muted small">None. Building the template makes one, or build one alone.</p>
        : <IsoList isos={t.isos} card={t} data={data} start={start} starting={starting}
                   onBuildFrom={(iso) => onRebuild(iso.name)} />}

      {!isAdmin ? (
        <p className="muted small">Building and checking templates needs the admin role.</p>
      ) : !state || state === "foreign" ? (
        <div className="actions"><BuildIsoButton t={t} data={data} start={start} starting={starting} /></div>
      ) : (
        <div className="actions">
          {(state === "declared" || state === "failed") && (
            <button disabled={!!gate.build || starting} title={gate.build}
                    onClick={() => start({ action: "template-build", template: t.name })}>
              {state === "failed" ? "Build again" : "Build template"}
            </button>
          )}
          {exists && (
            <button disabled={!!gate.busy || starting} title={gate.busy}
                    onClick={() => start({ action: "template-check", template: t.name,
                                           options: state === "unrecorded" ? { adopt: true } : {} })}>
              {state === "unrecorded" ? "Check and adopt" : "Check template"}
            </button>
          )}
          <BuildIsoButton t={t} data={data} start={start} starting={starting} />
          <button onClick={onPin} disabled={starting}>Update pin…</button>
          {t.state?.usable && t.hosts_on.length > 0 && (
            <button disabled={!!gate.busy || starting} title={gate.busy} onClick={onUpdate}>
              Update hosts on {t.name}…
            </button>
          )}
          {!t.default && t.state?.usable && (
            <a className="button-link" href={`#/templates/default/${encodeURIComponent(t.name)}`}>Make default…</a>
          )}
          <button onClick={onEdit} disabled={starting}>Edit settings…</button>
          {exists && (
            <>
              <button className="danger" disabled={!!gate.build || starting || !armed}
                      title={!armed ? DESTROY_OFF_TITLE : gate.build} onClick={() => onRebuild()}>
                Rebuild template…
              </button>
              {(!armed || gate.build) && (
                <span className="muted small locked-reason">
                  {!armed ? "Turn on Allow destroy to rebuild." : gate.build}
                </span>
              )}
            </>
          )}
        </div>
      )}
    </details>
  );
}

/** Build…: each template with its build action as the panel has it (decision 3). */
function BuildDialog({ data, starting, start, onRebuild, onClose }: {
  data: TemplatesStatus;
  starting: boolean;
  start: (r: RunRequest) => void;
  onRebuild: (t: TemplateCard) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  const { armed } = useContext(DestroyArmed);
  const gate = runGate(data);
  return (
    <dialog ref={ref} className="confirm build-dialog" onClose={onClose} onCancel={onClose}>
      <h2>Build</h2>
      <p className="muted small">Building a template makes its installer ISO, installs NixOS on a new VM, converts it into
        a template and checks it, as <code>./bootstrap.sh --template &lt;name&gt;</code> does.</p>
      <ul className="build-list">
        {data.templates.map((t) => {
          const state = t.state?.state;
          const exists = state !== undefined && state !== "declared" && state !== "failed" && state !== "foreign";
          return (
            <li key={t.name}>
              <div><code>{t.name}</code> <span className="muted small">NixOS {t.release}</span></div>
              <div className="actions flush">
                {!state ? <span className="muted small">Unknown without Proxmox</span>
                  : state === "foreign" ? <span className="muted small">VM {t.vm_id} isn't ours</span>
                  : !exists ? (
                    <button className="primary" disabled={!!gate.build || starting} title={gate.build}
                            onClick={() => start({ action: "template-build", template: t.name })}>
                      {state === "failed" ? "Build again" : "Build template"}
                    </button>
                  ) : (
                    <>
                      <button className="danger" disabled={!!gate.build || starting || !armed}
                              title={!armed ? DESTROY_OFF_TITLE : gate.build} onClick={() => onRebuild(t)}>Rebuild template…</button>
                      {!armed && <span className="muted small">Turn on Allow destroy to rebuild.</span>}
                    </>
                  )}
                <BuildIsoButton t={t} data={data} start={start} starting={starting} />
              </div>
            </li>
          );
        })}
      </ul>
      {gate.build && <p className="muted small">{gate.build}</p>}
      <div className="actions">
        <button onClick={onClose}>Close</button>
      </div>
    </dialog>
  );
}
