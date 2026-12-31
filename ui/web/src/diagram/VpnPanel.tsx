// The VPN's panel (docs/plans/NETWORK-FEATURES-UI.md, N3.3): selected from the
// VPN node on the topology. The router's settings.vpn: its subnet, port and
// endpoint as a form, its peers (add, remove), and its block as YAML. Its
// deploy is the router's, which makes the keys and the client files.

import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { BlockFields, type Json } from "../forms";
import { useAsksCode, useCan } from "../Role";
import { newPeer } from "./drop";
import { BlockYaml, DeployRouter, draftRouter, PartFrame, type PartPanelProps } from "./PartPanel";

type Tab = "settings" | "peers" | "yaml";
const TABS: [Tab, string][] = [["settings", "Settings"], ["peers", "Peers"], ["yaml", "YAML"]];

/** The checks' messages about the VPN. */
export const vpnMessages = (messages: string[]) => messages.filter((m) => /settings\.vpn|VPN peer|\bVPN\b/.test(m));

const toInt = (ip: string) => ip.split(".").reduce((a, b) => a * 256 + Number(b), 0);
const toIp = (n: number) => [24, 16, 8, 0].map((s) => (n >>> s) & 255).join(".");

/** The first address in the VPN's subnet after the router's that no peer has; "" if none or the subnet isn't one. */
export function nextPeerIp(vpn: Json): string {
  const m = typeof vpn?.cidr === "string" ? /^(\d+\.\d+\.\d+\.\d+)\/(\d+)$/.exec(vpn.cidr) : null;
  if (!m || Number(m[2]) < 16 || Number(m[2]) > 30) return "";
  const size = 2 ** (32 - Number(m[2]));
  const base = toInt(m[1]) - (toInt(m[1]) % size);
  const used = new Set((Array.isArray(vpn.peers) ? vpn.peers : []).map((p: Json) => String(p?.ip ?? "")));
  for (let n = base + 2; n < base + size - 1; n++) if (!used.has(toIp(n))) return toIp(n);
  return "";
}

export function VpnPanel({ network, model, draft, canEdit, canRun, onDeploy, onClose }: PartPanelProps) {
  const [tab, setTab] = useState<Tab>("settings");
  const { state, schemas } = draft;
  const router = draftRouter(draft);
  const hosts: Json[] = Array.isArray(state?.data?.hosts) ? state!.data.hosts : [];
  const vpn: Json = router.index >= 0 ? hosts[router.index]?.settings?.vpn : undefined;
  const node = model.nodes.find((n) => n.kind === "vpn");
  const peers: Json[] = Array.isArray(vpn?.peers) ? vpn.peers : [];
  const path = ["hosts", router.index, "settings", "vpn"];
  const props = schemas?.settings.router?.properties?.vpn?.properties ?? {};
  const wan = String(hosts[router.index]?.wan_ip ?? "");
  const sub = vpn ? <><code>{String(vpn.cidr ?? "")}</code> · udp {String(vpn.port ?? 51820)} on{" "}
    <code>{String(vpn.endpoint || wan)}</code> · {peers.length} peer{peers.length === 1 ? "" : "s"}</> : "Not in the draft of the file";
  const remove = () => {
    if (window.confirm(`Remove the VPN from ${router.name}? The router's next deploy takes wg0 down and every client stops working. `
      + "Its keys stay in the secrets folder.")) {
      // The whole settings: when the VPN was all the router had, not an empty settings: {}.
      const others = Object.keys(hosts[router.index]?.settings ?? {}).filter((k) => k !== "vpn");
      draft.change([{ op: "delete", path: others.length ? path : ["hosts", router.index, "settings"] }]);
      onClose();
    }
  };
  return (
    <PartFrame label={`VPN of ${network}`} title="VPN" sub={sub} tabs={TABS} tab={tab} setTab={setTab} onClose={onClose}
               actions={<DeployRouter draft={draft} router={router.name} canEdit={canEdit} canRun={canRun} onDeploy={onDeploy} />}>
      {draft.error && !state ? <div className="notice error" role="alert">{draft.error}</div>
        : !state || !schemas ? <p className="muted">Loading…</p>
        : !vpn ? (
          <p className="muted">The draft of the file has no VPN: it was removed. Undo or discard to get it back, or add one again
            from the palette.</p>
        ) : tab === "settings" ? (
          <>
            <Messages state={state} />
            {!canEdit && <p className="muted small">Changing the VPN needs the operator role.</p>}
            <fieldset className="plain" disabled={!canEdit}>
              <BlockFields props={props} values={vpn} path={path} onChange={draft.change} keys={["cidr", "port", "endpoint"]}
                           problems={vpnMessages([...state.errors, ...state.warnings])} />
            </fieldset>
            {node?.endpoint && <p className="muted small">Clients connect to <code>{node.endpoint}</code>
              {!vpn.endpoint && wan ? ", the router's WAN address, which only works from its upstream network" : ""}.</p>}
            <h3>What a change takes</h3>
            <ul className="panel-list small">
              <li>Any change: deploy the router.</li>
              <li><code>cidr</code>, <code>port</code>, <code>endpoint</code>: every client file changes, and has to be handed out again.</li>
              <li>From outside home, the home router must forward the UDP port to {wan || "this router's WAN address"}.</li>
            </ul>
            {canEdit && (
              <div className="actions">
                <button className="small-button danger" onClick={remove}>Remove VPN…</button>
              </div>
            )}
          </>
        ) : tab === "peers" ? (
          <Peers peers={peers} path={path} vpn={vpn} draft={draft} canEdit={canEdit} network={network} />
        ) : (
          <BlockYaml what="The router's VPN" current={state.blocks_yaml?.vpn} path={path} draft={draft} canEdit={canEdit} network={network} />
        )}
    </PartFrame>
  );
}

function Messages({ state }: { state: { errors: string[]; warnings: string[] } }) {
  const errors = vpnMessages(state.errors), warnings = vpnMessages(state.warnings);
  return <>
    {errors.length > 0 && <ul className="inline-messages error">{errors.map((m, i) => <li key={i}>{m}</li>)}</ul>}
    {warnings.length > 0 && <ul className="inline-messages warn">{warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>}
  </>;
}

/** The peers' table, and adding one: the device makes its own key unless asked otherwise (decision 6). */
function Peers({ peers, path, vpn, draft, canEdit, network }: {
  peers: Json[]; path: (string | number)[]; vpn: Json; draft: Draft; canEdit: boolean; network: string;
}) {
  const [adding, setAdding] = useState(false);
  const [client, setClient] = useState<{ name: string; ownKey: boolean } | null>(null);
  const isAdmin = useCan("admin");
  const blank = () => ({ peer_name: "", peer_ip: nextPeerIp(vpn), own_key: true, peer_key: "" });
  const [form, setForm] = useState<Record<string, string | boolean>>(blank);
  const ready = String(form.peer_name).trim() !== "" && String(form.peer_ip).trim() !== "" && (!form.own_key || String(form.peer_key).trim() !== "");
  const add = () => {
    draft.change([{ op: "append", path: [...path, "peers"], value: newPeer(form) }]);
    setAdding(false);
    setForm(blank());
  };
  const removePeer = (i: number) => {
    const name = String(peers[i]?.name ?? "");
    if (window.confirm(`Remove ${name}? After the router's next deploy it can't connect, and its key files are deleted, so a peer `
      + `added later as ${name} gets a new key.`)) draft.change([{ op: "delete", path: [...path, "peers", i] }]);
  };
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value }));
  return (
    <>
      {peers.length === 0 ? <p className="muted small">No peers yet: nothing can connect.</p> : (
        <table className="peers">
          <thead><tr><th>Name</th><th>Address</th><th>Key</th><th /></tr></thead>
          <tbody>
            {peers.map((p, i) => (
              <tr key={`${i}-${p?.name}`}>
                <td>{String(p?.name ?? "")}</td>
                <td><code>{String(p?.ip ?? "")}</code></td>
                <td className="muted small">{p?.public_key ? "its own" : "made by the deploy"}</td>
                <td className="actions-cell">
                  {(p?.public_key ? canEdit : isAdmin) && (
                    <button className="small-button" onClick={() => setClient({ name: String(p?.name), ownKey: !!p?.public_key })}
                            aria-label={`${p?.name}'s client file`}>Client file…</button>
                  )}
                  {canEdit && <button className="small-button" onClick={() => removePeer(i)} aria-label={`Remove ${p?.name}`}>Remove</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">The network's VMs are never peers: only the devices you connect from. Each gets a client file
        from the router's deploy, in <code>secrets/&lt;network&gt;/vpn/</code> on the machine that ran it. A file whose key the
        deploy made holds the private key: only an admin can show it{peers.some((p) => !p?.public_key) && !isAdmin ? ", so it isn't offered to you" : ""}.</p>
      {client && <ClientFile network={network} peer={client.name} ownKey={client.ownKey} onClose={() => setClient(null)} />}
      {canEdit && !adding && <div className="actions"><button className="small-button" onClick={() => setAdding(true)}>Add peer…</button></div>}
      {canEdit && adding && (
        <form className="peer-form" onSubmit={(e) => { e.preventDefault(); if (ready) add(); }}>
          <label>Name<input value={String(form.peer_name)} onChange={set("peer_name")} autoFocus spellCheck={false} />
            <small className="muted">Like laptop: lowercase letters, digits and -.</small></label>
          <label>Address<input value={String(form.peer_ip)} onChange={set("peer_ip")} spellCheck={false} />
            <small className="muted">In {String(vpn?.cidr ?? "the VPN's subnet")}.</small></label>
          <label className="check"><input type="checkbox" checked={!!form.own_key} onChange={set("own_key")} /> The device makes its own key (recommended)</label>
          {form.own_key ? (
            <label>Its public key<input value={String(form.peer_key)} onChange={set("peer_key")} spellCheck={false} />
              <small className="muted">From <code>wg genkey | tee key | wg pubkey</code> on the device, or the WireGuard app's key
                pair. No private key passes through here.</small></label>
          ) : <p className="muted small">The router's deploy makes its key pair; its client file then holds the private key, and
              only an admin can show it.</p>}
          <div className="actions">
            <button type="submit" className="primary" disabled={!ready}>Add to the draft</button>
            <button type="button" onClick={() => { setAdding(false); setForm(blank()); }}>Cancel</button>
          </div>
        </form>
      )}
    </>
  );
}

type Draft = PartPanelProps["draft"];

/** A peer's client file: its text, a download and a QR code for the WireGuard apps. With a key the deploy
 * made, it asks for a fresh code first, and the showing is logged (decision 8). Saved nowhere in the browser. */
function ClientFile({ network, peer, ownKey, onClose }: { network: string; peer: string; ownKey: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const asksCode = useAsksCode();
  const needsCode = !ownKey && asksCode;
  const [code, setCode] = useState("");
  const [file, setFile] = useState<{ file: string; text: string; qr_svg: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { ref.current?.showModal(); }, []);
  const show = () => {
    setBusy(true);
    setError(null);
    api.vpnClient(network, peer, code.trim()).then(setFile).catch((e) => setError(e.message)).finally(() => { setBusy(false); setCode(""); });
  };
  // A file with its own key holds nothing secret: shown at once.
  useEffect(() => { if (!needsCode) show(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const download = () => {
    if (!file) return;
    const url = URL.createObjectURL(new Blob([file.text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${peer}.conf`;
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <dialog ref={ref} className="confirm client-file" onClose={onClose} onCancel={onClose}>
      <h2>{peer}'s client file</h2>
      {ownKey ? <p className="muted small">{peer} brought its own key, so the file has a placeholder where its private key goes:
        put the device's own private key there.</p>
        : <p className="muted small">The router's deploy made {peer}'s key, so this file holds its private key. Hand it only to
          that device, and don't keep copies. Showing it is logged.</p>}
      {!file && needsCode && (
        <form onSubmit={(e) => { e.preventDefault(); if (code.trim()) show(); }}>
          <label>Your code, from your authenticator app
            <input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" maxLength={8} autoComplete="one-time-code" autoFocus />
          </label>
          <div className="dialog-buttons">
            <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
            <button type="submit" className="primary" disabled={!code.trim() || busy}>Show it</button>
          </div>
        </form>
      )}
      {!file && !needsCode && busy && <p className="muted">Loading…</p>}
      {error && <div className="notice error" role="alert">{error}</div>}
      {file && (
        <>
          <pre className="client-text" aria-label={`${peer}.conf`}>{file.text}</pre>
          {file.qr_svg ? <img className="client-qr" alt={`${peer}.conf as a QR code, for the WireGuard app`}
                              src={`data:image/svg+xml;base64,${btoa(file.qr_svg)}`} />
            : <p className="muted small">No QR code: qrencode isn't installed on the UI machine.</p>}
          <p className="muted small">From <code>{file.file}</code>. Import it with the WireGuard app, or
            <code> nmcli connection import type wireguard file {peer}.conf</code>.</p>
          <div className="dialog-buttons">
            <button onClick={download}>Download {peer}.conf</button>
            <button className="primary" onClick={() => ref.current?.close()}>Close</button>
          </div>
        </>
      )}
      {!file && (!needsCode || error) && !busy && (
        <div className="dialog-buttons"><button onClick={() => ref.current?.close()}>Close</button></div>
      )}
    </dialog>
  );
}
