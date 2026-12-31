// card.ts: reading cards from the model's lines, heights, zones and fitting the header.

import { describe, expect, it } from "vitest";
import type { DiagramNode } from "../api";
import { bandPath, cardHeight, cardOf, cloudPath, CLOUD_TOP, fitHeader, HARDWARE_H, hardwareText, levelFor, LINE_H, rowsAt, SECTION_H, sectionsHeight, TILE_GAP, TILE_H, tileOf, zoneOf, type Fit } from "./card";

const node = (n: Partial<DiagramNode> & Pick<DiagramNode, "kind" | "lines">): DiagramNode =>
  ({ id: n.kind, group: null, shape: "box", pending: false, ...n });

describe("cardOf", () => {
  it("reads a host", () => {
    const c = cardOf(node({ kind: "host", group: "lan", name: "webserver-lab", type: "webserver",
                            lines: ["webserver-lab, VM 111", "webserver, 10.1.0.11", "tcp 80", "not deployed"] }));
    expect(c).toEqual({ shape: "card", name: "webserver-lab", type: "webserver", vm: "VM 111",
                        mono: ["10.1.0.11"], lines: ["tcp 80", "not deployed"] });
  });

  it("reads the router's interfaces as mono lines", () => {
    const c = cardOf(node({ kind: "router", name: "router", type: "router",
                            lines: ["router, VM 113", "WAN 192.168.1.13", "LAN 10.1.0.1", "DMZ 10.1.1.1", "NAT, firewall, DHCP, DNS"] }));
    expect(c.mono).toEqual(["WAN 192.168.1.13", "LAN 10.1.0.1", "DMZ 10.1.1.1"]);
    expect(c.lines).toEqual(["NAT, firewall, DHCP, DNS"]);
    expect(c.vm).toBe("VM 113");
    expect(c.type).toBe("router");
  });

  it("names another network's router without repeating its type", () => {
    const c = cardOf(node({ kind: "router_ref", group: "net", network: "lab",
                            lines: ["router of lab, VM 113", "WAN 192.168.1.13", "not deployed"] }));
    expect(c).toMatchObject({ name: "router of lab", type: undefined, vm: "VM 113", mono: ["WAN 192.168.1.13"], lines: ["not deployed"] });
  });

  it("draws the upstream network as a cloud with its CIDR and bridge", () => {
    const c = cardOf(node({ kind: "upstream", network: "home", lines: ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"] }));
    expect(c).toEqual({ shape: "cloud", name: "home", mono: ["192.168.1.0/24 on vmbr0"], lines: ["gateway 192.168.1.1"] });
  });

  it("drops an upstream host's empty state line", () => {
    const c = cardOf(node({ kind: "upstream_host", type: "nats", lines: ["home.nats", "nats, 192.168.1.18", ""] }));
    expect(c).toMatchObject({ name: "home.nats", type: "nats", mono: ["192.168.1.18"], lines: [] });
  });

  it("keeps the VPN and CA as pills", () => {
    expect(cardOf(node({ kind: "vpn", shape: "circle", lines: ["VPN clients", "10.201.0.0/24", "desktop"] })))
      .toEqual({ shape: "pill", name: "VPN clients", mono: ["10.201.0.0/24"], lines: ["desktop"] });
    expect(cardOf(node({ kind: "ca", shape: "stadium", lines: ["TLS root home.openbao", "not deployed"] })).shape).toBe("pill");
  });

  it("leaves lines it doesn't recognise as they are", () => {
    const c = cardOf(node({ kind: "host", lines: ["oddly named"] }));
    expect(c).toMatchObject({ name: "oddly named", vm: undefined, mono: [], lines: [] });
  });
});

describe("cardHeight", () => {
  it("has a row for the header, each mono line and each other line", () => {
    expect(cardHeight({ shape: "card", name: "a", mono: ["x"], lines: ["y", "z"] })).toBe(22 + 4 * LINE_H);
  });
  it("gives the cloud room for its bumps", () => {
    expect(cardHeight({ shape: "cloud", name: "home", mono: ["x"], lines: [] })).toBe(22 + 2 * LINE_H + CLOUD_TOP);
  });
});

describe("zoneOf", () => {
  it("colours by zone", () => {
    expect(zoneOf(node({ kind: "host", group: "lan", lines: [] }))).toBe("lan");
    expect(zoneOf(node({ kind: "host", group: "dmz", lines: [] }))).toBe("dmz");
    expect(zoneOf(node({ kind: "host", group: "net", lines: [] }))).toBe("upstream");
    expect(zoneOf(node({ kind: "router_ref", group: "net", lines: [] }))).toBe("upstream");
    expect(zoneOf(node({ kind: "upstream", lines: [] }))).toBe("upstream");
    expect(zoneOf(node({ kind: "vpn", lines: [] }))).toBe("vpn");
    expect(zoneOf(node({ kind: "router", lines: [] }))).toBe("other");
    expect(zoneOf(node({ kind: "ca", lines: [] }))).toBe("other");
  });
});

describe("fitHeader", () => {
  // 6px a character, cuts by whole characters with "…".
  const fit: Fit = {
    width: (t) => [...t].length * 6,
    cut: (t, max) => ([...t].length * 6 <= max ? t : [...t].slice(0, Math.max(1, Math.floor(max / 6) - 1)).join("") + "…"),
  };
  const F = "f";

  it("keeps both when they fit", () => {
    expect(fitHeader(fit, "ws", "workstation", 120, F, F)).toEqual({ name: "ws", type: "workstation" });
  });
  it("leaves out a type the same as the name", () => {
    expect(fitHeader(fit, "gitea", "gitea", 120, F, F)).toEqual({ name: "gitea", type: undefined });
  });
  it("cuts the type before the name", () => {
    // name 13 × 6 = 78, " · " 18, leaves 24px: three characters and "…".
    expect(fitHeader(fit, "reverse-proxy", "webserver", 120, F, F)).toEqual({ name: "reverse-proxy", type: "web…" });
  });
  it("drops the type, then cuts the name, when the name alone is too long", () => {
    expect(fitHeader(fit, "a-very-long-host-name", "proxy", 96, F, F)).toEqual({ name: "a-very-long-hos…", type: undefined });
  });
  it("cuts a name with no type", () => {
    expect(fitHeader(fit, "home gateway and DNS", undefined, 60, F, F)).toEqual({ name: "home gate…", type: undefined });
  });
});

describe("paths", () => {
  it("closes the cloud inside its box", () => {
    const d = cloudPath(230, 100);
    expect(d.startsWith("M23,100")).toBe(true);
    expect(d.endsWith("Z")).toBe(true);
    const nums = [...d.matchAll(/ (-?[\d.]+),(-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])]);
    for (const [x, y] of nums) {
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x).toBeLessThanOrEqual(230);
      expect(y).toBeLessThanOrEqual(100);
    }
  });
  it("runs the band down the card's whole left edge", () => {
    expect(bandPath(80)).toContain("V72");
  });
});

describe("levelFor", () => {
  it("starts each level at its threshold, past the slack", () => {
    expect(levelFor(0.5, 2)).toBe(1);
    expect(levelFor(0.9, 1)).toBe(2);
    expect(levelFor(1.3, 2)).toBe(3);
  });
  it("doesn't flicker around a threshold", () => {
    // Just over 0.6 from level 1 stays 1; just under from level 2 stays 2.
    expect(levelFor(0.62, 1)).toBe(1);
    expect(levelFor(0.58, 2)).toBe(2);
    expect(levelFor(1.22, 2)).toBe(2);
    expect(levelFor(1.18, 3)).toBe(3);
  });
  it("jumps straight across both thresholds", () => {
    expect(levelFor(2, 1)).toBe(3);
    expect(levelFor(0.3, 3)).toBe(1);
  });
});

describe("rowsAt", () => {
  const host = cardOf(node({ kind: "host", group: "lan", name: "proxy", type: "proxy",
                             lines: ["proxy, VM 116", "proxy, 10.1.1.10", "tcp 443, tcp 80", "not deployed"] }));
  it("shows the header only at level 1", () => {
    expect(rowsAt(host, 1)).toEqual({ mono: [], lines: [] });
    expect(cardHeight(host, 1)).toBe(22 + LINE_H);
  });
  it("adds the addresses and ports at level 2", () => {
    expect(rowsAt(host, 2)).toEqual({ mono: ["10.1.1.10"], lines: ["tcp 443, tcp 80"] });
  });
  it("shows everything at level 3", () => {
    expect(rowsAt(host, 3).lines).toEqual(["tcp 443, tcp 80", "not deployed"]);
    expect(cardHeight(host, 3)).toBe(22 + 4 * LINE_H);
  });
});

describe("cards from the model's fields", () => {
  const withFields = (extra: Partial<DiagramNode> = {}) => node({
    kind: "host", group: "lan", name: "gitea", type: "gitea",
    lines: ["gitea, VM 114", "gitea, 10.1.0.14", "tcp 3000", "not deployed"],
    vm_id: 114, ip: "10.1.0.14", fqdn: "gitea.lab.home.arpa", zone: "lan", ports: [{ proto: "tcp", port: 3000 }],
    services: [
      { kind: "route", name: "git", proto: "tcp", port: 3000, fqdn: "git.lab.home.arpa", external: true },
      { kind: "forward", name: "ssh", proto: "tcp", port: 22, wan_port: 2222 },
      { kind: "reach", name: "from proxy", proto: "tcp", port: 3000, from: "proxy" },
    ],
    hardware: { cpu: null, cores: 2, memory_mb: 4096, data_disks: [{ size_gb: 40, mount: "/var/lib/gitea", default: true, remove: false }], template: null },
    ...extra,
  });

  it("takes the fields over the lines, and keeps the lines' notes", () => {
    const c = cardOf(withFields());
    expect(c).toMatchObject({ name: "gitea", vm: "VM 114", mono: ["10.1.0.14"], fqdn: "gitea.lab.home.arpa",
                              lines: ["tcp 3000", "not deployed"], hardware: "2 cores · 4 GB · data 40 GB" });
    expect(c.services!.map((t) => [t.name, t.sub, t.tag])).toEqual([
      ["git", "git.lab.home.arpa", "tcp 3000"],
      ["ssh", "forwarded from WAN :2222", "tcp 22"],
      ["from proxy", "DMZ access from proxy", "tcp 3000"],
    ]);
  });

  it("shows the FQDN and the sections only at level 3", () => {
    const c = cardOf(withFields());
    expect(rowsAt(c, 2).mono).toEqual(["10.1.0.14"]);
    expect(rowsAt(c, 3).mono).toEqual(["10.1.0.14", "gitea.lab.home.arpa"]);
    expect(sectionsHeight(c, 2)).toBe(0);
    expect(sectionsHeight(c, 3)).toBe(6 + SECTION_H + 3 * (TILE_H + TILE_GAP) + HARDWARE_H);
    expect(cardHeight(c, 3)).toBe(22 + 5 * LINE_H + sectionsHeight(c, 3));
  });

  it("falls back to the lines without fields", () => {
    const c = cardOf(withFields({ vm_id: undefined }));
    expect(c.fqdn).toBeUndefined();
    expect(c.services).toBeUndefined();
    expect(c.mono).toEqual(["10.1.0.14"]);
  });

  it("says when a size is the template's", () => {
    expect(hardwareText({ cpu: null, cores: null, memory_mb: null, data_disks: [], template: null })).toBe("template size");
    expect(hardwareText({ cpu: "host", cores: 1, memory_mb: 1536, data_disks: [], template: null })).toBe("1 core · 1536 MB · cpu host");
  });

  it("names the data disks", () => {
    const disk = (size_gb: number, mount: string, isDefault = false, remove = false) => ({ size_gb, mount, default: isDefault, remove });
    const hw = (data_disks: ReturnType<typeof disk>[]) => ({ cpu: null, cores: null, memory_mb: null, data_disks, template: null });
    expect(hardwareText(hw([disk(20, "/var/lib/postgresql", true)]))).toBe("template size · data 20 GB");
    expect(hardwareText(hw([disk(20, "/srv/pg")]))).toBe("template size · data 20 GB at /srv/pg");
    expect(hardwareText(hw([disk(100, "/data", true), disk(500, "/archive")]))).toBe("template size · data 100 + 500 GB");
    expect(hardwareText(hw([disk(100, "/data", true), disk(500, "/archive", false, true)]))).toBe("template size · data 100 GB");
  });

  it("names the swap", () => {
    const hw = (swap: { kind: "file" | "zram"; size_mb: number } | null) =>
      ({ cpu: null, cores: 2, memory_mb: null, data_disks: [], template: null,
         swap: swap && { ...swap, swappiness: null, path: swap.kind === "file" ? "/swapfile" : "" } });
    expect(hardwareText(hw(null))).toBe("2 cores");
    expect(hardwareText(hw({ kind: "file", size_mb: 2048 }))).toBe("2 cores · swap 2 GB");
    expect(hardwareText(hw({ kind: "zram", size_mb: 1536 }))).toBe("2 cores · zram 1536 MB");
  });

  it("marks an internal route", () => {
    expect(tileOf({ kind: "route", name: "api", proto: "tcp", port: 8080, fqdn: "api.lab", external: false }).sub).toBe("api.lab (internal)");
  });
});
