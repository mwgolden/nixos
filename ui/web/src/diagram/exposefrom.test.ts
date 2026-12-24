// Limiting a port forward with from: (docs/plans/completed/EXPOSE-FROM.md): the
// palette's Only from sources, the expose: entry they make, and the tile.

import { describe, expect, it } from "vitest";
import type { Overview } from "../api";
import { tileOf } from "./card";
import { changesFor, sourceTargets, splitSources, type Target } from "./drop";

const data = { network: { name: "lab", type: "isolated", upstream: "home" }, hosts: [{ name: "router", type: "router" }, { name: "postgres", type: "postgres" }] };
const target: Target = { id: "h_postgres", label: "postgres", ok: true, host: "postgres" };

describe("Only from", () => {
  it("adds from: only with sources", () => {
    expect(changesFor({ kind: "forward" }, target, { port: "5432", wan_port: "", proto: "tcp", name: "", from: "" }, data)).toEqual([
      { op: "append", path: ["hosts", 1, "expose"], value: { port: 5432 } }]);
    expect(changesFor({ kind: "forward" }, target,
      { port: "5432", wan_port: "", proto: "tcp", name: "", from: "home.ws 192.168.1.50, 192.168.1.64/28 home.ws" }, data)).toEqual([
      { op: "append", path: ["hosts", 1, "expose"], value: { port: 5432, from: ["home.ws", "192.168.1.50", "192.168.1.64/28"] } }]);
  });

  it("splits sources on spaces and commas", () => {
    expect(splitSources(" a, b  c,,a ")).toEqual(["a", "b", "c"]);
    expect(splitSources(undefined)).toEqual([]);
  });

  it("offers the upstream's hosts but its routers", () => {
    const overview = { networks: [{ name: "home", hosts: [
      { name: "ws", type: "workstation", ip: "192.168.1.19" }, { name: "edge", type: "router", ip: "192.168.1.90" },
      { name: "openbao", type: "openbao", ip: "192.168.1.20" }] }] } as unknown as Overview;
    expect(sourceTargets(overview, "home").map((h) => h.id)).toEqual(["home.ws", "home.openbao"]);
    expect(sourceTargets(null, "home")).toEqual([]);
  });
});

describe("a limited forward's tile", () => {
  const forward = { kind: "forward" as const, name: "postgres", proto: "tcp", port: 5432, wan_port: 5432 };
  it("names its sources", () => {
    expect(tileOf({ ...forward, from: ["home.ws", "192.168.1.50"] }).sub).toBe("forwarded from WAN :5432, from home.ws and 1 more");
    expect(tileOf({ ...forward, from: ["home.ws"] }).sub).toBe("forwarded from WAN :5432, from home.ws");
    expect(tileOf({ ...forward, from: [] }).sub).toBe("forwarded from WAN :5432");
    expect(tileOf(forward).sub).toBe("forwarded from WAN :5432");
  });
});
