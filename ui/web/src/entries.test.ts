import { describe, expect, it } from "vitest";
import { addEntryChanges, entryLists, entryProblems, newEntry, removeEntryChanges } from "./Entries";

const path = ["hosts", 2];

describe("entryLists", () => {
  it("offers routes, forwards and access on an isolated network's host", () => {
    expect(entryLists("webserver", "isolated", {})).toEqual(["proxy", "expose", "reach"]);
  });
  it("offers only routes on a home network", () => {
    expect(entryLists("webserver", "home", {})).toEqual(["proxy"]);
  });
  it("offers none on a router or a proxy, but shows what the file has", () => {
    expect(entryLists("router", "isolated", {})).toEqual([]);
    expect(entryLists("proxy", "isolated", {})).toEqual(["expose", "reach"]);
    expect(entryLists("router", "isolated", { proxy: [{ name: "x", port: 1 }] })).toEqual(["proxy"]);
  });
});

describe("the edits", () => {
  it("adds the list with the first entry, then appends", () => {
    expect(addEntryChanges({}, path, "proxy", { name: "ui", port: 8080 }))
      .toEqual([{ op: "set", path: ["hosts", 2, "proxy"], value: [{ name: "ui", port: 8080 }] }]);
    expect(addEntryChanges({ proxy: [{ name: "a", port: 1 }] }, path, "proxy", { name: "ui", port: 8080 }))
      .toEqual([{ op: "append", path: ["hosts", 2, "proxy"], value: { name: "ui", port: 8080 } }]);
  });
  it("removes the key with the last entry, so no empty list is left", () => {
    expect(removeEntryChanges({ reach: [{ host: "a", port: 1 }] }, path, "reach", 0))
      .toEqual([{ op: "delete", path: ["hosts", 2, "reach"] }]);
    expect(removeEntryChanges({ reach: [{ host: "a", port: 1 }, { host: "b", port: 2 }] }, path, "reach", 1))
      .toEqual([{ op: "delete", path: ["hosts", 2, "reach", 1] }]);
  });
});

describe("newEntry", () => {
  it("keeps only what was given, with numbers as numbers", () => {
    expect(newEntry("proxy", { name: " spark ", port: "8080", external: false })).toEqual({ name: "spark", port: 8080 });
    expect(newEntry("proxy", { name: "spark", port: "8080", external: true })).toEqual({ name: "spark", port: 8080, external: true });
    expect(newEntry("expose", { port: "5432", proto: "tcp", wan_port: "" })).toEqual({ port: 5432 });
    expect(newEntry("expose", { port: "51820", proto: "udp", wan_port: "51821", name: "wg" }))
      .toEqual({ name: "wg", port: 51820, wan_port: 51821, proto: "udp" });
    expect(newEntry("reach", { host: "home.gitea", port: "3000" })).toEqual({ host: "home.gitea", port: 3000 });
  });
});

describe("entryProblems", () => {
  const problems = [
    "lab.web: proxy route 'ui': port must be from 1 to 65535.",
    "lab.web: expose entry 80: the router's tcp/80 is already forwarded to db.",
    "lab.web: expose entry 8080: unknown setting x.",
    "lab.web: reach entry db:5432: port must be from 1 to 65535.",
  ];
  it("finds each entry's own messages, not a longer label's", () => {
    expect(entryProblems(problems, "proxy", { name: "ui", port: 0 })).toEqual([problems[0]]);
    expect(entryProblems(problems, "expose", { port: 80 })).toEqual([problems[1]]);
    expect(entryProblems(problems, "reach", { host: "db", port: 5432 })).toEqual([problems[3]]);
  });
});
