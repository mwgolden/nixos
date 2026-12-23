// The Templates page (ui/server/template.py, docs/plans/TEMPLATES-PAGE.md):
// four tabs, #/templates (Overview), #/templates/hosts, #/templates/snapshots
// and #/templates/build. Overview: one card per template in the selected
// release's site/templates.yaml, with its state, pin, Proxmox VM, the hosts
// that run it and the hosts whose files ask for it; building, checking and
// rebuilding each. Hosts: the hosts and their templates. Snapshots: the
// moves' snapshots (Snapshots.tsx). Build environment: bootstrap.sh's
// prerequisites, free space and the ISOs (Isos.tsx).

import { useContext, useEffect, useState, type ReactNode } from "react";
import { api, type RunRequest, type TemplateCard, type TemplatesStatus, type UpdatePlan } from "./api";
import { DESTROY_OFF_TITLE, DestroyArmed } from "./Destroy";
import { useCan } from "./Role";
import { ConfirmDialog, useStartRun } from "./Runs";
import { BuildIsoButton, IsoList, IsoSection } from "./Isos";
import { EditTemplateDialog, NewTemplateDialog, UpdatePinDialog } from "./NewTemplate";
import { SnapshotsSection, useSnapshots } from "./Snapshots";
import { buildEnvironment } from "./templates";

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
  const { tab } = templatesRoute(route);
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
  const isAdmin = useCan("admin");
  const { start, error: startError, starting } = useStartRun();
  const { setArmed } = useContext(DestroyArmed);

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

  return (
    <>
      <div className="page-head">
        <h1>Templates</h1>
        <div className="actions">
          <button onClick={() => { load(true); snapshots.load(); }} disabled={loading}>{loading ? "Checking…" : "Check again"}</button>
          {isAdmin && <button onClick={() => { setDeclared(null); setDeclaring({}); }}>New template…</button>}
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
      {startError && <div className="notice error" role="alert">{startError}</div>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && (
        <>
          {!data.proxmox.available && <div className="notice warn">Proxmox can't be read, so the templates' states and
            the hosts on them aren't known: {data.proxmox.error}</div>}
          {data.busy && <div className="notice warn">{data.busy}</div>}
          {data.pin_draft_error && <div className="notice warn">{data.pin_draft_error}</div>}
          {tab === "overview" && <>
          <p className="lede">
            Every VM is a clone of a NixOS template, one per release, declared in the selected release's{" "}
            <code>site/templates.yaml</code>. Building one makes its installer ISO, installs NixOS on a new VM, converts it
            into a template and checks it: <code>./bootstrap.sh --template &lt;name&gt;</code>, as from a terminal.
          </p>
          {data.templates.length === 0 ? (
            <p>No templates are declared. Add one to <code>site/templates.yaml</code> with{" "}
              <code>scripts/template-pin</code>, then make and select a release.</p>
          ) : (
            <div className="cards template-cards">
              {data.templates.map((t) => (
                <TemplateCardView key={t.name} t={t} data={data} starting={starting}
                                  start={start} onRebuild={(iso) => setRebuilding({ t, iso })}
                                  onUpdate={() => setUpdating(t)}
                                  onEdit={() => { setDeclared(null); setEditing(t); }}
                                  onPin={() => { setDeclared(null); setPinning({ t }); }}
                                  onReviewDraft={() => { setDeclared(null); setPinning({ t, fromDraft: true }); }}
                                  onDismissDraft={() => dismissDraft(t)} />
              ))}
            </div>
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
          {tab === "hosts" && (data.not_adopted.length > 0 ? <>
            <section>
              <h2>Not adopted</h2>
              <p className="muted small">
                These hosts have no <code>tpl-</code> tag, so it isn't known which template they run. Their next
                deploy adopts them.
              </p>
              <ul>{data.not_adopted.map((h) => <li key={h.vmid}><code>{hostName(h)}</code> ({h.vmid})</li>)}</ul>
            </section>
          
          </> : <p className="muted">Every deployed host is adopted.</p>)}
          {tab === "snapshots" && <SnapshotsSection snapshots={snapshots} />}
          {tab === "build" && <>
          <section>
            <h2>Prerequisites</h2>
            <ul className="checks">
              {data.prerequisites.items.map((i, n) => (
                <li key={n} className={i.ok ? "ok" : "bad"}><span aria-hidden>{i.ok ? "✓" : "✗"}</span> {i.text}</li>
              ))}
            </ul>
          </section>

            <IsoSection data={data} start={start} starting={starting} />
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

function TemplateCardView({ t, data, starting, start, onRebuild, onUpdate, onEdit, onPin, onReviewDraft,
                            onDismissDraft }: {
  t: TemplateCard;
  data: TemplatesStatus;
  starting: boolean;
  start: (r: RunRequest) => void;
  onRebuild: (iso?: string) => void;
  onUpdate: () => void;
  onEdit: () => void;
  onPin: () => void;
  onReviewDraft: () => void;
  onDismissDraft: () => void;
}) {
  const f = t.freshness;
  const { armed } = useContext(DestroyArmed);
  const isAdmin = useCan("admin");
  const state = t.state?.state;
  const [label, tone] = state ? STATE_LABELS[state] : ["unknown", "plain"];
  const exists = state !== undefined && state !== "declared" && state !== "failed" && state !== "foreign";
  const busyTitle = data.busy ?? (!data.proxmox.available ? "Proxmox can't be read." : undefined);
  const buildBlocked = !!busyTitle || !data.prerequisites.ok;
  const buildTitle = busyTitle ?? (!data.prerequisites.ok ? "Fix the missing prerequisites below first." : undefined);
  const rec = t.state?.record;
  const waiting = t.hosts_asking.filter((h) => h.runs !== t.name);

  return (
    <section className="card template-card" aria-labelledby={`tpl-${t.name}`}>
      <div className="card-head">
        <h2 id={`tpl-${t.name}`}><code>{t.name}</code></h2>
        <span>
          {t.default && <span className="badge run">default</span>}{" "}
          <span className={`badge ${tone}`}>{label}</span>
        </span>
      </div>
      <dl className="facts">
        <dt>Release</dt>
        <dd>NixOS {t.release}</dd>
        <dt>Support</dt>
        <dd>
          {f?.eol ? <>expected to end {f.eol}{f.eol_days !== null && (
            <span className={f.eol_days <= 60 ? "" : "muted"}> · {f.eol_days < 0 ? `${-f.eol_days} days ago` : `in ${f.eol_days} days`}</span>
          )}</> : t.eol ?? "unknown"}
        </dd>
        <dt>Pin</dt>
        <dd>
          {t.nixpkgs.rev ? <code title={t.nixpkgs.rev}>{t.nixpkgs.rev.slice(0, 12)}</code> : "none"}
          {t.nixpkgs.date && <span className="muted"> · {t.nixpkgs.date}{f?.pin_age_days != null && `, ${f.pin_age_days} days old`}</span>}
        </dd>
        <dt>Branch</dt>
        <dd>
          {!f || f.ahead_by === null ? <span className="muted">{f?.error ?? "not compared yet"}</span>
            : f.ahead_by === 0 ? <>the pin is its head</>
            : <><a href={f.compare_url ?? undefined} target="_blank" rel="noreferrer">
                {f.ahead_by.toLocaleString()} commit{f.ahead_by === 1 ? "" : "s"} since the pin
              </a>{f.days_behind != null && <span className="muted"> · for {f.days_behind} days</span>}</>}
          {f?.checked && <span className="muted small"> · GitHub read {new Date(f.checked).toLocaleDateString()}</span>}
          {f?.error && f.ahead_by !== null && <div className="muted small">{f.error}: this is what it last knew.</div>}
        </dd>
        <dt>VM</dt>
        <dd>
          <code>{t.vm_id}</code> {t.vm ? <>{t.vm.name}{!t.vm.template && <span className="muted"> (not a template)</span>}</>
            : <span className="muted">{t.state ? "doesn't exist yet" : "unknown"}</span>}
        </dd>
        {rec && rec.built && <><dt>Built</dt><dd>{when(rec.built)}{rec.rev && rec.rev !== t.nixpkgs.rev &&
          <span className="muted"> from <code>{rec.rev.slice(0, 7)}</code></span>}</dd></>}
        {rec && rec.checked && <><dt>Checked</dt><dd>{when(rec.checked)}</dd></>}
      </dl>
      {t.state && state !== "checked" && <p className="muted small">{t.state.message}</p>}
      {t.error && <p className="card-note">{t.error}</p>}
      {f && f.reasons.length > 0 && (
        <div className="notice warn small" role="status">
          <ul className="flush">{f.reasons.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </div>
      )}
      {t.pin_draft && <PinDraftNote t={t} isAdmin={isAdmin} starting={starting}
                                    onReview={onReviewDraft} onDismiss={onDismissDraft} />}
      {t.drift.length > 0 && (
        <div className="notice warn small">
          Rebuild to apply: {t.drift.map((d, i) => (
            <span key={d.key}>{i > 0 && ", "}<code>{d.key}</code> {String(d.vm)} → {String(d.file)}</span>
          ))}. The template VM was built with the first; its next build takes the second.
        </div>
      )}

      <h3>Hosts on it</h3>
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

      {waiting.length > 0 && (
        <>
          <h3>Hosts asking for it</h3>
          <ul className="template-hosts">
            {waiting.map((h) => (
              <li key={h.id}>
                <code>{h.id}</code>{" "}
                {!t.state ? null : !h.deployed ? <span className="muted small">not deployed yet: its first deploy clones this template</span>
                  : h.runs ? <span className="badge warn">move pending: {h.runs} → {t.name}</span>
                  : <span className="muted small">not adopted yet</span>}
              </li>
            ))}
          </ul>
        </>
      )}

      <h3>Installer ISOs</h3>
      {t.isos.length === 0 ? <p className="muted small">None. Building the template makes one, or build one alone.</p>
        : <IsoList isos={t.isos} card={t} data={data} start={start} starting={starting}
                   onBuildFrom={(iso) => onRebuild(iso.name)} />}
      <div className="actions">
        <BuildIsoButton t={t} data={data} start={start} starting={starting} />
      </div>

      {!isAdmin ? (
        <p className="muted small">Building and checking templates needs the admin role.</p>
      ) : !state || state === "foreign" ? null : (
        <div className="actions">
          {(state === "declared" || state === "failed") && (
            <button disabled={buildBlocked || starting} title={buildTitle}
                    onClick={() => start({ action: "template-build", template: t.name })}>
              {state === "failed" ? "Build again" : "Build template"}
            </button>
          )}
          {exists && (
            <button disabled={!!busyTitle || starting} title={busyTitle}
                    onClick={() => start({ action: "template-check", template: t.name,
                                           options: state === "unrecorded" ? { adopt: true } : {} })}>
              {state === "unrecorded" ? "Check and adopt" : "Check template"}
            </button>
          )}
          {state && t.state?.usable && t.hosts_on.length > 0 && (
            <button disabled={!!busyTitle || starting} title={busyTitle} onClick={onUpdate}>
              Update hosts on {t.name}…
            </button>
          )}
          {!t.default && t.state?.usable && (
            <a className="button-link" href={`#/templates/default/${encodeURIComponent(t.name)}`}>Make default…</a>
          )}
          <button onClick={onEdit} disabled={starting}>Edit settings…</button>
          <button onClick={onPin} disabled={starting}>Update pin…</button>
          {exists && (
            <button className="danger" disabled={buildBlocked || starting || !armed}
                    title={!armed ? DESTROY_OFF_TITLE : buildTitle} onClick={() => onRebuild()}>
              Rebuild template…
            </button>
          )}
        </div>
      )}
    </section>
  );
}


// The daily check's draft of a newer pin (ui/server/pindrafts.py): Review
// opens Update pin... filled in from it; Dismiss removes it.
function PinDraftNote({ t, isAdmin, starting, onReview, onDismiss }: {
  t: TemplateCard;
  isAdmin: boolean;
  starting: boolean;
  onReview: () => void;
  onDismiss: () => void;
}) {
  const d = t.pin_draft!;
  const day = (iso: string) => new Date(iso).toLocaleDateString();
  return (
    <div className="notice pin-draft small" role="status">
      <strong>A newer pin is ready to review:</strong>{" "}
      <code title={d.to.rev}>{d.to.rev.slice(0, 12)}</code> <span className="muted">· {d.to.date}</span>
      {d.ahead_by != null && <>, {d.compare_url
        ? <a href={d.compare_url} target="_blank" rel="noreferrer">{d.ahead_by.toLocaleString()} commits</a>
        : `${d.ahead_by.toLocaleString()} commits`} after the pin</>}.{" "}
      <span className="muted">Found by the daily check {day(d.found)}{day(d.checked) !== day(d.found)
        && `, still the branch's head ${day(d.checked)}`}.</span>
      {isAdmin ? (
        <div className="actions">
          <button onClick={onReview} disabled={starting}>Review pin…</button>
          <button onClick={onDismiss} disabled={starting}
                  title="Removes the draft. The next daily check drafts it again while the pin is behind.">Dismiss</button>
        </div>
      ) : <div className="muted">Saving it needs the admin role.</div>}
    </div>
  );
}
