// Selecting the DMZ and the VPN (docs/plans/NETWORK-FEATURES-UI.md, N3.1).

import { describe, expect, it } from "vitest";
import { isHostSelection, partId, partOf } from "./parts";

describe("a part's selection", () => {
  it("can't be taken for a host's ID", () => {
    expect(partId("lab", "dmz")).toBe("lab/dmz");
    expect(partOf("lab/dmz", "lab")).toBe("dmz");
    expect(partOf("lab/vpn", "lab")).toBe("vpn");
    expect(partOf("lab/network", "lab")).toBe("network");
    expect(partOf("lab.network", "lab")).toBeNull();
    // A host named dmz is a host.
    expect(partOf("lab.dmz", "lab")).toBeNull();
    expect(isHostSelection("lab.dmz")).toBe(true);
    expect(isHostSelection("lab/dmz")).toBe(false);
    expect(isHostSelection(null)).toBe(false);
  });

  it("belongs to its network", () => {
    expect(partOf("shared/dmz", "lab")).toBeNull();
    expect(partOf(null, "lab")).toBeNull();
  });
});
