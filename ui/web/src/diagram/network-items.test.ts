// The palette's Network items (docs/plans/NETWORK-FEATURES-UI.md, N2.1 and
// N2.2): where the DMZ and the VPN may go, and the changes they make.

import { describe, expect, it } from "vitest";
import type { DiagramModel } from "../api";
import { changesFor, isNetworkItem, itemLabel, routerIndex, targetsFor, type Target } from "./drop";
import { paletteIcon } from "./icons";

const KEY = "x".repeat(43) + "=";
const model = (type = "isolated"): DiagramModel => ({
  network: "lab", type, groups: [], edges: [],
  nodes: [
    { id: "h_router", kind: "router", group: null, shape: "box", lines: ["router"], pending: false, name: "router", host: "lab.router" },
    { id: "h_web", kind: "host", group: "lan", shape: "box", lines: ["web"], pending: false, name: "web", host: "lab.web" },
  ],
} as unknown as DiagramModel);
const data = { network: { name: "lab", type: "isolated" }, hosts: [{ name: "web", type: "webserver" }, { name: "router", type: "router" }] };
const router: Target = { id: "h_router", label: "router", ok: true, host: "router" };

describe("the Network items", () => {
  it("are named and drawn", () => {
    expect(itemLabel({ kind: "dmz" })).toBe("DMZ");
    expect(itemLabel({ kind: "vpn" })).toBe("VPN");
    expect(isNetworkItem({ kind: "dmz" }) && isNetworkItem({ kind: "vpn" }) && !isNetworkItem({ kind: "route" })).toBe(true);
    expect(paletteIcon({ kind: "dmz" }).kind).toBe("glyph");
    expect(paletteIcon({ kind: "vpn" }).kind).toBe("glyph");
  });

  it("go on the router only", () => {
    for (const kind of ["dmz", "vpn"] as const) {
      expect(targetsFor({ kind }, model(), data)).toEqual([{ id: "h_router", label: "router", ok: true, host: "router", why: undefined }]);
    }
    expect(routerIndex(data)).toBe(1);
  });

  it("aren't offered twice", () => {
    const withDmz = { ...data, network: { ...data.network, dmz: { bridge: "vmbr4" } } };
    expect(targetsFor({ kind: "dmz" }, model(), withDmz)[0]).toMatchObject({ ok: false, why: "This network has a DMZ already" });
    expect(targetsFor({ kind: "vpn" }, model(), withDmz)[0].ok).toBe(true);
    const withVpn = { ...data, hosts: [data.hosts[0], { ...data.hosts[1], settings: { vpn: { cidr: "10.200.0.0/24" } } }] };
    expect(targetsFor({ kind: "vpn" }, model(), withVpn)[0]).toMatchObject({ ok: false, why: "This network has a VPN already" });
  });

  it("have nowhere to go on a home network", () => {
    expect(targetsFor({ kind: "dmz" }, model("home"), data)).toEqual([]);
    expect(targetsFor({ kind: "vpn" }, model(), { ...data, hosts: [data.hosts[0]] })).toEqual([]);
  });
});

describe("the DMZ's change", () => {
  const form = { bridge: "vmbr4", cidr: "10.1.1.0/24", gateway: "10.1.1.1", dhcp: false, dhcp_start: "10.1.1.100",
                 dhcp_end: "10.1.1.199", lease_time: "12h" };
  it("sets network.dmz, without DHCP unless asked", () => {
    expect(changesFor({ kind: "dmz" }, router, form, data)).toEqual([
      { op: "set", path: ["network", "dmz"], value: { bridge: "vmbr4", cidr: "10.1.1.0/24", gateway: "10.1.1.1" } }]);
    expect(changesFor({ kind: "dmz" }, router, { ...form, dhcp: true, lease_time: "" }, data)[0].value).toEqual({
      bridge: "vmbr4", cidr: "10.1.1.0/24", gateway: "10.1.1.1", dhcp: { start: "10.1.1.100", end: "10.1.1.199", lease_time: "12h" } });
  });
});

describe("the VPN's change", () => {
  const form = { cidr: "10.200.0.0/24", port: 51820, endpoint: "", peer_name: "", peer_ip: "10.200.0.2", own_key: true, peer_key: "" };
  it("sets the router's settings.vpn, leaving out the defaults", () => {
    expect(changesFor({ kind: "vpn" }, router, form, data)).toEqual([
      { op: "set", path: ["hosts", 1, "settings", "vpn"], value: { cidr: "10.200.0.0/24" } }]);
    expect(changesFor({ kind: "vpn" }, router, { ...form, port: "51821", endpoint: " vpn.example.com " }, data)[0].value)
      .toEqual({ cidr: "10.200.0.0/24", port: 51821, endpoint: "vpn.example.com" });
  });

  it("adds a first peer, with its own key or not", () => {
    expect(changesFor({ kind: "vpn" }, router, { ...form, peer_name: "laptop", peer_key: KEY }, data)[0].value).toEqual({
      cidr: "10.200.0.0/24", peers: [{ name: "laptop", ip: "10.200.0.2", public_key: KEY }] });
    expect(changesFor({ kind: "vpn" }, router, { ...form, peer_name: "laptop", own_key: false, peer_key: KEY }, data)[0].value).toEqual({
      cidr: "10.200.0.0/24", peers: [{ name: "laptop", ip: "10.200.0.2" }] });
  });
});
