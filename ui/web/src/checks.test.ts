// checks.ts: sorting, grouping and wording the checks' items.

import { describe, expect, it } from "vitest";
import type { CheckItem, ChecksView } from "./api";
import { allItems, attention, bySubject, countText, hostItems, networkItems, seenAgo, subjectLabel } from "./checks";

const item = (id: string, severity: CheckItem["severity"], subject: string, since = 100): CheckItem =>
  ({ id, check: "proxmox", severity, subject, text: id, since });

const view = (items: CheckItem[]): ChecksView => ({
  scheduler: true, now: 1000,
  checks: [{ name: "proxmox", title: "Proxmox state", description: "", enabled_here: true, enabled: true, interval: 60,
             ran_at: 990, ok_at: 990, took: 0.1, error: null, running: false, items, dismissed: [] }],
});

describe("items", () => {
  const items = [item("a", "warn", "lab.db", 50), item("b", "bad", "lab.web", 90), item("c", "info", "lab"),
                 item("d", "warn", "lab.db", 10), item("e", "bad", "proxmox", 80)];

  it("puts the worst first, then the longest seen", () => {
    expect(allItems(view(items)).map((i) => i.id)).toEqual(["e", "b", "d", "a", "c"]);
  });

  it("counts bad and warn, not info", () => {
    expect(attention(view(items)).map((i) => i.id)).toEqual(["e", "b", "d", "a"]);
    expect(countText(attention(view(items)))).toBe("2 problems, 2 warnings");
    expect(countText([item("x", "warn", "lab")])).toBe("1 warning");
    expect(countText([])).toBe("");
    expect(attention(null)).toEqual([]);
  });

  it("groups by subject, the worst group first", () => {
    const groups = bySubject(allItems(view(items)));
    expect(groups.map((g) => [g.label, g.worst, g.items.length])).toEqual([
      ["lab.web", "bad", 1], ["Proxmox", "bad", 1], ["lab.db", "warn", 2], ["lab", "info", 1]]);
  });

  it("picks a network's and a host's", () => {
    expect(networkItems(items, "lab").map((i) => i.id)).toEqual(["a", "b", "c", "d"]);
    expect(networkItems(items, "la")).toEqual([]);
    expect(hostItems(items, "lab.db").map((i) => i.id)).toEqual(["a", "d"]);
  });
});

describe("words", () => {
  it("names subjects", () => {
    expect(subjectLabel("ui")).toBe("This UI");
    expect(subjectLabel("openbao:home.openbao")).toBe("OpenBao home.openbao");
    expect(subjectLabel("lab.db")).toBe("lab.db");
  });

  it("says how long ago", () => {
    expect(seenAgo(990, 1000)).toBe("just now");
    expect(seenAgo(1000 - 120, 1000)).toBe("2 minutes ago");
    expect(seenAgo(1000 - 3600, 1000)).toBe("1 hour ago");
    expect(seenAgo(0, 3 * 86400)).toBe("3 days ago");
    expect(seenAgo(2000, 1000)).toBe("just now");
  });
});
