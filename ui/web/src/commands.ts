// What made each step of a draft (docs/plans/DRAFT-DIFF-AND-COMMANDS.md,
// 3.3): the commands, kept with the step's snapshot, which is what undo
// restores. They give the step its label, and are what a rebase replays.

import type { Change, PathPart } from "./api";
import type { Json } from "./forms";
import { pathText } from "./structure";

export type Command =
  | { kind: "changes"; changes: Change[] } // from forms, the palette, the panels
  | { kind: "app"; host: string; changes: Change[] } // a host's application settings
  | { kind: "text"; from: string; to: string } // the network file as typed in the YAML tab
  | { kind: "app_text"; host: string; text: string | null } // an application settings file as typed; null deletes it
  | { kind: "move_app"; from: string; to: string }; // a removed host's application settings file, to another host

const hostsOf = (data: Json): Json[] => (Array.isArray(data?.hosts) ? data.hosts : []);

/** changes with each ["hosts", <index>, …] path naming the host instead, as
 * ["hosts", {name}, …], so it means the same after other edits. data: the
 * draft the indexes were read from. A host without a name, or one whose
 * name two hosts have, keeps its index. */
export function withHostSelectors(changes: Change[], data: Json): Change[] {
  const hosts = hostsOf(data);
  const count = new Map<string, number>();
  for (const h of hosts) if (typeof h?.name === "string") count.set(h.name, (count.get(h.name) ?? 0) + 1);
  return changes.map((c) => {
    const [top, i, ...rest] = c.path;
    if (top !== "hosts" || typeof i !== "number") return c;
    const name = hosts[i < 0 ? hosts.length + i : i]?.name;
    if (typeof name !== "string" || count.get(name) !== 1) return c;
    return { ...c, path: ["hosts", { name }, ...rest] };
  });
}

/** The host a path names (by selector or, with data, by index), or null. */
function pathHost(path: PathPart[], data?: Json): string | null {
  if (path[0] !== "hosts" || path.length < 2) return null;
  const at = path[1];
  if (at !== null && typeof at === "object" && typeof at.name === "string") return at.name;
  if (typeof at === "number") {
    const name = hostsOf(data)[at]?.name;
    return typeof name === "string" ? name : null;
  }
  return null;
}

const shortValue = (v: unknown): string => {
  const t = typeof v === "string" ? v : JSON.stringify(v);
  return t === undefined ? "" : t.length > 30 ? `${t.slice(0, 29)}…` : t;
};

/** One change in a few words. data: the draft before it, to name a host an index points at. */
export function describeChange(c: Change, data?: Json): string {
  const host = pathHost(c.path, data);
  const rest = host !== null ? c.path.slice(2) : c.path;
  const where = pathText(rest);
  if (c.path.length === 1 && c.path[0] === "hosts" && c.op === "append") {
    const name = (c.value as Json)?.name;
    return name ? `Add ${name}` : "Add a host";
  }
  if (host !== null && !rest.length) {
    return c.op === "delete" ? `Remove ${host}` : c.op === "yaml" ? `${host}: edit its YAML` : `${host}: replace it`;
  }
  const prefix = host !== null ? `${host}: ` : "";
  if (c.op === "delete") return `${prefix}remove ${where}`;
  if (c.op === "append") return `${prefix}add to ${where}`;
  if (c.op === "yaml") return `${prefix}edit ${where} as YAML`;
  const value = c.value !== null && typeof c.value === "object" ? "" : ` → ${shortValue(c.value)}`;
  return `${prefix}${where}${value}`;
}

/** A step's label: its first command's, and how many more changes it makes. */
export function describeCommand(cmd: Command, data?: Json): string {
  if (cmd.kind === "text") return "Edit the YAML";
  if (cmd.kind === "app_text") return cmd.text === null ? `${cmd.host}: delete application settings` : `${cmd.host}: application settings as YAML`;
  if (cmd.kind === "move_app") return `Move ${cmd.from}'s application settings to ${cmd.to}`;
  const changes = cmd.changes;
  if (!changes.length) return "No change";
  if (cmd.kind === "app") {
    const first = `${cmd.host}: application settings ${pathText(changes[0].path)}`;
    return changes.length > 1 ? `${first} and ${changes.length - 1} more` : first;
  }
  const first = describeChange(changes[0], data);
  return changes.length > 1 ? `${first} and ${changes.length - 1} more` : first;
}
