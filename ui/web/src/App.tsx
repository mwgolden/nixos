import { Fragment, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError, SIGNED_OUT, type RepoState, type Session, type Diagram, type HostState, type LockStatus, type NetworkFile, type NetworkSummary, type Overview, type Run } from "./api";
import type { Json } from "./forms";
import { AdminPage } from "./Admin";
import { useLoad } from "./load";
import { CertificatesPage } from "./Certificates";
import { DESTROY_OFF_TITLE, DestroyArmed, DestroySwitch } from "./Destroy";
import { EditorPage } from "./Editor";
import { LoginPage } from "./Login";
import { OpenBaoStatus } from "./OpenBao";
import { ChecksProvider, HeaderChecks, useChecks } from "./Checks";
import { attention, countText, networkItems } from "./checks";
import { AsksCode, RoleContext, useCan } from "./Role";
import { ReleasesPage } from "./Releases";
import { RepoStatus } from "./Repo";
import { ConfirmDialog, RunPage, RunsPage, RunTable, useStartRun } from "./Runs";
import { TemplatesPage } from "./Template";
import { MakeDefaultPage } from "./MakeDefault";
import { MoveHostsPage } from "./MoveHosts";
import { Workbench } from "./diagram/Workbench";
import { HostPanel } from "./diagram/HostPanel";
import { DeleteNetworkDialog, NewNetworkDialog } from "./Networks";
import { RouteLookup, TransitTables } from "./Transit";
import type { Pins } from "./diagram/layout";
import type { LastDeploy, Mark, MenuItem } from "./diagram/NetworkGraph";
import { RunConsoleProvider, useRunConsole } from "./RunConsole";
import { SaveNotices, UndoControls, useDraft, useUndoKeys, type Draft } from "./draft";
import { parseProblem } from "./problems";
import { changesTitle, hostEntries } from "./structure";
import { StaleDraftNotice } from "./Rebase";
import { ReviewDrawer, type DeployTarget } from "./Review";
import { edgeLabel } from "./diagram/layout";

// Pages are picked from the URL hash: #/ for the list, #/networks/<name>
// (and /host/<host> with that host selected, /edit, /edit/<host>), #/runs, #/runs/<id>, #/releases,
// #/templates (#/template too) and its tabs /hosts (?filter=), /snapshots and /build,
// #/templates/default/<name> (Make default), #/templates/move/<name>?hosts= (Move hosts),
// #/ssh, and #/admin/<tab> (tests, repository, secrets, accounts; #/secrets,
// #/accounts and #/remote still open their tab).
function useRoute(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => setRoute(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export function App() {
  const route = useRoute();
  const [armed, setArmed] = useState(false);
  const [session, setSession] = useState<Session | null>(null);
  useEffect(() => {
    const check = () => api.session().then(setSession).catch(() => setSession({ signed_in: false }));
    check();
    window.addEventListener(SIGNED_OUT, check);
    return () => window.removeEventListener(SIGNED_OUT, check);
  }, []);

  if (!session) return <div className="shell"><p className="muted">Loading…</p></div>;
  if (!session.signed_in) {
    return (
      <div className="shell">
        <header className="top"><span className="brand">nixlab</span></header>
        <main><LoginPage session={session} onSignedIn={setSession} /></main>
      </div>
    );
  }
  const logout = () => api.logout().finally(() => { setArmed(false); setSession({ signed_in: false, accounts: true }); });
  return (
    <RoleContext.Provider value={session.role ?? "viewer"}>
    <AsksCode.Provider value={session.asks_code !== false}>
    <DestroyArmed.Provider value={{ armed, setArmed }}>
    <RunConsoleProvider>
    <ChecksProvider>
    <div className="shell">
      <header className="top">
        <a className="brand" href="#/">nixlab</a>
        <nav>
          <a href="#/" aria-current={route.length === 0 || route[0] === "networks" ? "page" : undefined}>Networks</a>
          <a href="#/releases" aria-current={route[0] === "releases" ? "page" : undefined}>Releases</a>
          <a href="#/templates" aria-current={route[0] === "templates" || route[0] === "template" ? "page" : undefined}>
            Templates<TemplatesBadge />
          </a>
          <a href="#/runs" aria-current={route[0] === "runs" ? "page" : undefined}>Runs</a>
          <a href="#/ssh" aria-current={route[0] === "ssh" ? "page" : undefined}>SSH certificates</a>
          <a href="#/admin" aria-current={["admin", "secrets", "accounts", "remote"].includes(route[0]) ? "page" : undefined}>Admin</a>
        </nav>
        <span className="who">
          {session.user} <span className="muted small">{session.role}</span>
          <button className="small-button" onClick={logout}>Log out</button>
        </span>
        <div className="top-tools">
          <HeaderChecks />
          <OpenBaoStatus />
          {session.role === "admin" && <DestroySwitch />}
        </div>
      </header>
      <main>
        {route[0] === "networks" && route[1] && route[2] === "edit" ? (
          <EditorPage name={route[1]} />
        ) : route[0] === "networks" && route[1] ? (
          <NetworkPage name={route[1]} host={route[2] === "host" ? route[3] : undefined} />
        ) : route[0] === "runs" && route[1] ? (
          <RunPage id={route[1]} />
        ) : route[0] === "runs" ? (
          <RunsPage />
        ) : route[0] === "releases" ? (
          <ReleasesPage />
        ) : route[0] === "admin" ? (
          <AdminPage tab={route[1]} />
        ) : route[0] === "accounts" || route[0] === "secrets" ? (
          <AdminPage tab={route[0]} />
        ) : route[0] === "remote" ? (
          <AdminPage tab="repository" />
        ) : route[0] === "ssh" ? (
          <CertificatesPage />
        ) : route[0] === "templates" && route[1] === "default" && route[2] ? (
          <MakeDefaultPage name={decodeURIComponent(route[2])} />
        ) : route[0] === "templates" && route[1] === "move" && route[2] ? (
          <MoveHostsPage target={decodeURIComponent(route[2].split("?")[0])}
                         query={new URLSearchParams(route[2].split("?")[1] ?? "")} />
        ) : route[0] === "templates" || route[0] === "template" ? (
          <TemplatesPage route={route.slice(1)} />
        ) : (
          <NetworksPage />
        )}
      </main>
    </div>
    </ChecksProvider>
    </RunConsoleProvider>
    </DestroyArmed.Provider>
    </AsksCode.Provider>
    </RoleContext.Provider>
  );
}

function Failure({ error }: { error: Error }) {
  const signedOut = error instanceof ApiError && error.status === 401;
  return (
    <div className="notice error" role="alert">
      {signedOut ? "Not signed in." : error.message}
    </div>
  );
}

function Badge({ valid, warnings }: { valid: boolean; warnings: number }) {
  if (!valid) return <span className="badge bad">errors</span>;
  if (warnings) return <span className="badge warn">warnings</span>;
  return <span className="badge ok">valid</span>;
}

function Messages({ title, items, kind }: { title: string; items: string[]; kind: "error" | "warn" }) {
  if (!items.length) return null;
  return (
    <section className={`messages ${kind}`}>
      <h3>{title}</h3>
      <ul>{items.map((m, i) => <li key={i}>{m}</li>)}</ul>
    </section>
  );
}

function NetworksPage() {
  const { data, error, loading, reload } = useLoad<Overview>(api.networks, []);
  const canOperate = useCan("operator");
  const canDelete = useCan("admin");
  const { armed } = useContext(DestroyArmed);
  const [making, setMaking] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // A delete's destroy deletes the file when it's done: show the list as it is then.
  const finished = useRunConsole()?.finished ?? 0;
  useEffect(() => { if (finished) reload(); }, [finished]); // reload is stable for this page
  return (
    <>
      <div className="page-head">
        <h1>Networks</h1>
        <div className="section-tools">
          <button onClick={reload} disabled={loading}>{loading ? "Checking…" : "Check again"}</button>
          {canOperate && <button className="primary" onClick={() => setMaking(true)}>New network…</button>}
        </div>
      </div>
      {making && <NewNetworkDialog onClose={() => setMaking(false)} onMade={(n) => { window.location.hash = `#/networks/${n}`; }} />}
      {deleting && (
        <DeleteNetworkDialog name={deleting} onClose={() => setDeleting(null)}
                             onDeleted={(m) => { setNotice(m); reload(); }}
                             onStarted={() => setNotice(`Destroying ${deleting}'s VMs; its file is deleted once that succeeds. Follow it in the console below.`)} />
      )}
      {notice && <div className="notice ok-notice" role="status">{notice}</div>}
      <p className="lede">
        One entry per file in <code>{data?.folder ?? "networks/"}</code>, checked together with the same rules as{" "}
        <code>validate-network.yaml</code>. <strong>New network…</strong> makes a file; deleting one (admins) destroys its VMs first.
      </p>
      <RepoStatus folder={data?.folder} onSynced={reload} />
      {error && <Failure error={error} />}
      {data && (
        <>
          <Messages title="Problems outside any one file" items={data.errors} kind="error" />
          <Messages title="Warnings outside any one file" items={data.warnings} kind="warn" />
          <div className="cards">
            {data.networks.map((n) => (
              <NetworkCard key={n.name} network={n}
                           onDelete={canDelete ? () => { setNotice(null); setDeleting(n.name); } : undefined} armed={armed} />
            ))}
          </div>
          {data.networks.length === 0 && <p>No network files yet.</p>}
        </>
      )}
    </>
  );
}

function NetworkCard({ network: n, onDelete, armed }: { network: NetworkSummary; onDelete?: () => void; armed: boolean }) {
  // What the checks found about the network and its hosts (checks.ts).
  const found = networkItems(attention(useChecks().view), n.name);
  return (
    <div className="card-wrap">
    <a className="card" href={`#/networks/${n.name}`}>
      <div className="card-head">
        <h2>{n.name}</h2>
        <Badge valid={n.valid} warnings={n.warnings.length} />
      </div>
      <dl className="facts">
        <dt>Type</dt><dd>{n.type ?? "—"}</dd>
        <dt>Subnet</dt><dd>{n.cidr ?? "—"}</dd>
        {n.upstream && (<><dt>Upstream</dt><dd>{n.upstream}</dd></>)}
        {n.transit && (<><dt>Transit</dt><dd>{n.transit}</dd></>)}
        {n.type === "transit" && (<><dt>Attached</dt><dd>{(n.attachments ?? []).join(", ") || "none yet"}</dd></>)}
        {n.type === "transit" && (<><dt>Route tables</dt><dd>{(n.route_tables ?? []).length}</dd></>)}
        {n.type !== "transit" && <><dt>Hosts</dt><dd>{n.hosts.length}</dd></>}
      </dl>
      {!n.valid && <p className="card-note">{n.errors.length} problem{n.errors.length === 1 ? "" : "s"}</p>}
      {found.length > 0 && (
        <p className={`card-note check-card-note ${found.some((i) => i.severity === "bad") ? "bad" : "warn"}`}
           title={found.map((i) => i.text).join("\n")}>
          Checks: {countText(found)}
        </p>
      )}
    </a>
    {onDelete && (
      <button className="small-button danger card-action" onClick={onDelete} disabled={!armed}
              title={armed ? `Destroy ${n.name}'s VMs and delete its file` : DESTROY_OFF_TITLE}>Delete…</button>
    )}
    </div>
  );
}

function stateLabel(h: HostState, known: boolean): [string, string] {
  if (!known || h.deployed === null) return ["unknown", "unknown"];
  if (!h.deployed) return ["not deployed", "missing"];
  if (h.status && h.status !== "running") return [h.status, "stopped"];
  return [h.status ?? "deployed", "running"];
}

/** The network page's unsaved edits, from the host panel: undo, discard, and review before saving. */
function DraftBar({ draft, network, onReview, onHost }: {
  draft: Draft; network: string; onReview: () => void; onHost: (host: string) => void;
}) {
  const { state } = draft;
  if (!draft.dirty && !draft.saved && !draft.saveError && !draft.stale) return null;
  const listed = state ? [...state.errors, ...state.other_errors].map((m) => parseProblem(m, network)) : [];
  const problems = listed.length;
  return (
    <div className="draft-bar">
      <StaleDraftNotice draft={draft} />
      {!draft.dirty && <SaveNotices draft={draft} />}
      {draft.dirty && state && (
        <div className={`notice ${state.valid ? "warn" : "error"}`}>
          <div className="draft-head">
            <span>
              Unsaved changes to <code>{draft.fileLabel}</code>
              {state.summary && <span className="muted"> · {state.summary.replace(/^[^:]*: /, "")}</span>}
              {problems > 0 && <> · {problems} problem{problems === 1 ? "" : "s"}, fix {problems === 1 ? "it" : "them"} to save</>}
            </span>
            <span className="actions">
              <UndoControls draft={draft} small />
              <button className="small-button" onClick={draft.discard}>Discard</button>
              <button className="small-button primary" onClick={onReview}>Review and save…</button>
            </span>
          </div>
          {problems > 0 && (
            <ul className="draft-problems">
              {listed.slice(0, DRAFT_PROBLEMS_SHOWN).map((p, i) => (
                <li key={i}>
                  {p.host ? <>
                    <button className="link-button" onClick={() => onHost(p.host!)} title={`Show ${p.host}'s settings`}>{p.host}</button>: {p.text}
                  </> : p.text}
                </li>
              ))}
              {problems > DRAFT_PROBLEMS_SHOWN && (
                <li><button className="link-button" onClick={onReview}>and {problems - DRAFT_PROBLEMS_SHOWN} more</button></li>
              )}
            </ul>
          )}
          {draft.error && <div role="alert">{draft.error}</div>}
        </div>
      )}
    </div>
  );
}

/** How many of a draft's problems its bar lists; the rest are in Review. */
const DRAFT_PROBLEMS_SHOWN = 5;

/** While a draft has edits, its diagram (from the server, as the playbooks would see it) and which hosts it adds or changes. */
function useDraftDiagram(name: string, draft: Draft) {
  const [diagram, setDiagram] = useState<Diagram | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const text = draft.dirty ? draft.state?.text ?? null : null;
  useEffect(() => {
    if (text === null) { setDiagram(null); setNote(null); return; }
    // Drawn with its problems too (DRAFT-DIFF-AND-COMMANDS.md D0.2): the
    // server leaves out only what it can't draw, and says which.
    let alive = true;
    const t = window.setTimeout(() => {
      api.diagramPreview(name, text)
        .then((d) => { if (alive) { setDiagram(d); setNote(null); } })
        .catch(() => {
          if (!alive) return;
          setDiagram(null);
          setNote("The map shows the saved file: the draft's problems stop it being drawn. They're listed above.");
        });
    }, 250);
    return () => { alive = false; window.clearTimeout(t); };
  }, [name, text]);
  const shown = text ? diagram : null;
  const marks = useMemo(() => {
    const m = new Map<string, Mark>();
    if (!text) return m;
    for (const id of Object.keys(shown?.problems ?? {})) m.set(id, "problem");
    const h = draft.state?.changes?.hosts ?? {};
    for (const n of h.add ?? []) if (!m.has(`${name}.${n}`)) m.set(`${name}.${n}`, "added");
    for (const n of [...(h.change ?? []), ...(draft.state?.changes?.app_settings ?? [])]) {
      if (!m.has(`${name}.${n}`)) m.set(`${name}.${n}`, "changed");
    }
    return m;
  }, [name, text, shown, draft.state?.changes]);
  // Each mark's tooltip: a problem's messages, or how many changes and which (S2.3).
  const markTitles = useMemo(() => {
    const t = new Map<string, string>();
    if (!text) return t;
    const entries = draft.state?.changes?.structure ?? [];
    for (const [id, mark] of marks) {
      const host = id.slice(name.length + 1);
      if (mark === "problem") {
        const list = (shown?.problems?.[id] ?? []).map((m) => parseProblem(m, name).text);
        t.set(id, `${list.length} problem${list.length === 1 ? "" : "s"}: ${list.join(" ")}`);
      } else if (mark === "changed") {
        const mine = hostEntries(entries, host);
        if (mine.length) t.set(id, changesTitle(mine));
      } else if (mark === "added") {
        t.set(id, "New in the draft, not saved yet");
      }
    }
    return t;
  }, [name, text, marks, shown, draft.state?.changes]);
  return { diagram: shown, note, marks, markTitles, leftOut: shown?.left_out ?? [] };
}

/** Why the map isn't the draft's, or which of its hosts it couldn't draw, each a link to its panel. */
/** A row of the host table: the host as the diagram shown has it, its
 * problems in the draft, and whether it had to be left off the map, when
 * it's read from the draft's data instead. */
interface HostRow { host: HostState; problems: string[]; leftOut: boolean }

function hostRows(network: string, shown: Diagram | null, draft: Draft): HostRow[] {
  if (!shown) return [];
  const problems = shown.problems ?? {};
  const rows: HostRow[] = shown.hosts.map((h) => ({ host: h, problems: problems[h.id] ?? [], leftOut: false }));
  const data: Json[] = Array.isArray(draft.state?.data?.hosts) ? draft.state!.data.hosts : [];
  for (const name of shown.left_out ?? []) {
    const entry = data.find((x) => x?.name === name) ?? {};
    const id = `${network}.${name}`;
    rows.push({
      host: { id, name, type: String(entry.type ?? ""), vm_id: entry.vm_id, ip: String(entry.ip ?? ""),
              zone: String(entry.zone ?? "lan"), deployed: null, status: null } as HostState,
      problems: problems[id] ?? [], leftOut: true,
    });
  }
  return rows;
}

function DraftMapNotes({ note, leftOut, onHost }: { note: string | null; leftOut: string[]; onHost: (host: string) => void }) {
  if (!note && !leftOut.length) return null;
  return (
    <div className="notice warn draft-map-note" role="status">
      {note ?? <>
        Not on the map until {leftOut.length === 1 ? "its problem is" : "their problems are"} fixed:{" "}
        {leftOut.map((h, i) => <span key={h}>{i > 0 && ", "}
          <button className="link-button" onClick={() => onHost(h)} title={`Show ${h}'s settings`}>{h}</button></span>)}
      </>}
    </div>
  );
}

/** The draft's marks, and "not applied" on hosts whose saved application settings their last deploy didn't install. */
function withPending(name: string, d: Diagram, marks: Map<string, Mark>): Map<string, Mark> {
  const pending = d.app_settings_pending ?? [];
  if (!pending.length) return marks;
  const m = new Map(marks);
  for (const h of pending) if (!m.has(`${name}.${h}`)) m.set(`${name}.${h}`, "pending");
  return m;
}

// deploy-network's deploy_parallel: the playbook's default and its limit
// (deploy_parallel_error in plugins/filter/network_config.py).
const DEPLOY_PARALLEL_DEFAULT = 3;
const DEPLOY_PARALLEL_MAX = 8;

/** Each host's last deploy from this UI, from the network's run history: its own deploys and the network's. */
function lastDeployOf(network: string, runs: Run[], hosts: HostState[]): Map<string, LastDeploy> {
  const out = new Map<string, LastDeploy>();
  for (const r of runs) { // newest first
    if (r.network !== network || r.status === "running" || r.status === "cancelling") continue;
    const ok = r.status === "succeeded";
    if (r.action === "deploy-host" && r.host && !out.has(`${network}.${r.host}`)) out.set(`${network}.${r.host}`, { ok, when: r.started });
    if (r.action === "deploy-network") for (const h of hosts) if (!out.has(h.id)) out.set(h.id, { ok, when: r.started });
  }
  return out;
}

function NetworkPage({ name, host }: { name: string; host?: string }) {
  const file = useLoad<NetworkFile>(() => api.network(name), [name]);
  const [refresh, setRefresh] = useState(0);
  const diagram = useLoad<Diagram>(() => api.diagram(name, refresh > 0), [name, refresh]);
  const [selected, setSelected] = useState<string | null>(host ? `${name}.${host}` : null);
  // The page's tabs: the topology, the host and connection tables, and recent runs; on a
  // transit network also its route tables and a route lookup (Transit.tsx).
  const [tab, setTab] = useState<"topology" | "hosts" | "routes" | "lookup" | "runs">("topology");
  // The host open in the Hosts and connections tab: apart from the topology's selection.
  const [expanded, setExpanded] = useState<string | null>(null);
  // #/networks/<name>/host/<host>, as a reached upstream host on another
  // network's diagram links here.
  useEffect(() => { if (host) { setSelected(`${name}.${host}`); setTab("topology"); } }, [name, host]);
  const draft = useDraft(name);
  // A problem's link: the host's panel, under its row in the host table,
  // or beside the topology from any other tab.
  const showHost = (h: string) => {
    if (tab === "hosts") { setExpanded(`${name}.${h}`); return; }
    setSelected(`${name}.${h}`);
    setTab("topology");
  };
  const activity = useRunConsole()?.activity;
  const draftView = useDraftDiagram(name, draft);
  // Where hosts were dragged to on the diagram, kept (and committed) in <name>.layout.json.
  const [pins, setPins] = useState<Pins>({});
  const [layoutError, setLayoutError] = useState<string | null>(null);
  useEffect(() => { api.layout(name).then((l) => setPins(l.positions)).catch(() => setPins({})); }, [name]);
  const savePins = (next: Pins) => {
    setPins(next);
    setLayoutError(null);
    api.saveLayout(name, next).then((r) => setLayoutError(r.commit_error)).catch((e: Error) => setLayoutError(e.message));
  };
  const d = diagram.data;
  // The draft's diagram while there is one, else the saved file's.
  const shown = draftView.diagram ?? d;
  // The host table and connections show the draft too (DRAFT-DIFF-AND-COMMANDS.md D0.3).
  const nodeNames = new Map(shown?.model.nodes.map((n) => [n.id, n.lines[0]]) ?? []);
  const groupNames = new Map(shown?.model.groups.map((g) => [g.id, g.lines[0]]) ?? []);
  const endName = (id: string) => nodeNames.get(id) ?? groupNames.get(id) ?? id;
  const flows = shown?.model.edges.filter((e) => e.kind !== "link") ?? [];
  const tableHosts = hostRows(name, shown, draft);
  const deployedCount = d?.hosts.filter((h) => h.deployed).length ?? 0;
  // docs/plans/completed/HOST-DEPENDENCIES.md: hosts whose deploy would stop on a use
  // their router drops (in the draft, when there is one), relationships
  // found but not declared, and what uses a host.
  const blockedHosts = (shown?.model.nodes ?? []).filter((n) => n.host && n.deploy_blocked?.length);
  const isBlocked = (hostId: string) => blockedHosts.some((n) => n.host === hostId);
  const openSuggestions = (shown?.suggestions ?? []).filter((s) => !s.ignored);
  const usersOf = (host: string) => (d?.relations ?? []).filter((e) => e.to === `${name}.${host}` && e.source !== "router");
  const locks = useLoad<LockStatus>(api.locks, [name]);
  const history = useLoad<{ runs: Run[] }>(() => api.runs(name), [name]);
  const busy = locks.data?.networks[name] ?? null;
  const lastDeploy = useMemo(() => lastDeployOf(name, history.data?.runs ?? [], diagram.data?.hosts ?? []),
                             [name, history.data, diagram.data]);
  const { start, error: startError, starting, clear } = useStartRun();
  const [restart, setRestart] = useState(false);
  // Deploys may move a data disk's mount, restarting the VM (-e nixos_base_data_disk_move=true, docs/plans/completed/DATA-DISK.md 3.6).
  const [moveDisks, setMoveDisks] = useState(false);
  // remove-data-disk: keep the volumes as unused disks instead of deleting them.
  const [keepVolume, setKeepVolume] = useState(false);
  // Hosts deploy-network deploys at the same time (deploy_parallel, docs/plans/completed/PARALLEL-DEPLOY.md).
  const [parallel, setParallel] = useState(DEPLOY_PARALLEL_DEFAULT);
  // On a transit network: also redeploy the attached networks' routers (deploy-network -e transit_routers=true).
  const [transitRouters, setTransitRouters] = useState(false);
  const [confirm, setConfirm] = useState<null | { kind: "network" } | { kind: "host"; host: string } | { kind: "disks"; host: string }>(null);
  // Isolated networks whose upstream rules name a host, from the diagram model.
  const reachedFrom = (host: string) =>
    diagram.data?.model.nodes.find((n) => n.host === `${name}.${host}`)?.reached_from ?? [];
  const [removeBridge, setRemoveBridge] = useState(false);
  const canOperate = useCan("operator");
  const canDestroy = useCan("admin");
  useUndoKeys(draft, canOperate);
  const canRun = canOperate && !busy && !starting && !!file.data?.valid;
  const coreHosts = d?.hosts.filter((h) => h.core).map((h) => h.name) ?? [];
  const isCore = (host: string) => coreHosts.includes(host);
  const { armed, setArmed } = useContext(DestroyArmed);
  const destroyTitle = armed ? undefined : DESTROY_OFF_TITLE;
  const [review, setReview] = useState<null | { focus: DeployTarget | null }>(null);
  const [deleting, setDeleting] = useState(false);
  // Whether deploys read the selected release (the network folder is a repository), and how far the branch is ahead of it.
  const repo = useLoad<RepoState>(api.repo, []);
  const release = useLoad(api.selected, []);
  const releases = !!repo.data?.git;
  const afterSave = () => { file.reload(); diagram.reload(); release.reload(); };
  const isTransit = d?.model.type === "transit";
  const attachedNetworks = (d?.model.nodes ?? []).filter((n) => n.kind === "attachment").map((n) => n.network!);
  const deploy = (t: DeployTarget) => start(t.kind === "network"
    ? { action: "deploy-network", network: name,
        options: { restart, move_disks: moveDisks, parallel, ...(isTransit && transitRouters ? { transit_routers: true } : {}) } }
    : { action: "deploy-host", network: name, host: t.host, options: { restart, move_disks: moveDisks } });
  // With unsaved edits a deploy goes through the review: save first, then deploy.
  const deployOrReview = (t: DeployTarget) => (draft.dirty ? setReview({ focus: t }) : deploy(t));
  const deployHost = (host: string) => deployOrReview({ kind: "host", host });
  const removeDisks = canDestroy ? (host: string) => { clear(); setConfirm({ kind: "disks", host }); } : undefined;
  // The saved file's disks marked remove: true, from the diagram model (docs/plans/completed/DATA-DISK.md, 3.10).
  const disksToRemove = (hostId: string) =>
    (diagram.data?.model.nodes.find((n) => n.host === hostId)?.hardware?.data_disks ?? [])
      .map((disk, i) => ({ ...disk, slot: `scsi${i + 1}` })).filter((disk) => disk.remove);
  const menuFor = (hostId: string): MenuItem[] => {
    const host = hostId.slice(name.length + 1);
    const items: MenuItem[] = [{ label: "Show its settings", onSelect: () => setSelected(hostId) }];
    if (canOperate) {
      items.push({ label: draft.dirty ? "Save and deploy host…" : "Deploy host", onSelect: () => deployHost(host),
                   disabled: (!canRun && !draft.dirty) || isBlocked(hostId),
                   title: isBlocked(hostId) ? "Its deploy would stop: a use its router drops. See its panel." : undefined });
      items.push({ label: "Verify network", onSelect: () => start({ action: "verify", network: name }), disabled: !canRun });
    }
    if (draftView.marks.has(hostId)) items.push({ label: "View the changes…", onSelect: () => setReview({ focus: null }) });
    items.push({ label: "Open in editor", onSelect: () => { window.location.hash = `#/networks/${name}/edit/${encodeURIComponent(host)}`; } });
    if (canDestroy) {
      const state = d?.hosts.find((h) => h.id === hostId);
      if (disksToRemove(hostId).length > 0) {
        items.push({ label: "Remove data disks…", danger: true, onSelect: () => { clear(); setConfirm({ kind: "disks", host }); },
                     disabled: !canRun || !armed || state?.deployed === false,
                     title: !armed ? DESTROY_OFF_TITLE : state?.deployed === false ? "Its VM doesn't exist yet" : undefined });
      }
      items.push({ label: "Destroy host…", danger: true, onSelect: () => { clear(); setConfirm({ kind: "host", host }); },
                   disabled: !canRun || !armed || state?.deployed === false, title: armed ? undefined : DESTROY_OFF_TITLE });
    }
    return items;
  };

  return (
    <>
      <p className="crumbs"><a href="#/">Networks</a> / {name}</p>
      <div className="page-head">
        <h1>{name}</h1>
        <div className="section-tools">
          {file.data && <Badge valid={file.data.valid} warnings={file.data.warnings.length} />}
          <a className="button-link" href={`#/networks/${name}/edit`}>Edit</a>
        </div>
      </div>
      {file.error && <Failure error={file.error} />}
      {file.data && (
        <>
          <Messages title="Problems" items={file.data.errors} kind="error" />
          <Messages title="Problems in other files" items={file.data.other_errors} kind="error" />
          <Messages title="Warnings" items={file.data.warnings} kind="warn" />
        </>
      )}

      <section>
        <h2>Actions</h2>
        {busy && <div className="notice warn">{busy}</div>}
        {startError && <div className="notice error" role="alert">{startError}</div>}
        {file.data && !file.data.valid && <div className="notice warn">Fix the problems above before running anything.</div>}
        {blockedHosts.length > 0 && (
          <div className="notice warn">
            Deploying the network stops before changing anything: {blockedHosts.map((n) => n.name).join(", ")}{" "}
            {blockedHosts.length === 1 ? "uses a host" : "use hosts"} its router would drop. Select{" "}
            {blockedHosts.length === 1 ? "it" : "each"} on the topology to add the missing rule.
          </div>
        )}
        {(d?.moved_out ?? []).length > 0 && (
          <div className="notice warn">
            Move pending (docs/plans/completed/MOVE-HOST.md):{" "}
            {d!.moved_out!.map((m, i) => (
              <span key={m.id}>{i > 0 && ", "}<code>{m.name}</code> (VM {m.vm_id}) is on{" "}
                <a href={`#/networks/${m.to}/host/${encodeURIComponent(m.name)}`}>{m.to}</a> in the files</span>
            ))}
            , and {d!.moved_out!.length === 1 ? "its VM is" : "their VMs are"} still here. Deploying this network's router
            first would drop {d!.moved_out!.length === 1 ? "its" : "their"} DNS records and rules while{" "}
            {d!.moved_out!.length === 1 ? "it still runs" : "they still run"} here: run the move from the other network first.
          </div>
        )}
        {!canOperate && <p className="muted small">Running anything needs the operator role.</p>}
        {releases && release.data && (
          <p className="muted small release-line">
            {release.data.selected
              ? <>Deploys use release <code>{release.data.selected.tag}</code> <span className="code-name">{release.data.selected.code_name}</span>
                  {release.data.branch_ahead ? <>{" · "}<span className="badge warn">{release.data.branch_ahead} unreleased change{release.data.branch_ahead === 1 ? "" : "s"}</span></> : null}
                  {" · "}<a href="#/releases">Releases</a></>
              : <><span className="badge bad">no release selected</span> Deploys need one: <a href="#/releases">make and select a release</a>.</>}
          </p>
        )}
        <div className="actions">
          <button onClick={() => deployOrReview({ kind: "network" })}
                  disabled={(!canRun && !(draft.dirty && canOperate)) || blockedHosts.length > 0}
                  title={blockedHosts.length ? "Its deploy would stop: see the warning above"
                    : draft.dirty ? "Review and save the changes first" : undefined}>
            {draft.dirty ? "Save and deploy network…" : "Deploy network"}
          </button>
          <button onClick={() => start({ action: "verify", network: name })} disabled={!canRun}>Verify</button>
          <button onClick={() => start({ action: "diagram", network: name })} disabled={!canRun}>Redraw diagram</button>
          {canDestroy && <button className="danger" onClick={() => { clear(); setConfirm({ kind: "network" }); }}
                  disabled={!canRun || !armed || coreHosts.length > 0}
                  title={coreHosts.length ? `It has core hosts (${coreHosts.join(", ")}), which are never deleted with their network.` : destroyTitle}>
            Destroy network…
          </button>}
          {canDestroy && <button className="danger" onClick={() => { clear(); setDeleting(true); }}
                  disabled={!armed || coreHosts.length > 0 || !!busy}
                  title={coreHosts.length ? `It has core hosts (${coreHosts.join(", ")}), which are never deleted with their network.`
                    : busy ?? (armed ? "Destroy its VMs, then delete its file" : DESTROY_OFF_TITLE)}>
            Delete network…
          </button>}
          <label className="check small">
            <input type="checkbox" checked={restart} onChange={(e) => setRestart(e.target.checked)} />
            Restart VMs whose CPU or memory changed
          </label>
          <label className="check small" title="A deploy stops when a deployed data disk's mount changed. With this, it switches at boot and restarts those VMs.">
            <input type="checkbox" checked={moveDisks} onChange={(e) => setMoveDisks(e.target.checked)} />
            Move data disk mounts
          </label>
          {isTransit && attachedNetworks.length > 0 && (
            <label className="check small" title="For an attachment added or removed. A route table change needs only the gateway.">
              <input type="checkbox" checked={transitRouters} onChange={(e) => setTransitRouters(e.target.checked)} />
              Also redeploy the attached routers ({attachedNetworks.join(", ")})
            </label>
          )}
          <label className="check small" title="Hosts that don't depend on each other are deployed together. Deploy host always deploys one.">
            Hosts at a time
            <select value={parallel} onChange={(e) => setParallel(Number(e.target.value))}>
              {Array.from({ length: DEPLOY_PARALLEL_MAX }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
        </div>
      </section>

      {deleting && (
        <DeleteNetworkDialog name={name} onClose={() => setDeleting(false)}
                             onDeleted={() => { window.location.hash = "#/"; }}
                             onStarted={() => { window.location.hash = "#/"; }} />
      )}
      {confirm?.kind === "network" && (
        <ConfirmDialog
          title={`Destroy network ${name}?`}
          name={name}
          action="Destroy network"
          onClose={() => setConfirm(null)}
          onConfirm={(typed, code) => {
            setConfirm(null);
            setArmed(false);
            start({ action: "destroy-network", network: name, confirm: typed, code, options: { remove_bridge: removeBridge } });
          }}
        >
          <p>This stops and permanently deletes every VM of {name}, with all their disks and data. The network file stays.</p>
          {isTransit && attachedNetworks.length > 0 && (
            <p className="notice warn">{name} is the transit gateway for {attachedNetworks.join(", ")}, so the destroy stops
              before deleting anything. Remove them from its <code>attachments:</code> and redeploy their routers first.</p>
          )}
          <label className="check">
            <input type="checkbox" checked={removeBridge} onChange={(e) => setRemoveBridge(e.target.checked)} />
            Also remove the network's bridges from Proxmox
          </label>
        </ConfirmDialog>
      )}
      {confirm?.kind === "host" && (
        <ConfirmDialog
          title={`Destroy ${confirm.host}?`}
          name={isCore(confirm.host) ? `core ${confirm.host}` : confirm.host}
          action="Destroy host"
          onClose={() => setConfirm(null)}
          onConfirm={(typed, code) => {
            const host = confirm.host;
            setConfirm(null);
            setArmed(false);
            start({ action: "destroy-host", network: name, host, confirm: typed, code });
          }}
        >
          {isCore(confirm.host) && (
            <p><strong>{confirm.host} is a core host.</strong> Deleting it takes everything in it with it: for OpenBao,
              every secret and CA (a snapshot is saved first).</p>
          )}
          {usersOf(confirm.host).length > 0 && (
            <p>These hosts use {confirm.host} and stop working without it:{" "}
              {usersOf(confirm.host).map((e, i) => (
                <span key={i}>{i > 0 ? ", " : ""}<code>{e.from.startsWith(`${name}.`) ? e.from.slice(name.length + 1) : e.from}</code>
                  {e.why ? ` (${e.why})` : ""}</span>
              ))}. Their entries stay in the network files.</p>
          )}
          {reachedFrom(confirm.host).length > 0 && (
            <p>Hosts on {reachedFrom(confirm.host).join(", ")} reach {confirm.host} through their router's upstream
              rules. Those rules stay, pointing at its address, until the entries are removed and the routers redeployed.</p>
          )}
          <p>
            This stops and permanently deletes the VM of {confirm.host} in {name}, with its data disk. Its entry stays in the
            network file, so the next deploy creates it again.
          </p>
          {draft.state?.app_settings?.[confirm.host]?.exists && (
            <p>Its application settings, <code>{draft.state.app_settings[confirm.host].file}</code>, stay too, and are
              applied again when it's redeployed.</p>
          )}
        </ConfirmDialog>
      )}

      {confirm?.kind === "disks" && (
        <ConfirmDialog
          title={`Remove ${confirm.host}'s data disks?`}
          name={confirm.host}
          action="Remove data disks"
          onClose={() => setConfirm(null)}
          onConfirm={(typed, code) => {
            const host = confirm.host;
            setConfirm(null);
            setArmed(false);
            start({ action: "remove-data-disk", network: name, host, confirm: typed, code, options: { keep_volume: keepVolume } });
          }}
        >
          <p>
            These disks are marked <code>remove: true</code> in {name}'s file. The VM restarts without them, and they are
            {keepVolume ? " detached and kept in Proxmox as unused disks" : " deleted, with everything on them"}:
          </p>
          <ul>
            {disksToRemove(`${name}.${confirm.host}`).map((disk) => (
              <li key={disk.slot}><code>{disk.slot}</code>, {disk.size_gb} GB{disk.mount ? <>, mounted at <code>{disk.mount}</code></> : null}</li>
            ))}
          </ul>
          <p>The disk a service keeps its data on, and the VM's own disk, are never removed. The entries stay in the file
            so the disks after them keep their slots.</p>
          <label className="check">
            <input type="checkbox" checked={keepVolume} onChange={(e) => setKeepVolume(e.target.checked)} />
            Keep the volumes in Proxmox, detached
          </label>
        </ConfirmDialog>
      )}

      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "topology"} onClick={() => setTab("topology")}>Topology</button>
        <button role="tab" aria-selected={tab === "hosts"} onClick={() => setTab("hosts")}>Hosts and connections</button>
        {isTransit && <button role="tab" aria-selected={tab === "routes"} onClick={() => setTab("routes")}>Attachments and route tables</button>}
        {isTransit && <button role="tab" aria-selected={tab === "lookup"} onClick={() => setTab("lookup")}>Route lookup</button>}
        <button role="tab" aria-selected={tab === "runs"} onClick={() => setTab("runs")}>Recent runs</button>
      </div>

      {tab === "topology" && <section>
        <div className="section-head">
          <h2>Topology</h2>
          <div className="section-tools">
            {d && (
              <span className="muted small">
                {d.deployed_known
                  ? `${deployedCount} of ${d.hosts.length} hosts deployed · Proxmox read ${Math.round(d.proxmox.age)}s ago`
                  : "Deployed state unknown"}
              </span>
            )}
            {openSuggestions.length > 0 && (
              <button className="small-button" onClick={() => setSelected(openSuggestions[0].from)}
                      title="Relationships found in the hosts' settings that no uses: entry declares. Opens the first host with one.">
                <span className="badge warn">{openSuggestions.length}</span> suggested {openSuggestions.length === 1 ? "dependency" : "dependencies"}
              </button>
            )}
            <button onClick={() => setRefresh((r) => r + 1)} disabled={diagram.loading}>
              {diagram.loading ? "Reading…" : "Read Proxmox again"}
            </button>

          </div>
        </div>
        {diagram.error && (
          <div className="notice error" role="alert">
            {diagram.error.message}
            {diagram.error instanceof ApiError && diagram.error.details.length > 0 && (
              <ul>{diagram.error.details.map((m, i) => <li key={i}>{m}</li>)}</ul>
            )}
          </div>
        )}
        {d && !d.proxmox.available && (
          <div className="notice warn">{d.proxmox.error} Hosts are drawn without their state.</div>
        )}
        <DraftBar draft={draft} network={name} onReview={() => setReview({ focus: null })} onHost={showHost} />
        {review && (
          <ReviewDrawer draft={draft} network={name} focus={review.focus} canDeploy={canOperate} releases={releases}
                        deployBlocked={busy} onSaved={afterSave} onDeploy={deploy}
                        onClose={() => { setReview(null); release.reload(); }} />
        )}
        {d && (
          <>
            <DraftMapNotes note={draftView.note} leftOut={draftView.leftOut} onHost={showHost} />
            {layoutError && <div className="notice warn">Where the hosts were moved to wasn't saved: {layoutError}</div>}
            <Workbench network={name} diagram={draftView.diagram ?? d} draft={draft} selected={selected}
                       onSelect={setSelected} activity={activity} marks={withPending(name, d, draftView.marks)} markTitles={draftView.markTitles} runs={history.data?.runs ?? []}
                       canEdit={canOperate} canRun={canRun} onDeploy={deployHost} onRemoveDisks={removeDisks}
                       pins={pins} onPinsChange={canOperate ? savePins : undefined}
                       lastDeploy={lastDeploy} menuFor={menuFor} />
          </>
        )}
      </section>}

      {tab === "hosts" && diagram.loading && !d && <p className="muted">Loading…</p>}
      {tab === "hosts" && diagram.error && <Failure error={diagram.error} />}
      {tab === "hosts" && d && (
        <section>
          <DraftBar draft={draft} network={name} onReview={() => setReview({ focus: null })} onHost={showHost} />
          {review && (
            <ReviewDrawer draft={draft} network={name} focus={review.focus} canDeploy={canOperate} releases={releases}
                          deployBlocked={busy} onSaved={afterSave} onDeploy={deploy}
                          onClose={() => { setReview(null); release.reload(); }} />
          )}
          {draftView.note && <DraftMapNotes note="The table shows the saved file: the draft's problems stop its hosts being read. They're listed above."
                                            leftOut={[]} onHost={showHost} />}
          <h2>Hosts</h2>
          {tableHosts.length === 0 && <p className="muted">No hosts yet. Add one on the topology, or in the editor.</p>}
          <div className="table-wrap">
            <table>
              <thead><tr><th>Name</th><th>Type</th><th>Zone</th><th>VM ID</th><th>Address</th><th>State</th><th></th></tr></thead>
              <tbody>
                {tableHosts.map(({ host: h, problems, leftOut }) => {
                  const [label, cls] = leftOut ? ["not on the map", "unknown"] : stateLabel(h, d.deployed_known);
                  const open = h.id === expanded;
                  const toggle = () => setExpanded(open ? null : h.id);
                  return (
                    <Fragment key={h.id}>
                    <tr className={`host-row${open ? " selected" : ""}`} onClick={toggle}>
                      <td>
                        <button className="row-toggle" aria-expanded={open} aria-controls={`host-${h.name}`}
                                onClick={(e) => { e.stopPropagation(); toggle(); }}
                                title={open ? "Hide its settings" : "Show its settings"}>
                          <span aria-hidden>{open ? "▾" : "▸"}</span> {h.name}
                        </button>{h.core && <> <span className="badge warn" title="core: true">core</span></>}
                        {problems.length > 0 && <> <span className="badge bad" title={problems.join("\n")}>
                          {problems.length === 1 ? "problem" : `${problems.length} problems`}</span></>}</td>
                      <td>{h.type}</td><td>{h.zone}</td>
                      <td className="num">{h.vm_id}</td><td><code>{h.ip}</code></td>
                      <td><span className={`dot state-${cls}`} /> {label}</td>
                      <td className="row-actions" onClick={(e) => e.stopPropagation()}>
                        <button className="small-button" disabled={(!canRun && !(draft.dirty && canOperate)) || isBlocked(h.id)}
                                onClick={() => deployHost(h.name)}
                                title={isBlocked(h.id) ? "Its deploy would stop: a use its router drops. See its panel."
                                  : draft.dirty ? "Review and save the changes first" : undefined}>
                          Deploy
                        </button>
                        {canDestroy && <button className="small-button danger" disabled={!canRun || !armed || h.deployed === false} title={destroyTitle}
                                onClick={() => { clear(); setConfirm({ kind: "host", host: h.name }); }}>
                          Destroy…
                        </button>}
                      </td>
                    </tr>
                    {open && (
                      <tr className="host-detail" id={`host-${h.name}`}>
                        <td colSpan={7}>
                          <HostPanel inline network={name} hostId={h.id} host={(shown ?? d).hosts.find((x) => x.id === h.id) ?? h}
                                     known={d.deployed_known} model={(shown ?? d).model} draft={draft} runs={history.data?.runs ?? []}
                                     canEdit={canOperate} canRun={canRun}
                                     appPending={((shown ?? d).app_settings_pending ?? []).includes(h.name)}
                                     appApplied={(shown ?? d).app_settings_applied?.[h.name]}
                                     relations={(shown ?? d).relations ?? []} suggestions={(shown ?? d).suggestions ?? []}
                                     onDeploy={deployHost} onRemoveDisks={removeDisks} onClose={() => setExpanded(null)} />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === "hosts" && d && (
        <section>
          <h2>Connections</h2>
          {flows.length === 0 && <p className="muted">No traffic between zones or networks is allowed or blocked by this file.</p>}
          {flows.length > 0 && <div className="table-wrap">
            <table>
              <thead><tr><th>From</th><th>To</th><th>What</th></tr></thead>
              <tbody>
                {flows.map((e, i) => (
                  <tr key={i} className={e.kind === "blocked" ? "blocked" : undefined}>
                    <td>{endName(e.from)}</td><td>{endName(e.to)}</td><td className="wrap">{edgeLabel(e)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>}
        </section>
      )}

      {(tab === "routes" || tab === "lookup") && diagram.loading && !d && <p className="muted">Loading…</p>}
      {(tab === "routes" || tab === "lookup") && diagram.error && <Failure error={diagram.error} />}
      {tab === "routes" && d && <>
        <DraftBar draft={draft} network={name} onReview={() => setReview({ focus: null })} onHost={showHost} />
        {review && (
          <ReviewDrawer draft={draft} network={name} focus={review.focus} canDeploy={canOperate} releases={releases}
                        deployBlocked={busy} onSaved={afterSave} onDeploy={deploy}
                        onClose={() => { setReview(null); release.reload(); }} />
        )}
        <DraftMapNotes note={draftView.note} leftOut={draftView.leftOut} onHost={showHost} />
        <TransitTables model={(draftView.diagram ?? d).model} draft={draft} canEdit={canOperate} />
      </>}
      {tab === "lookup" && d && <RouteLookup network={name} attached={attachedNetworks} />}

      {tab === "runs" && (
        <section>
          <h2>Recent runs</h2>
          {history.loading && !history.data && <p className="muted">Loading…</p>}
          {history.error && <Failure error={history.error} />}
          {history.data && history.data.runs.length === 0 && <p className="muted">No runs on {name} yet. Deploy or verify it from Actions above.</p>}
          {history.data && history.data.runs.length > 0 && <RunTable runs={history.data.runs.slice(0, 10)} />}
        </section>
      )}
    </>
  );
}

/** Beside Templates in the navigation: how many templates need attention
 * (an old pin, an end of life near, hosts not on the pin), read every ten minutes. */
function TemplatesBadge() {
  const [found, setFound] = useState<{ count: number; templates: { name: string; reasons: string[] }[] } | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () => api.templatesAttention().then((d) => alive && setFound(d)).catch(() => {});
    load();
    const timer = window.setInterval(load, 600_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);
  if (!found || found.count === 0) return null;
  const title = found.templates.map((t) => `${t.name}: ${t.reasons.join(" ")}`).join("\n");
  return <> <span className="badge warn" title={title} aria-label={`${found.count} need attention`}>{found.count}</span></>;
}

