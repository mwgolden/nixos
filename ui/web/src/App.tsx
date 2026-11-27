import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type NetworkFile, type NetworkSummary, type Overview } from "./api";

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

function NetworkPage({ name }: { name: string }) {
  const overview = useLoad<Overview>(api.networks, []);
  const file = useLoad<NetworkFile>(() => api.network(name), [name]);
  const summary = overview.data?.networks.find((n) => n.name === name);
  const error = file.error ?? overview.error;
  return (
    <>
      <p className="crumbs"><a href="#/">Networks</a> / {name}</p>
      <div className="page-head">
        <h1>{name}</h1>
        {file.data && <Badge valid={file.data.valid} warnings={file.data.warnings.length} />}
      </div>
      {error && <Failure error={error} />}
      {file.data && (
        <>
          <Messages title="Problems" items={file.data.errors} kind="error" />
          <Messages title="Problems in other files" items={file.data.other_errors} kind="error" />
          <Messages title="Warnings" items={file.data.warnings} kind="warn" />
        </>
      )}
      {summary && (
        <section>
          <h2>Hosts</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Name</th><th>Type</th><th>VM ID</th><th>Address</th></tr></thead>
              <tbody>
                {summary.hosts.map((h, i) => (
                  <tr key={h.name ?? i}>
                    <td>{h.name ?? "—"}</td><td>{h.type ?? "—"}</td>
                    <td className="num">{h.vm_id ?? "—"}</td><td><code>{h.ip ?? "—"}</code></td>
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
