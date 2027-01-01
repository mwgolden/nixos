// A host's proxy:, expose: and reach: entries as lists in its settings form:
// each entry's fields, Remove, and a row to add one. The edits are the usual
// draft changes; the server's checks decide what's valid. Entry keys are the
// validator's (PROXY_KEYS, EXPOSE_KEYS, REACH_KEYS in plugins/filter/network_config.py).

import { useId, useState } from "react";
import type { Change } from "./api";
import { Chips, Field, Tip, type FieldSpec, type Json } from "./forms";

type Path = (string | number)[];
export type EntryKey = "proxy" | "expose" | "reach";

const set = (path: Path, value: unknown): Change => ({ op: "set", path, value });
const del = (path: Path): Change => ({ op: "delete", path });

/** The lists a host gets: those its type and network take, and any it already has. */
export function entryLists(type: string, netType: string, host: Json): EntryKey[] {
  const has = (k: EntryKey) => Array.isArray(host?.[k]) && host[k].length > 0;
  const isolated = netType === "isolated";
  const offered: Record<EntryKey, boolean> = {
    proxy: !["proxy", "router", "transit_gateway"].includes(type),
    expose: isolated && type !== "router",
    reach: isolated && type !== "router",
  };
  return (["proxy", "expose", "reach"] as EntryKey[]).filter((k) => offered[k] || has(k));
}

/** The edits that add an entry: the list when there's none yet, else appended to it. */
export function addEntryChanges(host: Json, path: Path, key: EntryKey, entry: Json): Change[] {
  return Array.isArray(host?.[key]) ? [{ op: "append", path: [...path, key], value: entry }] : [set([...path, key], [entry])];
}

/** The edits that remove entry i: the whole key with the last one, so no empty list is left. */
export function removeEntryChanges(host: Json, path: Path, key: EntryKey, i: number): Change[] {
  const list: Json[] = Array.isArray(host?.[key]) ? host[key] : [];
  return list.length <= 1 ? [del([...path, key])] : [del([...path, key, i])];
}

/** How the checks name an entry in their messages, as "<label>: …". */
export function entryLabel(key: EntryKey, entry: Json): string {
  if (key === "proxy") return `proxy route '${entry?.name}'`;
  if (key === "expose") return `expose entry ${entry?.name || entry?.port}`;
  return `reach entry ${entry?.host}:${entry?.port}`;
}

/** The checks' messages about one entry. */
export function entryProblems(problems: string[], key: EntryKey, entry: Json): string[] {
  const label = `${entryLabel(key, entry)}:`;
  return problems.filter((p) => p.includes(label));
}

/** A new entry from the add row's text, with only what was given (the defaults left out). */
export function newEntry(key: EntryKey, form: Record<string, string | boolean>): Json {
  const text = (k: string) => String(form[k] ?? "").trim();
  const num = (k: string) => (/^\d+$/.test(text(k)) ? Number(text(k)) : text(k));
  const entry: Record<string, unknown> = {};
  if (key === "proxy") {
    entry.name = text("name");
    entry.port = num("port");
    if (form.external) entry.external = true;
  } else if (key === "expose") {
    if (text("name")) entry.name = text("name");
    entry.port = num("port");
    if (text("wan_port")) entry.wan_port = num("wan_port");
    if (text("proto") && text("proto") !== "tcp") entry.proto = text("proto");
  } else {
    entry.host = text("host");
    entry.port = num("port");
    if (text("proto") && text("proto") !== "tcp") entry.proto = text("proto");
  }
  return entry;
}

/** What the add row needs before it can add. */
const NEEDED: Record<EntryKey, string[]> = { proxy: ["name", "port"], expose: ["port"], reach: ["host", "port"] };

const PROTO: FieldSpec = { label: "proto", kind: "select", options: ["tcp", "udp"], placeholder: "tcp", help: "tcp or udp." };

interface ListText {
  title: string;
  add: string; // the add row's lead-in
  tip: string[];
  after: string;
  fields: (FieldSpec & { key: string })[];
}

function listText(key: EntryKey, domain: string): ListText {
  if (key === "proxy") {
    return {
      title: "Web routes (proxy:)",
      add: "Add a route:",
      tip: ["Web services on this host that the network's proxy serves over HTTPS, each as <name>." + (domain || "<domain>") + "."],
      after: "After changing them, deploy the proxy, and the router too for external routes.",
      fields: [
        { key: "name", label: "name", kind: "text", required: true, help: `One DNS label, served as <name>.${domain || "<domain>"}.` },
        { key: "port", label: "port", kind: "int", required: true, help: "The port on this host the proxy sends requests to." },
        { key: "external", label: "external", kind: "bool", placeholder: "false",
          help: "Also published through the router's TCP 443 and 80 (isolated networks only)." },
      ],
    };
  }
  if (key === "expose") {
    return {
      title: "Port forwards (expose:)",
      add: "Add a forward:",
      tip: ["Ports on the router's WAN address forwarded to this host."],
      after: "After changing them, deploy the router.",
      fields: [
        { key: "name", label: "name", kind: "text", placeholder: "none", help: "Letters, digits, - and _. Optional." },
        { key: "port", label: "port", kind: "int", required: true, help: "The port on this host." },
        { key: "wan_port", label: "wan_port", kind: "int", placeholder: "the same port", help: "The port on the router. Empty: the same port." },
        { ...PROTO, key: "proto" },
      ],
    };
  }
  return {
    title: "Access (reach:)",
    add: "Add access:",
    tip: ["Connections the router lets this host open: to a LAN host from the DMZ (a bare name), "
      + "or to a host on the upstream or across a transit gateway (<network>.<host>)."],
    after: "After changing them, deploy the router. Transit access also has a uses: entry, under Dependencies.",
    fields: [
      { key: "host", label: "host", kind: "text", required: true, help: "A LAN host's name, or a host ID: <network>.<host>." },
      { key: "port", label: "port", kind: "int", required: true, help: "The port on that host. The rule allows only this port." },
      { ...PROTO, key: "proto" },
    ],
  };
}

/** The proxy:, expose: and reach: lists of the host at path. */
export function HostEntries({ host, path, netType, domain = "", hosts = [], onChange, problems = [] }: {
  host: Json;
  path: Path; // the host's entry, ["hosts", i]
  netType: string;
  domain?: string; // the network's, for route names
  hosts?: Json[]; // the network's hosts: whether it has a proxy, and names for reach:
  onChange: (changes: Change[]) => void;
  problems?: string[]; // the checks' messages about this host
}) {
  const type = String(host?.type ?? "");
  const lists = entryLists(type, netType, host);
  if (!lists.length) return null;
  const hasProxy = hosts.some((h) => h?.type === "proxy");
  // Bare names only from the DMZ, to LAN hosts; a host ID (<network>.<host>) is typed, or picked in the palette.
  const others = host?.zone === "dmz"
    ? hosts.filter((h) => typeof h?.name === "string" && h.zone !== "dmz" && h.type !== "router").map((h) => h.name as string)
    : [];
  return (
    <>
      {lists.map((key) => (
        <EntryList key={key} k={key} host={host} path={path} text={listText(key, domain)} onChange={onChange} problems={problems}
                   canAdd={key !== "proxy" || hasProxy}
                   cantAdd={key === "proxy" && !hasProxy ? "Add a proxy host to this network first." : undefined}
                   names={key === "reach" ? others : []} />
      ))}
    </>
  );
}

function EntryList({ k, host, path, text, onChange, problems, canAdd, cantAdd, names }: {
  k: EntryKey; host: Json; path: Path; text: ListText; onChange: (c: Change[]) => void; problems: string[];
  canAdd: boolean; cantAdd?: string; names: string[];
}) {
  const id = useId();
  const items: Json[] = Array.isArray(host?.[k]) ? host[k] : [];
  const [form, setForm] = useState<Record<string, string | boolean>>({});
  const ready = NEEDED[k].every((f) => String(form[f] ?? "").trim() !== "");
  const add = () => {
    if (!ready) return;
    onChange(addEntryChanges(host, path, k, newEntry(k, form)));
    setForm({});
  };
  const at = (i: number, f: string): Path => [...path, k, i, f];
  const title = (item: Json, i: number) =>
    k === "proxy" ? String(item?.name ?? `route ${i + 1}`)
      : k === "expose" ? `${item?.name ? `${item.name}: ` : ""}${item?.proto ?? "tcp"} ${item?.wan_port ?? item?.port} → ${item?.port}`
      : `${item?.host}:${item?.port}${item?.proto === "udp" ? "/udp" : ""}`;
  return (
    <fieldset className="subform field wide entry-list">
      <legend className="field-label"><span className="label">{text.title}</span><Tip label={text.title} lines={text.tip} /></legend>
      {items.length === 0 && <p className="muted small">None.</p>}
      {items.map((item, i) => {
        const mine = entryProblems(problems, k, item);
        const mapping = item && typeof item === "object" && !Array.isArray(item);
        return (
          <div key={i} className={`subcard${mine.length ? " has-problem" : ""}`}>
            <div className="subcard-head">
              <strong>{mapping ? title(item, i) : String(item)}</strong>
              <span className="actions">
                <button type="button" className="small-button danger" onClick={() => onChange(removeEntryChanges(host, path, k, i))}
                        aria-label={`Remove ${mapping ? title(item, i) : "entry"} from ${k}`}>Remove</button>
              </span>
            </div>
            {mine.map((m) => <small key={m} className="field-problem" role="status">{m}</small>)}
            {!mapping ? (
              <p className="muted small">It isn't a mapping, so the form can't edit it: change it in the YAML tab.</p>
            ) : (
              <div className="field-grid">
                {text.fields.map(({ key, ...spec }) => (
                  <Field key={key} spec={spec} value={item[key]}
                         onCommit={(v) => onChange([v === undefined ? del(at(i, key)) : set(at(i, key), v)])} />
                ))}
                {k === "expose" && (
                  <div className="field wide">
                    <div className="field-label">
                      <label htmlFor={`${id}-from-${i}`}>from</label>
                      <Tip label="from" lines={["Only these sources may use it: host IDs of the upstream network, addresses or subnets. None: anyone."]} />
                    </div>
                    <Chips id={`${id}-from-${i}`} name="from" value={Array.isArray(item.from) ? item.from : []}
                           placeholder={undefined}
                           onAdd={(v) => onChange([Array.isArray(item.from) ? { op: "append", path: at(i, "from"), value: v }
                                                                          : set(at(i, "from"), [v])])}
                           onRemove={(j) => onChange([Array.isArray(item.from) && item.from.length > 1
                                                        ? del([...at(i, "from"), j]) : del(at(i, "from"))])} />
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}
      {canAdd ? (
        <div className="entry-add">
          <span className="muted small">{text.add}</span>
          {text.fields.map((f) => f.kind === "bool" ? (
            <label key={f.key} className="entry-check">
              <input type="checkbox" checked={!!form[f.key]} onChange={(e) => setForm({ ...form, [f.key]: e.target.checked })} /> {f.label}
            </label>
          ) : f.kind === "select" ? (
            <select key={f.key} aria-label={`New entry's ${f.label}`} value={String(form[f.key] ?? "")}
                    onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}>
              {f.options!.map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
            </select>
          ) : (
            <input key={f.key} aria-label={`New entry's ${f.label}`} placeholder={f.required ? f.label : `${f.label} (optional)`}
                   value={String(form[f.key] ?? "")} spellCheck={false} inputMode={f.kind === "int" ? "numeric" : undefined}
                   list={f.key === "host" && names.length ? `${id}-names` : undefined}
                   onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}
                   onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
          ))}
          {names.length > 0 && <datalist id={`${id}-names`}>{names.map((n) => <option key={n} value={n} />)}</datalist>}
          <button type="button" className="small-button" disabled={!ready} onClick={add}>Add</button>
        </div>
      ) : cantAdd && <p className="muted small">{cantAdd}</p>}
      <p className="muted small">{text.after}</p>
    </fieldset>
  );
}
