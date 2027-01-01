import { describe, expect, it } from "vitest";
import type { StructureEntry } from "./api";
import { changesTitle, entryHost, entryText, groupEntries, hostEntries, inverseOf, pathText } from "./structure";

const e = (path: StructureEntry["path"], label: string, kind: StructureEntry["kind"] = "change"): StructureEntry =>
  ({ path, kind, old: null, new: null, label });

const port = e(["hosts", { name: "postgres" }, "settings", "port"], "postgres: settings.port 5432 → 5433");
const added = e(["hosts", { name: "web" }], "add host web", "add");
const dhcp = e(["network", "dhcp", "end"], "network.dhcp.end a → b");
const app = e(["app_settings", "gitea", "ui"], "gitea: application settings + ui {…}", "add");

describe("the structure's entries", () => {
  it("name their host", () => {
    expect([port, added, dhcp, app].map(entryHost)).toEqual(["postgres", "web", null, "gitea"]);
  });
  it("say what changed under their host", () => {
    expect(entryText(port)).toBe("settings.port 5432 → 5433");
    expect(entryText(added)).toBe("added");
    expect(entryText(e(["hosts", { name: "a" }], "remove host a", "remove"))).toBe("removed");
    expect(entryText(dhcp)).toBe("network.dhcp.end a → b");
    expect(entryText(app)).toBe("application settings + ui {…}");
  });
  it("group the network's first, then each host's", () => {
    const more = e(["hosts", { name: "postgres" }, "vm_id"], "postgres: vm_id 1 → 2");
    expect(groupEntries([port, added, dhcp, more]).map((g) => [g.host, g.entries.length]))
      .toEqual([[null, 1], ["postgres", 2], ["web", 1]]);
    expect(hostEntries([port, added, more], "postgres")).toEqual([port, more]);
  });
  it("write paths as the server does", () => {
    expect(pathText(["hosts", { name: "a" }, "proxy", { name: "grafana" }, "port"])).toBe("hosts[a].proxy[grafana].port");
    expect(pathText(["expose", { port: 80, proto: "tcp" }])).toBe("expose[80, tcp]");
    expect(pathText(["reserved", 2])).toBe("reserved[2]");
  });
});

describe("inverseOf", () => {
  const at = ["hosts", { name: "postgres" }, "settings", "port"];
  it("sets a changed value back", () => {
    expect(inverseOf({ ...port, old: 5432, new: 5433 })).toEqual({ app: null, changes: [{ op: "set", path: at, value: 5432 }] });
  });
  it("deletes what was added", () => {
    expect(inverseOf(added)).toEqual({ app: null, changes: [{ op: "delete", path: ["hosts", { name: "web" }] }] });
  });
  it("sets a removed key again", () => {
    const removed: StructureEntry = { path: at, kind: "remove", old: 5432, new: null, label: "" };
    expect(inverseOf(removed)).toEqual({ app: null, changes: [{ op: "set", path: at, value: 5432 }] });
  });
  it("puts a removed list item back at the end", () => {
    const route = { name: "grafana", port: 3000 };
    const removed: StructureEntry = { path: ["hosts", { name: "a" }, "proxy", { name: "grafana" }], kind: "remove", old: route, new: null, label: "" };
    expect(inverseOf(removed)).toEqual({ app: null, changes: [{ op: "append", path: ["hosts", { name: "a" }, "proxy"], value: route }],
                                         note: "It goes back at the end of its list." });
  });
  it("undoes an application settings entry in its file", () => {
    expect(inverseOf(app)).toEqual({ app: "gitea", changes: [{ op: "delete", path: ["ui"] }] });
  });
  it("can't undo a move alone", () => {
    expect(inverseOf({ path: ["hosts", { name: "a" }], kind: "move", old: 0, new: 1, label: "" })).toBeNull();
  });
});

describe("changesTitle", () => {
  it("counts them and names the first few", () => {
    expect(changesTitle([port])).toBe("1 unsaved change: settings.port 5432 → 5433");
    const many = [1, 2, 3, 4, 5].map((i) => e(["hosts", { name: "a" }, `k${i}`], `a: k${i}`));
    expect(changesTitle(many)).toBe("5 unsaved changes: k1; k2; k3; and 2 more");
  });
});
