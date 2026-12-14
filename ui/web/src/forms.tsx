// Form fields for network files: one control per setting, built from the
// host types' JSON Schemas in networks/schema/ (GET /api/schema). Used by
// the editor page and by the host panel beside the topology.

import { useEffect, useRef, useState } from "react";
import type { Change, SchemaProp, Schemas } from "./api";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Json = any;

export const NETWORK_FIELDS: [string, string][] = [
  ["bridge", "Proxmox bridge"],
  ["cidr", "Subnet"],
  ["gateway", "Gateway"],
  ["nameserver", "DNS server"],
  ["upstream", "Upstream network (isolated networks)"],
  ["domain", "DNS domain"],
];

const CPU_TYPES = ["", "x86-64-v2-AES", "x86-64-v2", "host"];

export interface FieldSpec {
  label: string;
  kind: "text" | "int" | "bool" | "select" | "lines" | "flex";
  options?: (string | number)[];
  placeholder?: string;
  help?: string;
}

/** One form field. Text commits on blur or Enter; the rest on change. Clearing a field removes the key. */
export function Field({ spec, value, onCommit }: { spec: FieldSpec; value: Json; onCommit: (value: Json | undefined) => void }) {
  const shown = value === undefined || value === null ? "" : spec.kind === "lines" ? (value as unknown[]).join("\n") : String(value);
  const [local, setLocal] = useState(shown);
  useEffect(() => setLocal(shown), [shown]);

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

  const id = useRef(`f${Math.random().toString(36).slice(2)}`).current;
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
    <div className="field">
      <label htmlFor={id}>{spec.label}</label>
      {input}
      {spec.help && <small>{spec.help}</small>}
    </div>
  );
}

export function fromSchema(key: string, prop: SchemaProp): FieldSpec | null {
  const types = Array.isArray(prop.type) ? prop.type : [prop.type];
  const placeholder = prop.default === undefined || prop.default === "" ? undefined
    : Array.isArray(prop.default) ? prop.default.join(", ") : String(prop.default);
  const base = { label: key, placeholder, help: prop.description };
  if (prop.enum) return { ...base, kind: "select", options: prop.enum };
  if (types.length === 1 && types[0] === "boolean") return { ...base, kind: "bool" };
  if (types.length === 1 && types[0] === "integer") return { ...base, kind: "int" };
  if (types.includes("integer") && types.includes("string")) return { ...base, kind: "flex" };
  if (types.length === 1 && types[0] === "string") return { ...base, kind: "text" };
  if (types[0] === "array" && prop.items && prop.items.type === "string") return { ...base, kind: "lines", placeholder };
  return null; // mappings and lists of mappings: the YAML tab
}

/** A host's own fields and its type's settings. Changes go to onChange as edits at paths in the file. */
export function HostFields({ index, host, schemas, netType, onChange }: {
  index: number;
  host: Json;
  schemas: Schemas;
  netType: string;
  onChange: (changes: Change[]) => void;
}) {
  const path = ["hosts", index];
  const set = (sub: (string | number)[]) => (value: Json | undefined) =>
    onChange([value === undefined ? { op: "delete", path: [...path, ...sub] } : { op: "set", path: [...path, ...sub], value }]);
  const type: string = host?.type ?? "";
  const schema = schemas.settings[type];
  const settings = host?.settings ?? {};
  const complex = Object.entries(schema?.properties ?? {}).filter(([k, p]) => !fromSchema(k, p) && settings[k] !== undefined);
  const extra = Object.keys(settings).filter((k) => !schema?.properties?.[k]);
  return (
    <>
      <div className="field-grid">
        <Field spec={{ label: "name", kind: "text" }} value={host?.name} onCommit={set(["name"])} />
        <Field spec={{ label: "vm_id", kind: "int" }} value={host?.vm_id} onCommit={set(["vm_id"])} />
        <Field spec={{ label: "ip", kind: "text" }} value={host?.ip} onCommit={set(["ip"])} />
        {type === "router" ? (
          <Field spec={{ label: "wan_ip", kind: "text", help: "On the upstream network" }} value={host?.wan_ip} onCommit={set(["wan_ip"])} />
        ) : (
          <Field spec={{ label: "zone", kind: "select", options: ["lan", "dmz"], placeholder: "lan" }} value={host?.zone} onCommit={set(["zone"])} />
        )}
        <Field spec={{ label: "cpu", kind: "select", options: CPU_TYPES, help: "Empty: the project default" }} value={host?.cpu ?? ""}
               onCommit={(v) => set(["cpu"])(v === "" ? undefined : v)} />
        <Field spec={{ label: "cores", kind: "int", placeholder: "the template's" }} value={host?.cores} onCommit={set(["cores"])} />
        <Field spec={{ label: "memory_mb", kind: "int", placeholder: "the template's" }} value={host?.memory_mb} onCommit={set(["memory_mb"])} />
        <Field spec={{ label: "full_clone", kind: "bool", placeholder: "false" }} value={host?.full_clone} onCommit={set(["full_clone"])} />
        {netType === "home" && (
          <Field spec={{ label: "core", kind: "bool", placeholder: "false", help: "Never deleted with its network (OpenBao, git)" }}
                 value={host?.core} onCommit={set(["core"])} />
        )}
        <Field spec={{ label: "data_disk.size_gb", kind: "int" }} value={host?.data_disk?.size_gb}
               onCommit={(v) => onChange(v === undefined && !host?.data_disk?.storage ? [{ op: "delete", path: [...path, "data_disk"] }]
                 : [v === undefined ? { op: "delete", path: [...path, "data_disk", "size_gb"] } : { op: "set", path: [...path, "data_disk", "size_gb"], value: v }])} />
        <Field spec={{ label: "data_disk.storage", kind: "text", placeholder: "local-lvm" }} value={host?.data_disk?.storage}
               onCommit={set(["data_disk", "storage"])} />
      </div>
      {schema && Object.keys(schema.properties).length > 0 && (
        <>
          <h4>settings</h4>
          <div className="field-grid">
            {Object.entries(schema.properties).map(([key, prop]) => {
              const spec = fromSchema(key, prop);
              return spec && <Field key={key} spec={spec} value={settings[key]} onCommit={set(["settings", key])} />;
            })}
          </div>
          {complex.length > 0 && (
            <p className="muted small">
              Set in the YAML tab: {complex.map(([k]) => <code key={k}>{k}</code>).reduce((a, b) => <>{a}, {b}</>)}.
            </p>
          )}
        </>
      )}
      {extra.length > 0 && <p className="muted small">Not settings of a {type} host: {extra.join(", ")}.</p>}
      {extra.length > 0 && <p className="muted small">Not settings of a {type} host: {extra.join(", ")}.</p>}
    </>
  );
}

export function DiffView({ diff }: { diff: string }) {
  if (!diff) return <p className="muted">No changes.</p>;
  return (
    <pre className="yaml diff">
      {diff.split("\n").map((line, i) => (
        <span key={i} className={line.startsWith("+") && !line.startsWith("+++") ? "add"
          : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : undefined}>
          {line + "\n"}
        </span>
      ))}
    </pre>
  );
}

