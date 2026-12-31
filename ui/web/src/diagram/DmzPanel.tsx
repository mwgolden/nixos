// The DMZ's panel (docs/plans/NETWORK-FEATURES-UI.md, N3.2): selected from the
// DMZ group on the topology. Its settings as a form from
// networks/schema/network/dmz.json, its hosts and what they may reach on the
// LAN, and its block as YAML. Its deploy is the router's; removing it is a
// change to the file, refused while hosts are in it.

import { useState } from "react";
import { BlockFields, type Json } from "../forms";
import { BlockYaml, DeployRouter, draftRouter, PartFrame, type PartPanelProps } from "./PartPanel";

type Tab = "settings" | "hosts" | "yaml";
const TABS: [Tab, string][] = [["settings", "Settings"], ["hosts", "Hosts"], ["yaml", "YAML"]];

/** The checks' messages about the DMZ block. */
export const dmzMessages = (messages: string[]) => messages.filter((m) => /\bdmz\.|\bDMZ\b|dmz:/.test(m) && !/consider zone: dmz/.test(m));

export function DmzPanel({ network, model, draft, canEdit, canRun, onDeploy, onSelect, onClose }: PartPanelProps) {
  const [tab, setTab] = useState<Tab>("settings");
  const { state, schemas } = draft;
  const data = state?.data;
  const dmz: Json = data?.network?.dmz;
  const group = model.groups.find((g) => g.id === "dmz");
  const router = draftRouter(draft);
  const hosts: Json[] = (Array.isArray(data?.hosts) ? data.hosts : []).filter((h: Json) => h?.zone === "dmz");
  const sub = dmz ? <><code>{String(dmz.cidr ?? "")}</code> on <code>{String(dmz.bridge ?? "")}</code> · gateway <code>{String(dmz.gateway ?? "")}</code>
    {" "}· {hosts.length} host{hosts.length === 1 ? "" : "s"}</> : "Not in the draft of the file";
  const remove = () => {
    if (window.confirm(`Remove the DMZ from ${draft.fileLabel}? The router's next deploy takes its card off. Its bridge, ${
      String(dmz?.bridge ?? "")}, stays on Proxmox.`)) {
      draft.change([{ op: "delete", path: ["network", "dmz"] }]);
      onClose();
    }
  };
  return (
    <PartFrame label={`DMZ of ${network}`} title="DMZ" sub={sub} tabs={TABS} tab={tab} setTab={setTab} onClose={onClose}
               actions={<DeployRouter draft={draft} router={router.name} canEdit={canEdit} canRun={canRun} onDeploy={onDeploy} />}>
      {draft.error && !state ? <div className="notice error" role="alert">{draft.error}</div>
        : !state || !schemas ? <p className="muted">Loading…</p>
        : !dmz ? (
          <p className="muted">The draft of the file has no DMZ: it was removed. Undo or discard to get it back, or add one again
            from the palette.</p>
        ) : tab === "settings" ? (
          <>
            {dmzMessages(state.errors).length > 0 && <ul className="inline-messages error">{dmzMessages(state.errors).map((m, i) => <li key={i}>{m}</li>)}</ul>}
            {dmzMessages(state.warnings).length > 0 && <ul className="inline-messages warn">{dmzMessages(state.warnings).map((m, i) => <li key={i}>{m}</li>)}</ul>}
            {!canEdit && <p className="muted small">Changing the DMZ needs the operator role.</p>}
            {schemas.network?.dmz?.description && <p className="muted small">{schemas.network.dmz.description}</p>}
            <fieldset className="plain" disabled={!canEdit}>
              <BlockFields props={schemas.network?.dmz?.properties ?? {}} values={dmz} path={["network", "dmz"]}
                           onChange={draft.change} problems={dmzMessages([...state.errors, ...state.warnings])} />
            </fieldset>
            <h3>What a change takes</h3>
            <ul className="panel-list small">
              <li><code>dhcp</code>, <code>reserved</code>: deploy the router.</li>
              <li><code>cidr</code>, <code>gateway</code>: every DMZ host needs an address in the new subnet first (the checks
                list them); then deploy the router, then each host.</li>
              <li><code>bridge</code>: deploy the router, then each DMZ host, which has no network until it is. The old bridge
                stays on Proxmox.</li>
            </ul>
            {canEdit && (
              <div className="actions">
                <button className="small-button danger" onClick={remove} disabled={hosts.length > 0}
                        title={hosts.length ? "Move its hosts to the LAN first" : undefined}>Remove DMZ…</button>
                <span className="muted small">{hosts.length > 0 ? <>Move {hosts.map((h) => h.name).join(", ")} to the LAN first (its zone
                  and address, in its settings), save, and deploy {hosts.length === 1 ? "it" : "each"}: the router must still have its
                  DMZ for {hosts.length === 1 ? "its" : "their"} deploy to find {hosts.length === 1 ? "it" : "them"}. Then remove the DMZ,
                  and deploy the router.</> : "Then save and deploy the router. Its deploy refuses while a VM still has a card on the DMZ's bridge."}</span>
              </div>
            )}
          </>
        ) : tab === "hosts" ? (
          <>
            {hosts.length === 0 ? <p className="muted small">No hosts yet. Drop a VM type on the DMZ, or move a host here with
              its zone setting or Move to network…; a proxy first, with external routes.</p> : (
              <ul className="panel-list">
                {hosts.map((h) => (
                  <li key={String(h.name)}>
                    <button className="link-button" onClick={() => onSelect(`${network}.${h.name}`)}>{String(h.name)}</button>
                    {" "}<span className="muted small">{String(h.type ?? "")} · <code>{String(h.ip ?? "")}</code></span>
                  </li>
                ))}
              </ul>
            )}
            <h3>What they may reach on the LAN</h3>
            {(group?.rules ?? []).length === 0 ? <p className="muted small">Nothing: DMZ hosts reach the LAN only through the
              proxy's routes and <code>reach:</code> entries, which the palette's DMZ access adds.</p> : (
              <ul className="panel-list">
                {(group?.rules ?? []).map((r, i) => (
                  <li key={i}>{r.src} → {r.dst}, {r.proto} {r.port} <span className="muted small">{r.name}</span></li>
                ))}
              </ul>
            )}
          </>
        ) : (
          <BlockYaml what="The DMZ's block" current={state.blocks_yaml?.dmz} path={["network", "dmz"]} draft={draft}
                     canEdit={canEdit} network={network} />
        )}
    </PartFrame>
  );
}
