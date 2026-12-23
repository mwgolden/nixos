import { describe, expect, it } from "vitest";
import type { TemplateCard, TemplateHost, TemplatesStatus } from "./api";
import {
  ago, attention, canMove, daysText, defaultSplit, filterHosts, hostFilters, hostNextStep, hostState, moveTarget,
  newerTemplate, releaseKey, retireBlockers, selectionActions, templateNextStep,
} from "./templates";

function card(name: string, release: string, eolDays: number | null, extra: Partial<TemplateCard> = {}): TemplateCard {
  return {
    name, release, default: false, eol: null, vm_id: 0, vm_name: name, nixpkgs: {}, vm: null,
    state: { state: "checked", usable: true, in_use: true, message: "", record: { built: "", checked: "", rev: "", iso: "", run: "" } },
    hosts_on: [], hosts_asking: [], build: {}, drift: [], isos: [], pin_draft: null,
    freshness: { pin_date: null, pin_age_days: null, ahead_by: null, days_behind: null, compare_url: null, checked: null,
                 error: null, eol: null, eol_days: eolDays, hosts_behind: [], attention: false, reasons: [] },
    ...extra,
  };
}

function host(id: string, extra: Partial<TemplateHost>): TemplateHost {
  const [network, name] = id.split(".");
  return { id, network, name, vm_id: 1, template: "nixos-2605", source: "default", release: "26.05", deployed: true,
           runs: null, skip_release_check: false, ...extra };
}

// The design's sample: nixos-2605 the default, 8 days of support left; ten
// deployed hosts not adopted, seven undeployed, all taking the default; four
// home hosts naming nixos-2611 and running it.
function sample(): TemplatesStatus {
  const agents = ["router", "web-proxy", "gitea", "dev-workstation", "garage", "openbao", "postgres", "monitoring",
                  "tpp-collector", "gitea-runner"].map((n) => host(`agent-developer.${n}`, {}));
  const undeployed = ["lab.proxy", "lab.router", "lab.webserver-lab", "workstation-lab.gitea",
                      "workstation-lab.reverse-proxy", "workstation-lab.router", "workstation-lab.ws"]
    .map((id) => host(id, { deployed: false, vm_id: null }));
  const home = ["gitea", "ws", "nats", "openbao"].map((n) => host(`home.${n}`, {
    template: "nixos-2611", source: "host", release: "26.11", runs: "nixos-2611" }));
  return {
    proxmox: { available: true, error: null },
    default: "nixos-2605",
    templates: [
      card("nixos-2605", "26.05", 8, { default: true }),
      card("nixos-2611", "26.11", 189, { hosts_on: home.map((h, i) => ({ vmid: 100 + i, name: h.name, network: "home", asks: "nixos-2611" })) }),
    ],
    hosts: [...agents, ...undeployed, ...home],
    default_hosts: { total: 17, deployed: 10, undeployed: 7, unknown: 0 },
    not_adopted: [], undeclared: [], isos: [], iso_error: null, space: [], prerequisites: { ok: true, items: [] },
    busy: null, iso_busy: null,
  };
}

/** The sample once agent-developer is adopted on nixos-2605. */
function adopted(): TemplatesStatus {
  const d = sample();
  d.hosts = d.hosts.map((h) => (h.network === "agent-developer" ? { ...h, runs: "nixos-2605" } : h));
  return d;
}

describe("host state", () => {
  it("reads adopted, not adopted, not deployed and unknown", () => {
    expect(hostState(host("a.b", { runs: "nixos-2605" }))).toBe("adopted");
    expect(hostState(host("a.b", {}))).toBe("not-adopted");
    expect(hostState(host("a.b", { deployed: false }))).toBe("not-deployed");
    expect(hostState(host("a.b", { deployed: null }))).toBe("unknown");
  });
});

describe("releases", () => {
  it("orders YY.05 before YY.11", () => {
    expect(releaseKey("26.05")).toBe(52);
    expect(releaseKey("26.11")).toBe(53);
    expect(releaseKey("26.04")).toBeNull();
  });
  it("finds the newest later template", () => {
    const d = sample();
    expect(newerTemplate(d, "nixos-2605")?.name).toBe("nixos-2611");
    expect(newerTemplate(d, "nixos-2611")).toBeNull();
  });
});

describe("can move", () => {
  const d = adopted();
  it("refuses hosts with no VM, not adopted or unknown", () => {
    expect(canMove(host("x.y", { deployed: false }), "nixos-2611", d)).toMatchObject({ ok: false, reason: expect.stringContaining("No VM yet") });
    expect(canMove(host("x.y", {}), "nixos-2611", d)).toMatchObject({ ok: false, reason: expect.stringContaining("Not adopted") });
    expect(canMove(host("x.y", { deployed: null }), "nixos-2611", d).ok).toBe(false);
  });
  it("allows an adopted host one release forward", () => {
    expect(canMove(host("x.y", { runs: "nixos-2605" }), "nixos-2611", d)).toEqual({ ok: true });
  });
  it("refuses a host already there, and going back", () => {
    expect(canMove(host("x.y", { runs: "nixos-2611" }), "nixos-2611", d)).toMatchObject({ reason: "Already on nixos-2611." });
    expect(canMove(host("x.y", { runs: "nixos-2611" }), "nixos-2605", d)).toMatchObject({ reason: expect.stringContaining("only go forward") });
  });
  it("refuses skipping a release unless the host allows it", () => {
    const far = { ...d, templates: [...d.templates, card("nixos-2711", "27.11", 500)] };
    expect(canMove(host("x.y", { runs: "nixos-2605" }), "nixos-2711", far)).toMatchObject({ reason: expect.stringContaining("skips a release") });
    expect(canMove(host("x.y", { runs: "nixos-2605", skip_release_check: true }), "nixos-2711", far)).toEqual({ ok: true });
  });
  it("moves a host to what its file asks for, else to a newer template", () => {
    expect(moveTarget(host("x.y", { runs: "nixos-2605", template: "nixos-2611" }), d)).toBe("nixos-2611");
    expect(moveTarget(host("x.y", { runs: "nixos-2605" }), d)).toBe("nixos-2611");
    expect(moveTarget(host("x.y", { runs: "nixos-2611", template: "nixos-2611" }), d)).toBeNull();
    expect(moveTarget(host("x.y", {}), d)).toBeNull();
  });
});

describe("next steps", () => {
  it("follows the design's table for hosts", () => {
    const d = sample();
    const by = (id: string) => hostNextStep(d.hosts.find((h) => h.id === id)!, d);
    expect(by("agent-developer.router")).toBe("Adopt on its current release");
    expect(by("lab.proxy")).toBe("Change the default, then deploy");
    expect(by("home.gitea")).toBe("Nothing to do");
    const a = adopted();
    expect(hostNextStep(a.hosts[0], a)).toBe("Move to nixos-2611");
  });
  it("gives one step per template", () => {
    const d = sample();
    expect(templateNextStep(d.templates[1], d)).toBe("make-default");
    expect(templateNextStep(d.templates[0], d)).toBe("adopt");
    const a = adopted();
    expect(templateNextStep(a.templates[0], a)).toBe("move");
    const unbuilt = card("nixos-2705", "27.05", 400, { state: { ...d.templates[0].state!, state: "declared" } });
    expect(templateNextStep(unbuilt, d)).toBe("build");
  });
});

describe("the default's split", () => {
  it("counts hosts taking the default, deployed and not, adding up", () => {
    const s = defaultSplit(sample());
    expect([s.total, s.deployed.length, s.undeployed.length, s.unknown.length]).toEqual([17, 10, 7, 0]);
    expect(s.own.length).toBe(4);
  });
  it("never counts an unknown host as either", () => {
    const d = sample();
    d.hosts = d.hosts.map((h) => ({ ...h, deployed: null }));
    const s = defaultSplit(d);
    expect([s.deployed.length, s.undeployed.length, s.unknown.length]).toEqual([0, 0, 17]);
  });
});

describe("attention", () => {
  it("gives the default near its end three steps, waiting on adoption", () => {
    const [a, ...rest] = attention(sample());
    expect(rest).toEqual([]);
    expect([a.template.name, a.days, a.isDefault, a.newer?.name]).toEqual(["nixos-2605", 8, true, "nixos-2611"]);
    expect(a.steps.map((s) => s.kind)).toEqual(["make-default", "adopt", "move"]);
    const move = a.steps[2] as Extract<typeof a.steps[number], { kind: "move" }>;
    expect([move.movable.length, move.waitingFor]).toEqual([0, 2]);
  });
  it("leaves out adopting when every host is adopted, and counts those that can move", () => {
    const [a] = attention(adopted());
    expect(a.steps.map((s) => s.kind)).toEqual(["make-default", "move"]);
    const move = a.steps[1] as Extract<typeof a.steps[number], { kind: "move" }>;
    expect([move.movable.length, move.waitingFor]).toEqual([10, null]);
  });
  it("has no make-default step once another template is the default", () => {
    const d = adopted();
    d.default = "nixos-2611";
    d.hosts = d.hosts.map((h) => (h.network === "agent-developer" ? { ...h, source: "host" as const } : h));
    const [a] = attention(d);
    expect(a.isDefault).toBe(false);
    expect(a.steps.map((s) => s.kind)).toEqual(["move"]);
  });
  it("asks for a newer template when there is none", () => {
    const d = sample();
    d.templates = [d.templates[0]];
    expect(attention(d)[0].steps).toEqual([{ kind: "new-template" }]);
  });
  it("is empty when nothing is near its end, or nothing is on it", () => {
    const d = sample();
    d.templates[0] = card("nixos-2605", "26.05", 120);
    expect(attention(d)).toEqual([]);
    const e = sample();
    e.hosts = e.hosts.filter((h) => h.template !== "nixos-2605");
    expect(attention(e)).toEqual([]);
  });
});

describe("hosts tab", () => {
  it("offers the design's filters with counts", () => {
    expect(hostFilters(sample()).map((f) => `${f.label} ${f.count}`)).toEqual([
      "Taking the default 17", "Not adopted 10", "Not deployed 7", "On nixos-2605 17", "On nixos-2611 4", "All 21"]);
  });
  it("filters by template from what a VM runs, else what its file asks for", () => {
    const d = adopted();
    expect(filterHosts(d.hosts, "on:nixos-2611").map((h) => h.network)).toEqual(["home", "home", "home", "home"]);
  });
  it("offers Move only for hosts that can move", () => {
    const d = sample();
    const home = d.hosts.filter((h) => h.network === "home");
    expect(selectionActions(home, d).move).toEqual([]);  // already on nixos-2611
    const s = selectionActions(d.hosts, d);
    expect([s.move.length, s.adopt.length, s.undeployed.length]).toEqual([0, 10, 7]);
    expect(selectionActions(adopted().hosts, adopted()).move.length).toBe(10);
  });
  it("lists undeployed hosts that name a template as blocking its retirement", () => {
    const d = sample();
    d.hosts.push(host("lab.trial", { template: "nixos-2611", source: "host", deployed: false }));
    expect(retireBlockers(d, "nixos-2611").undeployed.map((h) => h.id)).toEqual(["lab.trial"]);
    expect(retireBlockers(d, "nixos-2605").undeployed).toEqual([]);  // the default's takers don't count
  });
});

describe("ages", () => {
  const now = Date.UTC(2026, 11, 23, 12);
  it("is in hours for the first day, then days", () => {
    expect(ago(now - 21 * 3_600_000, now)).toBe("21 hours ago");
    expect(ago(now - 1 * 3_600_000, now)).toBe("1 hour ago");
    expect(ago(now - 30 * 60_000, now)).toBe("less than an hour ago");
    expect(ago(now - 50 * 3_600_000, now)).toBe("2 days ago");
    expect(daysText(8)).toBe("8 days");
    expect(daysText(-1)).toBe("ended 1 day ago");
  });
});
