// A host's relationships in its panel (docs/plans/completed/HOST-DEPENDENCIES.md): what
// it uses and what uses it, from host_relations on the server; relationships
// the files suggest but don't declare, to declare with uses: or ignore with
// uses_ignore:; and the dialog that adds a use. Every edit goes to the page's
// draft of the network file; the server's checks decide what's valid.

import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Change, type Overview, type Relation, type Suggestion } from "../api";
import type { Draft } from "../draft";
import type { Json } from "../forms";

const SOURCE: Record<Relation["source"], string> = {
  uses: "uses:", router: "its router", secrets: "secrets", pki: "certificate", runner: "runner", cluster: "cluster", rolling: "one at a time", service: "service",
  proxy: "proxy route", monitoring: "monitoring",
};

const portText = (port: number | null, proto: string) => (port !== null ? `${proto} ${port}` : "");

/** A host ID as the host's network file writes it: a bare name on its own network. */
export const shortId = (network: string, id: string) => (id.startsWith(`${network}.`) ? id.slice(network.length + 1) : id);

const draftHosts = (data: Json): Json[] => (Array.isArray(data?.hosts) ? data.hosts : []);

/** The index of a uses: or uses_ignore: entry naming id, written bare or as an ID. */
const entryIndex = (list: Json, network: string, id: string, match: (e: Json) => boolean = () => true) =>
  Array.isArray(list) ? list.findIndex((e) => e && (e.host === id || e.host === shortId(network, id)) && match(e)) : -1;

export function UsesSection({ network, name, hostId, relations, suggestions, draft, canEdit }: {
  network: string;
  name: string;
  hostId: string;
  relations: Relation[];
  suggestions: Suggestion[];
  draft: Draft;
  canEdit: boolean;
}) {
  const data = draft.state?.data;
  const hosts = draftHosts(data);
  const index = hosts.findIndex((h) => h?.name === name);
  const entry = index >= 0 ? hosts[index] : null;
  const [adding, setAdding] = useState(false);
  const [ignoring, setIgnoring] = useState<string | null>(null);
  const [why, setWhy] = useState("");
  if (!entry) return null;
  const at = (key: string, ...rest: (string | number)[]) => ["hosts", index, key, ...rest];
  const short = (id: string) => shortId(network, id);
  const uses = relations.filter((e) => e.from === hostId);
  const usedBy = relations.filter((e) => e.to === hostId);
  const open = suggestions.filter((s) => s.from === hostId && !s.ignored);
  const ignored = suggestions.filter((s) => s.from === hostId && s.ignored);
  const ignoreAll = entry.uses_ignore === "all";

  const remove = (e: Relation) => {
    const j = entryIndex(entry.uses, network, e.to, (u) => (u.port ?? null) === e.port && (u.proto ?? "tcp") === e.proto);
    if (j >= 0) draft.change([{ op: "delete", path: at("uses", j) }]);
  };
  // The reach: entry an unopened use needs, when it goes on this host.
  const reachFix = (e: Relation): Change | null =>
    e.blocked?.includes("to its reach:") && e.port !== null
      ? { op: "append", path: at("reach"), value: { host: short(e.to), port: e.port, ...(e.proto !== "tcp" ? { proto: e.proto } : {}) } }
      : null;
  const declare = (s: Suggestion) => {
    const port = s.evidence.find((x) => x.port !== null)?.port ?? null;
    draft.change([{ op: "append", path: at("uses"), value: { host: short(s.to), ...(port !== null ? { port } : {}) } }]);
  };
  const ignore = (s: Suggestion) => {
    draft.change([{ op: "append", path: at("uses_ignore"), value: { host: short(s.to), ...(why.trim() ? { why: why.trim() } : {}) } }]);
    setIgnoring(null);
    setWhy("");
  };
  const unignore = (s: Suggestion) => {
    const j = entryIndex(entry.uses_ignore, network, s.to);
    if (j >= 0) draft.change([{ op: "delete", path: at("uses_ignore", j) }]);
  };

  const edge = (e: Relation, peer: string, i: number) => (
    <li key={i}>
      <code>{short(peer)}</code>{portText(e.port, e.proto) && <> · {portText(e.port, e.proto)}</>}{" "}
      <span className="muted small">({SOURCE[e.source]})</span>
      {e.source === "uses" && e.opened === "" && <> <span className="badge bad">not opened</span></>}
      {e.why && <div className="muted small">{e.why}</div>}
      {e.blocked && <div className="small field-problem">{e.blocked}</div>}
      {canEdit && e.source === "uses" && e.from === hostId && (
        <div className="actions">
          {reachFix(e) && <button className="small-button" onClick={() => draft.change([reachFix(e)!])}>Add the reach: entry</button>}
          {e.blocked && !reachFix(e) && e.blocked.includes("expose:") && (
            <a className="small" href={`#/networks/${e.to.split(".")[0]}/host/${encodeURIComponent(e.to.split(".")[1])}`}>
              Open {e.to} to add the port forward
            </a>
          )}
          <button className="small-button" onClick={() => remove(e)}>Remove</button>
        </div>
      )}
    </li>
  );

  return (
    <>
      <h3>Uses</h3>
      {uses.length === 0 ? <p className="muted small">{name} uses no other host.</p>
        : <ul className="panel-list">{uses.map((e, i) => edge(e, e.to, i))}</ul>}
      {canEdit && <div className="actions"><button className="small-button" onClick={() => setAdding(true)}>Add use…</button></div>}
      <h3>Used by</h3>
      {usedBy.length === 0 ? <p className="muted small">No host uses {name}.</p>
        : <ul className="panel-list">{usedBy.map((e, i) => edge(e, e.from, i))}</ul>}

      <h3>Suggested</h3>
      {ignoreAll && <p className="muted small">{name} ignores every relationship found in its settings (<code>uses_ignore: all</code>).</p>}
      {open.length === 0 && !ignoreAll && <p className="muted small">Nothing in its settings points at a host it doesn't declare.</p>}
      {open.length > 0 && (
        <ul className="panel-list">
          {open.map((s) => (
            <li key={s.key}>
              <code>{short(s.to)}</code> <span className="muted small">may be used by {name}</span>
              <ul className="evidence">
                {s.evidence.map((x, i) => (
                  <li key={i} className="small"><span className="muted">{x.where}</span> <code>{x.key}</code>: <code>{x.value}</code></li>
                ))}
              </ul>
              {canEdit && (ignoring === s.key ? (
                <form className="actions" onSubmit={(e) => { e.preventDefault(); ignore(s); }}>
                  <input value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Why (optional)" aria-label="Why it isn't real" autoFocus />
                  <button type="submit" className="small-button">Ignore</button>
                  <button type="button" className="small-button" onClick={() => setIgnoring(null)}>Cancel</button>
                </form>
              ) : (
                <div className="actions">
                  <button className="small-button" onClick={() => declare(s)}>Declare</button>
                  <button className="small-button" onClick={() => { setIgnoring(s.key); setWhy(""); }}>Ignore…</button>
                </div>
              ))}
            </li>
          ))}
        </ul>
      )}
      {(ignored.length > 0) && (
        <details className="ignored">
          <summary className="muted small">Ignored ({ignored.length})</summary>
          <ul className="panel-list">
            {ignored.map((s) => {
              const j = entryIndex(entry.uses_ignore, network, s.to);
              const reason = j >= 0 ? entry.uses_ignore[j]?.why : "";
              return (
                <li key={s.key}>
                  <code>{short(s.to)}</code>{reason && <span className="muted small"> · {reason}</span>}
                  {canEdit && !ignoreAll && <div className="actions"><button className="small-button" onClick={() => unignore(s)}>Stop ignoring</button></div>}
                </li>
              );
            })}
          </ul>
          {canEdit && ignoreAll && (
            <button className="small-button" onClick={() => draft.change([{ op: "delete", path: at("uses_ignore") }])}>Stop ignoring all</button>
          )}
        </details>
      )}
      {adding && <AddUseDialog network={network} name={name} draft={draft} onClose={() => setAdding(false)} />}
    </>
  );
}

/** The dialog that adds a uses: entry to a host, and the reach: entry its router needs when it can tell. */
export function AddUseDialog({ network, name, draft, onClose }: {
  network: string;
  name: string; // the host that uses the other
  draft: Draft;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  const data = draft.state?.data;
  const hosts = draftHosts(data);
  const index = hosts.findIndex((h) => h?.name === name);
  const me = index >= 0 ? hosts[index] : null;
  const upstream = typeof data?.network?.upstream === "string" ? data.network.upstream : "";
  const [overview, setOverview] = useState<Overview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  useEffect(() => { api.networks().then(setOverview).catch((e) => setOverviewError(e.message)); }, []);
  const local = hosts.filter((h) => typeof h?.name === "string" && h.name !== name && h.type !== "router");
  const others = useMemo(() => (overview?.networks ?? []).filter((n) => n.name !== network), [overview, network]);
  const [form, setForm] = useState({ host: local[0]?.name ?? "", port: "", proto: "tcp", why: "", reach: true });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.type === "checkbox" ? (e.target as HTMLInputElement).checked : e.target.value }));

  // Whether its router would drop the use (networks/README.md, Dependencies): only a hint, the checks decide.
  const target = local.find((h) => h.name === form.host);
  const qualified = form.host.includes(".") ? form.host.split(".")[0] : "";
  const needsReach = (!!target && me?.zone === "dmz" && target.zone !== "dmz") || (!!qualified && qualified === upstream);
  const needsExpose = !!qualified && data?.network?.type === "home"
    && overview?.networks.find((n) => n.name === qualified)?.type === "isolated";
  const port = form.port.trim();
  const ready = !!me && form.host.trim() !== "" && (port === "" || /^\d+$/.test(port)) && !(needsReach && form.reach && port === "");

  const submit = () => {
    const use: Record<string, unknown> = { host: form.host.trim() };
    if (port) use.port = Number(port);
    if (form.proto !== "tcp") use.proto = form.proto;
    if (form.why.trim()) use.why = form.why.trim();
    const changes: Change[] = [{ op: "append", path: ["hosts", index, "uses"], value: use }];
    if (needsReach && form.reach) {
      changes.push({ op: "append", path: ["hosts", index, "reach"],
                     value: { host: form.host.trim(), port: Number(port), ...(form.proto !== "tcp" ? { proto: form.proto } : {}) } });
    }
    draft.change(changes);
    ref.current?.close();
  };

  return (
    <dialog ref={ref} className="confirm drop-dialog" onClose={onClose} onCancel={onClose}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (ready) submit(); }}>
        <h2>{name} uses…</h2>
        <p className="muted small">A uses: entry records that {name} depends on another host. It opens nothing by itself. It goes into the
          draft of the network file; nothing is saved or deployed until you review and save.</p>
        <label>Host
          <select value={form.host} onChange={set("host")} autoFocus>
            <optgroup label={network}>{local.map((h) => <option key={h.name} value={h.name}>{h.name} ({h.type})</option>)}</optgroup>
            {others.map((n) => (
              <optgroup key={n.name} label={n.name}>
                {(n.hosts ?? []).filter((h) => typeof h.name === "string" && h.type !== "router")
                  .map((h) => <option key={h.name} value={`${n.name}.${h.name}`}>{n.name}.{h.name} ({h.type})</option>)}
              </optgroup>
            ))}
          </select>
          {overviewError && <small className="field-problem">Couldn't list other networks' hosts: {overviewError}</small>}
        </label>
        <label>Port<input value={form.port} onChange={set("port")} inputMode="numeric" spellCheck={false} />
          <small className="muted">On that host. Empty: no particular port.</small></label>
        <label>Protocol<select value={form.proto} onChange={set("proto")}><option>tcp</option><option>udp</option></select></label>
        <label>Why<input value={form.why} onChange={set("why")} spellCheck={false} />
          <small className="muted">Optional, shown on the diagram, such as "app database".</small></label>
        {needsReach && (
          <label className="check">
            <input type="checkbox" checked={form.reach} onChange={set("reach")} />
            Also add the reach: entry, so the router lets it through{form.reach && port === "" ? " (needs a port)" : ""}
          </label>
        )}
        {needsExpose && (
          <p className="notice warn small">Hosts on {qualified} are reached only through their router's port forwards. Add an
            expose: entry for this port to {form.host} on <a href={`#/networks/${qualified}`}>{qualified}'s page</a>, or deploying {name} stops.</p>
        )}
        <div className="dialog-buttons">
          <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
          <button type="submit" className="primary" disabled={!ready}>Add to the draft</button>
        </div>
      </form>
    </dialog>
  );
}
