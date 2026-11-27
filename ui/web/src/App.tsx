import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Diagram, type HostState, type NetworkFile, type NetworkSummary, type Overview } from "./api";
import { edgeLabel, Topology } from "./Topology";

// Pages are picked from the URL hash: #/ for the list, #/networks/<name>.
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

function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [loading, setLoading] = useState(true);
  const run = useCallback(load, deps);
  const reload = useCallback(() => {
    setLoading(true);
    run()
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(e))
      .finally(() => setLoading(false));
  }, [run]);
  useEffect(reload, [reload]);
  return { data, error, loading, reload };
}

export function App() {
  const route = useRoute();
  return (
    <div className="shell">
      <header className="top">
        <a className="brand" href="#/">nixlab</a>
        <nav>
          <a href="#/" aria-current={route.length === 0 ? "page" : undefined}>Networks</a>
        </nav>
      </header>
      <main>
        {route[0] === "networks" && route[1] ? <NetworkPage name={route[1]} /> : <NetworksPage />}
      </main>
    </div>
  );
}

function Failure({ error }: { error: Error }) {
  const signedOut = error instanceof ApiError && error.status === 401;
  return (
    <div className="notice error" role="alert">
      {signedOut ? "Not signed in. Open the URL that ui.sh printed, with its token." : error.message}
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
  return (
    <>
      <div className="page-head">
        <h1>Networks</h1>
        <button onClick={reload} disabled={loading}>{loading ? "Checking…" : "Check again"}</button>
      </div>
      <p className="lede">
        One entry per file in <code>networks/</code>, checked together with the same rules as{" "}
        <code>validate-network.yaml</code>. Nothing here changes a file or talks to Proxmox.
      </p>
      {error && <Failure error={error} />}
      {data && (
        <>
          <Messages title="Problems outside any one file" items={data.errors} kind="error" />
          <Messages title="Warnings outside any one file" items={data.warnings} kind="warn" />
          <div className="cards">
            {data.networks.map((n) => <NetworkCard key={n.name} network={n} />)}
          </div>
          {data.networks.length === 0 && <p>No network files yet.</p>}
        </>
      )}
    </>
  );
}

function NetworkCard({ network: n }: { network: NetworkSummary }) {
  return (
    <a className="card" href={`#/networks/${n.name}`}>
      <div className="card-head">
        <h2>{n.name}</h2>
        <Badge valid={n.valid} warnings={n.warnings.length} />
      </div>
      <dl className="facts">
        <dt>Type</dt><dd>{n.type ?? "—"}</dd>
        <dt>Subnet</dt><dd>{n.cidr ?? "—"}</dd>
        {n.upstream && (<><dt>Upstream</dt><dd>{n.upstream}</dd></>)}
        <dt>Hosts</dt><dd>{n.hosts.length}</dd>
      </dl>
      {!n.valid && <p className="card-note">{n.errors.length} problem{n.errors.length === 1 ? "" : "s"}</p>}
    </a>
  );
}

function stateLabel(h: HostState, known: boolean): [string, string] {
  if (!known || h.deployed === null) return ["unknown", "unknown"];
  if (!h.deployed) return ["not deployed", "missing"];
  if (h.status && h.status !== "running") return [h.status, "stopped"];
  return [h.status ?? "deployed", "running"];
}

function NetworkPage({ name }: { name: string }) {
  const file = useLoad<NetworkFile>(() => api.network(name), [name]);
  const [refresh, setRefresh] = useState(0);
  const diagram = useLoad<Diagram>(() => api.diagram(name, refresh > 0), [name, refresh]);
  const [selected, setSelected] = useState<string | null>(null);
  const d = diagram.data;
  const nodeNames = new Map(d?.model.nodes.map((n) => [n.id, n.lines[0]]) ?? []);
  const groupNames = new Map(d?.model.groups.map((g) => [g.id, g.lines[0]]) ?? []);
  const endName = (id: string) => nodeNames.get(id) ?? groupNames.get(id) ?? id;
  const flows = d?.model.edges.filter((e) => e.kind !== "link") ?? [];
  const deployedCount = d?.hosts.filter((h) => h.deployed).length ?? 0;

  return (
    <>
      <p className="crumbs"><a href="#/">Networks</a> / {name}</p>
      <div className="page-head">
        <h1>{name}</h1>
        {file.data && <Badge valid={file.data.valid} warnings={file.data.warnings.length} />}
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
        {d && (
          <>
            <Topology model={d.model} hosts={d.hosts} known={d.deployed_known} selected={selected} onSelect={setSelected} />
            <ul className="legend">
              <li><span className="dot state-running" /> running</li>
              <li><span className="dot state-stopped" /> deployed, not running</li>
              <li><span className="dot state-missing" /> not deployed</li>
              <li><span className="line link" /> network connection</li>
              <li><span className="line flow" /> allowed traffic (hover for details)</li>
              <li><span className="line blocked" /> blocked</li>
            </ul>
          </>
        )}
      </section>

      {d && (
        <section>
          <h2>Hosts</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Name</th><th>Type</th><th>Zone</th><th>VM ID</th><th>Address</th><th>State</th></tr></thead>
              <tbody>
                {d.hosts.map((h) => {
                  const [label, cls] = stateLabel(h, d.deployed_known);
                  return (
                    <tr key={h.id} className={h.id === selected ? "selected" : undefined}
                        onClick={() => setSelected(h.id === selected ? null : h.id)}>
                      <td>{h.name}</td><td>{h.type}</td><td>{h.zone}</td>
                      <td className="num">{h.vm_id}</td><td><code>{h.ip}</code></td>
                      <td><span className={`dot state-${cls}`} /> {label}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {flows.length > 0 && (
        <section>
          <h2>Connections</h2>
          <div className="table-wrap">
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
          </div>
        </section>
      )}

      {file.data && (
        <section>
          <h2><code>{file.data.file}</code></h2>
          <pre className="yaml">{file.data.text}</pre>
        </section>
      )}
    </>
  );
}
