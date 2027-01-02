// sites.ts: the proxy's sites, and the router's WAN address they're reached through.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode } from "../api";
import { proxySites, routerWan } from "./sites";

const node = (n: Partial<DiagramNode> & Pick<DiagramNode, "kind">): DiagramNode =>
  ({ id: n.name ?? n.kind, group: null, shape: "box", pending: false, lines: [], ...n });

const model = (nodes: DiagramNode[]): DiagramModel =>
  ({ network: "spark-home", type: "isolated", groups: [], nodes, edges: [], pending: [] });

const m = model([
  node({ kind: "router", name: "router", interfaces: [
    { name: "ens18", role: "wan", ip: "192.168.1.32", bridge: "vmbr0" },
    { name: "ens19", role: "lan", ip: "10.4.0.1", bridge: "vmbr2" }] }),
  node({ kind: "host", name: "spark-master", services: [
    { kind: "route", name: "spark-ui", proto: "tcp", port: 8080, fqdn: "spark-ui.spark-home.home.arpa", external: true },
    { kind: "forward", name: "ssh", proto: "tcp", port: 22, wan_port: 2222 }] }),
  node({ kind: "host", name: "jupyter", services: [
    { kind: "route", name: "notebooks", proto: "tcp", port: 8000, fqdn: "notebooks.spark-home.home.arpa", external: false }] }),
  node({ kind: "upstream_host", name: "gitea", services: [
    { kind: "route", name: "git", proto: "tcp", port: 3000, fqdn: "git.home.arpa", external: true }] }),
]);

describe("proxySites", () => {
  it("lists every route on the network's hosts, by name, as URLs", () => {
    expect(proxySites(m)).toEqual([
      { name: "notebooks", url: "https://notebooks.spark-home.home.arpa/", host: "jupyter", port: 8000, external: false },
      { name: "spark-ui", url: "https://spark-ui.spark-home.home.arpa/", host: "spark-master", port: 8080, external: true },
    ]);
  });

  it("lists only one host's routes when asked", () => {
    expect(proxySites(m, "jupyter").map((s) => s.name)).toEqual(["notebooks"]);
    expect(proxySites(m, "router")).toEqual([]);
  });

  it("is empty for a model without services", () => {
    expect(proxySites(model([node({ kind: "host", name: "web" })]))).toEqual([]);
  });
});

describe("routerWan", () => {
  it("reads the router's WAN interface", () => expect(routerWan(m)).toBe("192.168.1.32"));
  it("is empty without one", () => expect(routerWan(model([]))).toBe(""));
});
