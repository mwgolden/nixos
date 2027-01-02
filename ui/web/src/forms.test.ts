import { describe, expect, it } from "vitest";
import type { Schemas } from "./api";
import { addDiskChanges, deleteLastDiskChanges, hostDisks, namesIn, newTool, pgSuggestions, reachAsked, runLine, swapChanges,
         toolKind, toolMisfit, toolSummary } from "./forms";

// The real schema, so the form is tested against the kinds the deploy knows (tests/test_schema.py ties them).
const workstation = Object.values(import.meta.glob("../../../networks/schema/workstation.json",
                                                    { eager: true, import: "default" }))[0];

const entry = (packages: string[], sql: Record<string, string[]>) => ({ packages, contrib: ["pg_stat_statements", "plpgsql"], sql });
const schemas = {
  host_types: ["postgres"], settings: {}, next_vm_id: 100, default_template: "nixos-2605",
  templates: [{ name: "nixos-2605", release: "26.05" }, { name: "nixos-2611", release: "26.11" }],
  postgres_extensions: {
    "26.05": { "17": entry(["pgvector", "postgis"], { pgvector: ["vector"], postgis: ["postgis", "postgis_topology"] }),
               "18": entry(["pgvector"], { pgvector: ["vector"] }) },
    "26.11": { "17": entry(["pgvector", "pg_new"], { pgvector: ["vector"] }) },
  },
} as unknown as Schemas;
const props = { version: { type: "integer", default: 17 } };

describe("postgres extension suggestions", () => {
  it("offers the release's packages and the listed packages' SQL names", () => {
    const found = pgSuggestions(schemas, { extensions: ["pgvector"] }, props);
    expect(found["postgres-packages"]).toEqual(["pgvector", "postgis"]);
    expect(found["postgres-sql"]).toEqual(["pg_stat_statements", "vector"]);
  });
  it("follows the host's template and major version", () => {
    expect(pgSuggestions(schemas, {}, props, "nixos-2611")["postgres-packages"]).toEqual(["pgvector", "pg_new"]);
    expect(pgSuggestions(schemas, { version: 18 }, props)["postgres-packages"]).toEqual(["pgvector"]);
  });
  it("falls back to the newest release, and offers nothing for an unknown version", () => {
    expect(pgSuggestions(schemas, {}, props, "nixos-3505")["postgres-packages"]).toEqual(["pgvector", "pg_new"]);
    expect(pgSuggestions(schemas, { version: 15 }, props)).toEqual({});
    expect(pgSuggestions({ ...schemas, postgres_extensions: undefined }, {}, props)).toEqual({});
  });
});

describe("data disk edits (docs/plans/completed/DATA-DISK.md)", () => {
  const path = ["hosts", 2];
  const one = { size_gb: 20, storage: "local-lvm" };
  const two = { size_gb: 50, storage: "bulk", mount: "/archive" };

  it("reads both forms", () => {
    expect(hostDisks({})).toEqual([]);
    expect(hostDisks({ data_disk: one })).toEqual([one]);
    expect(hostDisks({ data_disks: [one, two] })).toEqual([one, two]);
  });

  it("adds the first disk as data_disk, and goes to data_disks for the second", () => {
    expect(addDiskChanges({}, path)).toEqual([{ op: "set", path: [...path, "data_disk"], value: { storage: "local-lvm" } }]);
    expect(addDiskChanges({ data_disk: one }, path)).toEqual([
      { op: "delete", path: [...path, "data_disk"] },
      { op: "set", path: [...path, "data_disks"], value: [one, { storage: "local-lvm" }] }]);
    expect(addDiskChanges({ data_disks: [one, two] }, path)).toEqual([
      { op: "append", path: [...path, "data_disks"], value: { storage: "local-lvm" } }]);
  });

  it("deletes only the last entry, and goes back to data_disk at one", () => {
    expect(deleteLastDiskChanges({ data_disk: one }, path)).toEqual([{ op: "delete", path: [...path, "data_disk"] }]);
    expect(deleteLastDiskChanges({ data_disks: [one, two] }, path)).toEqual([
      { op: "delete", path: [...path, "data_disks"] }, { op: "set", path: [...path, "data_disk"], value: one }]);
    expect(deleteLastDiskChanges({ data_disks: [one, two, two] }, path)).toEqual([
      { op: "delete", path: [...path, "data_disks", 2] }]);
  });
});

describe("swap", () => {
  const path = ["hosts", 3];
  it("starts swap: with the first value set", () => {
    expect(swapChanges({}, path, "size_mb", 2048)).toEqual([{ op: "set", path: [...path, "swap"], value: { size_mb: 2048 } }]);
    expect(swapChanges({}, path, "size_mb", undefined)).toEqual([]);
  });
  it("sets and clears its keys", () => {
    const host = { swap: { size_mb: 2048 } };
    expect(swapChanges(host, path, "kind", "zram")).toEqual([{ op: "set", path: [...path, "swap", "kind"], value: "zram" }]);
    expect(swapChanges(host, path, "swappiness", undefined)).toEqual([{ op: "delete", path: [...path, "swap", "swappiness"] }]);
  });
  it("takes swap: out when the size is cleared", () => {
    expect(swapChanges({ swap: { size_mb: 2048, kind: "zram" } }, path, "size_mb", undefined))
      .toEqual([{ op: "delete", path: [...path, "swap"] }]);
  });
});

describe("the tools form (x-kinds)", () => {
  const kinds = (workstation as any).properties.tools.items["x-kinds"];

  it("knows each entry's kind, and which it can't edit", () => {
    expect(toolKind({ uv: "ruff" }, kinds)).toBe("uv");
    expect(toolKind({ uv: "ruff", npm: "x" }, kinds)).toBeNull();
    expect(toolKind("ruff", kinds)).toBeNull();
    expect(toolMisfit({ github: "o/r", bin: ["rg"] }, kinds)).toBeNull();
    expect(toolMisfit({ uv: "ruff", npm: "x" }, kinds)).toMatch(/exactly one of npm, uv, curl, github, gitea/);
    expect(toolMisfit({ github: "o/r", creates: "~/x" }, kinds)).toBe("A github tool doesn't take creates.");
  });

  it("heads each card with what it installs", () => {
    expect(toolSummary({ github: "BurntSushi/ripgrep", version: "14.1.1", bin: ["rg"] }, kinds))
      .toBe("GitHub · BurntSushi/ripgrep @14.1.1 → rg");
    expect(toolSummary({ gitea: "me/s", server: "home.gitea", source: true, ref: "main", bin: ["bin/s"] }, kinds))
      .toBe("Gitea source · me/s on home.gitea @main → s");
    expect(toolSummary({ uv: "mypkg", repo: "me/mypkg", server: "gitea", ref: "v1" }, kinds))
      .toBe("uv · mypkg from gitea:me/mypkg @v1");
  });

  it("shows run as one command line, quoting what needs it", () => {
    expect(runLine(["make", "build"])).toBe("make build");
    expect(runLine(["./build.sh", "--prefix", "a b", "it's", ""])).toBe("./build.sh --prefix 'a b' 'it'\\''s' ''");
  });

  it("adds a tool by kind, a checkout with source: true", () => {
    expect(newTool("npm", "typescript")).toEqual({ npm: "typescript" });
    expect(newTool("github-source", "o/r")).toEqual({ github: "o/r", source: true });
    expect(newTool("gitea", "me/t")).toEqual({ gitea: "me/t" });
  });

  it("reads the reach: entry the checks ask for", () => {
    expect(reachAsked("host ws (network lab): settings.tools[0].server is home.gitea, on the upstream network, whose "
      + "connections the router drops without a reach: entry, so the workstation's deploy will stop. "
      + "Add {host: home.gitea, port: 3000} to its reach:.")).toEqual({ host: "home.gitea", port: 3000 });
    expect(reachAsked("settings.tools[0].ref must be a tag")).toBeNull();
    expect(reachAsked(null)).toBeNull();
  });
});

describe("the shapes the form now draws", () => {
  it("draws lists of numbers and of choices, free-form mappings and true-or-settings", async () => {
    const { supported } = await import("./forms");
    expect(supported({ type: "array", items: { type: "integer" } } as never)).toBe(true);
    expect(supported({ type: "array", items: { enum: ["mqtt", "stomp"] } } as never)).toBe(true);
    expect(supported({ type: "object" } as never)).toBe(true);
    expect(supported({ type: ["boolean", "object"], properties: { cert_ttl: { type: "string" } } } as never)).toBe(true);
    expect(supported({ type: ["boolean", "object"] } as never)).toBe(false);
    expect(supported({ type: "object", additionalProperties: false } as never)).toBe(false);
  });
  it("draws every setting of every type's schema", async () => {
    const { supported } = await import("./forms");
    const all = import.meta.glob("../../../networks/schema/*.json", { eager: true, import: "default" }) as Record<string, { properties?: Record<string, never> }>;
    const missing = Object.entries(all).flatMap(([file, schema]) =>
      Object.entries(schema.properties ?? {}).filter(([, p]) => !supported(p)).map(([k]) => `${file}: ${k}`));
    expect(missing).toEqual([]);
  });
  it("keeps a value's type when its text is edited", async () => {
    const { keptType } = await import("./forms");
    expect(keptType(86400000, "3600000")).toBe(3600000);
    expect(keptType(86400000, "1d")).toBe("1d");
    expect(keptType(true, "false")).toBe(false);
    expect(keptType("compact", "delete")).toBe("delete");
  });
  it("ticks choices in the schema's order, keeping unknown values", async () => {
    const { choiceList } = await import("./forms");
    const opts = ["mqtt", "stomp", "stream"];
    expect(choiceList(opts, ["stream"], "mqtt", true)).toEqual(["mqtt", "stream"]);
    expect(choiceList(opts, ["mqtt", "stream", "odd"], "stream", false)).toEqual(["mqtt", "odd"]);
  });
});

describe("dhcpChanges", () => {
  it("makes the block with its first key, and edits keys in it", async () => {
    const { dhcpChanges } = await import("./forms");
    expect(dhcpChanges(undefined, "start", "192.168.1.100", false))
      .toEqual([{ op: "set", path: ["network", "dhcp"], value: { start: "192.168.1.100" } }]);
    expect(dhcpChanges({ start: "a", end: "b" }, "end", "c", true)).toEqual([{ op: "set", path: ["network", "dhcp", "end"], value: "c" }]);
  });
  it("takes a home network's block out with its last key, never an isolated one's", async () => {
    const { dhcpChanges } = await import("./forms");
    expect(dhcpChanges({ start: "a" }, "start", undefined, false)).toEqual([{ op: "delete", path: ["network", "dhcp"] }]);
    expect(dhcpChanges({ start: "a" }, "start", undefined, true)).toEqual([{ op: "delete", path: ["network", "dhcp", "start"] }]);
    expect(dhcpChanges({ start: "a", end: "b" }, "start", undefined, false)).toEqual([{ op: "delete", path: ["network", "dhcp", "start"] }]);
    expect(dhcpChanges(undefined, "start", undefined, false)).toEqual([]);
  });
});

describe("namesIn", () => {
  it("gives the names in a list setting, for x-suggest-from", () => {
    expect(namesIn(["alice", "", 3, "bob"])).toEqual(["alice", "bob"]);
    expect(namesIn(undefined)).toEqual([]);
    expect(namesIn("alice")).toEqual([]);
  });
});
