// The hosts a new VM must name, asked for by the add dialog
// (docs/plans/DRAFT-DIFF-AND-COMMANDS.md, D0.4).

import { describe, expect, it } from "vitest";
import type { DiagramModel, Schemas } from "../api";
import { addedHost, changesFor, refDefaults, refFields, refKey, targetsFor, type Target } from "./drop";

const schemas = {
  host_types: [], settings: {}, next_vm_id: 100,
  required_refs: {
    spark_worker: [{ key: "cluster", types: ["spark_master"], when: "always" }],
    gitea_runner: [{ key: "gitea", types: ["gitea"], when: "several" }],
  },
} as unknown as Schemas;
const model = {
  network: "lab", type: "isolated", edges: [], nodes: [],
  groups: [{ id: "lan", lines: ["LAN"] }],
} as unknown as DiagramModel;
const net = (...hosts: [string, string][]) => ({ network: { name: "lab" }, hosts: hosts.map(([name, type]) => ({ name, type })) });
const lan: Target = { id: "lan", label: "LAN", ok: true, zone: "lan" };

describe("refFields", () => {
  it("offers the draft's hosts of the types named", () => {
    const [f] = refFields("spark_worker", schemas, net(["spark", "spark_master"], ["web", "webserver"]));
    expect(f).toMatchObject({ key: "cluster", choices: ["spark"], ask: true, missing: false });
  });
  it("asks for a several-only one only among several", () => {
    expect(refFields("gitea_runner", schemas, net(["g1", "gitea"]))[0].ask).toBe(false);
    expect(refFields("gitea_runner", schemas, net(["g1", "gitea"], ["g2", "gitea"]))[0].ask).toBe(true);
  });
  it("has none for other types, or without schemas", () => {
    expect(refFields("webserver", schemas, net())).toEqual([]);
    expect(refFields("spark_worker", null, net())).toEqual([]);
  });
  it("starts on the only choice", () => {
    const one = refFields("spark_worker", schemas, net(["spark", "spark_master"]));
    expect(refDefaults(one)).toEqual({ [refKey("cluster")]: "spark" });
    const two = refFields("spark_worker", schemas, net(["a", "spark_master"], ["b", "spark_master"]));
    expect(refDefaults(two)).toEqual({ [refKey("cluster")]: "" });
  });
});

describe("a VM that must name a host", () => {
  it("can't go anywhere when there's none to name", () => {
    const [t] = targetsFor({ kind: "vm", type: "spark_worker" }, model, net(), schemas);
    expect(t.ok).toBe(false);
    expect(t.why).toBe("Add a spark_master first: a spark_worker names one in settings.cluster");
    expect(targetsFor({ kind: "vm", type: "spark_worker" }, model, net(["spark", "spark_master"]), schemas)[0].ok).toBe(true);
  });
  it("is added with the host it names", () => {
    const form = { name: "spark-w1", vm_id: 141, ip: "10.1.0.41", size_gb: 20, storage: "local-lvm", [refKey("cluster")]: "spark" };
    expect(changesFor({ kind: "vm", type: "spark_worker" }, lan, form, net())).toEqual([{ op: "append", path: ["hosts"], value: {
      name: "spark-w1", type: "spark_worker", vm_id: 141, ip: "10.1.0.41",
      data_disk: { size_gb: 20, storage: "local-lvm" }, settings: { cluster: "spark" } } }]);
  });
  it("leaves settings out when nothing is named", () => {
    const [c] = changesFor({ kind: "vm", type: "webserver" }, lan, { name: "w", vm_id: 1, ip: "10.1.0.5", [refKey("x")]: "" }, net());
    expect((c.value as Record<string, unknown>).settings).toBeUndefined();
  });
});

describe("addedHost", () => {
  it("is the new VM's name, for its panel", () => {
    expect(addedHost({ kind: "vm", type: "webserver" }, { name: " web2 " })).toBe("web2");
    expect(addedHost({ kind: "route" }, { name: "grafana" })).toBeNull();
  });
});
