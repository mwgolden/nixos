// What the server's checks found (ui/server/checks.py;
// docs/plans/SCHEDULED-CHECKS.md), sorted and grouped for the header's
// "Needs attention" list and for the pages that show the items about
// their host or network. Pure functions, no DOM.

import type { CheckItem, CheckSeverity, ChecksView } from "./api";

const ORDER: Record<CheckSeverity, number> = { bad: 0, warn: 1, info: 2 };

/** Every item of every check, worst first, then the longest seen. */
export function allItems(view: ChecksView | null | undefined): CheckItem[] {
  return (view?.checks ?? []).flatMap((c) => c.items)
    .sort((a, b) => ORDER[a.severity] - ORDER[b.severity] || a.since - b.since || a.id.localeCompare(b.id));
}

/** The items the header counts: bad and warn, not info. */
export const attention = (view: ChecksView | null | undefined) => allItems(view).filter((i) => i.severity !== "info");

/** What a subject is called in the list. */
export function subjectLabel(subject: string): string {
  if (subject === "ui") return "This UI";
  if (subject === "proxmox") return "Proxmox";
  if (subject.startsWith("openbao:")) return `OpenBao ${subject.slice("openbao:".length)}`;
  return subject; // a host ID (lab.db) or a network (lab)
}

export interface Group { subject: string; label: string; worst: CheckSeverity; items: CheckItem[] }

/** Items grouped by subject, the groups in the order of their worst item. */
export function bySubject(items: CheckItem[]): Group[] {
  const groups = new Map<string, Group>();
  for (const item of items) {
    const g = groups.get(item.subject) ?? { subject: item.subject, label: subjectLabel(item.subject), worst: item.severity, items: [] };
    g.items.push(item);
    if (ORDER[item.severity] < ORDER[g.worst]) g.worst = item.severity;
    groups.set(item.subject, g);
  }
  return [...groups.values()].sort((a, b) => ORDER[a.worst] - ORDER[b.worst] || a.label.localeCompare(b.label));
}

/** The items about one network: itself and its hosts (<network>.<host>). */
export const networkItems = (items: CheckItem[], network: string) =>
  items.filter((i) => i.subject === network || i.subject.startsWith(`${network}.`));

/** The items about one host, by host ID. */
export const hostItems = (items: CheckItem[], hostId: string) => items.filter((i) => i.subject === hostId);

/** The header's summary: "2 problems, 3 warnings", or "" when there's nothing. */
export function countText(items: CheckItem[]): string {
  const bad = items.filter((i) => i.severity === "bad").length;
  const warn = items.filter((i) => i.severity === "warn").length;
  return [bad && `${bad} problem${bad === 1 ? "" : "s"}`, warn && `${warn} warning${warn === 1 ? "" : "s"}`]
    .filter(Boolean).join(", ");
}

/** "just now", "5 minutes ago", "3 hours ago", "2 days ago", from seconds since the epoch. */
export function seenAgo(then: number, now: number): string {
  const s = Math.max(0, now - then);
  if (s < 60) return "just now";
  const unit = s < 3600 ? ["minute", 60] : s < 86400 ? ["hour", 3600] : ["day", 86400];
  const n = Math.floor(s / (unit[1] as number));
  return `${n} ${unit[0]}${n === 1 ? "" : "s"} ago`;
}
