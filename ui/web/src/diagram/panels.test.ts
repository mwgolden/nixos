// panels.ts: the Networks panel's rows from the model's lines.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode } from "../api";
import { networkRows } from "./panels";

const n = (id: string, kind: DiagramNode["kind"], lines: string[], extra: Partial<DiagramNode> = {}): DiagramNode =>
  ({ id, kind, group: null, shape: "box", pending: false, lines, ...extra });

describe("networkRows", () => {
  it("lists upstream, the LAN, the DMZ and the VPN of an isolated network", () => {
    const model: DiagramModel = {
      network: "lab", type: "isolated", pending: [],
      groups: [{ id: "lan", lines: ["LAN 10.1.0.0/24 on vmbr1", "DHCP .100 to .199"] }, { id: "dmz", lines: ["DMZ 10.1.1.0/24 on vmbr4", "no DHCP"] }],
      nodes: [n("up", "upstream", ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"], { network: "home" }),
              n("vpn", "vpn", ["VPN clients", "10.201.0.0/24", "desktop"], { shape: "circle" })],
      edges: [{ from: "r", to: "lan", kind: "link", lines: ["ens19 LAN 10.1.0.1"] }, { from: "r", to: "dmz", kind: "link", lines: ["ens20 DMZ 10.1.1.1"] }],
    };
    expect(networkRows(model)).toEqual([
      { zone: "upstream", name: "home", cidr: "192.168.1.0/24", bridge: "vmbr0", details: ["gateway 192.168.1.1"] },
      { zone: "lan", name: "LAN", cidr: "10.1.0.0/24", bridge: "vmbr1", details: ["gateway 10.1.0.1", "DHCP .100 to .199"] },
      { zone: "dmz", name: "DMZ", cidr: "10.1.1.0/24", bridge: "vmbr4", details: ["gateway 10.1.1.1", "no DHCP"] },
      { zone: "vpn", name: "VPN", cidr: "10.201.0.0/24", details: ["peers: desktop"] },
    ]);
  });

  it("lists a home network's one group in the upstream zone", () => {
    const model: DiagramModel = {
      network: "home", type: "home", pending: [], nodes: [], edges: [],
      groups: [{ id: "net", lines: ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1, DHCP by the home router"] }],
    };
    expect(networkRows(model)).toEqual([
      { zone: "upstream", name: "home", cidr: "192.168.1.0/24", bridge: "vmbr0", details: ["gateway 192.168.1.1, DHCP by the home router"] },
    ]);
  });

  it("keeps a line it can't read as the name", () => {
    const model: DiagramModel = { network: "x", type: "isolated", pending: [], nodes: [], edges: [], groups: [{ id: "lan", lines: ["something else"] }] };
    expect(networkRows(model)[0]).toMatchObject({ name: "something else", cidr: undefined });
  });
});

describe("networkRows with the model's fields", () => {
  it("takes the groups' CIDR, bridge and gateway", () => {
    const model: DiagramModel = {
      network: "lab", type: "isolated", pending: [], nodes: [], edges: [],
      groups: [{ id: "lan", lines: ["LAN 10.1.0.0/24 on vmbr1", "DHCP .100 to .199"], zone: "lan", cidr: "10.1.0.0/24",
                 bridge: "vmbr1", gateway: "10.1.0.1", dhcp: { start: "10.1.0.100", end: "10.1.0.199" } }],
    };
    expect(networkRows(model)[0]).toEqual({ zone: "lan", name: "LAN", cidr: "10.1.0.0/24", bridge: "vmbr1",
                                            details: ["gateway 10.1.0.1", "DHCP .100 to .199"] });
  });
});
