import { describe, expect, it } from "vitest";
import { describeChange, describeCommand, withHostSelectors } from "./commands";

const data = { hosts: [{ name: "router" }, { name: "postgres" }, { type: "x" }] };

describe("withHostSelectors", () => {
  it("names the host an index points at", () => {
    expect(withHostSelectors([{ op: "set", path: ["hosts", 1, "settings", "port"], value: 1 }], data))
      .toEqual([{ op: "set", path: ["hosts", { name: "postgres" }, "settings", "port"], value: 1 }]);
    expect(withHostSelectors([{ op: "delete", path: ["hosts", -1 + 2] }], data)[0].path).toEqual(["hosts", { name: "postgres" }]);
  });
  it("leaves other paths, nameless hosts and shared names alone", () => {
    const other = [{ op: "set" as const, path: ["network", "cidr"], value: "x" }, { op: "append" as const, path: ["hosts"], value: {} }];
    expect(withHostSelectors(other, data)).toEqual(other);
    expect(withHostSelectors([{ op: "set", path: ["hosts", 2, "name"], value: "a" }], data)[0].path).toEqual(["hosts", 2, "name"]);
    const twice = { hosts: [{ name: "a" }, { name: "a" }] };
    expect(withHostSelectors([{ op: "set", path: ["hosts", 0, "ip"], value: "x" }], twice)[0].path).toEqual(["hosts", 0, "ip"]);
  });
});

describe("describeCommand", () => {
  it("says what a form's or the palette's change does", () => {
    expect(describeChange({ op: "append", path: ["hosts"], value: { name: "spark-w1" } })).toBe("Add spark-w1");
    expect(describeChange({ op: "delete", path: ["hosts", { name: "a" }] })).toBe("Remove a");
    expect(describeChange({ op: "delete", path: ["hosts", 1] }, data)).toBe("Remove postgres");
    expect(describeChange({ op: "set", path: ["hosts", { name: "postgres" }, "settings", "port"], value: 5433 }))
      .toBe("postgres: settings.port → 5433");
    expect(describeChange({ op: "append", path: ["hosts", { name: "a" }, "proxy"], value: { name: "g" } })).toBe("a: add to proxy");
    expect(describeChange({ op: "set", path: ["network", "dmz"], value: { cidr: "x" } })).toBe("network.dmz");
    expect(describeChange({ op: "yaml", path: ["hosts", { name: "a" }], value: "" })).toBe("a: edit its YAML");
  });
  it("counts the rest of a step's changes", () => {
    expect(describeCommand({ kind: "changes", changes: [
      { op: "append", path: ["hosts"], value: { name: "w" } },
      { op: "set", path: ["network", "x"], value: 1 }] })).toBe("Add w and 1 more");
  });
  it("names the other kinds", () => {
    expect(describeCommand({ kind: "text", from: "a", to: "b" })).toBe("Edit the YAML");
    expect(describeCommand({ kind: "app", host: "gitea", changes: [{ op: "set", path: ["ui", "THEME"], value: 1 }] }))
      .toBe("gitea: application settings ui.THEME");
    expect(describeCommand({ kind: "app_text", host: "gitea", text: null })).toBe("gitea: delete application settings");
    expect(describeCommand({ kind: "move_app", from: "a", to: "b" })).toBe("Move a's application settings to b");
  });
});
