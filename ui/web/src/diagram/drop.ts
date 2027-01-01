// What can be dropped where on the topology, and the edits a drop makes to
// the network file. Pure functions, no DOM. The reasons given for a
// target that won't take an item are only hints: the server's checks
// decide, on the draft's preview.

import type { Change, DiagramModel, Overview, RequiredRef, Schemas } from "../api";
import type { Json } from "../forms";

export type PaletteItem =
  | { kind: "vm"; type: string }
  | { kind: "route" } // a proxy: entry, served by the network's proxy host
  | { kind: "forward" } // an expose: entry, forwarded from the router's WAN address
  | { kind: "reach" } // a reach: entry, from a DMZ host to a LAN host
  | { kind: "upstream_reach" } // a reach: entry naming <upstream>.<host>, from any host of an isolated network
  | { kind: "transit_reach" } // a reach: and uses: entry naming a host across the network's transit gateway
  | { kind: "use" } // a uses: entry, on the host that depends on another (Uses.tsx's dialog)
  // The network's own parts (docs/plans/NETWORK-FEATURES-UI.md), dropped on the router:
  | { kind: "dmz" } // the network's dmz: block
  | { kind: "vpn" }; // the router's settings.vpn

export interface Target { id: string; label: string; ok: boolean; why?: string; zone?: "lan" | "dmz"; host?: string }

// One of these per network (network_config's checks).
const ONE_PER_NETWORK = new Set(["proxy", "openbao", "router"]);

export const itemLabel = (item: PaletteItem) =>
  item.kind === "vm" ? item.type : item.kind === "route" ? "Web route" : item.kind === "forward" ? "Port forward"
    : item.kind === "reach" ? "DMZ access" : item.kind === "use" ? "Dependency"
    : item.kind === "transit_reach" ? "Transit access" : item.kind === "dmz" ? "DMZ" : item.kind === "vpn" ? "VPN"
    : "Upstream access";

/** Items for the network itself, not for a host: they drop on the router. */
export const isNetworkItem = (item: PaletteItem) => item.kind === "dmz" || item.kind === "vpn";

/** The index of the draft's router in hosts, or -1. */
export const routerIndex = (data: Json): number => draftHosts(data).findIndex((h) => h?.type === "router");

const draftHosts = (data: Json): Json[] => (Array.isArray(data?.hosts) ? data.hosts : []);

/** A setting the add dialog asks for: a host the new one must name. choices
 * are the draft's hosts it may name; ask whether the dialog shows it (a
 * "several" one only among several); missing when there's none to name. */
export interface RefField extends RequiredRef { choices: string[]; ask: boolean; missing: boolean }

/** The host references a new host of type needs on this draft (D0.4). */
export function refFields(type: string, schemas: Schemas | null | undefined, data: Json): RefField[] {
  const hosts = draftHosts(data);
  return (schemas?.required_refs?.[type] ?? []).map((ref) => {
    const choices = hosts.filter((h) => ref.types.includes(h?.type)).map((h) => String(h.name));
    return { ...ref, choices, ask: ref.when === "always" || choices.length > 1, missing: choices.length === 0 };
  });
}

/** The form's field for a required reference's key. */
export const refKey = (key: string) => `ref.${key}`;

/** The form's starting values for them: the only choice, when there's one. */
export function refDefaults(fields: RefField[]): DropForm {
  return Object.fromEntries(fields.filter((f) => f.ask).map((f) => [refKey(f.key), f.choices.length === 1 ? f.choices[0] : ""]));
}

/** Every place on the diagram the item could go, each with whether it can and why not. schemas: for
 * the hosts a new VM must name, whose absence dims every place. */
export function targetsFor(item: PaletteItem, model: DiagramModel, data: Json, schemas?: Schemas | null): Target[] {
  const hosts = draftHosts(data);
  const byName = new Map(hosts.map((h) => [h?.name, h]));
  if (item.kind === "vm") {
    const taken = ONE_PER_NETWORK.has(item.type) && hosts.some((h) => h?.type === item.type);
    const lacking = refFields(item.type, schemas, data).find((f) => f.missing);
    const why = taken ? `A network can have only one ${item.type} host`
      : lacking ? `Add a ${lacking.types.join(" or ")} first: a ${item.type} names one in settings.${lacking.key}` : undefined;
    return model.groups.map((g) => ({
      id: g.id, label: g.lines[0] ?? g.id, ok: !why, why, zone: g.id === "dmz" ? "dmz" as const : "lan" as const,
    }));
  }
  if (isNetworkItem(item)) {
    // Only the router: the DMZ hangs off its card, the VPN is its settings.
    const router = model.nodes.find((n) => n.kind === "router");
    const r = draftHosts(data)[routerIndex(data)];
    if (!router || model.type !== "isolated" || !r) return [];
    const label = router.name ?? r.name;
    const has = item.kind === "dmz" ? !!data?.network?.dmz : !!r?.settings?.vpn;
    return [{ id: router.id, label, ok: !has, host: r.name,
              why: has ? `This network has ${item.kind === "dmz" ? "a DMZ" : "a VPN"} already` : undefined }];
  }
  const hasProxy = hosts.some((h) => h?.type === "proxy");
  return model.nodes
    .filter((n) => n.kind === "host" && n.name && byName.has(n.name))
    .map((n) => {
      const h = byName.get(n.name)!;
      const dmz = h?.zone === "dmz";
      const label = n.name!;
      if (item.kind === "route") {
        return h?.type === "proxy" ? { id: n.id, label, ok: false, why: "The proxy serves routes; drop it on the host behind one", host: label }
          : !hasProxy ? { id: n.id, label, ok: false, why: "Add a proxy host to this network first", host: label }
          : { id: n.id, label, ok: true, host: label };
      }
      if (item.kind === "forward") {
        return model.type !== "isolated" ? { id: n.id, label, ok: false, why: "Port forwards are for isolated networks", host: label }
          : { id: n.id, label, ok: true, host: label };
      }
      if (item.kind === "use") return { id: n.id, label, ok: true, host: label };
      if (item.kind === "transit_reach") {
        return !model.nodes.some((m) => m.kind === "transit")
          ? { id: n.id, label, ok: false, why: "This network isn't attached to a transit gateway", host: label }
          : { id: n.id, label, ok: true, zone: dmz ? "dmz" as const : "lan" as const, host: label };
      }
      if (item.kind === "upstream_reach") {
        return model.type !== "isolated" ? { id: n.id, label, ok: false, why: "Home hosts reach each other already", host: label }
          : { id: n.id, label, ok: true, zone: dmz ? "dmz" as const : "lan" as const, host: label };
      }
      return dmz ? { id: n.id, label, ok: true, host: label }
        : { id: n.id, label, ok: false, why: "Only DMZ hosts take reach: entries", host: label };
    });
}

// Addresses.

const toInt = (ip: string) => ip.split(".").reduce((a, b) => a * 256 + Number(b), 0);
const toIp = (n: number) => [24, 16, 8, 0].map((s) => (n >>> s) & 255).join(".");

/** A free address in the zone's subnet, skipping the gateway, the DHCP range and used ones; "" if none is found. */
export function suggestIp(data: Json, zone: "lan" | "dmz"): { ip: string; cidr: string | null } {
  const net = data?.network ?? {};
  const block = zone === "dmz" ? net.dmz ?? {} : net;
  const cidr: string | null = typeof block.cidr === "string" ? block.cidr : null;
  const m = cidr ? /^(\d+\.\d+\.\d+\.\d+)\/(\d+)$/.exec(cidr) : null;
  if (!m || Number(m[2]) < 16 || Number(m[2]) > 30) return { ip: "", cidr };
  const size = 2 ** (32 - Number(m[2]));
  const base = toInt(m[1]) - (toInt(m[1]) % size);
  const used = new Set<number>(draftHosts(data).flatMap((h) => [h?.ip, h?.wan_ip]).filter((x) => typeof x === "string").map(toInt));
  if (typeof block.gateway === "string") used.add(toInt(block.gateway));
  const dhcp = block.dhcp;
  const inDhcp = (n: number) => dhcp?.start && dhcp?.end && n >= toInt(dhcp.start) && n <= toInt(dhcp.end);
  for (let n = base + 10; n < base + size - 1; n++) if (!used.has(n) && !inDhcp(n)) return { ip: toIp(n), cidr };
  return { ip: "", cidr };
}

/** A name for a new host of this type that the network doesn't use yet. */
export function newName(data: Json, type: string): string {
  const names = new Set(draftHosts(data).map((h) => h?.name));
  const base = `${type.replace(/_/g, "-")}-new`;
  for (let i = 1; ; i++) {
    const name = i === 1 ? base : `${base}-${i}`;
    if (!names.has(name)) return name;
  }
}

/** The next VM ID: the server's, or past every one in the draft. */
export function newVmId(data: Json, schemas: Schemas): number {
  const ids = draftHosts(data).map((h) => Number(h?.vm_id)).filter(Number.isFinite);
  return Math.max(schemas.next_vm_id, ...ids.map((i) => i + 1));
}

// The edits.

export type DropForm = Record<string, string | number | boolean>;

/** The name of the host an item's form adds, or null when it adds none (a route, the DMZ). */
export function addedHost(item: PaletteItem, form: DropForm): string | null {
  return item.kind === "vm" && String(form.name ?? "").trim() ? String(form.name).trim() : null;
}

export function changesFor(item: PaletteItem, target: Target, form: DropForm, data: Json): Change[] {
  if (item.kind === "vm") {
    const host: Record<string, unknown> = { name: String(form.name).trim(), type: item.type, vm_id: Number(form.vm_id), ip: form.ip };
    if (target.zone === "dmz") host.zone = "dmz";
    if (form.size_gb) host.data_disk = { size_gb: Number(form.size_gb), storage: form.storage || "local-lvm" };
    // The hosts it names (refFields): settings.<key>, when picked.
    const settings = Object.fromEntries(Object.entries(form)
      .filter(([k, v]) => k.startsWith("ref.") && String(v).trim() !== "").map(([k, v]) => [k.slice(4), String(v)]));
    if (Object.keys(settings).length) host.settings = settings;
    return [{ op: "append", path: ["hosts"], value: host }];
  }
  if (item.kind === "dmz") {
    const dmz: Record<string, unknown> = { bridge: form.bridge, cidr: form.cidr, gateway: form.gateway };
    if (form.dhcp) dmz.dhcp = { start: form.dhcp_start, end: form.dhcp_end, lease_time: form.lease_time || "12h" };
    return [{ op: "set", path: ["network", "dmz"], value: dmz }];
  }
  if (item.kind === "vpn") {
    // Port and endpoint only when they aren't the defaults.
    const vpn: Record<string, unknown> = { cidr: form.cidr };
    if (form.port && Number(form.port) !== 51820) vpn.port = Number(form.port);
    if (String(form.endpoint ?? "").trim()) vpn.endpoint = String(form.endpoint).trim();
    if (String(form.peer_name ?? "").trim()) vpn.peers = [newPeer(form)];
    return [{ op: "set", path: ["hosts", routerIndex(data), "settings", "vpn"], value: vpn }];
  }
  const index = draftHosts(data).findIndex((h) => h?.name === target.host);
  const at = (key: string) => ["hosts", index, key];
  if (item.kind === "route") {
    const entry: Record<string, unknown> = { name: form.name, port: Number(form.port) };
    if (form.external) entry.external = true;
    return [{ op: "append", path: at("proxy"), value: entry }];
  }
  if (item.kind === "forward") {
    const entry: Record<string, unknown> = { port: Number(form.port) };
    if (form.wan_port) entry.wan_port = Number(form.wan_port);
    if (form.proto && form.proto !== "tcp") entry.proto = form.proto;
    if (form.name) entry.name = form.name;
    // Only from these sources; none means anyone (docs/plans/completed/EXPOSE-FROM.md).
    const from = splitSources(form.from);
    if (from.length) entry.from = from;
    return [{ op: "append", path: at("expose"), value: entry }];
  }
  // DMZ access names a LAN host; upstream and transit access a host ID, <network>.<host>.
  const entry: Record<string, unknown> = { host: form.host, port: Number(form.port) };
  if (form.proto && form.proto !== "tcp") entry.proto = form.proto;
  const changes: Change[] = [{ op: "append", path: at("reach"), value: entry }];
  // Across a transit gateway the host depends on the other, so the use is recorded with the rule.
  if (item.kind === "transit_reach") changes.push({ op: "append", path: at("uses"), value: { ...entry } });
  return changes;
}

/** A VPN peer from a form's peer_name, peer_ip and peer_key (a public key when the device made its own). */
export function newPeer(form: DropForm): Record<string, unknown> {
  const peer: Record<string, unknown> = { name: String(form.peer_name).trim(), ip: String(form.peer_ip ?? "").trim() };
  const key = String(form.peer_key ?? "").trim();
  if (form.own_key && key) peer.public_key = key;
  return peer;
}

/** A port forward's sources as the form keeps them: one string, separated by spaces or commas. */
export const splitSources = (value: unknown): string[] =>
  [...new Set(String(value ?? "").split(/[\s,]+/).filter((s) => s !== ""))];

/** Hosts of the upstream network a port forward's from: may name, as host
 * IDs: any host but a router. From the overview. */
export function sourceTargets(overview: Overview | null, upstream: string): { id: string; label: string }[] {
  const net = overview?.networks.find((n) => n.name === upstream);
  return (net?.hosts ?? [])
    .filter((h) => typeof h.name === "string" && h.type !== "router")
    .map((h) => ({ id: `${upstream}.${h.name}`, label: `${h.name} (${h.type}, ${h.ip})` }));
}

/** Hosts of the upstream network a reach: entry may name, as host IDs: not
 * routers, and not OpenBao (validation refuses it). From the overview. */
export function upstreamTargets(overview: Overview | null, upstream: string): { id: string; label: string }[] {
  const net = overview?.networks.find((n) => n.name === upstream);
  return (net?.hosts ?? [])
    .filter((h) => typeof h.name === "string" && h.type !== "router" && h.type !== "openbao")
    .map((h) => ({ id: `${upstream}.${h.name}`, label: `${h.name} (${h.type}, ${h.ip})` }));
}

/** Hosts on the other networks attached to transit gateway gateway, as host IDs: not
 * routers, OpenBao or the gateway (validation refuses them). From the overview: whether
 * the route tables carry the connection is the preview's checks' to say. */
export function transitTargets(overview: Overview | null, network: string, gateway: string): { id: string; label: string }[] {
  return (overview?.networks ?? [])
    .filter((n) => n.name !== network && n.transit === gateway)
    .flatMap((n) => n.hosts
      .filter((h) => typeof h.name === "string" && !["router", "openbao", "transit_gateway"].includes(h.type ?? ""))
      .map((h) => ({ id: `${n.name}.${h.name}`, label: `${n.name}.${h.name} (${h.type}, ${h.ip})` })));
}

/** LAN hosts of the draft, for a reach: entry's target. */
export const lanHosts = (data: Json): string[] =>
  draftHosts(data).filter((h) => h?.zone !== "dmz" && h?.type !== "router" && typeof h?.name === "string").map((h) => h.name);
