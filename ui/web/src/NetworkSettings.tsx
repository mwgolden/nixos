// The network's own settings, the network: block of its file: its addresses,
// template, DHCP and reserved addresses, and its security: block. Shared by
// the editor's Form tab (Editor.tsx) and the network's panel on the topology
// (diagram/NetworkPanel.tsx). Edits go to the draft, as every form's do.

import { useEffect, useState } from "react";
import { api } from "./api";
import type { Draft } from "./draft";
import { BlockFields, Field, NETWORK_FIELDS, NetworkAddresses, templateSpec, type Json } from "./forms";

/** Messages about the network's security: block, shown with its fields. */
export const securityMessages = (messages: string[]) => messages.filter((m) => /\bsecurity\b/.test(m));

/** The network's addresses, domain, upstream and template, then its DHCP and reserved addresses. */
export function NetworkFieldsBlock({ draft }: { draft: Draft }) {
  const { state, schemas, change } = draft;
  if (!state || !schemas) return null;
  const net: Json = state.data?.network ?? {};
  return (
    <>
      <div className="field-grid">
        {NETWORK_FIELDS.filter(([k]) => k !== "upstream" || net.type === "isolated").map(([key, label]) => (
          <Field key={key} spec={{ label: `${key}`, kind: "text", help: label }} value={net[key]}
                 onCommit={(v) => change([v === undefined ? { op: "delete", path: ["network", key] } : { op: "set", path: ["network", key], value: v }])} />
        ))}
        <Field spec={templateSpec(schemas, schemas.default_template,
                 "The NixOS template for the network's hosts that don't name their own. Empty: site/templates.yaml's default. Changing it on hosts that exist needs a move for each.",
                 net.template)}
               value={net.template ?? ""}
               onCommit={(v) => change([v === undefined || v === "" ? { op: "delete", path: ["network", "template"] } : { op: "set", path: ["network", "template"], value: v }])} />
      </div>
      {net.type !== "transit" && <>
        <h3>DHCP and reserved addresses</h3>
        <NetworkAddresses net={net} onChange={change} />
      </>}
    </>
  );
}

/** The network's security: block (networks/schema/network/security.json): its
 * strategy and the authorities it names. The instance fields offer every
 * OpenBao host the server knows, by host ID. */
export function SecurityFields({ draft, canEdit }: { draft: Draft; canEdit: boolean }) {
  const { state, schemas } = draft;
  const [openbaos, setOpenbaos] = useState<string[]>([]);
  useEffect(() => { api.openbao().then((r) => setOpenbaos(r.hosts.map((h) => h.id).sort())).catch(() => setOpenbaos([])); }, []);
  const spec = schemas?.network?.security;
  if (!spec) return <p className="muted small">The server has no form for the security block. Edit it as YAML.</p>;
  const security: Json = state?.data?.network?.security;
  const problems = securityMessages([...(state?.errors ?? []), ...(state?.warnings ?? [])]);
  return (
    <>
      <p className="muted small">
        {security ? spec.description
          : "Not set: strategy current, static SSH keys, and certificates from the proxy's own CA. Set a strategy to use OpenBao."}
      </p>
      {problems.length > 0 && <ul className="inline-messages warn">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      <fieldset className="plain" disabled={!canEdit}>
        <BlockFields props={spec.properties} values={security} path={["network", "security"]} onChange={draft.change}
                     problems={problems} suggestions={{ "openbao-hosts": openbaos }} />
      </fieldset>
      <p className="muted small">
        A change to an instance needs that OpenBao deployed first, which makes this network's SSH roles and
        intermediate, then this network.
      </p>
    </>
  );
}
