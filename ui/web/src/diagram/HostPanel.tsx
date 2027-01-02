// The panel beside the topology for the selected host: its state and
// actions, then tabs for its settings as a form, its application settings
// (edits go to the page's draft of the network file and those files), what
// it uses and what uses it (Uses.tsx), its entry in the file as YAML, and its
// history
// (runs, and commits of the network file or its application settings that
// changed it: GET /api/networks/{name}/history).

import { useContext, useEffect, useRef, useState } from "react";
import { api, type SiteResult, type DiagramModel, type DiagramNode, type FileCommit, type HostState, type Relation, type Run, type Suggestion } from "../api";
import { DESTROY_OFF_TITLE, DestroyArmed } from "../Destroy";
import type { Draft } from "../draft";
import { entryText, hostEntries, inverseOf, type Revert } from "../structure";
import { HostFields, type Json } from "../forms";
import { HostEntries } from "../Entries";
import { NetworkMoveDialog } from "../NetworkMove";
import { useCan } from "../Role";
import { ConfirmDialog, useStartRun } from "../Runs";
import { AppSettings } from "./AppSettings";
import { edgeLabel } from "./layout";
import { STATE_LABEL, stateOf } from "./state";
import { UsesSection } from "./Uses";
import { partId } from "./parts";
import { CheckNotes, useChecks, useSiteResults } from "../Checks";
import { allItems, hostItems, seenAgo } from "../checks";
import { proxySites, routerWan, siteStatus } from "./sites";

const WIDTH_KEY = "nixlab.panelWidth";

type Tab = "host" | "apps" | "deps" | "yaml" | "history";
const TABS: [Tab, string][] = [["host", "Host settings"], ["apps", "Application settings"], ["deps", "Dependencies"],
                               ["yaml", "YAML"], ["history", "History"]];

/** Validation's messages about dependencies, shown in the Dependencies tab rather than with the host's settings. */
const isDependencyMessage = (m: string) => m.includes("doesn't declare uses") || m.includes("uses_ignore entry");
const MIN_W = 320;
const MAX_W = 680;

interface Props {
  network: string;
  hostId: string;
  host: HostState | undefined;
  known: boolean;
  model: DiagramModel;
  draft: Draft;
  runs: Run[];
  canEdit: boolean;
  canRun: boolean;
  appPending?: boolean; // its saved application settings aren't deployed yet
  appApplied?: { run: string; finished: string | null; lines: string[] }; // its last deploy, and what that changed in them
  relations: Relation[]; // host_relations edges of the network's hosts
  suggestions: Suggestion[];
  onDeploy: (host: string) => void;
  onRemoveDisks?: (host: string) => void; // admins: remove the disks its file marks remove: true
  onClose: () => void;
  inline?: boolean; // opened under its row in the host table, not beside the topology
  onSelect?: (id: string | null) => void; // the router's DMZ and VPN lines open their panels (parts.ts)
}

export function HostPanel({ network, hostId, host, known, model, draft, runs, canEdit, canRun, appPending, appApplied,
                           relations, suggestions, onDeploy, onRemoveDisks, onClose, inline, onSelect }: Props) {
  const name = hostId.slice(network.length + 1);
  const [tab, setTab] = useState<Tab>("host");
  const [width, setWidth] = useState(() => Number(localStorage.getItem(WIDTH_KEY)) || 420);
  const node = model.nodes.find((n) => n.host === hostId);
  const state = node ? stateOf(node, host, known) : "unknown";
  // Its data disks as the file sets them (docs/plans/completed/DATA-DISK.md).
  const disks = node?.hardware?.data_disks ?? [];
  const marked = disks.some((disk) => disk.remove);
  const { armed } = useContext(DestroyArmed);
  // Uses its router would drop: deploying it stops until the files open them.
  const blocked = node?.deploy_blocked ?? [];
  // What the Dependencies tab asks you to look at.
  const attention = relations.filter((e) => e.from === hostId && e.source === "uses" && e.opened === "").length
    + suggestions.filter((s) => s.from === hostId && !s.ignored).length;
  const isAdmin = useCan("admin");
  const { start, error: moveError, starting } = useStartRun();
  const [moving, setMoving] = useState(false);
  // A move is pending when the saved file asks for another template than the VM runs.
  const movePending = !!(host?.deployed && host.runs && host.template && host.runs !== host.template);
  // Moving the host to another network (docs/plans/completed/MOVE-HOST.md, section 4),
  // and a move saved but not run yet: its VM is still tagged for another network.
  const [moveDialog, setMoveDialog] = useState(false);
  const [movedTo, setMovedTo] = useState<string | null>(null);
  const [releases, setReleases] = useState(false);
  useEffect(() => { api.repo().then((r) => setReleases(!!r.git)).catch(() => setReleases(false)); }, []);
  const netMoveFrom = host?.move_from ?? null;
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [hostId]);
  // What the server's checks found about it (docs/plans/SCHEDULED-CHECKS.md).
  const found = hostItems(allItems(useChecks().view), hostId);

  // Drag the left edge to resize; the width is kept in this browser.
  const startResize = (e: React.PointerEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = width;
    const move = (ev: PointerEvent) => setWidth(Math.max(MIN_W, Math.min(MAX_W, startW + startX - ev.clientX)));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setWidth((w) => { localStorage.setItem(WIDTH_KEY, String(w)); return w; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const resizeKeys = (e: React.KeyboardEvent) => {
    const step = e.key === "ArrowLeft" ? 20 : e.key === "ArrowRight" ? -20 : 0;
    if (!step) return;
    e.preventDefault();
    setWidth((w) => { const n = Math.max(MIN_W, Math.min(MAX_W, w + step)); localStorage.setItem(WIDTH_KEY, String(n)); return n; });
  };

  return (
    <aside className={`host-panel${inline ? " inline" : ""}`} style={{ "--panel-w": `${width}px` } as React.CSSProperties} aria-label={`${name} settings`}
           onKeyDown={(e) => { if (e.key === "Escape" && (e.target as HTMLElement).tagName !== "INPUT") onClose(); }}>
      {!inline && <div className="panel-resize" role="separator" aria-orientation="vertical" aria-label="Resize the panel"
           aria-valuenow={width} aria-valuemin={MIN_W} aria-valuemax={MAX_W} tabIndex={0}
           onPointerDown={startResize} onKeyDown={resizeKeys} />}
      <div className="panel-head">
        <div>
          <div className="panel-title">
            <h2 ref={heading} tabIndex={-1}>
              {node?.deployed !== undefined && <span className={`dot state-${state}`} aria-hidden />}
              {name}
              {host?.core && <> <span className="badge warn" title="core: true">core</span></>}
            </h2>
            {canEdit && (
              <button className="small-button" onClick={() => onDeploy(name)} disabled={(!canRun && !draft.dirty) || blocked.length > 0}
                      title={blocked.length ? "Its deploy would stop: a use its router drops (see below)"
                        : draft.dirty ? "Review and save the changes first" : !canRun ? "Not while the file has problems or a run uses the network" : undefined}>
                {draft.dirty ? "Save and deploy…" : "Deploy host"}
              </button>
            )}
          </div>
          <div className="muted small">
            {host ? <>{host.type} · VM {host.vm_id} · <code>{host.ip}</code> · {host.zone}</> : "Not in the saved file yet"}
            {STATE_LABEL[state] && <> · {STATE_LABEL[state]}</>}
          </div>
          {disks.length > 0 && (
            <div className="muted small">
              Data disks:{" "}
              {disks.map((disk, i) => (
                <span key={i}>{i > 0 ? "; " : ""}{disk.size_gb} GB at <code>{disk.mount}</code>{disk.remove ? " (to remove)" : ""}</span>
              ))}
            </div>
          )}
          {marked && onRemoveDisks && (
            <div className="actions">
              <button className="small-button danger" onClick={() => onRemoveDisks(name)}
                      disabled={!canRun || !armed || host?.deployed === false}
                      title={!armed ? DESTROY_OFF_TITLE : host?.deployed === false ? "Its VM doesn't exist yet"
                        : !canRun ? "Not while the file has problems or a run uses the network" : undefined}>
                Remove data disks…
              </button>
            </div>
          )}
          {node?.kind === "router" && model.type === "isolated" && <RouterParts network={network} node={node} onSelect={onSelect} />}
          {(host?.type ?? node?.type) === "proxy" ? <Sites model={model} proxy />
            : node?.kind === "host" && <Sites model={model} host={name} />}
          {host?.template && (
            <div className="muted small">
              {host.deployed === true && host.runs ? <>Runs NixOS {host.runs_release ?? "?"} (<code>{host.runs}</code>)</>
                : host.deployed === true ? <>Its template isn't recorded yet: its next deploy records it</>
                : host.deployed === false ? <>NixOS {host.release ?? "?"} (<code>{host.template}</code>) once it's deployed</>
                : <>Its file asks for NixOS {host.release ?? "?"} (<code>{host.template}</code>)</>}
            </div>
          )}
        </div>
        <button className="small-button" onClick={onClose} aria-label="Close the panel" title="Close (Esc)">×</button>
      </div>
      <CheckNotes items={found} className="panel-blocked" />
      {movePending && host && (
        <div className="notice warn panel-blocked">
          <p className="flush">
            Move pending: <code>{host.runs}</code> → <code>{host.template}</code>. Its file asks for NixOS {host.release},
            and its VM runs {host.runs_release}. A deploy stops for {name} until it's moved.
          </p>
          {isAdmin ? (
            <div className="actions">
              <button onClick={() => setMoving(true)} disabled={starting || draft.dirty}
                      title={draft.dirty ? "Review and save the changes first" : undefined}>
                Move to {host.template}…
              </button>
            </div>
          ) : <p className="flush small">Moving a host needs the admin role.</p>}
          {moveError && <p className="flush" role="alert">{moveError}</p>}
        </div>
      )}
      {moving && host && (
        <ConfirmDialog
          title={`Move ${name} to ${host.template}?`}
          name={name}
          action={`Move ${name}`}
          onClose={() => setMoving(false)}
          onConfirm={(typed, code) => {
            setMoving(false);
            start({ action: "template-move", network, host: name, confirm: typed, code });
          }}
        >
          <p>
            This moves {name} from NixOS {host.runs_release} to {host.release} in place, with the selected release's
            files: it builds the new system, snapshots the VM's disks, switches, reboots and checks it. If a step after
            the switch fails, it goes back to the generation it ran and checks it again. The snapshot is kept either way,
            and the run says how to remove it.
          </p>
        </ConfirmDialog>
      )}
      {netMoveFrom && (
        <div className="notice warn panel-blocked">
          <p className="flush">
            Move pending: {name}'s entry is on {network}, and its VM is still on {netMoveFrom}. Move now runs{" "}
            <code>move-host</code>, which checks it's a move, copies its secrets and moves the VM, its disks kept.
            {releases && " It uses the selected release, which must hold the move."}
          </p>
          {canEdit ? (
            <div className="actions">
              <button onClick={() => start({ action: "move-host", network, host: name, source: netMoveFrom })}
                      disabled={starting || !canRun} title={!canRun ? "Not while the file has problems or a run uses the network" : undefined}>
                Move now
              </button>
            </div>
          ) : <p className="flush small">Moving a host needs the operator role.</p>}
          {moveError && <p className="flush" role="alert">{moveError}</p>}
        </div>
      )}
      {canEdit && host && !inline && (
        <div className="actions panel-move">
          <button className="small-button" onClick={() => setMoveDialog(true)} disabled={draft.dirty || !!netMoveFrom}
                  title={draft.dirty ? "Review and save the changes first" : netMoveFrom ? "Its last move hasn't run yet" : undefined}>
            Move to network…
          </button>
        </div>
      )}
      {moveDialog && host && (
        <NetworkMoveDialog network={network} host={name} type={host.type} releases={releases}
                           onSaved={(dst) => setMovedTo(dst)}
                           onClose={() => {
                             setMoveDialog(false);
                             // Saved: the host is on the other network now, so go there.
                             if (movedTo) window.location.hash = `#/networks/${movedTo}/host/${encodeURIComponent(name)}`;
                           }} />
      )}
      {blocked.length > 0 && (
        <div className="notice warn panel-blocked">
          Deploying {name} stops before changing anything until these are fixed in the network files:
          <ul>{blocked.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </div>
      )}
      <DraftChanges name={name} draft={draft} canEdit={canEdit} />
      <div className="tabs panel-tabs" role="tablist">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>
            {label}
            {id === "apps" && appPending && <> <span className="badge warn" title="Saved, not deployed yet">not applied</span></>}
            {id === "deps" && attention > 0 && <> <span className="badge warn" title="Uses not opened, and relationships suggested but not declared">{attention}</span></>}
          </button>
        ))}
      </div>
      <div className="panel-body">
        {tab === "history" ? <History network={network} name={name} runs={runs} savedAt={draft.saved} />
          : tab === "yaml" ? <HostYaml network={network} name={name} draft={draft} canEdit={canEdit} />
          : <Settings tab={tab} name={name} draft={draft} canEdit={canEdit} model={model} hostId={hostId} network={network}
                      appPending={appPending} appApplied={appApplied} relations={relations} suggestions={suggestions} />}
      </div>
    </aside>
  );
}

/** This host's changes in the draft, path by path, each with a revert that
 * undoes it alone as a new edit (DRAFT-DIFF-AND-COMMANDS.md S2.2). */
function DraftChanges({ name, draft, canEdit }: { name: string; draft: Draft; canEdit: boolean }) {
  const entries = hostEntries(draft.dirty ? draft.state?.changes?.structure ?? [] : [], name);
  if (!entries.length) return null;
  const revert = (r: Revert) => (r.app ? draft.changeApp(r.app, r.changes) : draft.change(r.changes));
  return (
    <details className="draft-changes" open>
      <summary>Unsaved changes here <span className="badge">{entries.length}</span></summary>
      <ul>
        {entries.map((e, i) => {
          const r = canEdit ? inverseOf(e) : null;
          return (
            <li key={i} className={`change-${e.kind}`}>
              <span>{entryText(e)}</span>
              {r && <button className="small-button" onClick={() => revert(r)}
                            title={`Undo this change alone, as a new edit.${r.note ? ` ${r.note}` : ""}`}>Revert</button>}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

/** The router's DMZ and VPN, each opening its own panel (docs/plans/NETWORK-FEATURES-UI.md, N3.4). */
function RouterParts({ network, node, onSelect }: { network: string; node: DiagramNode; onSelect?: (id: string | null) => void }) {
  const open = (part: "dmz" | "vpn") => onSelect && (() => onSelect(partId(network, part)));
  const line = (label: string, text: React.ReactNode, part: "dmz" | "vpn") => (
    <div className="muted small">
      {label}: {open(part) ? <button className="link-button" onClick={open(part)!}>{text} →</button> : text}
    </div>
  );
  return (
    <>
      {node.dmz ? line("DMZ", <><code>{node.dmz.cidr}</code> on <code>{node.dmz.bridge}</code></>, "dmz")
        : <div className="muted small">No DMZ: add one with the palette's Network section.</div>}
      {node.vpn ? line("VPN", <><code>{node.vpn.cidr}</code>, {node.vpn.peers} peer{node.vpn.peers === 1 ? "" : "s"}</>, "vpn")
        : <div className="muted small">No VPN: add one with the palette's Network section.</div>}
    </>
  );
}

/** A site's last check beside its URL: answers, days left, or what's wrong (detail in its title). */
function SiteStatusText({ result, now }: { result: SiteResult | undefined; now: number | undefined }) {
  const st = siteStatus(result);
  if (!st.text) return null;
  const title = [result?.detail, result?.why, result && now ? `Checked ${seenAgo(result.checked, now)}.` : ""]
    .filter(Boolean).join(" ");
  return <span className={`site-status ${st.tone}`} title={title}> · {st.text}</span>;
}

/** The URLs the proxy serves: on the proxy's panel every route, on another
 * host's the routes to it. Taken from the saved file, so a route shows once
 * it's saved and works once the proxy is deployed. */
function Sites({ model, host, proxy }: { model: DiagramModel; host?: string; proxy?: boolean }) {
  const sites = proxySites(model, proxy ? undefined : host);
  const results = useSiteResults();
  const now = useChecks().view?.now;
  if (!sites.length) {
    return proxy ? <div className="muted small">No sites yet: give a host a <code>proxy:</code> route, or drop the palette's web route on it.</div> : null;
  }
  const wan = routerWan(model);
  const external = sites.some((s) => s.external);
  return (
    <div className="panel-sites">
      <div className="muted small">{proxy ? "Serves" : "Served by the proxy at"}:</div>
      <ul>
        {sites.map((s) => (
          <li key={s.name} className="small">
            <a href={s.url} target="_blank" rel="noreferrer"><code>{s.url}</code></a>
            {proxy && <span className="muted"> → {s.host}:{s.port}</span>}
            {!s.external && <span className="muted"> (internal)</span>}
            <SiteStatusText result={results[s.fqdn]} now={now} />
          </li>
        ))}
      </ul>
      {external && wan && model.type === "isolated" && (
        <div className="muted small">
          From home, external sites go through the router at <code>{wan}</code>: point their names at it on the home
          router, or in your machine's hosts file.
        </div>
      )}
      {sites.some((s) => !s.external) && (
        <div className="muted small">Internal sites answer only this network's LAN and its VPN.</div>
      )}
    </div>
  );
}

/** The tabs drawn from the draft: the host's settings, its application settings and its dependencies. */
// Hosts whose open port forwards get a hint to limit them with from:.
const LIMIT_HINT_TYPES = new Set(["postgres", "openbao"]);

function Settings({ tab, name, draft, canEdit, model, hostId, network, appPending, appApplied, relations, suggestions }: {
  tab: Exclude<Tab, "history" | "yaml">;
  name: string; draft: Draft; canEdit: boolean; model: DiagramModel; hostId: string; network: string;
  appPending?: boolean; appApplied?: Props["appApplied"]; relations: Relation[]; suggestions: Suggestion[];
}) {
  const { state, schemas } = draft;
  if (draft.error && !state) return <div className="notice error" role="alert">{draft.error}</div>;
  if (!state || !schemas) return <p className="muted">Loading…</p>;
  const hosts: Json[] = Array.isArray(state.data?.hosts) ? state.data.hosts : [];
  const index = hosts.findIndex((h) => h?.name === name);
  if (index < 0) {
    return <p className="muted">{name} isn't in the draft of the file. It was renamed or removed; undo or discard to get it back.</p>;
  }
  const mine = (list: string[]) => list.filter((m) => m.includes(`host ${name} (network`));
  const problems = mine(state.errors);
  const node = model.nodes.find((n) => n.host === hostId);
  // Uses that stop its deploy have their own notice at the top of the panel;
  // dependency suggestions are in their own tab.
  const warnings = mine(state.warnings).filter((m) => !(node?.deploy_blocked ?? []).includes(m) && !isDependencyMessage(m));
  const type = String(hosts[index]?.type ?? "");
  const spec = schemas.app_settings?.[type];
  if (tab === "apps") {
    return (
      <>
        {!canEdit && <p className="muted small">Changing application settings needs the operator role.</p>}
        {spec ? <AppSettings network={network} host={name} type={type} draft={draft} spec={spec} canEdit={canEdit}
                             pending={appPending} applied={appApplied} />
          : <p className="muted small">{type} hosts take no application settings: everything they set comes from their
              host settings. See networks/README.md, Application settings.</p>}
      </>
    );
  }
  if (tab === "deps") {
    return (
      <>
        {!canEdit && <p className="muted small">Changing dependencies needs the operator role.</p>}
        <UsesSection network={network} name={name} hostId={hostId} relations={relations} suggestions={suggestions}
                     draft={draft} canEdit={canEdit} />
      </>
    );
  }
  const nodeId = node?.id;
  const reachedFrom = node?.reached_from ?? [];
  const traffic = model.edges.filter((e) => e.kind !== "link" && e.kind !== "uses" && (e.from === nodeId || e.to === nodeId));
  const nodeName = (id: string) => model.nodes.find((n) => n.id === id)?.lines[0]
    ?? model.groups.find((g) => g.id === id)?.lines[0] ?? id;
  // Hosts across a transit gateway this host reaches or is reached from: their rules are on both routers.
  const across = [...new Set(traffic.flatMap((e) => [e.from, e.to])
    .map((id) => model.nodes.find((n) => n.id === id))
    .filter((n) => n?.kind === "transit_host")
    .map((n) => n!.network!))];
  const gateway = model.nodes.find((n) => n.kind === "transit")?.network;
  // Port forwards to it that anyone on the upstream can use (no from:).
  const upstream = typeof state.data?.network?.upstream === "string" ? state.data.network.upstream : "";
  const openForwards = (node?.services ?? []).flatMap((s) => s.kind === "forward" && !(s.from ?? []).length ? [s] : []);
  return (
    <>
      {problems.length > 0 && <ul className="inline-messages error">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      {warnings.length > 0 && <ul className="inline-messages warn">{warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      {!canEdit && <p className="muted small">Changing settings needs the operator role.</p>}
      <fieldset className="plain" disabled={!canEdit}>
        <HostFields index={index} host={hosts[index]} schemas={schemas} netType={String(state.data?.network?.type ?? "")}
                    skip={type === "router" && state.data?.network?.type === "isolated" ? ["vpn"] : []}
                    netTemplate={typeof state.data?.network?.template === "string" ? state.data.network.template : undefined}
                    onChange={draft.change} problems={[...problems, ...warnings]} hosts={hosts}
                    upstream={state.data?.network?.type === "isolated" && upstream ? upstream : undefined} />
        <HostEntries host={hosts[index]} path={["hosts", index]} netType={String(state.data?.network?.type ?? "")}
                     domain={typeof state.data?.network?.domain === "string" ? state.data.network.domain : ""}
                     hosts={hosts} onChange={draft.change} problems={[...problems, ...warnings]} />
      </fieldset>
      <h3>Traffic</h3>
      {traffic.length === 0 ? <p className="muted small">No forwarded or blocked traffic involves {name}.</p> : (
        <ul className="panel-list">
          {traffic.map((e, i) => (
            <li key={i}>
              <span className={`line ${e.kind}`} aria-hidden /> {e.kind === "flow" ? "allowed" : "blocked"}:{" "}
              {nodeName(e.from)} → {nodeName(e.to)}
              {e.lines.length > 0 && <div className="muted small">{edgeLabel(e)}</div>}
            </li>
          ))}
        </ul>
      )}
      {openForwards.length > 0 && (
        <p className="muted small">
          {openForwards.map((f) => `${f.name} (${f.proto} :${f.wan_port})`).join(", ")}: anyone on {upstream || "the upstream"} can
          use {openForwards.length === 1 ? "this port forward" : "these port forwards"}.
          {LIMIT_HINT_TYPES.has(type) && <> Limit {openForwards.length === 1 ? "it" : "them"} to the machines
            that need {type === "postgres" ? "the database" : "OpenBao"} with <code>from:</code> on the <code>expose:</code> entry,
            in the YAML tab.</>}
        </p>
      )}
      {reachedFrom.length > 0 && (
        <div className="notice">
          The router{reachedFrom.length === 1 ? " of" : "s of"}{" "}
          {reachedFrom.map((n, i) => <span key={n}>{i > 0 ? ", " : ""}<a href={`#/networks/${n}`}>{n}</a></span>)}{" "}
          {reachedFrom.length === 1 ? "has" : "have"} {name}'s address in an upstream rule. If you change its address,
          redeploy {reachedFrom.length === 1 ? "that router" : "those routers"} too.
        </div>
      )}
      {across.length > 0 && (
        <div className="notice">
          {name}'s connections across transit gateway <a href={`#/networks/${gateway}`}>{gateway}</a> are rules on this
          network's router and on the router{across.length === 1 ? "" : "s"} of{" "}
          {across.map((n, i) => <span key={n}>{i > 0 ? ", " : ""}<a href={`#/networks/${n}`}>{n}</a></span>)}. After
          changing them, or {name}'s address, redeploy both.
        </div>
      )}
      {type === "router" && state.data?.network?.type === "isolated" && (
        <p className="muted small">Its VPN, <code>settings.vpn</code>, is edited in the VPN's panel: select the VPN on the
          topology, or add one with the palette.</p>
      )}
      <p className="muted small">
        The palette adds web routes, port forwards, and DMZ, upstream or transit access too, with the hosts to pick from.
      </p>
    </>
  );
}

/** The host's entry in the network file as YAML, edited as text and put back
 * in its place in the draft (the server's yaml change), comments and all. */
function HostYaml({ network, name, draft, canEdit }: { network: string; name: string; draft: Draft; canEdit: boolean }) {
  const { state } = draft;
  const current = state?.hosts_yaml?.[name];
  const index = Array.isArray(state?.data?.hosts) ? state!.data.hosts.findIndex((h: { name?: unknown }) => h?.name === name) : -1;
  // What's typed and not yet in the draft; null: the draft's own text.
  const [typed, setTyped] = useState<string | null>(null);
  const applying = useRef(false);
  // Once the draft has the edit (or an undo changes the entry), show the draft's text again.
  useEffect(() => {
    if (applying.current) { applying.current = false; setTyped(null); }
  }, [current]);
  // A refused edit leaves the typed text, to fix and apply again.
  useEffect(() => { if (draft.error) applying.current = false; }, [draft.error]);
  if (draft.error && !state) return <div className="notice error" role="alert">{draft.error}</div>;
  if (!state) return <p className="muted">Loading…</p>;
  if (index < 0) return <p className="muted">{name} isn't in the draft of the file. It was renamed or removed; undo or discard to get it back.</p>;
  if (current === undefined) {
    return (
      <p className="muted small">{name}'s entry isn't written as a block of settings, so it can't be edited alone. Edit it
        in the <a href={`#/networks/${network}/edit/${encodeURIComponent(name)}`}>editor</a>'s YAML tab.</p>
    );
  }
  const text = typed ?? current;
  const edited = typed !== null && typed !== current;
  const apply = () => {
    applying.current = true;
    draft.change([{ op: "yaml", path: ["hosts", index], value: text }]);
  };
  return (
    <>
      <p className="muted small">
        {name}'s entry in <code>{draft.fileLabel}</code>, comments included. <strong>Apply</strong> puts it in the draft; nothing else in
        the file changes. Renaming it here closes this panel: select it again under its new name.
      </p>
      {edited && draft.error && <div className="notice error" role="alert">{draft.error}</div>}
      {/* No wrapping: a wrapped line would look like a wrongly indented one. */}
      <textarea className="yaml-editor" value={text} readOnly={!canEdit} spellCheck={false} aria-label={`${name} as YAML`} wrap="off"
                rows={Math.min(36, Math.max(10, text.split("\n").length + 1))}
                onChange={(e) => setTyped(e.target.value)}
                onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && edited) { e.preventDefault(); apply(); } }} />
      {canEdit ? (
        <div className="actions">
          <button className="primary" onClick={apply} disabled={!edited} title={edited ? "Ctrl+Enter" : "Nothing changed yet"}>Apply</button>
          <button onClick={() => setTyped(null)} disabled={!edited}>Revert</button>
          <a className="small" href={`#/networks/${network}/edit/${encodeURIComponent(name)}`}>The whole file in the editor</a>
        </div>
      ) : <p className="muted small">Editing it needs the operator role.</p>}
    </>
  );
}

function History({ network, name, runs, savedAt }: { network: string; name: string; runs: Run[]; savedAt: unknown }) {
  const [commits, setCommits] = useState<FileCommit[] | null>(null);
  const [repository, setRepository] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.history(network)
      .then((h) => { setCommits(h.commits); setRepository(h.repository); setError(null); })
      .catch((e) => setError(e.message));
  }, [network, savedAt]);

  const mine = runs.filter((r) => r.host === name || (r.network === network && !r.host)).slice(0, 10);
  const touched = (commits ?? []).filter((c) => Object.values(c.hosts).some((names) => names?.includes(name))
    || c.app_settings?.includes(name));
  const verbOf = (c: FileCommit) => (Object.entries(c.hosts).find(([, names]) => names?.includes(name)) ?? ["change"])[0];
  const what = (c: FileCommit) => {
    const inFile = Object.values(c.hosts).some((names) => names?.includes(name));
    const verb = verbOf(c) === "add" ? "added" : verbOf(c) === "remove" ? "removed" : "changed";
    return [inFile ? verb : null, c.app_settings?.includes(name) ? "application settings changed" : null].filter(Boolean).join(", ");
  };
  return (
    <>
      <h3>Runs</h3>
      {mine.length === 0 ? <p className="muted small">No runs of {name} or its network yet.</p> : (
        <ul className="panel-list">
          {mine.map((r) => (
            <li key={r.id}>
              <a href={`#/runs/${r.id}`}>{r.action}</a>{r.host ? "" : " (network)"}{" "}
              <span className={`badge ${r.status === "succeeded" ? "ok" : r.status === "running" ? "run" : r.status === "failed" ? "bad" : "warn"}`}>
                {r.status}
              </span>
              <div className="muted small">{new Date(r.started).toLocaleString()}{r.user ? ` · ${r.user}` : ""}</div>
            </li>
          ))}
        </ul>
      )}
      <h3>Changes to its settings</h3>
      {error ? <div className="notice error">{error}</div>
        : commits === null ? <p className="muted small">Loading…</p>
        : !repository ? <p className="muted small">The network folder isn't a git repository, so there's no history of changes.</p>
        : touched.length === 0 ? <p className="muted small">No commits in the last {commits.length} of the file or its application settings changed {name}.</p>
        : (
          <ul className="panel-list">
            {touched.map((c) => (
              <li key={c.commit}>
                <code title={c.commit}>{c.short}</code> {c.subject}
                <div className="muted small">{what(c)} · {c.author}, {new Date(c.date).toLocaleString()}</div>
              </li>
            ))}
          </ul>
        )}
    </>
  );
}
