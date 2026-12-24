// The Templates page's Hosts tab (#/templates/hosts?filter=,
// docs/plans/completed/TEMPLATES-PAGE.md, 5): every host in the selected release's
// files with its template, where that comes from, its state and its next
// step, from the rules in templates.ts. Filters, and buttons that follow the
// selection: Move only for hosts that can move now. Host VMs that aren't in
// the files (the UI machine) are listed under All, without actions.

import { useState } from "react";
import type { TemplateHost, TemplatesStatus } from "./api";
import { useCan } from "./Role";
import {
  canMove, filterHosts, hostFilters, hostNextStep, hostState, moveTarget, outsideHosts, plural, selectionActions,
  SOURCE_TEXT, STATE_TEXT, type HostFilter, type HostState,
} from "./templates";

const STATE_BADGE: Record<HostState, string> = {
  adopted: "ok", "not-adopted": "warn", "not-deployed": "plain", unknown: "plain",
};

export function TemplateHostsTab({ data, query }: { data: TemplatesStatus; query: URLSearchParams }) {
  const isAdmin = useCan("admin");
  const filters = hostFilters(data);
  const asked = query.get("filter") as HostFilter | null;
  const initial = filters.some((f) => f.id === asked) ? asked! : "default";
  const [filter, setFilterState] = useState<HostFilter>(initial);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const setFilter = (f: HostFilter) => { setFilterState(f); setSelected(new Set()); };

  const shown = filterHosts(data.hosts, filter);
  const outside = filter === "all" ? outsideHosts(data) : [];
  const selectable = (h: TemplateHost) => isAdmin && hostState(h) !== "unknown";
  const chosen = data.hosts.filter((h) => selected.has(h.id));
  const actions = selectionActions(chosen, data);
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const selectAll = () => setSelected(new Set(shown.filter(selectable).map((h) => h.id)));

  // Move hosts, by where they'd move to.
  const targets = new Map<string, TemplateHost[]>();
  for (const h of actions.move) {
    const t = moveTarget(h, data)!;
    targets.set(t, [...(targets.get(t) ?? []), h]);
  }

  return (
    <section>
      <h2>Hosts and their templates</h2>
      <p className="lede">
        Only an adopted host can move. One with no <code>tpl-</code> tag is adopted by deploying it on the release it runs
        now. One with no VM clones its template on first deploy.
      </p>
      <div className="host-filter-row">
        <div className="host-filters" role="group" aria-label="Show">
          {filters.map((f) => (
            <button key={f.id} aria-pressed={f.id === filter} onClick={() => setFilter(f.id)}>
              {f.label} <span className="muted">{f.count ?? <span title="Not known without Proxmox">?</span>}</span>
            </button>
          ))}
        </div>
        {isAdmin && (
          <div className="host-actions">
            {shown.some(selectable) && selected.size === 0 && (
              <button onClick={selectAll}>Select these {shown.filter(selectable).length}</button>
            )}
            {selected.size > 0 && <button onClick={() => setSelected(new Set())}>Clear selection</button>}
            {[...targets].map(([target, hosts]) => (
              <a key={target} className="button-link primary"
                 href={`#/templates/move/${encodeURIComponent(target)}?hosts=${encodeURIComponent(hosts.map((h) => h.id).join(","))}`}>
                Move {plural(hosts.length, "host")} to {target}…
              </a>
            ))}
            {selected.size === 0 && <span className="muted small">Select hosts to act on</span>}
          </div>
        )}
      </div>
      {isAdmin && (actions.adopt.length > 0 || actions.undeployed.length > 0) && (
        <p className="muted small selection-notes">
          {actions.adopt.length > 0 && <>
            {plural(actions.adopt.length, "selected host")} {actions.adopt.length === 1 ? "isn't" : "aren't"} adopted: deploy each on
            the release it runs now, from {[...new Set(actions.adopt.map((h) => h.network))].map((n, i) =>
              <span key={n}>{i > 0 && ", "}<a href={`#/networks/${encodeURIComponent(n)}`}>{n}</a></span>)}'s page.{" "}
          </>}
          {actions.undeployed.length > 0 && <>
            {plural(actions.undeployed.length, "selected host")} {actions.undeployed.length === 1 ? "has" : "have"} no VM: the
            first deploy clones {actions.undeployed.length === 1 ? "its" : "their"} template. Nothing moves.
          </>}
        </p>
      )}
      {shown.length === 0 && outside.length === 0 ? (
        <p className="muted">No hosts here.</p>
      ) : (
        <div className="table-wrap">
          <table className="template-hosts-table">
            <thead>
              <tr>
                {isAdmin && <th><span className="visually-hidden">Select</span></th>}
                <th>Host</th><th>VM</th><th>Template</th><th>State</th><th>Next step</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((h) => {
                const state = hostState(h);
                const target = moveTarget(h, data);
                const why = target ? canMove(h, target, data) : null;
                return (
                  <tr key={h.id} className={selected.has(h.id) ? "selected" : undefined}>
                    {isAdmin && (
                      <td className="pick">
                        {selectable(h) && (
                          <input type="checkbox" checked={selected.has(h.id)} onChange={() => toggle(h.id)}
                                 aria-label={`Select ${h.id}`} />
                        )}
                      </td>
                    )}
                    <td><code>{h.id}</code></td>
                    <td className="num">{h.vm_id !== null && state !== "not-deployed" ? h.vm_id : <span className="muted">None yet</span>}</td>
                    <td>
                      <code>{h.runs && h.runs !== h.template ? h.runs : h.template ?? "—"}</code>
                      <div className="muted small">
                        {h.runs && h.runs !== h.template ? <>runs it; its file asks for <code>{h.template}</code></> : SOURCE_TEXT[h.source]}
                      </div>
                    </td>
                    <td><span className={`badge ${STATE_BADGE[state]}`}>{STATE_TEXT[state]}</span></td>
                    <td className="wrap">
                      {hostNextStep(h, data)}
                      {why && !why.ok && <div className="muted small">{why.reason}</div>}
                    </td>
                  </tr>
                );
              })}
              {outside.map((v) => (
                <tr key={v.vmid}>
                  {isAdmin && <td />}
                  <td><code>{v.label}</code></td>
                  <td className="num">{v.vmid}</td>
                  <td>{v.runs ? <code>{v.runs}</code> : <span className="muted">not recorded</span>}
                    <div className="muted small">from its tag</div></td>
                  <td><span className="badge plain">Not in the network files</span></td>
                  <td className="wrap">Moved from a terminal</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
