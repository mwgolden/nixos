import { describe, expect, it } from "vitest";
import type { StructureEntry } from "./api";
import { entryHost, entryText, groupEntries, hostEntries, pathText } from "./structure";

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
