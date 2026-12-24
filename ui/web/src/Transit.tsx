// A transit network's own tabs (docs/plans/completed/TRANSIT-GATEWAY.md): its
// attachments and route tables, with each table's effective routes as the
// diagram model carries them (transit_effective_routes), and a route lookup
// that asks the server where the gateway sends a connection and its replies
// (GET /api/networks/{name}/transit/lookup). Nothing here works routing out
// in the browser.
//
// Operators edit the tables here as changes to the page's draft (draft.tsx),
// as the topology's edits are: an attachment's table, a table's
// propagations and static routes, new and removed tables. The server's
// checks on the draft's preview say what's wrong; nothing is saved until the
// review, and nothing is deployed.

import { useEffect, useState } from "react";
import { api, ApiError, type Change, type DiagramModel, type Overview, type TransitLookup, type TransitLookupStep } from "./api";
import type { Draft } from "./draft";
import type { Json } from "./forms";

const NAME_RE = /^[a-z][a-z0-9-]{0,62}$/;

/** The attachments and route tables of a transit network's diagram model, with editing for operators. */
export function TransitTables({ model, draft, canEdit = false }: { model: DiagramModel; draft?: Draft; canEdit?: boolean }) {
  const attachments = model.nodes.filter((n) => n.kind === "attachment");
  const tables = model.route_tables ?? [];
  // The file as the draft has it: where each attachment and table is, for the changes' paths.
  const data: Json = draft?.state?.data ?? null;
  const fileTables: Json[] = Array.isArray(data?.network?.route_tables) ? data.network.route_tables : [];
  const fileAttachments: Json[] = Array.isArray(data?.network?.attachments) ? data.network.attachments : [];
  const editable = canEdit && !!draft && !!data;
  const change = (changes: Change[]) => draft?.change(changes);
  const tableIndex = (name: string) => fileTables.findIndex((t) => t?.name === name);
  const attachedNames = fileAttachments.map((a) => a?.network).filter((n): n is string => typeof n === "string");
  const [newTable, setNewTable] = useState("");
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
                  <td>{editable ? (() => {
                    const k = fileAttachments.findIndex((f) => f?.network === a.network);
                    return k < 0 ? a.route_table : (
                      <select aria-label={`${a.network}'s route table`} value={String(fileAttachments[k]?.route_table ?? "")}
                              onChange={(e) => change([{ op: "set", path: ["network", "attachments", k, "route_table"], value: e.target.value }])}>
                        {fileTables.map((t) => <option key={String(t?.name)}>{String(t?.name)}</option>)}
                      </select>);
                  })() : a.route_table}</td>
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
        {tables.length === 0 && <p className="muted">No route tables yet.{editable ? " Add one below." : ""}</p>}
        {draft?.dirty && <p className="muted small">The routes shown are the draft's. Review and save it to keep them.</p>}
        <div className="route-tables">
          {tables.map((t) => {
            const i = tableIndex(t.name);
            const file = i >= 0 ? fileTables[i] : null;
            const propagations: string[] = Array.isArray(file?.propagations) ? file.propagations : [];
            const statics: Json[] = Array.isArray(file?.routes) ? file.routes : [];
            return (
            <div key={t.name} className="route-table">
              <div className="section-head">
                <h3>{t.name}</h3>
                <span className="muted small">kernel table {t.kernel_table}</span>
                {editable && i >= 0 && (
                  <button className="small-button" onClick={() => change([{ op: "delete", path: ["network", "route_tables", i] }])}
                          disabled={t.associations.length > 0}
                          title={t.associations.length ? `Used by ${t.associations.join(", ")}: give them another table first` : "Remove this table from the draft"}>
                    Remove table
                  </button>
                )}
              </div>
              <dl className="facts">
                <dt>Used by</dt><dd>{t.associations.join(", ") || <span className="muted">no attachment</span>}</dd>
                <dt>Propagated from</dt><dd>
                  {!editable && (t.propagations.join(", ") || <span className="muted">none</span>)}
                  {editable && i >= 0 && <span className="chips">
                    {propagations.map((p, j) => (
                      <span key={p} className="chip">{p}
                        <button className="chip-remove" aria-label={`Stop propagating ${p} into ${t.name}`}
                                onClick={() => change([{ op: "delete", path: ["network", "route_tables", i, "propagations", j] }])}>×</button>
                      </span>
                    ))}
                    <AddPropagation options={attachedNames.filter((n) => !propagations.includes(n))}
                                    onAdd={(n) => change([{ op: "append", path: ["network", "route_tables", i, "propagations"], value: n }])} />
                  </span>}
                </dd>
              </dl>
              {t.routes.length === 0 && <p className="muted small">No routes: everything from its networks is unreachable.</p>}
              {t.routes.length > 0 && <div className="table-wrap">
                <table>
                  <thead><tr><th>Destination</th><th>Goes to</th><th>From</th>{editable && <th></th>}</tr></thead>
                  <tbody>
                    {t.routes.map((r) => {
                      const j = r.source === "static" ? statics.findIndex((s) => s?.cidr === r.cidr) : -1;
                      return (
                      <tr key={r.cidr} className={r.target === "blackhole" ? "blocked" : undefined}>
                        <td><code>{r.cidr}</code></td>
                        <td>{r.target === "blackhole" ? <span className="badge bad">blackhole</span> : r.target}</td>
                        <td>{r.source === "static" ? "static route" : `propagated, ${r.origin}`}</td>
                        {editable && <td className="row-actions">{j >= 0 && (
                          <button className="small-button" aria-label={`Remove the route to ${r.cidr}`} title="Remove this static route"
                                  onClick={() => change([{ op: "delete", path: ["network", "route_tables", i, "routes", j] }])}>×</button>
                        )}</td>}
                      </tr>);
                    })}
                  </tbody>
                </table>
              </div>}
              {editable && i >= 0 && (
                <AddRoute attachments={attachedNames}
                          onAdd={(value) => change([{ op: "append", path: ["network", "route_tables", i, "routes"], value }])} />
              )}
            </div>);
          })}
        </div>
        {editable && (
          <form className="lookup-form" onSubmit={(e) => {
            e.preventDefault();
            if (!NAME_RE.test(newTable) || tableIndex(newTable) >= 0) return;
            change([{ op: "append", path: ["network", "route_tables"], value: { name: newTable, propagations: [] } }]);
            setNewTable("");
          }}>
            <label>New route table
              <input value={newTable} onChange={(e) => setNewTable(e.target.value.toLowerCase())} spellCheck={false}
                     placeholder="lowercase letters, digits and -" />
            </label>
            <button type="submit" disabled={!NAME_RE.test(newTable) || tableIndex(newTable) >= 0}
                    title={tableIndex(newTable) >= 0 ? "A table already has this name" : undefined}>Add table</button>
          </form>
        )}
      </section>
    </>
  );
}

/** A select of the attached networks not yet propagated into a table. */
function AddPropagation({ options, onAdd }: { options: string[]; onAdd: (network: string) => void }) {
  if (!options.length) return null;
  return (
    <select aria-label="Propagate another network into this table" value=""
            onChange={(e) => { if (e.target.value) onAdd(e.target.value); }}>
      <option value="">+ propagate…</option>
      {options.map((n) => <option key={n}>{n}</option>)}
    </select>
  );
}

/** A static route: a subnet inside an attached network's, to that network or a blackhole. */
function AddRoute({ attachments, onAdd }: { attachments: string[]; onAdd: (route: Record<string, unknown>) => void }) {
  const [cidr, setCidr] = useState("");
  const [target, setTarget] = useState("blackhole");
  const ok = /^\d+\.\d+\.\d+\.\d+\/\d+$/.test(cidr.trim());
  return (
    <form className="add-route" onSubmit={(e) => {
      e.preventDefault();
      if (!ok) return;
      onAdd(target === "blackhole" ? { cidr: cidr.trim(), blackhole: true } : { cidr: cidr.trim(), attachment: target });
      setCidr("");
    }}>
      <input aria-label="Destination subnet" value={cidr} onChange={(e) => setCidr(e.target.value)} spellCheck={false}
             placeholder="10.5.0.128/25" />
      <select aria-label="Where it goes" value={target} onChange={(e) => setTarget(e.target.value)}>
        <option value="blackhole">blackhole</option>
        {attachments.map((n) => <option key={n} value={n}>to {n}</option>)}
      </select>
      <button type="submit" className="small-button" disabled={!ok}
              title={ok ? undefined : "A subnet like 10.5.0.128/25, inside an attached network's"}>Add route</button>
    </form>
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
