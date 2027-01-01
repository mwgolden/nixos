// The structural diff the preview serves (changes.structure;
// ui/server/structure.py), grouped for the review and the host panel
// (docs/plans/DRAFT-DIFF-AND-COMMANDS.md, phase 2).

import type { Change, PathPart, StructureEntry } from "./api";

/** The host an entry is about, by name: under hosts, or its application settings file; null for the network's. */
export function entryHost(entry: StructureEntry): string | null {
  const [top, second] = entry.path;
  if (top === "app_settings" && typeof second === "string") return second;
  if (top === "hosts" && second && typeof second === "object" && typeof second.name === "string") return second.name;
  return null;
}

/** Whether an entry adds, removes or moves a whole host. */
export const isHostEntry = (entry: StructureEntry) =>
  entry.path.length === 2 && entry.path[0] === "hosts" && typeof entry.path[1] === "object";

/** An entry's label without its host's name in front, for a list under that host. */
export function entryText(entry: StructureEntry): string {
  const host = entryHost(entry);
  if (host !== null && isHostEntry(entry)) {
    return entry.kind === "add" ? "added" : entry.kind === "remove" ? "removed" : entry.kind === "move" ? "moved in the list" : entry.label;
  }
  return host !== null && entry.label.startsWith(`${host}: `) ? entry.label.slice(host.length + 2) : entry.label;
}

export interface EntryGroup {
  host: string | null; // null: the network's own settings
  entries: StructureEntry[];
}

/** The entries by what they're about: the network's first, then each host's, in the order they come. */
export function groupEntries(entries: StructureEntry[]): EntryGroup[] {
  const groups = new Map<string | null, StructureEntry[]>();
  for (const e of entries) {
    const host = entryHost(e);
    if (!groups.has(host)) groups.set(host, []);
    groups.get(host)!.push(e);
  }
  const out = [...groups.entries()].map(([host, list]) => ({ host, entries: list }));
  return [...out.filter((g) => g.host === null), ...out.filter((g) => g.host !== null)];
}

/** A host's entries: those of its entry in the file and of its application settings. */
export const hostEntries = (entries: StructureEntry[], host: string) => entries.filter((e) => entryHost(e) === host);

/** A path as text, as the server labels it: settings.port, proxy[grafana], reserved[2]. */
export function pathText(path: PathPart[]): string {
  let out = "";
  for (const p of path) {
    if (p !== null && typeof p === "object") out += `[${Object.values(p).filter((v) => v !== null).join(", ")}]`;
    else if (typeof p === "number") out += `[${p}]`;
    else out += (out ? "." : "") + p;
  }
  return out;
}

/** How to undo one entry, as a new edit: changes to the network file, or to
 * app's application settings file when it's one of its entries. note: how
 * it isn't quite the same as before. null when one entry can't be undone
 * alone (a move, which follows from the others' order). */
export interface Revert { app: string | null; changes: Change[]; note?: string }

export function inverseOf(entry: StructureEntry): Revert | null {
  let path = entry.path;
  let app: string | null = null;
  if (path[0] === "app_settings" && typeof path[1] === "string") {
    app = path[1];
    path = path.slice(2);
  }
  if (!path.length || entry.kind === "move") return null;
  if (entry.kind === "change") return { app, changes: [{ op: "set", path, value: entry.old }] };
  if (entry.kind === "add") return { app, changes: [{ op: "delete", path }] };
  // A removed key is set again; a removed list item goes back at the list's end, as there's no insert.
  const last = path[path.length - 1];
  if (typeof last === "string") return { app, changes: [{ op: "set", path, value: entry.old }] };
  return { app, changes: [{ op: "append", path: path.slice(0, -1), value: entry.old }], note: "It goes back at the end of its list." };
}

/** A changed host's mark's tooltip: how many changes, and the first few. */
export function changesTitle(entries: StructureEntry[], shown = 3): string {
  const n = entries.length;
  const first = entries.slice(0, shown).map(entryText);
  return `${n} unsaved change${n === 1 ? "" : "s"}: ${first.join("; ")}${n > shown ? `; and ${n - shown} more` : ""}`;
}
