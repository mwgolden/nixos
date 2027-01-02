// Form fields for network files: one control per setting, built from the
// host types' JSON Schemas in networks/schema/ (GET /api/schema). Used by
// the editor page and by the host panel beside the topology.
//
// Every control turns an edit into Change[] at a path in the file (set,
// delete, append), which the server makes in the YAML keeping its comments
// and layout. A setting left at its default isn't written: its default
// shows as the placeholder, and the reset arrow removes a value again.

import { useEffect, useId, useState, type ReactNode } from "react";
import { api, type Change, type SchemaProp, type Schemas, type ToolKind } from "./api";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Json = any;
type Path = (string | number)[];

export const NETWORK_FIELDS: [string, string][] = [
  ["bridge", "Proxmox bridge"],
  ["cidr", "Subnet"],
  ["gateway", "Gateway"],
  ["nameserver", "DNS server"],
  ["upstream", "Upstream network (isolated networks)"],
  ["domain", "DNS domain"],
];

/** The edits for one of the network's dhcp: keys (undefined clears it). Clearing the last
 * key takes dhcp: out, unless the network needs one (isolated: its router serves DHCP). */
export function dhcpChanges(dhcp: Json, key: string, v: Json | undefined, required: boolean): Change[] {
  const block = dhcp && typeof dhcp === "object" ? dhcp : null;
  const path = ["network", "dhcp"];
  if (v !== undefined) return [block ? set([...path, key], v) : set(path, { [key]: v })];
  if (!block || !(key in block)) return [];
  const left = Object.keys(block).filter((k) => k !== key);
  return left.length === 0 && !required ? [del(path)] : [del([...path, key])];
}

/** A home or isolated network's dhcp: range and reserved: addresses. */
export function NetworkAddresses({ net, onChange }: { net: Json; onChange: (changes: Change[]) => void }) {
  const id = useId();
  const isolated = net?.type === "isolated";
  const dhcp = net?.dhcp && typeof net.dhcp === "object" ? net.dhcp : null;
  const reserved: string[] = Array.isArray(net?.reserved) ? net.reserved.map(String) : [];
  const commit = (key: string) => (v: Json | undefined) => onChange(dhcpChanges(net?.dhcp, key, v, isolated));
  return (
    <div className="field-grid">
      <Field spec={{ label: "dhcp.start", kind: "text", required: isolated, help: isolated
                       ? "The first address the router hands out, in the network's subnet. Deploy the router after changing the range."
                       : "The first address of the home router's pool, so no host is given one from it. Empty start and end: no pool recorded." }}
             value={dhcp?.start} onCommit={commit("start")} />
      <Field spec={{ label: "dhcp.end", kind: "text", required: isolated, help: "The last address in the range." }}
             value={dhcp?.end} onCommit={commit("end")} />
      <Field spec={{ label: "dhcp.lease_time", kind: "text", placeholder: "12h", help: "How long a lease lasts, like 12h, 30m or infinite." }}
             value={dhcp?.lease_time} onCommit={commit("lease_time")} />
      <Shell id={id} label="reserved" wide tip={["Addresses no host may take, such as devices the project doesn't manage. Single IPv4 addresses."]}>
        <Chips id={id} name="reserved" value={reserved}
               onAdd={(a) => onChange([Array.isArray(net?.reserved) ? { op: "append", path: ["network", "reserved"], value: a } : set(["network", "reserved"], [a])])}
               onRemove={(i) => onChange([reserved.length > 1 ? del(["network", "reserved", i]) : del(["network", "reserved"])])} />
      </Shell>
    </div>
  );
}

const CPU_TYPES = ["", "x86-64-v2-AES", "x86-64-v2", "host"];

const show = (v: unknown) => (Array.isArray(v) ? (v.length ? v.join(", ") : "none") : v === "" ? "empty" : String(v));
const isSet = (v: unknown) => v !== undefined && v !== null;

/** The (i) next to a field: its help, shown on hover or focus. It's placed
 * against the window, so a scrolling panel or the screen's edge can't cut it. */
export function Tip({ label, lines }: { label: string; lines: (string | null | undefined | false)[] }) {
  const id = useId();
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const text = lines.filter(Boolean) as string[];
  if (!text.length) return null;
  const open = (e: { currentTarget: HTMLElement }) => {
    const r = e.currentTarget.getBoundingClientRect();
    const width = 280;
    setAt({ left: Math.max(8, Math.min(r.left - 8, window.innerWidth - width - 8)), top: r.bottom + 6 });
  };
  return (
    <span className="tip" onMouseEnter={open} onMouseLeave={() => setAt(null)}>
      <button type="button" aria-label={`About ${label}`} aria-describedby={id}
              onFocus={open} onBlur={() => setAt(null)} onKeyDown={(e) => { if (e.key === "Escape") setAt(null); }}>i</button>
      <span role="tooltip" id={id} className={at ? "open" : undefined} style={at ?? undefined}>
        {text.map((l, i) => <span key={i}>{l}</span>)}
      </span>
    </span>
  );
}

function propTip(prop: SchemaProp): string[] {
  const lines: string[] = [];
  if (prop.description) lines.push(prop.description);
  if (prop.enum) lines.push(`One of: ${prop.enum.join(", ")}.`);
  if (prop.minimum !== undefined || prop.maximum !== undefined) {
    lines.push(prop.minimum !== undefined && prop.maximum !== undefined ? `From ${prop.minimum} to ${prop.maximum}.`
      : prop.minimum !== undefined ? `At least ${prop.minimum}.` : `At most ${prop.maximum}.`);
  }
  if (prop.default !== undefined && prop.default !== null) lines.push(`Default: ${show(prop.default)}.`);
  return lines;
}

/** A label with its tip and reset arrow, the control, and its problem if any. */
function Shell({ id, label, tip, onReset, problem, wide, children }: {
  id?: string; label: string; tip: (string | undefined)[]; onReset?: () => void; problem?: string | null; wide?: boolean; children: ReactNode;
}) {
  return (
    <div className={`field${wide ? " wide" : ""}${problem ? " has-problem" : ""}`}>
      <div className="field-label">
        {id ? <label htmlFor={id}>{label}</label> : <span className="label">{label}</span>}
        <Tip label={label} lines={tip} />
        {onReset && (
          <button type="button" className="reset" onClick={onReset} title="Back to the default (removes it from the file)"
                  aria-label={`Reset ${label} to the default`}>↺</button>
        )}
      </div>
      {children}
      {problem && <small className="field-problem" role="status">{problem}</small>}
    </div>
  );
}

// A host's own fields (name, vm_id, cpu…), which aren't in the schemas.

export interface FieldSpec {
  label: string;
  kind: "text" | "int" | "bool" | "select" | "lines" | "flex";
  options?: (string | number)[];
  placeholder?: string;
  help?: string;
  required?: boolean; // no reset arrow
}

/** One form field. Text commits on blur or Enter; the rest on change. Clearing a field removes the key. */
export function Field({ spec, value, onCommit, problem }: {
  spec: FieldSpec; value: Json; onCommit: (value: Json | undefined) => void; problem?: string | null;
}) {
  const shown = value === undefined || value === null ? "" : spec.kind === "lines" ? (value as unknown[]).join("\n") : String(value);
  const [local, setLocal] = useState(shown);
  useEffect(() => setLocal(shown), [shown]);
  const id = useId();

  const commit = (raw: string) => {
    if (raw === shown) return;
    if (raw.trim() === "") return onCommit(undefined);
    if (spec.kind === "int") {
      const n = Number(raw);
      return onCommit(Number.isInteger(n) ? n : raw);
    }
    if (spec.kind === "flex") {
      const n = Number(raw);
      return onCommit(/^\d+$/.test(raw.trim()) && Number.isInteger(n) ? n : raw);
    }
    if (spec.kind === "lines") return onCommit(raw.split("\n").map((l) => l.trim()).filter(Boolean));
    if (spec.kind === "select") {
      const option = spec.options?.find((o) => String(o) === raw);
      return onCommit(option ?? raw);
    }
    onCommit(raw);
  };

  let input;
  if (spec.kind === "bool") {
    input = (
      <select id={id} value={value === undefined ? "" : String(value)}
              onChange={(e) => onCommit(e.target.value === "" ? undefined : e.target.value === "true")}>
        <option value="">{spec.placeholder ? `default (${spec.placeholder})` : "unset"}</option>
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    );
  } else if (spec.kind === "select") {
    input = (
      <select id={id} value={local} onChange={(e) => { setLocal(e.target.value); commit(e.target.value); }}>
        {!spec.options?.includes("") && <option value="">{spec.placeholder ? `default (${spec.placeholder})` : "unset"}</option>}
        {spec.options?.map((o) => <option key={String(o)} value={String(o)}>{o === "" ? "default" : String(o)}</option>)}
      </select>
    );
  } else if (spec.kind === "lines") {
    input = (
      <textarea id={id} rows={Math.max(2, local.split("\n").length)} value={local} placeholder={spec.placeholder}
                onChange={(e) => setLocal(e.target.value)} onBlur={() => commit(local)} spellCheck={false} />
    );
  } else {
    input = (
      <input id={id} value={local} placeholder={spec.placeholder} spellCheck={false}
             inputMode={spec.kind === "int" ? "numeric" : undefined}
             onChange={(e) => setLocal(e.target.value)} onBlur={() => commit(local)}
             onKeyDown={(e) => { if (e.key === "Enter") commit(local); }} />
    );
  }
  return (
    <Shell id={id} label={spec.label} tip={[spec.help]} problem={problem}
           onReset={!spec.required && isSet(value) && value !== "" ? () => onCommit(undefined) : undefined}>
      {input}
    </Shell>
  );
}

// Settings, from the schemas.

interface Ctx {
  settings: Json; // the host's settings, for x-visible-if
  hosts: Json[]; // every host in the draft, for x-host-ref
  hostPath?: Path; // the host's entry, for edits beside its settings (a tool's reach: entry)
  host?: Json;
  upstream?: string; // an isolated network's upstream, for x-upstream
  upstreamHosts?: Json[]; // its hosts, from the overview (name, type), for x-upstream
  suggestions: Record<string, string[]>; // names for x-suggest fields, by hint
  problems: string[]; // the checks' messages about this host
  onChange: (changes: Change[]) => void;
}

/** The names in a list setting, for an x-suggest-from field beside it (jupyter's admins, from local_users). */
export const namesIn = (value: Json): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === "string" && v.trim() !== "") : [];

const set = (path: Path, value: unknown): Change => ({ op: "set", path, value });
const del = (path: Path): Change => ({ op: "delete", path });

/** settings.scrape[0].job: how the checks name a place, from its path in the host. */
function where(path: Path): string {
  const i = path.indexOf("settings");
  return path.slice(i).map((p, n) => (typeof p === "number" ? `[${p}]` : n ? `.${p}` : p)).join("");
}

/** The checks' message for exactly this place (not a longer name that starts the same). */
function problemAt(problems: string[], path: Path): string | null {
  const at = where(path);
  const m = problems.find((p) => p.includes(`: ${at} `) || p.includes(` ${at} `));
  return m ? m.slice(m.indexOf(at)) : null;
}

const typesOf = (prop: SchemaProp) => (Array.isArray(prop.type) ? prop.type : [prop.type]);

/** Whether the form has a control for this setting; the rest go to the YAML tab. */
export function supported(prop: SchemaProp): boolean {
  const t = typesOf(prop);
  if (prop["x-host-ref"] || prop.enum) return true;
  if (t.length === 1 && ["boolean", "integer", "string", "number"].includes(t[0])) return true;
  if (t.includes("integer") && t.includes("string") && t.length === 2) return true;
  if (t[0] === "array" && prop.items) {
    if (prop.items["x-kinds"]) return true;
    if (prop.items.enum) return true; // ticks, one per choice
    if (["string", "integer", "number"].includes(typesOf(prop.items)[0])) return true;
    return !!prop.items.properties && Object.values(prop.items.properties).every(supported);
  }
  if (t.includes("object") && t.every((x) => x === "object" || x === "null" || x === "boolean")) {
    if (prop.properties) return Object.values(prop.properties).every(supported);
    if (t.includes("boolean")) return false;
    // A free-form mapping: names to text, or values of no one type (a topic's config).
    const ap = prop.additionalProperties;
    return ap === undefined || ap === true || (typeof ap === "object" && ["string", undefined].includes(typesOf(ap)[0]));
  }
  return false;
}

/** One setting's control, at path in the file. Recurses into mappings and lists of mappings. */
function Setting({ name, prop, value, path, ctx }: { name: string; prop: SchemaProp; value: Json; path: Path; ctx: Ctx }) {
  const id = useId();
  const t = typesOf(prop);
  const tip = propTip(prop);
  const problem = problemAt(ctx.problems, path);
  const reset = isSet(value) ? () => ctx.onChange([del(path)]) : undefined;
  const commit = (v: Json | undefined) => ctx.onChange([v === undefined ? del(path) : set(path, v)]);

  if (prop["x-host-ref"]) {
    const ref = prop["x-host-ref"];
    const kinds: string[] = Array.isArray(ref) ? ref : [ref];
    const names = ctx.hosts.filter((h) => kinds.includes(h?.type as string) && typeof h?.name === "string").map((h) => h.name as string);
    // x-upstream: the upstream network's hosts of that type too, by host ID (they need a reach: entry).
    const upstream = prop["x-upstream"] && ctx.upstream
      ? (ctx.upstreamHosts ?? []).filter((h) => kinds.includes(h?.type as string) && typeof h?.name === "string")
          .map((h) => `${ctx.upstream}.${h.name}`)
      : [];
    const current = isSet(value) ? String(value) : "";
    const known = [...names, ...upstream];
    const options = current !== "" && !known.includes(current) ? [...known, current] : known;
    return (
      <Shell id={id} label={name} tip={tip} onReset={reset} problem={problem}>
        <select id={id} value={current} onChange={(e) => commit(e.target.value === "" ? undefined : e.target.value)}>
          <option value="">{typeof prop.default === "string" ? `default (${prop.default})`
                            : names.length === 1 ? `default (${names[0]})` : `default`}</option>
          {options.map((n) => (
            <option key={n} value={n}>{n}{names.includes(n) ? "" : upstream.includes(n) ? " (upstream)" : " (not on this network)"}</option>
          ))}
        </select>
      </Shell>
    );
  }
  if (prop.enum) {
    const opts = prop.enum;
    if (opts.length <= 4) {
      return (
        <Shell label={name} tip={tip} onReset={reset} problem={problem}>
          <div className="segmented" role="radiogroup" aria-label={name}>
            {opts.map((o) => {
              const on = isSet(value) ? value === o : prop.default === o;
              return (
                <label key={String(o)} className={on ? "on" : undefined}>
                  <input type="radio" name={id} checked={on} onChange={() => commit(o)} />
                  {String(o)}{!isSet(value) && prop.default === o && <span className="muted"> (default)</span>}
                </label>
              );
            })}
          </div>
        </Shell>
      );
    }
    return (
      <Shell id={id} label={name} tip={tip} onReset={reset} problem={problem}>
        <select id={id} value={isSet(value) ? String(value) : ""}
                onChange={(e) => commit(e.target.value === "" ? undefined : opts.find((o) => String(o) === e.target.value))}>
          <option value="">{isSet(prop.default) ? `default (${show(prop.default)})` : "unset"}</option>
          {opts.map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
        </select>
      </Shell>
    );
  }
  if (t.length === 1 && t[0] === "boolean") {
    const on = isSet(value) ? !!value : !!prop.default;
    return (
      <Shell label={name} tip={tip} onReset={reset} problem={problem}>
        <label className="toggle">
          <input type="checkbox" role="switch" checked={on} onChange={(e) => commit(e.target.checked)} />
          <span>{on ? "on" : "off"}{!isSet(value) && <span className="muted"> (default)</span>}</span>
        </label>
      </Shell>
    );
  }
  if (prop["x-format"] === "duration" && (t[0] === "string")) {
    return <Duration id={id} name={name} prop={prop} tip={tip} value={value} reset={reset} problem={problem} commit={commit} />;
  }
  if (t.length === 1 && (t[0] === "integer" || t[0] === "number" || t[0] === "string")) {
    return <TextLike id={id} name={name} prop={prop} tip={tip} value={value} reset={reset} problem={problem} commit={commit}
                     kind={t[0] === "string" ? "text" : "number"}
                     suggestions={prop["x-suggest"] ? ctx.suggestions[prop["x-suggest"]] : undefined} />;
  }
  if (t.includes("integer") && t.includes("string")) {
    return <TextLike id={id} name={name} prop={prop} tip={tip} value={value} reset={reset} problem={problem} commit={commit} kind="flex" />;
  }
  if (t[0] === "array" && prop.items?.enum) {
    return <Choices id={id} name={name} prop={prop} tip={tip} value={value} reset={reset} problem={problem} commit={commit} />;
  }
  if (t[0] === "array" && prop.items && ["integer", "number"].includes(typesOf(prop.items)[0])) {
    return (
      <Shell id={id} label={name} tip={tip} onReset={reset} problem={problem} wide>
        <Chips id={id} name={name} value={Array.isArray(value) ? value.map(String) : []} placeholder={isSet(value) ? undefined : prop.default}
               onAdd={(item) => {
                 const n = Number(item);
                 const v = Number.isFinite(n) && item.trim() !== "" ? n : item; // not a number: sent as typed, for the checks to name
                 ctx.onChange([Array.isArray(value) ? { op: "append", path, value: v } : set(path, [v])]);
               }}
               onRemove={(i) => ctx.onChange([del([...path, i])])} />
      </Shell>
    );
  }
  if (t[0] === "array" && prop.items && typesOf(prop.items)[0] === "string") {
    return (
      <Shell id={id} label={name} tip={tip} onReset={reset} problem={problem} wide>
        <Chips id={id} name={name} value={Array.isArray(value) ? value : []} placeholder={isSet(value) ? undefined : prop.default}
               suggestions={prop["x-suggest"] ? ctx.suggestions[prop["x-suggest"]]
                 : prop["x-suggest-from"] ? namesIn(ctx.settings?.[prop["x-suggest-from"]]) : undefined}
               onAdd={(item) => ctx.onChange([Array.isArray(value) ? { op: "append", path, value: item } : set(path, [item])])}
               onRemove={(i) => ctx.onChange([del([...path, i])])} />
      </Shell>
    );
  }
  if (t[0] === "array" && prop.items?.["x-kinds"]) {
    return <KindList name={name} kinds={prop.items["x-kinds"]} tip={tip} value={value} path={path} ctx={ctx} reset={reset}
                     problem={problem} />;
  }
  if (t[0] === "array" && prop.items?.properties) {
    return <ObjectList name={name} prop={prop} tip={tip} value={value} path={path} ctx={ctx} reset={reset} problem={problem} />;
  }
  if (t.includes("object") && t.includes("boolean") && prop.properties) {
    return <OnOrSettings name={name} prop={prop} tip={tip} value={value} path={path} ctx={ctx} reset={reset} problem={problem} />;
  }
  if (t.includes("object") && prop.properties) {
    const off = !isSet(value) && t.includes("null");
    return (
      <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
        <legend className="field-label">
          <span className="label">{name}</span><Tip label={name} lines={tip} />
          {reset && <button type="button" className="reset" onClick={reset} title="Remove it from the file"
                            aria-label={`Remove ${name}`}>↺</button>}
        </legend>
        {problem && <small className="field-problem">{problem}</small>}
        {off ? (
          <div><span className="muted small">Off. </span>
            <button type="button" className="small-button" onClick={() => commit({})}>Turn on {name}</button></div>
        ) : (
          <div className="field-grid">
            {Object.entries(prop.properties).map(([k, p]) => (
              <Setting key={k} name={k} prop={p} value={value?.[k]} path={[...path, k]} ctx={ctx} />
            ))}
          </div>
        )}
      </fieldset>
    );
  }
  if (t.includes("object")) {
    return <KeyValues name={name} tip={tip} value={value && typeof value === "object" ? value : {}} path={path} ctx={ctx} reset={reset} problem={problem} />;
  }
  return null;
}

function TextLike({ id, name, prop, tip, value, reset, problem, commit, kind, suggestions }: {
  id: string; name: string; prop: SchemaProp; tip: string[]; value: Json; reset?: () => void; problem: string | null;
  commit: (v: Json | undefined) => void; kind: "text" | "number" | "flex";
  suggestions?: string[]; // an x-suggest field's names, offered as you type
}) {
  const shown = isSet(value) ? String(value) : "";
  const [local, setLocal] = useState(shown);
  useEffect(() => setLocal(shown), [shown]);
  // Out of range shows at once, before the server's checks come back.
  const n = Number(local);
  const range = kind === "number" && local !== "" && (
    !Number.isFinite(n) ? "should be a number"
      : prop.minimum !== undefined && n < prop.minimum ? `should be at least ${prop.minimum}`
      : prop.maximum !== undefined && n > prop.maximum ? `should be at most ${prop.maximum}` : null);
  const done = () => {
    if (local === shown) return;
    if (local.trim() === "") return commit(undefined);
    if (kind === "number") return commit(Number.isFinite(n) ? n : local);
    if (kind === "flex") return commit(/^\d+$/.test(local.trim()) ? Number(local) : local);
    commit(local);
  };
  const placeholder = isSet(prop.default) && prop.default !== "" ? show(prop.default) : prop.default === "" ? "worked out" : undefined;
  return (
    <Shell id={id} label={name} tip={tip} onReset={reset} problem={range ? `${name} ${range}.` : problem}>
      <input id={id} value={local} placeholder={placeholder} spellCheck={false} aria-invalid={!!range || !!problem}
             type={kind === "number" ? "number" : "text"} min={prop.minimum} max={prop.maximum}
             list={suggestions?.length ? `${id}-list` : undefined}
             onChange={(e) => setLocal(e.target.value)} onBlur={done}
             onKeyDown={(e) => { if (e.key === "Enter") done(); }} />
      {!!suggestions?.length && <datalist id={`${id}-list`}>{suggestions.map((s) => <option key={s} value={s} />)}</datalist>}
    </Shell>
  );
}

function Duration({ id, name, prop, tip, value, reset, problem, commit }: {
  id: string; name: string; prop: SchemaProp; tip: string[]; value: Json; reset?: () => void; problem: string | null;
  commit: (v: Json | undefined) => void;
}) {
  const units = prop["x-units"] ?? ["s", "m", "h", "d"];
  const parse = (v: unknown) => {
    const m = typeof v === "string" ? /^(\d+)([a-z]+)$/.exec(v) : null;
    return m && units.includes(m[2]) ? { n: m[1], unit: m[2] } : null;
  };
  const cur = parse(value);
  const def = parse(prop.default);
  const [n, setN] = useState(cur?.n ?? "");
  const [unit, setUnit] = useState(cur?.unit ?? def?.unit ?? units[0]);
  // Follow the file when it changes underneath (undo, another edit); cur is derived from value.
  useEffect(() => { setN(cur?.n ?? ""); if (cur) setUnit(cur.unit); }, [value]);
  if (isSet(value) && !cur) {
    // Something this control can't show, such as 1y5d: edit it as text.
    return <TextLike id={id} name={name} prop={prop} tip={tip} value={value} reset={reset} problem={problem} commit={commit} kind="text" />;
  }
  const send = (num: string, u: string) => {
    if (num.trim() === "") return isSet(value) ? commit(undefined) : undefined;
    if (!/^\d+$/.test(num.trim())) return;
    const next = `${Number(num)}${u}`;
    if (next !== value) commit(next);
  };
  return (
    <Shell id={id} label={name} tip={tip} onReset={reset} problem={problem}>
      <div className="duration">
        <input id={id} type="number" min={1} value={n} placeholder={def?.n} onChange={(e) => setN(e.target.value)}
               onBlur={() => send(n, unit)} onKeyDown={(e) => { if (e.key === "Enter") send(n, unit); }} />
        <select aria-label={`${name} unit`} value={unit}
                onChange={(e) => { setUnit(e.target.value); if (n !== "") send(n, e.target.value); }}>
          {units.map((u) => <option key={u} value={u}>{UNIT_NAMES[u] ?? u}</option>)}
        </select>
      </div>
    </Shell>
  );
}
const UNIT_NAMES: Record<string, string> = { s: "seconds", m: "minutes", h: "hours", d: "days", w: "weeks", y: "years" };

/** A list of strings as chips; Enter or a comma adds what's typed. */
export function Chips({ id, name, value, placeholder, onAdd, onRemove, suggestions }: {
  id: string; name: string; value: string[]; placeholder?: unknown; onAdd: (v: string) => void; onRemove: (i: number) => void;
  suggestions?: string[]; // offered while typing, leaving out the ones already there
}) {
  const [text, setText] = useState("");
  const listId = `${id}-suggestions`;
  const offered = (suggestions ?? []).filter((s) => !value.includes(s));
  const add = () => {
    const v = text.trim().replace(/,$/, "").trim();
    if (v) onAdd(v);
    setText("");
  };
  return (
    <div className="chips">
      {value.map((v, i) => (
        <span key={`${i}-${v}`} className="chip">
          <code>{String(v)}</code>
          <button type="button" aria-label={`Remove ${v} from ${name}`} onClick={() => onRemove(i)}>×</button>
        </span>
      ))}
      <input id={id} value={text} spellCheck={false} list={offered.length ? listId : undefined}
             placeholder={value.length ? "add…" : Array.isArray(placeholder) && placeholder.length ? `default: ${placeholder.join(", ")}` : "add…"}
             onChange={(e) => (e.target.value.endsWith(",") ? (setText(e.target.value), setTimeout(add)) : setText(e.target.value))}
             onBlur={() => text.trim() && add()}
             onKeyDown={(e) => {
               if (e.key === "Enter") { e.preventDefault(); add(); }
               else if (e.key === "Backspace" && text === "" && value.length) onRemove(value.length - 1);
             }} />
      {offered.length > 0 && <datalist id={listId}>{offered.map((s) => <option key={s} value={s} />)}</datalist>}
    </div>
  );
}

/** A list of choices (items with an enum) as ticks. Unset shows the default ticked; a change writes the whole list. */
function Choices({ id, name, prop, tip, value, reset, problem, commit }: {
  id: string; name: string; prop: SchemaProp; tip: string[]; value: Json; reset?: () => void; problem: string | null;
  commit: (v: Json | undefined) => void;
}) {
  const options: Json[] = prop.items!.enum!;
  const current: Json[] = Array.isArray(value) ? value : Array.isArray(prop.default) ? prop.default : [];
  return (
    <Shell label={name} tip={tip} onReset={reset} problem={problem} wide>
      <div className="choice-ticks" role="group" aria-label={name} id={id}>
        {options.map((o) => (
          <label key={String(o)} className="entry-check">
            <input type="checkbox" checked={current.includes(o)}
                   onChange={(e) => commit(choiceList(options, current, o, e.target.checked))} /> {String(o)}
          </label>
        ))}
        {/* Values the file has that aren't choices stay, for the checks to name. */}
        {current.filter((v) => !options.includes(v)).map((v) => <code key={String(v)} className="muted">{String(v)}</code>)}
      </div>
      {!isSet(value) && <small className="muted">The default{current.length ? "" : ": none"}.</small>}
    </Shell>
  );
}

/** The list after ticking or unticking one choice: in the schema's order, keeping values that aren't choices at the end. */
export function choiceList(options: Json[], current: Json[], option: Json, on: boolean): Json[] {
  const picked = new Set(current.filter((v) => v !== option));
  if (on) picked.add(option);
  return [...options.filter((o) => picked.has(o)), ...current.filter((v) => !options.includes(v) && v !== option)];
}

/** true, false, or a mapping of its settings (an openbao host's pki): a switch, and the
 * settings once they're wanted. Setting one turns true into the mapping; Reset goes back. */
function OnOrSettings({ name, prop, tip, value, path, ctx, reset, problem }: {
  name: string; prop: SchemaProp; tip: string[]; value: Json; path: Path; ctx: Ctx; reset?: () => void; problem: string | null;
}) {
  const mapping = !!value && typeof value === "object" && !Array.isArray(value);
  const on = mapping || (isSet(value) ? value === true : prop.default === true);
  return (
    <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
      <legend className="field-label">
        <span className="label">{name}</span><Tip label={name} lines={tip} />
        {reset && <button type="button" className="reset" onClick={reset} title="Remove it from the file" aria-label={`Remove ${name}`}>↺</button>}
      </legend>
      {problem && <small className="field-problem">{problem}</small>}
      <label className="toggle">
        <input type="checkbox" role="switch" checked={on} onChange={(e) => ctx.onChange([set(path, e.target.checked)])} />
        <span>{on ? "on" : "off"}{!isSet(value) && <span className="muted"> (default)</span>}</span>
      </label>
      {on && !mapping && (
        <div><span className="muted small">With its defaults. </span>
          <button type="button" className="small-button" onClick={() => ctx.onChange([set(path, {})])}>Change its settings</button></div>
      )}
      {mapping && (
        <>
          <div className="field-grid">
            {Object.entries(prop.properties!).map(([k, p]) => (
              <Setting key={k} name={k} prop={p} value={value[k]} path={[...path, k]} ctx={ctx} />
            ))}
          </div>
          {Object.keys(value).length === 0 && (
            <button type="button" className="link-button" onClick={() => ctx.onChange([set(path, true)])}>Back to just on</button>
          )}
        </>
      )}
    </fieldset>
  );
}

/** A list of mappings: one sub-form per item, with add, remove and reorder. */
function ObjectList({ name, prop, tip, value, path, ctx, reset, problem }: {
  name: string; prop: SchemaProp; tip: string[]; value: Json; path: Path; ctx: Ctx; reset?: () => void; problem: string | null;
}) {
  const items: Json[] = Array.isArray(value) ? value : [];
  const props = prop.items!.properties!;
  const title = (item: Json, i: number) => item?.name ?? item?.job ?? item?.schema ?? item?.database ?? `item ${i + 1}`;
  const swap = (i: number, j: number) => ctx.onChange([set([...path, i], items[j]), set([...path, j], items[i])]);
  return (
    <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
      <legend className="field-label">
        <span className="label">{name}</span><Tip label={name} lines={tip} />
        {reset && <button type="button" className="reset" onClick={reset} title="Remove the list from the file"
                          aria-label={`Remove ${name}`}>↺</button>}
      </legend>
      {problem && <small className="field-problem">{problem}</small>}
      {items.length === 0 && <p className="muted small">None.</p>}
      {items.map((item, i) => (
        <div key={i} className="subcard">
          <div className="subcard-head">
            <strong>{String(title(item, i))}</strong>
            <span className="actions">
              <button type="button" className="small-button" disabled={i === 0} onClick={() => swap(i, i - 1)}
                      aria-label={`Move ${title(item, i)} up`}>↑</button>
              <button type="button" className="small-button" disabled={i === items.length - 1} onClick={() => swap(i, i + 1)}
                      aria-label={`Move ${title(item, i)} down`}>↓</button>
              <button type="button" className="small-button danger" onClick={() => ctx.onChange([del([...path, i])])}
                      aria-label={`Remove ${title(item, i)}`}>Remove</button>
            </span>
          </div>
          <div className="field-grid">
            {Object.entries(props).map(([k, p]) => (
              <Setting key={k} name={k} prop={p} value={item?.[k]} path={[...path, i, k]} ctx={ctx} />
            ))}
          </div>
        </div>
      ))}
      <button type="button" className="small-button" onClick={() => ctx.onChange([{ op: "append", path, value: {} }])}>
        Add to {name}
      </button>
    </fieldset>
  );
}

// Lists of entries in kinds (x-kinds): a workstation's tools
// (docs/plans/GITHUB-TOOLS.md, "Web UI: the tools form in the host panel").

/** What the add row offers: a kind, and for github and gitea, a release or a checkout. */
export const TOOL_CHOICES: { id: string; kind: string; source?: boolean; label: string; name: string }[] = [
  { id: "npm", kind: "npm", label: "npm", name: "package, such as typescript" },
  { id: "uv", kind: "uv", label: "uv", name: "package, such as ruff" },
  { id: "curl", kind: "curl", label: "curl", name: "https:// URL of an install script" },
  { id: "github", kind: "github", label: "GitHub release", name: "owner/repo, such as BurntSushi/ripgrep" },
  { id: "github-source", kind: "github", source: true, label: "GitHub source", name: "owner/repo" },
  { id: "gitea", kind: "gitea", label: "Gitea release", name: "owner/repo on the Gitea" },
  { id: "gitea-source", kind: "gitea", source: true, label: "Gitea source", name: "owner/repo on the Gitea" },
];

/** The one kind an entry has (the key naming it), or null with none or several. */
export function toolKind(item: Json, kinds: Record<string, ToolKind>): string | null {
  const found = typeof item === "object" && item && !Array.isArray(item) ? Object.keys(kinds).filter((k) => k in item) : [];
  return found.length === 1 ? found[0] : null;
}

/** Why the form can't edit an entry, or null: a kind of its own, and only that kind's keys. */
export function toolMisfit(item: Json, kinds: Record<string, ToolKind>): string | null {
  const kind = toolKind(item, kinds);
  if (!kind) return `It needs exactly one of ${Object.keys(kinds).join(", ")}.`;
  const extra = Object.keys(item).filter((k) => !(k in kinds[kind].properties));
  return extra.length ? `A ${kind} tool doesn't take ${extra.join(", ")}.` : null;
}

/** An argv list as one line, quoting what has spaces or quotes, so its order and arguments show. */
export function runLine(argv: unknown[]): string {
  return argv.map((a) => {
    const s = String(a);
    return s === "" || /[\s'"\\$`]/.test(s) ? `'${s.replace(/'/g, `'\\''`)}'` : s;
  }).join(" ");
}

/** A tool's card heading: kind, name, what it's pinned to, and its commands, such as
 * "GitHub · BurntSushi/ripgrep @14.1.1 → rg". */
export function toolSummary(item: Json, kinds: Record<string, ToolKind>): string {
  const kind = toolKind(item, kinds);
  if (!kind) return "Unknown kind";
  const label = (kinds[kind].label ?? kind) + (item.source === true ? " source" : "");
  const pin = item.version ?? item.ref;
  const from = item.repo ? ` from ${item.server ? `${item.server}:` : ""}${item.repo}` : "";
  const on = kind === "gitea" && item.server ? ` on ${item.server}` : "";
  const bin = Array.isArray(item.bin) && item.bin.length ? ` → ${item.bin.map((b: unknown) => String(b).split("/").pop()).join(", ")}` : "";
  return `${label} · ${String(item[kind])}${from}${on}${isSet(pin) ? ` @${pin}` : ""}${bin}`;
}

/** The entry the add row appends: {<kind>: <name>}, with source: true for a checkout. */
export function newTool(choiceId: string, name: string): Json {
  const choice = TOOL_CHOICES.find((c) => c.id === choiceId)!;
  return choice.source ? { [choice.kind]: name, source: true } : { [choice.kind]: name };
}

/** The reach: entry the checks ask for in a message ("Add {host: home.gitea, port: 3000} to its reach:"), or null. */
export function reachAsked(message: string | null): { host: string; port: number } | null {
  const m = message ? /Add \{host: ([A-Za-z0-9.-]+), port: (\d+)\} to its reach:/.exec(message) : null;
  return m ? { host: m[1], port: Number(m[2]) } : null;
}

/** Kinds whose tools run code from their source on the VM, as the user. */
const RUNS_CODE = ["curl", "github", "gitea"];

/** A list whose items come in kinds (x-kinds), such as settings.tools: added by kind, each a card with its
 * kind's fields. An entry the form can't show (two kinds, or a key its kind doesn't take) is read-only. */
function KindList({ name, kinds, tip, value, path, ctx, reset, problem }: {
  name: string; kinds: Record<string, ToolKind>; tip: string[]; value: Json; path: Path; ctx: Ctx; reset?: () => void;
  problem: string | null;
}) {
  const items: Json[] = Array.isArray(value) ? value : [];
  const choices = TOOL_CHOICES.filter((c) => c.kind in kinds);
  const [choice, setChoice] = useState(choices[0]?.id ?? "");
  const [text, setText] = useState("");
  const addId = useId();
  const swap = (i: number, j: number) => ctx.onChange([set([...path, i], items[j]), set([...path, j], items[i])]);
  const add = () => {
    const v = text.trim();
    if (!v) return;
    ctx.onChange([Array.isArray(value) ? { op: "append", path, value: newTool(choice, v) } : set(path, [newTool(choice, v)])]);
    setText("");
  };
  const user = typeof ctx.settings?.user === "string" ? ctx.settings.user : "the user";
  const placeholder = choices.find((c) => c.id === choice)?.name;
  return (
    <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
      <legend className="field-label">
        <span className="label">{name}</span><Tip label={name} lines={tip} />
        {reset && <button type="button" className="reset" onClick={reset} title="Remove the list from the file"
                          aria-label={`Remove ${name}`}>↺</button>}
      </legend>
      {problem && <small className="field-problem">{problem}</small>}
      {items.length === 0 && <p className="muted small">None.</p>}
      {items.map((item, i) => {
        const at = [...path, i];
        const kind = toolKind(item, kinds);
        const misfit = toolMisfit(item, kinds);
        const summary = toolSummary(item, kinds);
        const entryProblem = problemAt(ctx.problems, at);
        const props = kind ? kinds[kind].properties : {};
        const fromRepo = isSet(item?.repo);
        // ref and server only mean something with repo: on npm and uv tools.
        const shown = Object.entries(props).filter(([k, p]) =>
          isSet(item?.[k]) || ((kind !== "npm" && kind !== "uv") || !["ref", "server"].includes(k) || fromRepo) && applies(p, item, props));
        const serverProblem = problemAt(ctx.problems, [...at, "server"]);
        const reach = reachAsked(serverProblem);
        const reachList: Json[] = Array.isArray(ctx.host?.reach) ? ctx.host.reach : [];
        const hasReach = reach && reachList.some((r) => r?.host === reach.host && Number(r?.port) === reach.port);
        return (
          <div key={i} className={`subcard tool-card${entryProblem ? " has-problem" : ""}`}>
            <div className="subcard-head">
              <span className="tool-title">
                {kind && <span className="badge">{kinds[kind].label}{item.source === true ? " source" : ""}</span>}
                <code>{summary.split(" · ").slice(1).join(" · ") || summary}</code>
              </span>
              <span className="actions">
                <button type="button" className="small-button" disabled={i === 0} onClick={() => swap(i, i - 1)}
                        aria-label={`Move ${summary} up`}>↑</button>
                <button type="button" className="small-button" disabled={i === items.length - 1} onClick={() => swap(i, i + 1)}
                        aria-label={`Move ${summary} down`}>↓</button>
                <button type="button" className="small-button danger" onClick={() => ctx.onChange([del(at)])}
                        aria-label={`Remove ${summary}`}>Remove</button>
              </span>
            </div>
            {entryProblem && <small className="field-problem" role="status">{entryProblem}</small>}
            {misfit ? (
              <div className="tool-misfit">
                <pre className="snippet">{JSON.stringify(item)}</pre>
                <p className="muted small">{misfit} The form can't edit it: change it in the YAML tab. It stays in the file as it is.</p>
              </div>
            ) : (
              <>
                {kind && RUNS_CODE.includes(kind) && (
                  <p className="muted small">Runs code from this source as <code>{user}</code> on every deploy that installs it.</p>
                )}
                {Array.isArray(item?.run) && item.run.length > 0 && (
                  <p className="small">run: <code>{runLine(item.run)}</code></p>
                )}
                <div className="field-grid">
                  {shown.map(([k, p]) => (
                    <Setting key={k} name={k} prop={p} value={item?.[k]} path={[...at, k]} ctx={ctx} />
                  ))}
                </div>
                {reach && !hasReach && ctx.hostPath && (
                  <p className="small">
                    <button type="button" className="small-button"
                            onClick={() => ctx.onChange([Array.isArray(ctx.host?.reach)
                              ? { op: "append", path: [...ctx.hostPath!, "reach"], value: reach }
                              : set([...ctx.hostPath!, "reach"], [reach])])}>
                      Add reach
                    </button>{" "}
                    <span className="muted">adds <code>{`{host: ${reach.host}, port: ${reach.port}}`}</code> to this host's reach:</span>
                  </p>
                )}
              </>
            )}
          </div>
        );
      })}
      <div className="tool-add">
        <select aria-label={`Kind of ${name} entry`} value={choice} onChange={(e) => setChoice(e.target.value)}>
          {choices.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
        </select>
        <input id={addId} value={text} placeholder={placeholder} spellCheck={false} aria-label={`New ${name} entry's name`}
               onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
        <button type="button" className="small-button" disabled={!text.trim()} onClick={add}
                title={text.trim() ? undefined : "Type the name first"}>Add</button>
      </div>
    </fieldset>
  );
}

/** A host entry's data disks: data_disks:, or data_disk: as a list of one. */
export function hostDisks(host: Json): Json[] {
  return Array.isArray(host?.data_disks) ? host.data_disks : host?.data_disk ? [host.data_disk] : [];
}

/** The edits that add a disk: data_disk: for the first, and the list form from the second on. */
export function addDiskChanges(host: Json, path: Path): Change[] {
  const disks = hostDisks(host);
  const fresh = { storage: "local-lvm" };
  if (disks.length === 0) return [set([...path, "data_disk"], fresh)];
  if (!Array.isArray(host?.data_disks)) return [del([...path, "data_disk"]), set([...path, "data_disks"], [disks[0], fresh])];
  return [{ op: "append", path: [...path, "data_disks"], value: fresh }];
}

/** The edits that delete the last disk's entry, back to data_disk: when one is left. */
export function deleteLastDiskChanges(host: Json, path: Path): Change[] {
  const disks = hostDisks(host);
  if (!Array.isArray(host?.data_disks)) return [del([...path, "data_disk"])];
  if (disks.length === 2) return [del([...path, "data_disks"]), set([...path, "data_disk"], disks[0])];
  return [del([...path, "data_disks", disks.length - 1])];
}

/**
 * A host's data disks (docs/plans/completed/DATA-DISK.md): data_disk: while there is one, data_disks: once there are more. A disk's
 * slot is its place in the list, so a disk is marked remove: true rather than taken out; only the last entry can be deleted.
 */
export function DataDisks({ host, path, type, schemas, onChange, problems }: {
  host: Json; path: Path; type: string; schemas: Schemas; onChange: (changes: Change[]) => void; problems: string[];
}) {
  const listed = Array.isArray(host?.data_disks);
  const disks = hostDisks(host);
  const at = (i: number): Path => (listed ? [...path, "data_disks", i] : [...path, "data_disk"]);
  const service = schemas.data_disk_mounts?.[type];
  const fallback = schemas.data_disk_default_mount ?? "/data";
  const max = schemas.data_disks_max ?? 8;
  const required = (schemas.data_disk_types ?? []).includes(type);
  const problem = problems.find((m) => /\bdata_disks?\b/.test(m)) ?? null;
  const add = () => onChange(addDiskChanges(host, path));
  const deleteLast = () => onChange(deleteLastDiskChanges(host, path));
  const tip = [
    service ? `The first disk is where a ${type} keeps its data, at ${service}. It can grow but can't be removed.`
      : `The first disk is mounted at ${fallback} unless it names a mount.`,
    "Every later disk needs a mount. Changing a deployed disk's mount needs a restart: deploy with Move data disk mounts.",
  ];
  return (
    <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
      <legend className="field-label"><span className="label">data disks</span><Tip label="data disks" lines={tip} /></legend>
      {problem && <small className="field-problem">{problem}</small>}
      {disks.length === 0 && (
        <p className="muted small">{required ? `None. A ${type} host needs one for its data.` : "None."}</p>
      )}
      {disks.map((disk, i) => {
        const isService = i === 0 && !!service;
        const removing = disk?.remove === true;
        const commit = (key: string) => (v: Json | undefined) =>
          onChange([v === undefined ? del([...at(i), key]) : set([...at(i), key], v)]);
        const mountHelp = isService
          ? `Where it is mounted. Empty: ${service}. Anywhere else, it is also bound onto ${service}, where the ${type} looks.`
          : i === 0 ? `Where it is mounted. Empty: ${fallback}.` : "Where it is mounted. Needed for every disk after the first.";
        return (
          <div key={i} className={`subcard${removing ? " removing" : ""}`}>
            <div className="subcard-head">
              <span className="disk-title">
                <strong>scsi{i + 1}</strong>
                {isService && <span className="muted small">where a {type} keeps its data</span>}
                {removing && <span className="badge warn">to remove</span>}
              </span>
              <span className="actions">
                {!isService && (removing
                  ? <button type="button" className="small-button" onClick={() => onChange([del([...at(i), "remove"])])}
                            title="Keep the disk: takes remove: true out">Keep</button>
                  : <button type="button" className="small-button danger" onClick={() => onChange([set([...at(i), "remove"], true)])}
                            title="Marks it remove: true. Remove data disks then deletes it and what is on it.">Mark for removal</button>)}
                {i === disks.length - 1 && !(i === 0 && required) && (
                  <button type="button" className="small-button" onClick={deleteLast}
                          title="Deletes the entry from the file. Only for a disk never deployed, or one already removed: a deploy stops while a disk the file doesn't list is still attached.">
                    Delete entry
                  </button>
                )}
              </span>
            </div>
            {removing ? (
              <p className="muted small">
                Marked <code>remove: true</code>: deleted with what is on it when Remove data disks runs. The entry stays so
                the disks after it keep their slots. Deploys stop until it is removed.
              </p>
            ) : (
              <div className="field-grid">
                <Field spec={{ label: "size_gb", kind: "int", required: true, help: "Its size in GB. It can grow, never shrink." }}
                       value={disk?.size_gb} onCommit={commit("size_gb")} />
                <Field spec={{ label: "storage", kind: "text", required: true, placeholder: "local-lvm", help: "The Proxmox storage it goes on." }}
                       value={disk?.storage} onCommit={commit("storage")} />
                <Field spec={{ label: "mount", kind: "text", placeholder: i === 0 ? service ?? fallback : "required", help: mountHelp }}
                       value={disk?.mount} onCommit={commit("mount")} />
              </div>
            )}
          </div>
        );
      })}
      <button type="button" className="small-button" onClick={add} disabled={disks.length >= max}
              title={disks.length >= max ? `A host has at most ${max} data disks.` : undefined}>
        Add disk
      </button>
    </fieldset>
  );
}

/** The changes for one swap: key set to v (undefined to clear it). Clearing size_mb takes swap: out. */
export function swapChanges(host: Json, path: Path, key: string, v: Json | undefined): Change[] {
  const swap = host?.swap && typeof host.swap === "object" ? host.swap : null;
  if (key === "size_mb" && v === undefined) return swap ? [del([...path, "swap"])] : [];
  if (!swap) return v === undefined ? [] : [set([...path, "swap"], { [key]: v })];
  return [v === undefined ? del([...path, "swap", key]) : set([...path, "swap", key], v)];
}

/**
 * A host's swap (docs/plans/completed/SWAP.md): swap: {size_mb, kind, swappiness}. Empty size means no
 * swap, and takes the whole entry out; kind and swappiness only show once there is a size. Not offered on
 * the types that refuse it (k3s nodes).
 */
export function Swap({ host, path, onChange, problems }: {
  host: Json; path: Path; onChange: (changes: Change[]) => void; problems: string[];
}) {
  const swap = host?.swap && typeof host.swap === "object" ? host.swap : null;
  const problem = problems.find((m) => /\bswap\b/.test(m)) ?? null;
  const commit = (key: string) => (v: Json | undefined) => {
    const changes = swapChanges(host, path, key, v);
    if (changes.length) onChange(changes);
  };
  const tip = [
    "A swap file, /swapfile on the root disk, or zram: compressed swap in the VM's own memory.",
    "A deploy checks a new or larger file fits on the root disk, and turns swap off only when what it holds fits in memory.",
    "Swap doesn't replace enough memory_mb: a host that swaps all the time is slow.",
  ];
  return (
    <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
      <legend className="field-label"><span className="label">swap</span><Tip label="swap" lines={tip} /></legend>
      {problem && <small className="field-problem">{problem}</small>}
      <div className="field-grid">
        <Field spec={{ label: "size_mb", kind: "int", placeholder: "no swap", help: "Its size in MB, 256 to 65536. Empty: no swap." }}
               value={swap?.size_mb} onCommit={commit("size_mb")} />
        {swap && (
          <>
            <Field spec={{ label: "kind", kind: "select", options: ["file", "zram"], placeholder: "file",
                           help: "file: /swapfile on the root disk. zram: compressed, in memory." }}
                   value={swap.kind} onCommit={commit("kind")} />
            <Field spec={{ label: "swappiness", kind: "int", placeholder: "60", help: "vm.swappiness, 0 to 200. Lower swaps later." }}
                   value={swap.swappiness} onCommit={commit("swappiness")} />
          </>
        )}
      </div>
    </fieldset>
  );
}

/** A mapping of names to text, such as environment variables. */
function KeyValues({ name, tip, value, path, ctx, reset, problem }: {
  name: string; tip: string[]; value: Record<string, Json>; path: Path; ctx: Ctx; reset?: () => void; problem: string | null;
}) {
  const [key, setKey] = useState("");
  const [val, setVal] = useState("");
  const add = () => {
    if (!key.trim()) return;
    ctx.onChange([set([...path, key.trim()], val)]);
    setKey(""); setVal("");
  };
  return (
    <fieldset className={`subform field wide${problem ? " has-problem" : ""}`}>
      <legend className="field-label">
        <span className="label">{name}</span><Tip label={name} lines={tip} />
        {reset && <button type="button" className="reset" onClick={reset} title="Remove it from the file" aria-label={`Remove ${name}`}>↺</button>}
      </legend>
      {problem && <small className="field-problem">{problem}</small>}
      <div className="kv">
        {Object.entries(value).map(([k, v]) => (
          <KeyValueRow key={k} k={k} v={v} onCommit={(nv) => ctx.onChange([set([...path, k], nv)])}
                       onRemove={() => ctx.onChange([del([...path, k])])} />
        ))}
        <div className="kv-row">
          <input aria-label={`New ${name} name`} placeholder="name" value={key} spellCheck={false} onChange={(e) => setKey(e.target.value)} />
          <input aria-label={`New ${name} value`} placeholder="value" value={val} spellCheck={false} onChange={(e) => setVal(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter") add(); }} />
          <button type="button" className="small-button" onClick={add} disabled={!key.trim()}>Add</button>
        </div>
      </div>
    </fieldset>
  );
}

/** What a key-value row's text goes back as: a number or true/false when the value was one and still reads as one. */
export function keptType(before: Json, text: string): Json {
  if (typeof before === "number" && text.trim() !== "" && Number.isFinite(Number(text))) return Number(text);
  if (typeof before === "boolean" && (text === "true" || text === "false")) return text === "true";
  return text;
}

function KeyValueRow({ k, v, onCommit, onRemove }: { k: string; v: Json; onCommit: (v: Json) => void; onRemove: () => void }) {
  const [local, setLocal] = useState(String(v ?? ""));
  useEffect(() => setLocal(String(v ?? "")), [v]);
  const send = () => { if (local !== String(v ?? "")) onCommit(keptType(v, local)); };
  return (
    <div className="kv-row">
      <code>{k}</code>
      <input aria-label={k} value={local} spellCheck={false} onChange={(e) => setLocal(e.target.value)}
             onBlur={send} onKeyDown={(e) => { if (e.key === "Enter") send(); }} />
      <button type="button" className="small-button" aria-label={`Remove ${k}`} onClick={onRemove}>×</button>
    </div>
  );
}

/** Whether a setting applies, from its x-visible-if and the settings around it (or their defaults). */
function applies(prop: SchemaProp, settings: Json, props: Record<string, SchemaProp>) {
  const when = prop["x-visible-if"];
  if (!when) return true;
  return Object.entries(when).every(([k, want]) => (settings?.[k] ?? props[k]?.default) === want);
}

/** A host's own fields and its type's settings. Changes go to onChange as edits at paths in the file. */
/** A template: field's choices: each declared template, labelled with its release. */
export function templateSpec(schemas: Schemas, fallback: string | null | undefined, help: string, current?: Json): FieldSpec {
  const names = (schemas.templates ?? []).map((t) => t.name);
  // A name the file has that isn't declared stays choosable, so the field shows it (the checks flag it).
  if (typeof current === "string" && current && !names.includes(current)) names.push(current);
  return { label: "template", kind: "select", options: names, placeholder: fallback || "none declared", help };
}

/** Names for a postgres host's x-suggest fields, from the catalogue of its
 * template's release (else the newest) and its major version
 * (docs/plans/completed/PG-EXTENSIONS.md, 3.7). The SQL names are contrib's and
 * those of the packages it lists. */
export function pgSuggestions(schemas: Schemas, settings: Json, props: Record<string, SchemaProp>,
                              template?: string): Record<string, string[]> {
  const byRelease = schemas.postgres_extensions ?? {};
  const name = template || schemas.default_template;
  const release = schemas.templates?.find((t) => t.name === name)?.release;
  const newest = Object.keys(byRelease).sort().pop();
  const catalogue = byRelease[release && byRelease[release] ? release : newest ?? ""];
  const entry = catalogue?.[String(settings?.version ?? props.version?.default ?? "")];
  if (!entry) return {};
  const listed: string[] = Array.isArray(settings?.extensions) ? settings.extensions : [];
  const sql = new Set([...listed.flatMap((p) => entry.sql[p] ?? []), ...entry.contrib]);
  sql.delete("plpgsql"); // every database has it already
  return { "postgres-packages": entry.packages, "postgres-sql": [...sql].sort() };
}

/** A block of the file other than a host's settings, such as the network's
 * dmz: or the router's settings.vpn (docs/plans/NETWORK-FEATURES-UI.md): its
 * schema's settings at path, as HostFields draws a host's. keys: only these. */
export function BlockFields({ props, values, path, onChange, problems = [], keys, suggestions = {} }: {
  props: Record<string, SchemaProp>;
  values: Json;
  path: Path;
  onChange: (changes: Change[]) => void;
  problems?: string[];
  keys?: string[];
  suggestions?: Record<string, string[]>; // names for x-suggest fields, by hint
}) {
  const [advanced, setAdvanced] = useState(false);
  const settings = values ?? {};
  const ctx: Ctx = { settings, hosts: [], problems, onChange, suggestions };
  const entries = Object.entries(props).filter(([k, p]) => supported(p) && (!keys || keys.includes(k)));
  const shown = entries.filter(([k, p]) => isSet(settings[k]) || advanced || !p["x-advanced"]);
  const hidden = entries.length - shown.length;
  return (
    <>
      <div className="field-grid">
        {shown.map(([key, prop]) => <Setting key={key} name={key} prop={prop} value={settings[key]} path={[...path, key]} ctx={ctx} />)}
      </div>
      {(hidden > 0 || advanced) && (
        <button type="button" className="link-button" onClick={() => setAdvanced(!advanced)} aria-expanded={advanced}>
          {advanced ? "Hide advanced settings" : `Show advanced settings (${hidden})`}
        </button>
      )}
    </>
  );
}

export function HostFields({ index, host, schemas, netType, netTemplate, onChange, problems = [], hosts = [], upstream, skip = [] }: {
  skip?: string[]; // settings shown elsewhere: the router's vpn, in the VPN's panel
  index: number;
  host: Json;
  schemas: Schemas;
  netType: string;
  netTemplate?: string; // the network's template:, which the host takes when it has none
  onChange: (changes: Change[]) => void;
  problems?: string[]; // the checks' messages about this host, shown at their fields
  hosts?: Json[]; // the network's hosts, for settings that name one
  upstream?: string; // an isolated network's upstream, whose hosts x-upstream fields offer
}) {
  const [advanced, setAdvanced] = useState(false);
  const [upstreamHosts, setUpstreamHosts] = useState<Json[]>([]);
  const path = ["hosts", index];
  const setAt = (sub: Path) => (value: Json | undefined) =>
    onChange([value === undefined ? del([...path, ...sub]) : set([...path, ...sub], value)]);
  const type: string = host?.type ?? "";
  const schema = schemas.settings[type];
  const props = schema?.properties ?? {};
  const settings = host?.settings ?? {};
  // Only a schema with an x-upstream field needs the upstream's hosts: fetched once, when it's shown.
  const wantsUpstream = !!upstream && JSON.stringify(schema ?? {}).includes('"x-upstream"');
  useEffect(() => {
    if (!wantsUpstream) return;
    let live = true;
    api.networks().then((o) => { if (live) setUpstreamHosts(o.networks.find((n) => n.name === upstream)?.hosts ?? []); })
      .catch(() => { if (live) setUpstreamHosts([]); });
    return () => { live = false; };
  }, [wantsUpstream, upstream]);
  const ctx: Ctx = { settings, hosts, problems, onChange, host, hostPath: path, upstream, upstreamHosts,
                     suggestions: type === "postgres" ? pgSuggestions(schemas, settings, props, host?.template ?? netTemplate) : {} };
  const entries = Object.entries(props).filter(([k, p]) => supported(p) && !skip.includes(k));
  const shown = entries.filter(([k, p]) => isSet(settings[k]) || (applies(p, settings, props) && (advanced || !p["x-advanced"])));
  // The host's own advanced field: template (docs/plans/completed/NIXOS-TEMPLATES.md, 3.3).
  const templateHidden = !isSet(host?.template) && !advanced;
  // skip_release_check too: it's for a host held back on an old release on purpose.
  const releaseHidden = !isSet(host?.skip_release_check) && !advanced;
  const hiddenAdvanced = entries.filter(([k, p]) => p["x-advanced"] && !isSet(settings[k]) && applies(p, settings, props)).length
    + (!isSet(host?.template) ? 1 : 0) + (!isSet(host?.skip_release_check) ? 1 : 0);
  const aliases: string[] = Array.isArray(host?.aliases) ? host.aliases.map(String) : [];
  const aliasId = useId();
  const fallback = netTemplate ? `${netTemplate}, the network's` : schemas.default_template;
  const complex = Object.entries(props).filter(([k, p]) => !supported(p) && !skip.includes(k));
  const extra = Object.keys(settings).filter((k) => !props[k]);
  const hostProblem = (key: string) => {
    const m = problems.find((p) => new RegExp(`\\b${key}\\b`).test(p) && !p.includes("settings."));
    return m ?? null;
  };
  return (
    <>
      <div className="field-grid">
        <Field spec={{ label: "name", kind: "text", required: true, help: "The VM's name, unique on the network." }}
               value={host?.name} onCommit={setAt(["name"])} />
        <Field spec={{ label: "vm_id", kind: "int", required: true, help: "Its Proxmox VM ID, unique on the Proxmox node." }}
               value={host?.vm_id} onCommit={setAt(["vm_id"])} problem={hostProblem("vm_id")} />
        <Field spec={{ label: "ip", kind: "text", required: true, help: "Its address, in the network's subnet (or the DMZ's)." }}
               value={host?.ip} onCommit={setAt(["ip"])} problem={hostProblem("ip")} />
        {type === "router" ? (
          <Field spec={{ label: "wan_ip", kind: "text", help: "On the upstream network" }} value={host?.wan_ip} onCommit={setAt(["wan_ip"])} />
        ) : (
          <Field spec={{ label: "zone", kind: "select", options: ["lan", "dmz"], placeholder: "lan", help: "dmz puts it on the network's DMZ." }}
                 value={host?.zone} onCommit={setAt(["zone"])} />
        )}
        <Field spec={{ label: "cpu", kind: "select", options: CPU_TYPES, help: "The CPU type Proxmox gives the VM. Empty: the project default." }}
               value={host?.cpu ?? ""} onCommit={(v) => setAt(["cpu"])(v === "" ? undefined : v)} />
        <Field spec={{ label: "cores", kind: "int", placeholder: "the template's", help: "CPU cores. Empty: the template's." }}
               value={host?.cores} onCommit={setAt(["cores"])} />
        <Field spec={{ label: "memory_mb", kind: "int", placeholder: "the template's", help: "Memory in MB. Empty: the template's." }}
               value={host?.memory_mb} onCommit={setAt(["memory_mb"])} />
        <Field spec={{ label: "full_clone", kind: "bool", placeholder: "false", help: "A full copy of the template instead of a linked clone." }}
               value={host?.full_clone} onCommit={setAt(["full_clone"])} />
        {netType === "home" && (
          <Field spec={{ label: "core", kind: "bool", placeholder: "false", help: "Never deleted with its network (OpenBao, git)" }}
                 value={host?.core} onCommit={setAt(["core"])} />
        )}
        {(netType === "home" || aliases.length > 0) && (
          <Shell id={aliasId} label="aliases" wide problem={hostProblem("aliases")}
                 tip={["More names for it, each <alias>.home.arpa, such as git for a gitea host. Each goes in its TLS and SSH host certificates; add a DNS record for each on your home router.",
                       "A new or changed name needs the network's OpenBao deployed first. Only on home networks."]}>
            <Chips id={aliasId} name="aliases" value={aliases}
                   onAdd={(a) => onChange([Array.isArray(host?.aliases) ? { op: "append", path: [...path, "aliases"], value: a } : set([...path, "aliases"], [a])])}
                   onRemove={(i) => onChange([aliases.length > 1 ? del([...path, "aliases", i]) : del([...path, "aliases"])])} />
          </Shell>
        )}
        {type !== "transit_gateway" && (
          <DataDisks host={host} path={path} type={type} schemas={schemas} onChange={onChange} problems={problems} />
        )}
        {!(schemas.swap_refused_types ?? []).includes(type) && (
          <Swap host={host} path={path} onChange={onChange} problems={problems} />
        )}
        {!templateHidden && (
          <Field spec={templateSpec(schemas, fallback,
                   "The NixOS template it's cloned from, or, once its VM exists, the one it should run. Changing it on a host that exists needs a move.",
                   host?.template)}
                 value={host?.template ?? ""} onCommit={(v) => setAt(["template"])(v === "" ? undefined : v)}
                 problem={hostProblem("template")} />
        )}
        {!releaseHidden && (
          <Field spec={{ label: "skip_release_check", kind: "bool", placeholder: "false",
                         help: "Don't stop a deploy when its template is more than one NixOS release behind the newest: for a host kept on an old release on purpose." }}
                 value={host?.skip_release_check} onCommit={setAt(["skip_release_check"])} problem={hostProblem("skip_release_check")} />
        )}
      </div>
      {schema && entries.length > 0 && (
        <>
          <h4>settings</h4>
          {schema.description && <p className="muted small">{schema.description}</p>}
          <div className="field-grid">
            {shown.map(([key, prop]) => (
              <Setting key={key} name={key} prop={prop} value={settings[key]} path={[...path, "settings", key]} ctx={ctx} />
            ))}
          </div>
        </>
      )}
      {(hiddenAdvanced > 0 || advanced) && (
        <button type="button" className="link-button" onClick={() => setAdvanced(!advanced)} aria-expanded={advanced}>
          {advanced ? "Hide advanced settings" : `Show advanced settings (${hiddenAdvanced})`}
        </button>
      )}
      {complex.length > 0 && (
        <p className="muted small">
          Only in the YAML tab: {complex.map(([k]) => <code key={k}>{k}</code>).reduce((a, b) => <>{a}, {b}</>)}.
        </p>
      )}
      {extra.length > 0 && (
        <div className="other-values">
          <h4>Other values (from the file)</h4>
          <p className="muted small">Not settings of a {type} host, so the deploy ignores them. They stay in the file as they are.</p>
          <dl className="facts">
            {extra.map((k) => <FactRow key={k} k={k} v={settings[k]} />)}
          </dl>
        </div>
      )}
    </>
  );
}

const FactRow = ({ k, v }: { k: string; v: Json }) => (
  <><dt><code>{k}</code></dt><dd><code>{typeof v === "string" ? v : JSON.stringify(v)}</code></dd></>
);

export function DiffView({ diff }: { diff: string }) {
  if (!diff) return <p className="muted">No changes.</p>;
  return (
    <pre className="yaml diff">
      {diff.split("\n").map((line, i) => (
        <span key={i} className={line.startsWith("+") && !line.startsWith("+++") ? "add"
          : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : undefined}>
          {line}
        </span>
      ))}
    </pre>
  );
}
