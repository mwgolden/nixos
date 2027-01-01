// The DMZ's and the VPN's panels' helpers (docs/plans/NETWORK-FEATURES-UI.md, N3.2 and N3.3).

import { describe, expect, it } from "vitest";
import { dmzMessages } from "./DmzPanel";
import { nextPeerIp, vpnMessages } from "./VpnPanel";

describe("the VPN's next peer address", () => {
  it("skips the router and the peers", () => {
    expect(nextPeerIp({ cidr: "10.200.0.0/24", peers: [{ ip: "10.200.0.2" }, { ip: "10.200.0.4" }] })).toBe("10.200.0.3");
    expect(nextPeerIp({ cidr: "10.200.0.0/24" })).toBe("10.200.0.2");
    expect(nextPeerIp({ cidr: "10.200.0.0/30", peers: [{ ip: "10.200.0.2" }] })).toBe("");
    expect(nextPeerIp({ cidr: "nonsense" })).toBe("");
    expect(nextPeerIp(undefined)).toBe("");
  });
});

describe("the checks' messages a panel shows", () => {
  const messages = [
    "network lab: dmz.cidr 10.1.1.0/24 overlaps 10.1.1.0/24 of network other's DMZ.",
    "host postgres (network lab): has expose: entries but is on the LAN. Network lab has a DMZ; consider zone: dmz for published hosts.",
    "host router (network lab): settings.vpn.port must be from 1 to 65535.",
    "host router (network lab): VPN peer 'phone': ip must be a usable address in settings.vpn.cidr.",
    "host web (network lab): vm_id 111 is used twice.",
  ];
  it("are its own", () => {
    expect(dmzMessages(messages)).toEqual([messages[0]]);
    expect(vpnMessages(messages)).toEqual([messages[2], messages[3]]);
  });
});
