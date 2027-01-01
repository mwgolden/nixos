import { describe, expect, it } from "vitest";
import type { RebaseConflict } from "./api";
import { canKeepMine, conflictTitle } from "./Rebase";

const c = (over: Partial<RebaseConflict>): RebaseConflict =>
  ({ step: 0, kind: "changes", path: [], reason: "changed", mine: 1, theirs: 2, message: "", ...over });

describe("rebase conflicts", () => {
  it("say what they're about", () => {
    expect(conflictTitle(c({ path: ["hosts", { name: "postgres" }, "settings", "port"] }))).toBe("postgres: settings.port");
    expect(conflictTitle(c({ path: ["hosts", { name: "web" }] }))).toBe("web");
    expect(conflictTitle(c({ path: ["network", "cidr"] }))).toBe("network.cidr");
    expect(conflictTitle(c({ kind: "app", host: "gitea", path: ["ui", "THEME"] }))).toBe("gitea's application settings: ui.THEME");
    expect(conflictTitle(c({ kind: "text", reason: "text" }))).toBe("YAML typed in the editor");
    expect(conflictTitle(c({ kind: "app_text", host: "gitea", reason: "text" }))).toBe("gitea's application settings");
  });
  it("offer Keep mine only for a change that can still be made", () => {
    const change = { op: "set" as const, path: ["a"], value: 1 };
    expect(canKeepMine(c({ change }))).toBe(true);
    expect(canKeepMine(c({ change, reason: "gone" }))).toBe(false);
    expect(canKeepMine(c({ kind: "text", reason: "text" }))).toBe(false);
  });
});
