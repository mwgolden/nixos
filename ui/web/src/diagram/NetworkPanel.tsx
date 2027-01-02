// The network's own panel: selected from the frame around an isolated
// network's router, LAN and DMZ, from the group of a home or transit
// network, or from the map's title (parts.ts). Its settings, the network:
// block of the file, as the editor's Form tab has them (NetworkSettings.tsx),
// its security: block, and the whole block as YAML. It's not a VM: its
// changes reach the hosts with their deploys, as "What a change takes" says.

import { useState } from "react";
import { NetworkFieldsBlock, SecurityFields, securityMessages } from "../NetworkSettings";
import type { Json } from "../forms";
import { dmzMessages } from "./DmzPanel";
import { BlockYaml, DeployRouter, draftRouter, PartFrame, type PartPanelProps } from "./PartPanel";

type Tab = "settings" | "security" | "yaml";
const TABS: [Tab, string][] = [["settings", "Settings"], ["security", "Security"], ["yaml", "YAML"]];

/** The checks' messages about this network's block ("network <name>…", "networks/<name>.yaml…"), but for
 * its DMZ's and its security's, which have their own panel and tab. */
export const networkMessages = (messages: string[], network: string) =>
  messages.filter((m) => (m.startsWith(`network ${network} `) || m.startsWith(`network ${network}:`)
    || m.startsWith(`networks/${network}.yaml`)) && !dmzMessages([m]).length && !securityMessages([m]).length);

export function NetworkPanel({ network, model, draft, canEdit, canRun, onDeploy, onClose }: PartPanelProps) {
  const [tab, setTab] = useState<Tab>("settings");
  const { state, schemas } = draft;
  const net: Json = state?.data?.network ?? null;
  const router = draftRouter(draft);
  const type = String(net?.type ?? model.type);
  const sub = net ? <>{type} · <code>{String(net.cidr ?? "")}</code>{net.domain ? <> · <code>{String(net.domain)}</code></> : null}
    {net.upstream ? <> · on {String(net.upstream)}</> : null}</> : "Not in the draft of the file";
  const errors = state ? networkMessages(state.errors, network) : [];
  const warnings = state ? networkMessages(state.warnings, network) : [];
  const security = state ? securityMessages([...state.errors, ...state.warnings]).length : 0;
  return (
    <PartFrame label={`Network ${network}`} title={`Network ${network}`} sub={sub} tabs={TABS} tab={tab} setTab={setTab}
               onClose={onClose}
               actions={type === "isolated" && <DeployRouter draft={draft} router={router.name} canEdit={canEdit} canRun={canRun} onDeploy={onDeploy} />}>
      {draft.error && !state ? <div className="notice error" role="alert">{draft.error}</div>
        : !state || !schemas ? <p className="muted">Loading…</p>
        : state.data === null ? <p className="notice warn">The YAML doesn't parse, so the form can't show it. Fix it in
            the <a href={`#/networks/${network}/edit`}>editor</a>'s YAML tab.</p>
        : tab === "settings" ? (
          <>
            {errors.length > 0 && <ul className="inline-messages error">{errors.map((m, i) => <li key={i}>{m}</li>)}</ul>}
            {warnings.length > 0 && <ul className="inline-messages warn">{warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>}
            {security > 0 && <p className="muted small">The security block has {security} message{security === 1 ? "" : "s"}:
              see its tab.</p>}
            {!canEdit && <p className="muted small">Changing the network needs the operator role.</p>}
            <fieldset className="plain" disabled={!canEdit}>
              <NetworkFieldsBlock draft={draft} />
            </fieldset>
            <h3>What a change takes</h3>
            <ul className="panel-list small">
              {type === "isolated" && <li><code>dhcp</code>, <code>reserved</code>: deploy the router.</li>}
              <li><code>cidr</code>, <code>gateway</code>: every host needs an address in the new subnet first (the checks list
                them); then deploy the network, router first.</li>
              <li><code>template</code>: hosts that take it need a move each, from their panels.</li>
              <li>Anything else: deploy the network, with the page's <strong>Deploy network</strong>.</li>
            </ul>
            {type === "isolated" && <p className="muted small">The DMZ and the VPN have their own panels: select them on the map.</p>}
          </>
        ) : tab === "security" ? (
          <SecurityFields draft={draft} canEdit={canEdit} />
        ) : (
          <BlockYaml what="The network: block" current={state.blocks_yaml?.network} path={["network"]} draft={draft}
                     canEdit={canEdit} network={network} />
        )}
    </PartFrame>
  );
}
