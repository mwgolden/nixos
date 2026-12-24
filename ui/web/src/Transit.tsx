// A transit network's own tabs (docs/plans/TRANSIT-GATEWAY.md): its
// attachments and route tables, with each table's effective routes as the
// diagram model carries them (transit_effective_routes), and a route lookup
// that asks the server where the gateway sends a connection and its replies
// (GET /api/networks/{name}/transit/lookup). Nothing here works routing out
// in the browser.

import { useEffect, useState } from "react";
import { api, ApiError, type DiagramModel, type Overview, type TransitLookup, type TransitLookupStep } from "./api";

/** The attachments and route tables of a transit network's diagram model. */
export function TransitTables({ model }: { model: DiagramModel }) {
  const attachments = model.nodes.filter((n) => n.kind === "attachment");
  const tables = model.route_tables ?? [];
  return (
    <>
      <section>
        <h2>Attachments</h2>
        <p className="lede">Each attached network's router has the second address of its link, on its own <code>ens21</code>,
          tagged with the VLAN. Adding or removing one needs that router redeployed too.</p>
        {attachments.length === 0 && (
          <p className="muted">No networks are attached yet. Add one under <code>attachments:</code> in the editor, with its
            VLAN, its <code>/30</code> link and its route table.</p>
        )}
        {attachments.length > 0 && <div className="table-wrap">
          <table>
            <thead><tr><th>Network</th><th>VLAN</th><th>Link</th><th>Router</th><th>Route table</th><th>Subnets</th></tr></thead>
            <tbody>
              {attachments.map((a) => (
                <tr key={a.id}>
                  <td><a href={`#/networks/${a.network}`}>{a.network}</a>{a.pending && <> <span className="badge warn">not deployed</span></>}</td>
                  <td className="num">{a.vlan}</td>
                  <td><code>{a.link}</code></td>
                  <td><code>{a.router}</code> <code>{a.peer}</code></td>
                  <td>{a.route_table}</td>
                  <td className="wrap">{(a.subnets ?? []).map((s) => <code key={s}>{s} </code>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>}
      </section>
      <section>
        <h2>Route tables</h2>
        <p className="lede">Traffic from a network uses the table it's associated with, and only that table: anything not listed
          is unreachable. The longest prefix wins, and a static route replaces a propagated one with the same prefix. A route
          only makes a path possible: both routers still need a <code>reach:</code> entry to open a port.</p>
        {tables.length === 0 && <p className="muted">No route tables yet. Add one under <code>route_tables:</code> in the editor.</p>}
        <div className="route-tables">
          {tables.map((t) => (
            <div key={t.name} className="route-table">
              <div className="section-head">
                <h3>{t.name}</h3>
                <span className="muted small">kernel table {t.kernel_table}</span>
              </div>
              <dl className="facts">
                <dt>Used by</dt><dd>{t.associations.join(", ") || <span className="muted">no attachment</span>}</dd>
                <dt>Propagated from</dt><dd>{t.propagations.join(", ") || <span className="muted">none</span>}</dd>
              </dl>
              {t.routes.length === 0 && <p className="muted small">No routes: everything from its networks is unreachable.</p>}
              {t.routes.length > 0 && <div className="table-wrap">
                <table>
                  <thead><tr><th>Destination</th><th>Goes to</th><th>From</th></tr></thead>
                  <tbody>
                    {t.routes.map((r) => (
                      <tr key={r.cidr} className={r.target === "blackhole" ? "blocked" : undefined}>
                        <td><code>{r.cidr}</code></td>
                        <td>{r.target === "blackhole" ? <span className="badge bad">blackhole</span> : r.target}</td>
                        <td>{r.source === "static" ? "static route" : `propagated, ${r.origin}`}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>}
            </div>
          ))}
        </div>
      </section>
    </>
  );
}

/** One lookup's step as a sentence: the table, the route that matched, where it goes. */
function Step({ label, step }: { label: string; step: TransitLookupStep }) {
  const ok = step.result !== "blackhole" && step.result !== "no route";
  return (
    <div className="lookup-step">
      <dt>{label}</dt>
      <dd>
        {!step.table ? <span className="badge bad">not attached</span> : <>
          table <strong>{step.table}</strong>
          {step.route ? <>, route <code>{step.route.cidr}</code> ({step.route.source === "static" ? "static" : step.route.origin})</>
            : ", no route matches"}
          {" → "}<span className={`badge ${ok ? "ok" : "bad"}`}>{step.result}</span>
        </>}
      </dd>
    </div>
  );
}

/** Pick a host on an attached network and a destination; the server says where the gateway sends it. */
export function RouteLookup({ network, attached }: { network: string; attached: string[] }) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [src, setSrc] = useState("");
  const [dst, setDst] = useState("");
  const [result, setResult] = useState<TransitLookup | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.networks().then(setOverview).catch((e: Error) => setLoadError(e.message)); }, []);

  // Hosts of the attached networks, routers left out: they take nothing from the gateway.
  const hosts = (overview?.networks ?? [])
    .filter((n) => attached.includes(n.name))
    .flatMap((n) => n.hosts.filter((h) => h.name && h.type !== "router").map((h) => ({ id: `${n.name}.${h.name}`, ip: h.ip ?? "" })));
  const look = () => {
    setBusy(true);
    setError(null);
    api.transitLookup(network, src, dst.trim())
      .then(setResult)
      .catch((e: Error) => { setResult(null); setError(e instanceof ApiError && e.details.length ? `${e.message} ${e.details.join(" ")}` : e.message); })
      .finally(() => setBusy(false));
  };

  return (
    <section>
      <h2>Route lookup</h2>
      <p className="lede">Where {network}'s gateway sends a connection from a host, and where it sends the replies. This is the
        route tables only: the routers drop it anyway unless a <code>reach:</code> entry opens the port.</p>
      {attached.length === 0 && <p className="muted">No networks are attached yet, so there is nothing to look up.</p>}
      {loadError && <div className="notice error" role="alert">Couldn't read the networks' hosts: {loadError}</div>}
      {attached.length > 0 && !overview && !loadError && <p className="muted">Loading…</p>}
      {attached.length > 0 && overview && (
        <form className="lookup-form" onSubmit={(e) => { e.preventDefault(); if (src && dst.trim()) look(); }}>
          <label>From
            <select value={src} onChange={(e) => setSrc(e.target.value)}>
              <option value="">a host on an attached network</option>
              {hosts.map((h) => <option key={h.id} value={h.id}>{h.id} ({h.ip})</option>)}
            </select>
          </label>
          <label>To
            <input list="transit-hosts" value={dst} onChange={(e) => setDst(e.target.value)} spellCheck={false}
                   placeholder="a host, or an address" />
            <datalist id="transit-hosts">{hosts.map((h) => <option key={h.id} value={h.id}>{h.ip}</option>)}</datalist>
          </label>
          <button type="submit" disabled={!src || !dst.trim() || busy}>{busy ? "Looking…" : "Look up"}</button>
        </form>
      )}
      {error && <div className="notice error" role="alert">{error}</div>}
      {result && (
        <div className={`notice ${result.ok ? "ok-notice" : "warn"}`} role="status">
          <p>
            <code>{result.src.host}</code> ({result.src.ip}) to{" "}
            <code>{result.dst.host ?? result.dst.ip}</code>{result.dst.host ? ` (${result.dst.ip})` : ""}
            {result.dst.network ? ` on ${result.dst.network}` : ""}:{" "}
            <strong>{result.ok ? "routed both ways" : "not routed"}</strong>.
          </p>
          <dl className="facts wide">
            <Step label="There" step={result.forward} />
            {result.back && <Step label="Back" step={result.back} />}
          </dl>
          {result.problem && <p>{result.problem}</p>}
        </div>
      )}
    </section>
  );
}
