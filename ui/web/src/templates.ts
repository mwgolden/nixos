// The Templates page's rules (docs/plans/completed/TEMPLATES-PAGE.md, 3), pure so the
// page, its counts and its step pages agree, and so they can be tested:
// where a host's template comes from, its state, whether it can move and
// why not, the next step for a host and for a template, what needs
// attention, the Hosts tab's filters and ages as the page writes them.

import type { TemplateCard, TemplateHost, TemplatesStatus } from "./api";

/** A template within this many days of its expected end of support needs attention (as the cards had it). */
export const NEAR_END_DAYS = 60;

export type HostState = "adopted" | "not-adopted" | "not-deployed" | "unknown";

/** Adopted: a VM with a tpl- tag. Not adopted: a VM without one. Not deployed: no VM. Unknown: Proxmox wasn't read. */
export function hostState(h: TemplateHost): HostState {
  if (h.deployed === null) return "unknown";
  if (!h.deployed) return "not-deployed";
  return h.runs ? "adopted" : "not-adopted";
}

export const STATE_TEXT: Record<HostState, string> = {
  adopted: "Adopted",
  "not-adopted": "Not adopted",
  "not-deployed": "Not deployed",
  unknown: "Unknown",
};

export const SOURCE_TEXT: Record<TemplateHost["source"], string> = {
  default: "from the default",
  host: "named on the host",
  network: "named on the network",
};

/** A release's place in order, as nixos_templates.release_key: "26.05" -> 52, "26.11" -> 53. Null if it isn't one. */
export function releaseKey(release: string | null | undefined): number | null {
  const m = /^(\d{2})\.(05|11)$/.exec(String(release ?? ""));
  return m ? Number(m[1]) * 2 + (m[2] === "05" ? 0 : 1) : null;
}

function byName(data: TemplatesStatus, name: string | null) {
  return name ? data.templates.find((t) => t.name === name) : undefined;
}

/** The newest declared template on a later release than name's, or null. */
export function newerTemplate(data: TemplatesStatus, name: string | null): TemplateCard | null {
  const from = releaseKey(byName(data, name)?.release);
  if (from === null) return null;
  const later = data.templates.filter((t) => (releaseKey(t.release) ?? -1) > from);
  later.sort((a, b) => (releaseKey(b.release) ?? 0) - (releaseKey(a.release) ?? 0));
  return later[0] ?? null;
}

/** Days left of a template's support, or null when not known. */
export function supportDays(t: TemplateCard | undefined | null): number | null {
  return t?.freshness?.eol_days ?? null;
}

export function nearEnd(t: TemplateCard | undefined | null): boolean {
  const d = supportDays(t);
  return d !== null && d <= NEAR_END_DAYS;
}

/** Whether a host can move to target now, and why not, in the words the page uses (3, "Can move"). */
export function canMove(h: TemplateHost, target: string, data: TemplatesStatus): { ok: true } | { ok: false; reason: string } {
  const state = hostState(h);
  if (state === "unknown") return { ok: false, reason: "Unknown: Proxmox can't be read, so whether it's deployed isn't known." };
  if (state === "not-deployed") return { ok: false, reason: `No VM yet: its first deploy clones ${h.template ?? "its template"}.` };
  if (state === "not-adopted") return { ok: false, reason: "Not adopted: deploy it on the release it runs now first." };
  if (h.runs === target) return { ok: false, reason: `Already on ${target}.` };
  const to = byName(data, target);
  if (!to) return { ok: false, reason: `${target} isn't declared in site/templates.yaml.` };
  const runsRelease = byName(data, h.runs)?.release ?? null;
  const have = releaseKey(runsRelease), want = releaseKey(to.release);
  if (have === null || want === null) {
    return { ok: false, reason: `What it runs (${h.runs}) isn't a declared template, so the move can't be checked.` };
  }
  if (want < have) {
    return { ok: false, reason: `It runs ${runsRelease}, newer than ${target} (${to.release}). Releases only go forward.` };
  }
  if (want - have > 1 && !h.skip_release_check) {
    return { ok: false, reason: `Moving from ${runsRelease} to ${to.release} skips a release: move through each in turn, `
      + "or set skip_release_check: true on the host." };
  }
  return { ok: true };
}

/** Where a host would move to: the template its file asks for when its VM runs another, else a newer one. */
export function moveTarget(h: TemplateHost, data: TemplatesStatus): string | null {
  if (hostState(h) !== "adopted") return null;
  if (h.template && h.runs !== h.template) return h.template;
  return newerTemplate(data, h.runs)?.name ?? null;
}

/** The next step for a host, as the Hosts tab says it (DESIGN.md, "What each host can do"). */
export function hostNextStep(h: TemplateHost, data: TemplatesStatus): string {
  const state = hostState(h);
  const t = byName(data, h.template);
  const newer = newerTemplate(data, h.template);
  switch (state) {
    case "unknown":
      return "Unknown without Proxmox";
    case "not-deployed":
      if (nearEnd(t) && newer) return h.source === "default" ? "Change the default, then deploy" : `Set ${newer.name}, then deploy`;
      return `Deploy it: its first deploy clones ${h.template ?? "its template"}`;
    case "not-adopted":
      return "Adopt on its current release";
    case "adopted": {
      const target = moveTarget(h, data);
      if (target && (h.runs !== h.template || nearEnd(byName(data, h.runs)))) {
        return canMove(h, target, data).ok ? `Move to ${target}` : `Can't move to ${target} yet`;
      }
      return "Nothing to do";
    }
  }
}

/** Hosts taking the default, split as the Make default page and the attention card count them. */
export function defaultSplit(data: TemplatesStatus) {
  const takers = data.hosts.filter((h) => h.source === "default");
  return {
    total: takers.length,
    deployed: takers.filter((h) => h.deployed === true),
    undeployed: takers.filter((h) => h.deployed === false),
    unknown: takers.filter((h) => h.deployed === null),
    own: data.hosts.filter((h) => h.source !== "default"),
  };
}

/** Hosts whose file names this template themselves (or by their network) and have no VM yet: they block retiring it (F6.4). */
export function retireBlockers(data: TemplatesStatus, name: string) {
  return {
    undeployed: data.hosts.filter((h) => h.template === name && h.source !== "default" && h.deployed === false),
    running: (byName(data, name)?.hosts_on ?? []).length,
    isDefault: data.default === name,
  };
}

export type AttentionStep =
  | { kind: "make-default"; target: string }
  | { kind: "adopt"; hosts: TemplateHost[] }
  | { kind: "move"; target: string; movable: TemplateHost[]; waitingFor: number | null }
  | { kind: "new-template" };

export interface Attention {
  template: TemplateCard;
  days: number;
  isDefault: boolean;
  newer: TemplateCard | null;
  split: ReturnType<typeof defaultSplit> | null; // for the default
  steps: AttentionStep[];
}

/** Templates near the end of support that a host runs or resolves to, with their steps in order (3, "Attention"). */
export function attention(data: TemplatesStatus): Attention[] {
  const out: Attention[] = [];
  for (const t of data.templates) {
    const days = supportDays(t);
    if (days === null || days > NEAR_END_DAYS) continue;
    // On it: hosts whose VMs run it, and hosts whose files resolve to it.
    const on = data.hosts.filter((h) => h.runs === t.name || h.template === t.name);
    if (on.length === 0 && t.hosts_on.length === 0) continue;
    const isDefault = data.default === t.name;
    const newer = newerTemplate(data, t.name);
    const steps: AttentionStep[] = [];
    if (!newer) {
      steps.push({ kind: "new-template" });
    } else {
      if (isDefault) steps.push({ kind: "make-default", target: newer.name });
      const unadopted = on.filter((h) => hostState(h) === "not-adopted");
      if (unadopted.length) steps.push({ kind: "adopt", hosts: unadopted });
      const movable = on.filter((h) => h.runs === t.name && canMove(h, newer.name, data).ok);
      steps.push({ kind: "move", target: newer.name, movable,
                   waitingFor: movable.length === 0 && unadopted.length ? steps.length : null });
    }
    out.push({ template: t, days, isDefault, newer, split: isDefault ? defaultSplit(data) : null, steps });
  }
  return out;
}

export type TemplateStep = "build" | "build-again" | "check" | "check-adopt" | "make-default" | "adopt" | "move"
  | "review-pin" | "update-hosts" | null;

/** The one next step the Overview's table offers for a template. */
export function templateNextStep(t: TemplateCard, data: TemplatesStatus): TemplateStep {
  const state = t.state?.state;
  if (state === "declared") return "build";
  if (state === "failed") return "build-again";
  if (state === "unrecorded") return "check-adopt";
  if (state === "built") return "check";
  const current = byName(data, data.default);
  if (t.name !== data.default && t.state?.usable && current && nearEnd(current)
      && newerTemplate(data, current.name)?.name === t.name) return "make-default";
  if (nearEnd(t)) {
    const on = data.hosts.filter((h) => h.runs === t.name || h.template === t.name);
    if (on.some((h) => hostState(h) === "not-adopted")) return "adopt";
    const newer = newerTemplate(data, t.name);
    if (newer && on.some((h) => h.runs === t.name && canMove(h, newer.name, data).ok)) return "move";
  }
  if (t.pin_draft) return "review-pin";
  if ((t.freshness?.hosts_behind ?? []).length > 0 && t.state?.usable) return "update-hosts";
  return null;
}

export type HostFilter = "default" | "not-adopted" | "not-deployed" | "all" | `on:${string}`;

/** The Hosts tab's filters, with their counts: Taking the default, Not adopted, Not deployed, one per template in use, All. */
export function hostFilters(data: TemplatesStatus): { id: HostFilter; label: string; count: number | null }[] {
  const used = [...new Set(data.hosts.map((h) => h.runs ?? h.template).filter((n): n is string => !!n))].sort();
  // Without Proxmox the states aren't known: no count, rather than a zero.
  const known = (n: number) => (data.proxmox.available ? n : null);
  return [
    { id: "default", label: "Taking the default", count: filterHosts(data.hosts, "default").length },
    { id: "not-adopted", label: "Not adopted", count: known(filterHosts(data.hosts, "not-adopted").length) },
    { id: "not-deployed", label: "Not deployed", count: known(filterHosts(data.hosts, "not-deployed").length) },
    ...used.map((n) => ({ id: `on:${n}` as HostFilter, label: `On ${n}`, count: filterHosts(data.hosts, `on:${n}`).length })),
    { id: "all", label: "All", count: data.hosts.length },
  ];
}

export function filterHosts(hosts: TemplateHost[], filter: HostFilter): TemplateHost[] {
  if (filter === "all") return hosts;
  if (filter === "default") return hosts.filter((h) => h.source === "default");
  if (filter === "not-adopted") return hosts.filter((h) => hostState(h) === "not-adopted");
  if (filter === "not-deployed") return hosts.filter((h) => hostState(h) === "not-deployed");
  const name = filter.slice(3);
  // On a template: what its VM runs, or for a host without a tpl- tag, what its file resolves to.
  return hosts.filter((h) => (h.runs ?? h.template) === name);
}

/** What the Hosts tab's buttons offer for a selection. Move only for hosts that can move somewhere now. */
export function selectionActions(selected: TemplateHost[], data: TemplatesStatus) {
  return {
    move: selected.filter((h) => { const t = moveTarget(h, data); return !!t && canMove(h, t, data).ok; }),
    adopt: selected.filter((h) => hostState(h) === "not-adopted"),
    undeployed: selected.filter((h) => hostState(h) === "not-deployed"),
  };
}

/** "N hours ago" for the first day, then days (DESIGN.md, Snapshots). */
export function ago(thenMs: number, nowMs: number): string {
  const hours = (nowMs - thenMs) / 3_600_000;
  if (hours < 0) return "just now";
  if (hours < 1) return "less than an hour ago";
  if (hours < 24) { const n = Math.floor(hours); return `${n} hour${n === 1 ? "" : "s"} ago`; }
  const days = Math.floor(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

/** "N days", "1 day", or "ended N days ago" for a negative count. */
export function daysText(n: number): string {
  if (n < 0) return `ended ${-n} day${n === -1 ? "" : "s"} ago`;
  return `${n} day${n === 1 ? "" : "s"}`;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** The Build environment tab's word: "ready", or what is wrong. */
export function buildEnvironment(data: TemplatesStatus): { text: string; ok: boolean } {
  const missing = data.prerequisites.items.filter((i) => !i.ok).length;
  if (missing) return { text: `${missing} missing`, ok: false };
  if (data.space.some((s) => !s.ok)) return { text: "low space", ok: false };
  return { text: "ready", ok: true };
}

/** Host VMs that aren't in the selected release's files, such as the UI machine (decision 1): {label, vmid, runs}. */
export function outsideHosts(data: TemplatesStatus): { label: string; vmid: number; runs: string | null }[] {
  const inFiles = new Set(data.hosts.map((h) => h.id));
  const label = (v: { name: string; network: string | null }) => (v.network ? `${v.network}.${v.name}` : v.name);
  const out = new Map<number, { label: string; vmid: number; runs: string | null }>();
  for (const t of data.templates) {
    for (const v of t.hosts_on) if (!inFiles.has(label(v))) out.set(v.vmid, { label: label(v), vmid: v.vmid, runs: t.name });
  }
  for (const v of data.not_adopted) if (!inFiles.has(label(v))) out.set(v.vmid, { label: label(v), vmid: v.vmid, runs: null });
  return [...out.values()].sort((a, b) => a.vmid - b.vmid);
}

/** Snapshots of the same host together: hosts in order of their oldest snapshot, each host's oldest first. */
export function groupSnapshots<T extends { taken: number }>(snapshots: T[], key: (s: T) => string): T[] {
  const by = new Map<string, T[]>();
  for (const s of snapshots) by.set(key(s), [...(by.get(key(s)) ?? []), s]);
  return [...by.values()].map((g) => [...g].sort((a, b) => a.taken - b.taken))
    .sort((a, b) => a[0].taken - b[0].taken).flat();
}
