// The palette beside the topology: host types to add as new VMs, and
// services to add to a host. Each item can be dragged onto the diagram
// or added with its Add… button, which opens the same dialog with a
// picker for where it goes. Either way the change goes to the page's
// draft of the network file; nothing is deployed. It wears the map's
// look (the .network-graph tokens and fonts): each item a small card with
// its icon (icons.ts), like the cards on the map.

import { useEffect, useMemo, useRef, useState } from "react";
import { api, type DiagramModel, type Overview, type Schemas } from "../api";
import { Chips, type Json } from "../forms";
import { itemLabel, lanHosts, newName, newVmId, refDefaults, refFields, refKey, sourceTargets, splitSources, suggestIp, targetsFor, transitTargets, upstreamTargets, type DropForm, type PaletteItem, type Target } from "./drop";
import { paletteIcon, type Icon } from "./icons";

/** An icon as HTML, 16 × 16: a glyph stroked in the map's colour, or a brand icon (each mode's, when it has two). */
export function IconImage({ icon }: { icon: Icon }) {
  return (
    <span className="palette-icon" aria-hidden="true">
      {icon.kind === "glyph" ? (
        <svg width={16} height={16} viewBox="0 0 16 16"><path d={icon.d} /></svg>
      ) : (
        <>
          <img className={icon.dark ? "g-brand only-light" : "g-brand"} src={icon.src} width={16} height={16} alt="" />
          {icon.dark && <img className="g-brand only-dark" src={icon.dark} width={16} height={16} alt="" />}
        </>
      )}
    </span>
  );
}

// The network's own parts (docs/plans/NETWORK-FEATURES-UI.md): each goes on the router.
const NETWORK: { item: PaletteItem; text: string }[] = [
  { item: { kind: "dmz" }, text: "A second bridge behind the router, for hosts reached from outside." },
  { item: { kind: "vpn" }, text: "WireGuard into this network, for your own devices." },
];

const SERVICES: { item: PaletteItem; text: string }[] = [
  { item: { kind: "route" }, text: "A web service on a host, served over HTTPS by the network's proxy." },
  { item: { kind: "forward" }, text: "A port forwarded to a host from the router's WAN address." },
  { item: { kind: "reach" }, text: "Lets a DMZ host connect to a LAN host on one port." },
  { item: { kind: "upstream_reach" }, text: "Lets a host connect to one host on the upstream network on one port." },
  { item: { kind: "transit_reach" }, text: "Lets a host connect to one host on another network attached to the same transit gateway, on one port." },
  { item: { kind: "use" }, text: "Records that a host depends on another. Drop it on the host that uses the other." },
];

const firstSentence = (s?: string) => (s ? s.split(/(?<=\.)\s/)[0] : "");

export function Palette({ schemas, isolated, upstream, transit, onPointerDown, onAdd }: {
  schemas: Schemas;
  isolated: boolean; // the DMZ and VPN items are only for isolated networks
  upstream: string | null; // the network's upstream; Upstream access is only offered with one
  transit: string | null; // the transit gateway it's attached to; Transit access is only offered with one
  onPointerDown: (item: PaletteItem, e: React.PointerEvent) => void;
  onAdd: (item: PaletteItem) => void;
}) {
  const [open, setOpen] = useState(() => localStorage.getItem("nixlab.palette") !== "closed");
  const [filter, setFilter] = useState("");
  const toggle = () => setOpen((o) => { localStorage.setItem("nixlab.palette", o ? "closed" : "open"); return !o; });
  const parts = isolated ? NETWORK.filter((s) => itemLabel(s.item).toLowerCase().includes(filter.trim().toLowerCase())) : [];
  const vms = schemas.host_types.filter((t) => t !== "router" && t.includes(filter.trim().toLowerCase()));
  const services = SERVICES.filter((s) => (s.item.kind !== "upstream_reach" || !!upstream)
    && (s.item.kind !== "transit_reach" || !!transit)
    && itemLabel(s.item).toLowerCase().includes(filter.trim().toLowerCase()));
  if (!open) {
    return (
      <aside className="palette network-graph closed" aria-label="Palette">
        <button className="small-button" onClick={toggle} aria-expanded={false} title="Show the palette">Add ›</button>
      </aside>
    );
  }
  const row = (item: PaletteItem, text: string) => (
    <li key={itemLabel(item)} className="palette-item">
      <div className="palette-grip" onPointerDown={(e) => onPointerDown(item, e)} title={`Drag ${itemLabel(item)} onto the diagram`}>
        <IconImage icon={paletteIcon(item)} />
        <span className="palette-text">
          <strong>{itemLabel(item)}</strong>
          <span className="muted small">{text}</span>
        </span>
      </div>
      <button className="small-button" onClick={() => onAdd(item)} aria-label={`Add ${itemLabel(item)}…`}>Add…</button>
    </li>
  );
  return (
    <aside className="palette network-graph" aria-label="Palette">
      <div className="palette-head">
        <h4>Add</h4>
        <button className="small-button" onClick={toggle} aria-expanded title="Hide the palette">‹</button>
      </div>
      <input type="search" placeholder="Filter" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter the palette" />
      <p className="muted small">Drag onto the diagram, or use Add…</p>
      {parts.length > 0 && <h4>Network</h4>}
      <ul>{parts.map((s) => row(s.item, s.text))}</ul>
      {vms.length > 0 && <h4>New VM</h4>}
      <ul>{vms.map((t) => row({ kind: "vm", type: t }, firstSentence(schemas.settings[t]?.description)))}</ul>
      {services.length > 0 && <h4>On a host</h4>}
      <ul>{services.map((s) => row(s.item, s.text))}</ul>
    </aside>
  );
}

/** The form a drop or an Add… opens: where it goes (when not dropped) and the entry's fields. */
export function DropDialog({ item, target, model, data, text, schemas, onSubmit, onClose }: {
  item: PaletteItem;
  target: Target | null; // null: pick one
  model: DiagramModel;
  data: Json;
  text?: string; // the draft's text, for the DMZ's and VPN's suggestions
  schemas: Schemas;
  onSubmit: (target: Target, form: DropForm) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  const targets = useMemo(() => targetsFor(item, model, data, schemas), [item, model, data, schemas]);
  // The hosts a new VM must name (its cluster's first node, say), asked for here.
  const refs = useMemo(() => item.kind === "vm" ? refFields(item.type, schemas, data).filter((f) => f.ask) : [],
                       [item, schemas, data]);
  const valid = targets.filter((t) => t.ok);
  const [targetId, setTargetId] = useState(target?.id ?? valid[0]?.id ?? "");
  const chosen = targets.find((t) => t.id === targetId) ?? null;
  const zone = chosen?.zone ?? "lan";
  const suggestion = useMemo(() => suggestIp(data, zone), [data, zone]);
  const needsDisk = item.kind === "vm" && (schemas.data_disk_types ?? []).includes(item.type);
  const [form, setForm] = useState<DropForm>((): DropForm =>
    item.kind === "vm" ? { name: newName(data, item.type), vm_id: newVmId(data, schemas), ip: suggestion.ip, size_gb: needsDisk ? 20 : "", storage: "local-lvm",
                           ...refDefaults(refs) }
      : item.kind === "route" ? { name: "", port: "", external: false }
      : item.kind === "forward" ? { port: "", wan_port: "", proto: "tcp", name: "", from: "" }
      : item.kind === "reach" ? { host: lanHosts(data)[0] ?? "", port: "", proto: "tcp" }
      : item.kind === "dmz" ? { bridge: "", cidr: "", gateway: "", dhcp: false, dhcp_start: "", dhcp_end: "", lease_time: "12h" }
      : item.kind === "vpn" ? { cidr: "", port: 51820, endpoint: "", peer_name: "", peer_ip: "", own_key: true, peer_key: "" }
      : { host: "", port: "", proto: "tcp" });
  // The DMZ's and VPN's values: suggestions from the server, which knows every network's file.
  const [wanIp, setWanIp] = useState("");
  const [suggestError, setSuggestError] = useState<string | null>(null);
  useEffect(() => {
    if (item.kind === "dmz") {
      api.suggestDmz(model.network, text).then((s) => setForm((f) => ({ ...f, bridge: s.bridge, cidr: s.cidr, gateway: s.gateway,
                                                                     dhcp_start: s.dhcp_start, dhcp_end: s.dhcp_end })))
        .catch((e) => setSuggestError(e.message));
    } else if (item.kind === "vpn") {
      api.suggestVpn(model.network, text).then((s) => {
        setWanIp(s.endpoint);
        setForm((f) => ({ ...f, cidr: s.cidr, port: s.port, peer_ip: s.peer_ip }));
      }).catch((e) => setSuggestError(e.message));
    }
    // Once, when the dialog opens: later edits to the draft don't move what's typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item.kind]);
  // Upstream access: the upstream network's hosts, from the overview.
  const upstream = typeof data?.network?.upstream === "string" ? data.network.upstream : "";
  const [overview, setOverview] = useState<Overview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  useEffect(() => {
    if (item.kind !== "upstream_reach" && item.kind !== "transit_reach" && item.kind !== "forward") return;
    api.networks().then(setOverview).catch((e) => setOverviewError(e.message));
  }, [item.kind]);
  // Transit access: hosts on the networks attached to the same gateway.
  const gateway = model.nodes.find((n) => n.kind === "transit")?.network ?? "";
  const reachable = useMemo(() => item.kind === "transit_reach" ? transitTargets(overview, model.network, gateway)
    : upstreamTargets(overview, upstream), [item.kind, overview, model.network, gateway, upstream]);
  useEffect(() => {
    if ((item.kind === "upstream_reach" || item.kind === "transit_reach") && reachable.length && !form.host)
      setForm((f) => ({ ...f, host: reachable[0].id }));
  }, [item.kind, reachable, form.host]);
  const upstreamNet = overview?.networks.find((n) => n.name === upstream);
  // The suggested address follows the zone picked, until the user types one.
  const typedIp = useRef(false);
  useEffect(() => { if (item.kind === "vm" && !typedIp.current) setForm((f) => ({ ...f, ip: suggestion.ip })); }, [suggestion.ip, item.kind]);
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    if (k === "ip") typedIp.current = true;
    setForm((f) => ({ ...f, [k]: e.target.type === "checkbox" ? (e.target as HTMLInputElement).checked : e.target.value }));
  };
  const required = item.kind === "vm" ? ["name", "vm_id", "ip", ...refs.map((f) => refKey(f.key))] : item.kind === "route" ? ["name", "port"]
    : item.kind === "forward" ? ["port"] : item.kind === "dmz" ? ["bridge", "cidr", "gateway", ...(form.dhcp ? ["dhcp_start", "dhcp_end"] : [])]
    : item.kind === "vpn" ? ["cidr", ...(String(form.peer_name ?? "").trim() ? ["peer_ip", ...(form.own_key ? ["peer_key"] : [])] : [])]
    : ["host", "port"];
  const ready = !!chosen?.ok && required.every((k) => String(form[k] ?? "").trim() !== "");
  const field = (k: string, label: string, extra?: React.ReactNode, props: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <label>{label}<input value={String(form[k] ?? "")} onChange={set(k)} spellCheck={false} {...props} />{extra}</label>
  );

  return (
    <dialog ref={ref} className="confirm drop-dialog" onClose={onClose} onCancel={onClose}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (ready && chosen) { onSubmit(chosen, form); ref.current?.close(); } }}>
        <h2>Add {item.kind === "vm" ? `a ${item.type} VM` : item.kind === "dmz" ? "a DMZ" : item.kind === "vpn" ? "a VPN"
          : itemLabel(item).toLowerCase()}</h2>
        <p className="muted small">It goes into the draft of the network file. Nothing is saved or deployed until you review and save.</p>
        {target ? (
          <p>To <strong>{target.label}</strong>.</p>
        ) : (
          <label>Where
            <select value={targetId} onChange={(e) => setTargetId(e.target.value)} autoFocus>
              {targets.map((t) => <option key={t.id} value={t.id} disabled={!t.ok}>{t.label}{t.ok ? "" : ` (${t.why})`}</option>)}
            </select>
            {valid.length === 0 && <small className="field-problem">Nowhere on this network can take it: {targets[0]?.why ?? "no hosts yet"}.</small>}
          </label>
        )}
        {item.kind === "vm" && <>
          {field("name", "Name", undefined, { autoFocus: !!target })}
          {field("vm_id", "VM ID", undefined, { inputMode: "numeric" })}
          {field("ip", "Address", <small className="muted">{suggestion.cidr ? `In ${suggestion.cidr}.` : ""} The checks say if it's taken.</small>)}
          {needsDisk ? field("size_gb", "Data disk, GB", <small className="muted">A {item.type} host keeps its data on a second disk.</small>, { inputMode: "numeric" })
            : field("size_gb", "Data disk, GB (optional)",
                    <small className="muted">
                      {schemas.data_disk_mounts?.[item.type]
                        ? `Its data goes on it, at ${schemas.data_disk_mounts[item.type]}.`
                        : `Mounted at ${schemas.data_disk_default_mount ?? "/data"}. Empty: none.`} More disks in its settings.
                    </small>, { inputMode: "numeric" })}
          {refs.map((f) => {
            const prop = schemas.settings[item.type]?.properties?.[f.key];
            return (
              <label key={f.key}>{f.key === "cluster" ? "Cluster" : f.key[0].toUpperCase() + f.key.slice(1)}
                <select value={String(form[refKey(f.key)] ?? "")} onChange={set(refKey(f.key))}>
                  {f.choices.length !== 1 && <option value="">Pick a {f.types.join(" or ")}…</option>}
                  {f.choices.map((c) => <option key={c}>{c}</option>)}
                </select>
                <small className="muted">{prop?.description ?? `A ${f.types.join(" or ")} host on this network.`} Its settings.{f.key}.</small>
              </label>
            );
          })}
        </>}
        {item.kind === "route" && <>
          {field("name", "Name", <small className="muted">One DNS label, served as name.&lt;domain&gt;.</small>, { autoFocus: !!target })}
          {field("port", "Port on the host", undefined, { inputMode: "numeric" })}
          {model.type === "isolated" && (
            <label className="check"><input type="checkbox" checked={!!form.external} onChange={set("external")} /> Also publish it through the router (external)</label>
          )}
        </>}
        {item.kind === "forward" && <>
          {field("port", "Port on the host", undefined, { inputMode: "numeric", autoFocus: !!target })}
          {field("wan_port", "Port on the router", <small className="muted">Empty: the same port.</small>, { inputMode: "numeric" })}
          <label>Protocol<select value={String(form.proto)} onChange={set("proto")}><option>tcp</option><option>udp</option></select></label>
          {field("name", "Name", <small className="muted">Needed when the host has more than one.</small>)}
          <SourcesField value={String(form.from ?? "")} onChange={(from) => setForm((f) => ({ ...f, from }))}
                        upstream={upstream} hosts={sourceTargets(overview, upstream)}
                        note={overviewError ? `Couldn't list ${upstream}'s hosts: ${overviewError}.`
                          : upstreamNet && !upstreamNet.valid ? `${upstream}'s file has errors, so its hosts aren't listed.`
                          : !overview ? "Loading its hosts…" : ""} />
        </>}
        {item.kind === "upstream_reach" && <>
          {reachable.length > 0 ? (
            <label>Host on {upstream}<select value={String(form.host)} onChange={set("host")}>
              {reachable.map((h) => <option key={h.id} value={h.id}>{h.label}</option>)}</select>
              <small className="muted">OpenBao isn't offered: isolated networks get what they need from it at deploy time.</small>
            </label>
          ) : (
            field("host", `Host on ${upstream || "the upstream"}`,
              <small className={overviewError || (upstreamNet && !upstreamNet.valid) ? "field-problem" : "muted"}>
                {overviewError ? `Couldn't list ${upstream}'s hosts: ${overviewError}. `
                  : upstreamNet && !upstreamNet.valid ? `${upstream}'s file has errors, so its hosts aren't listed. `
                  : !overview ? "Loading its hosts… " : ""}
                Type its host ID, such as {upstream || "home"}.gitea.
              </small>)
          )}
          {field("port", "Port", <small className="muted">On that host. Its router's rule allows only this port.</small>,
            { inputMode: "numeric", autoFocus: !!target })}
          <label>Protocol<select value={String(form.proto)} onChange={set("proto")}><option>tcp</option><option>udp</option></select></label>
          <p className="muted small">Its connections come from this network's router address, not the host's own.</p>
        </>}
        {item.kind === "transit_reach" && <>
          {reachable.length > 0 ? (
            <label>Host across {gateway}<select value={String(form.host)} onChange={set("host")}>
              {reachable.map((h) => <option key={h.id} value={h.id}>{h.label}</option>)}</select>
              <small className="muted">Hosts on the other networks attached to {gateway}. The checks say whether its route
                tables carry the connection both ways.</small>
            </label>
          ) : (
            field("host", `Host across ${gateway || "the transit gateway"}`,
              <small className={overviewError ? "field-problem" : "muted"}>
                {overviewError ? `Couldn't list the attached networks' hosts: ${overviewError}. `
                  : !overview ? "Loading the attached networks' hosts… " : "No other network attached to it has hosts yet. "}
                Type its host ID, such as shared.postgres.
              </small>)
          )}
          {field("port", "Port", <small className="muted">On that host. Both routers' rules allow only this port, from this host.</small>,
            { inputMode: "numeric", autoFocus: !!target })}
          <label>Protocol<select value={String(form.proto)} onChange={set("proto")}><option>tcp</option><option>udp</option></select></label>
          <p className="muted small">Nothing is NATed: the other host sees this host's own address. It's also added to this
            host's <code>uses:</code>. Saving needs both routers redeployed.</p>
        </>}
        {suggestError && <p className="field-problem">Couldn't suggest values: {suggestError}. Type them in.</p>}
        {item.kind === "dmz" && <>
          {field("bridge", "Bridge", <small className="muted">One no network uses. The router's deploy creates it if it's missing.</small>, { autoFocus: !!target })}
          {field("cidr", "Subnet", <small className="muted">The DMZ's own, apart from every other network's.</small>)}
          {field("gateway", "Gateway", <small className="muted">The router's address on the DMZ, also its DNS server.</small>)}
          <label className="check"><input type="checkbox" checked={!!form.dhcp} onChange={set("dhcp")} /> Hand out addresses by DHCP</label>
          {form.dhcp && <>
            {field("dhcp_start", "First address")}
            {field("dhcp_end", "Last address")}
            {field("lease_time", "Lease time", <small className="muted">Like 12h, 30m or infinite.</small>)}
          </>}
          <p className="muted small">Then save, and deploy the router: it makes the bridge and its card. Put hosts in it by
            dropping them on the DMZ, or with Move to network…; a proxy first, with external routes. The checks then warn
            about published hosts left on the LAN.</p>
        </>}
        {item.kind === "vpn" && <>
          {field("cidr", "Subnet", <small className="muted">The VPN's own; the router is its first address.</small>, { autoFocus: !!target })}
          {field("port", "Port", <small className="muted">UDP, on the router's WAN address.</small>, { inputMode: "numeric" })}
          {field("endpoint", "Endpoint", <small className="muted">What devices connect to: a name or address they can reach.
            Empty: the router's WAN address{wanIp ? `, ${wanIp}` : ""}, which only works from its upstream network.</small>,
            { placeholder: wanIp })}
          <fieldset className="drop-peer">
            <legend>A first device (optional; more in the VPN's panel)</legend>
            {field("peer_name", "Name", <small className="muted">Like laptop: lowercase letters, digits and -.</small>)}
            {String(form.peer_name ?? "").trim() !== "" && <>
              {field("peer_ip", "Address", <small className="muted">In the VPN's subnet.</small>)}
              <label className="check"><input type="checkbox" checked={!!form.own_key} onChange={set("own_key")} /> The device makes its own key (recommended)</label>
              {form.own_key ? field("peer_key", "Its public key", <small className="muted">From <code>wg genkey | tee key | wg pubkey</code>,
                or the WireGuard app's key pair. No private key passes through here.</small>)
                : <p className="muted small">The router's deploy makes its key pair; its client file then holds the private key,
                  and only an admin can show it.</p>}
            </>}
          </fieldset>
          <p className="muted small">Then save, and deploy the router: it makes the keys and a client file for each device.
            From outside home, the home router must also forward the UDP port to this router.</p>
        </>}
        {item.kind === "reach" && <>
          <label>LAN host<select value={String(form.host)} onChange={set("host")}>{lanHosts(data).map((h) => <option key={h}>{h}</option>)}</select></label>
          {field("port", "Port", undefined, { inputMode: "numeric", autoFocus: !!target })}
          <label>Protocol<select value={String(form.proto)} onChange={set("proto")}><option>tcp</option><option>udp</option></select></label>
        </>}
        <div className="dialog-buttons">
          <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
          <button type="submit" className="primary" disabled={!ready}>Add to the draft</button>
        </div>
      </form>
    </dialog>
  );
}

/** A port forward's from: as chips, each a host ID on the upstream (picked
 * from its hosts) or a typed address or subnet. Kept as one string of
 * sources separated by spaces, which changesFor splits. Empty: anyone. */
function SourcesField({ value, onChange, upstream, hosts, note }: {
  value: string;
  onChange: (value: string) => void;
  upstream: string;
  hosts: { id: string; label: string }[];
  note: string; // why the hosts aren't listed, or ""
}) {
  const sources = splitSources(value);
  const add = (source: string) => onChange([...new Set([...sources, ...splitSources(source)])].join(" "));
  const left = hosts.filter((h) => !sources.includes(h.id));
  return (
    <div className="drop-sources">
      <label htmlFor="forward-from">Only from</label>
      <Chips id="forward-from" name="Only from" value={sources} placeholder={["anyone"]} onAdd={add}
             onRemove={(i) => onChange(sources.filter((_, j) => j !== i).join(" "))} />
      {left.length > 0 && (
        <select value="" onChange={(e) => { if (e.target.value) add(e.target.value); }} aria-label={`Add a host on ${upstream}`}>
          <option value="">Add a host on {upstream}…</option>
          {left.map((h) => <option key={h.id} value={h.id}>{h.label}</option>)}
        </select>
      )}
      <small className="muted">
        {sources.length === 0 ? `Empty: anyone on ${upstream || "the upstream"} can use it. ` : ""}
        Pick hosts, or type an address or subnet such as 192.168.1.50 or 192.168.1.64/28. The router drops
        connections from anything else. {note}
      </small>
    </div>
  );
}
