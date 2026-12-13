// The network editor: forms for the network and each host, built from
// networks/schema/, and the raw YAML. Every edit goes to the server, which
// makes it in the YAML keeping comments and layout, and answers with the
// new text, its checks and its diff from the file on disk. Nothing is
// written until Save.

import { useEffect, useRef, useState } from "react";
import { api, ApiError, type Change, type Preview, type SchemaProp, type Schemas, type SyncResult } from "./api";
import { SyncNotice } from "./Repo";
import { useCan } from "./Role";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Json = any;

const NETWORK_FIELDS: [string, string][] = [
  ["bridge", "Proxmox bridge"],
  ["cidr", "Subnet"],
  ["gateway", "Gateway"],
  ["nameserver", "DNS server"],
  ["upstream", "Upstream network (isolated networks)"],
  ["domain", "DNS domain"],
];

const CPU_TYPES = ["", "x86-64-v2-AES", "x86-64-v2", "host"];

interface FieldSpec {
  label: string;
  kind: "text" | "int" | "bool" | "select" | "lines" | "flex";
  options?: (string | number)[];
  placeholder?: string;
  help?: string;
}

/** One form field. Text commits on blur or Enter; the rest on change. Clearing a field removes the key. */
function Field({ spec, value, onCommit }: { spec: FieldSpec; value: Json; onCommit: (value: Json | undefined) => void }) {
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

function fromSchema(key: string, prop: SchemaProp): FieldSpec | null {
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

function HostCard({
  index, host, schemas, problems, warnings, onChange, onRemove, netType,
}: {
  netType: string;
  index: number;
  host: Json;
  schemas: Schemas;
  problems: string[];
  warnings: string[];
  onChange: (changes: Change[]) => void;
  onRemove: () => void;
}) {
  const path = ["hosts", index];
  const set = (sub: (string | number)[]) => (value: Json | undefined) =>
    onChange([value === undefined ? { op: "delete", path: [...path, ...sub] } : { op: "set", path: [...path, ...sub], value }]);
  const type: string = host?.type ?? "";
  const schema = schemas.settings[type];
  const settings = host?.settings ?? {};
  const complex = Object.entries(schema?.properties ?? {}).filter(([k, p]) => !fromSchema(k, p) && settings[k] !== undefined);
  const extra = Object.keys(settings).filter((k) => !schema?.properties?.[k]);
  const [open, setOpen] = useState(problems.length > 0);
  useEffect(() => { if (problems.length) setOpen(true); }, [problems.length]);

  return (
    <details className={`host-card${problems.length ? " has-errors" : ""}`} open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <strong>{host?.name || "(no name)"}</strong> <span className="muted">{type}</span>
        {host?.vm_id !== undefined && <span className="muted"> · VM {String(host.vm_id)}</span>}
        {host?.ip && <span className="muted"> · {String(host.ip)}</span>}
        {problems.length > 0 && <span className="badge bad">{problems.length} problem{problems.length > 1 ? "s" : ""}</span>}
        {problems.length === 0 && warnings.length > 0 && <span className="badge warn">warnings</span>}
      </summary>
      {problems.length > 0 && <ul className="inline-messages error">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      {warnings.length > 0 && <ul className="inline-messages warn">{warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>}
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
      <p className="muted small">expose:, proxy: and reach: are edited in the YAML tab.</p>
      <button className="danger small-button" onClick={onRemove}>Remove {host?.name || "host"} from the file</button>
    </details>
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

export function EditorPage({ name }: { name: string }) {
  const [schemas, setSchemas] = useState<Schemas | null>(null);
  const [state, setState] = useState<Preview | null>(null);
  const [baseHash, setBaseHash] = useState("");
  const [tab, setTab] = useState<"form" | "yaml">("form");
  const [yaml, setYaml] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<{ message: string; details: string[] } | null>(null);
  // After a save: the commit it made, or why it made none.
  const [saved, setSaved] = useState<null | { commit: string | null; error: string | null; pushError: string | null }>(null);
  const [synced, setSynced] = useState<SyncResult | null>(null);
  const [saving, setSaving] = useState(false);
  const [newType, setNewType] = useState("webserver");
  // The file as the server names it, such as networks/lab.yaml.
  const [fileLabel, setFileLabel] = useState(`networks/${name}.yaml`);
  const seq = useRef(0);
  const canEdit = useCan("operator");
  const timer = useRef<number | undefined>(undefined);

  const load = () => {
    setError(null);
    // Pull first (fast-forward only), so edits start from the remote's latest.
    api.sync().then(setSynced).catch(() => setSynced(null))
      .then(() => Promise.all([api.network(name), api.schema()]))
      .then(([file, s]) => {
        setSchemas(s);
        setBaseHash(file.hash);
        setFileLabel(file.file);
        setYaml(file.text);
        setState({ ...file, diff: "" });
      })
      .catch((e) => setError(e.message));
  };
  useEffect(load, [name]);

  const preview = (body: { text?: string; changes?: Change[] }) => {
    const mine = ++seq.current;
    setSaved(null);
    return api.preview(name, body).then((p) => {
      if (mine !== seq.current) return;
      setState(p);
      setError(null);
      if (body.changes) setYaml(p.text);
    }).catch((e) => mine === seq.current && setError(e.message));
  };
  const change = (changes: Change[]) => state && preview({ text: state.text, changes });

  const onYaml = (text: string) => {
    setYaml(text);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => preview({ text }), 450);
  };

  const save = async () => {
    if (!state) return;
    setSaving(true);
    setSaveError(null);
    try {
      const result = await api.save(name, baseHash, state.text);
      setBaseHash(result.hash);
      setState({ ...state, diff: "", hash: result.hash });
      setSaved({ commit: result.commit, error: result.commit_error, pushError: result.push_error });
    } catch (e) {
      setSaveError({ message: e instanceof Error ? e.message : String(e), details: e instanceof ApiError ? e.details : [] });
    } finally {
      setSaving(false);
    }
  };

  if (error && !state) return <div className="notice error" role="alert">{error}</div>;
  if (!state || !schemas) return <p className="muted">Loading…</p>;

  const hosts: Json[] = Array.isArray(state.data?.hosts) ? state.data.hosts : [];
  const net = state.data?.network ?? {};
  const forHost = (list: string[], host: Json) => list.filter((m) => host?.name && m.includes(`host ${host.name} (network`));
  const hostMessages = new Set(hosts.flatMap((h) => [...forHost(state.errors, h), ...forHost(state.warnings, h)]));
  const otherErrors = state.errors.filter((m) => !hostMessages.has(m));
  const otherWarnings = state.warnings.filter((m) => !hostMessages.has(m));
  const dirty = state.diff !== "";

  return (
    <>
      <p className="crumbs"><a href="#/">Networks</a> / <a href={`#/networks/${name}`}>{name}</a> / edit</p>
      <div className="page-head">
        <h1>Edit {name}</h1>
        <div className="section-tools">
          {state.valid ? <span className="badge ok">valid</span> : <span className="badge bad">problems</span>}
          {canEdit ? <>
            <button onClick={load} disabled={!dirty}>Discard changes</button>
            <button onClick={save} disabled={!dirty || !state.valid || saving}>{saving ? "Saving…" : "Save"}</button>
          </> : <span className="muted small">Saving needs the operator role; you can try changes and see their checks.</span>}
        </div>
      </div>
      <p className="lede">
        Changes keep the file's comments and layout. Nothing is written until you save, and a file with problems
        can't be saved, since every deploy checks all the network files.
      </p>
      <SyncNotice result={synced} />
      {saved && (
        saved.error
          ? <div className="notice warn">{saved.error}</div>
          : <div className="notice ok-notice">
              Saved <code>{fileLabel}</code>
              {saved.commit ? <>, committed as <code>{saved.commit}</code>.</> : "."}
              {saved.pushError && <div className="muted small">{saved.pushError} It waits here until a sync can push it.</div>}
            </div>
      )}
      {saveError && (
        <div className="notice error" role="alert">
          {saveError.message}
          {saveError.details.length > 0 && <ul>{saveError.details.map((m, i) => <li key={i}>{m}</li>)}</ul>}
        </div>
      )}
      {error && <div className="notice error" role="alert">{error}</div>}
      {otherErrors.length > 0 && (
        <section className="messages error"><h3>Problems</h3><ul>{otherErrors.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
      )}
      {state.other_errors.length > 0 && (
        <section className="messages error"><h3>Problems this causes in other files</h3><ul>{state.other_errors.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
      )}
      {otherWarnings.length > 0 && (
        <section className="messages warn"><h3>Warnings</h3><ul>{otherWarnings.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
      )}

      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "form"} onClick={() => setTab("form")}>Form</button>
        <button role="tab" aria-selected={tab === "yaml"} onClick={() => setTab("yaml")}>YAML</button>
      </div>

      {tab === "form" && (state.data === null ? (
        <p className="notice warn">The YAML doesn't parse, so the form can't show it. Fix it in the YAML tab.</p>
      ) : (
        <>
          <section>
            <h2>network</h2>
            <p className="muted small">name <code>{String(net.name ?? "")}</code> · type <code>{String(net.type ?? "")}</code>. DHCP, the DMZ, VPN and security are edited in the YAML tab.</p>
            <div className="field-grid">
              {NETWORK_FIELDS.filter(([k]) => k !== "upstream" || net.type === "isolated").map(([key, label]) => (
                <Field key={key} spec={{ label: `${key}`, kind: "text", help: label }} value={net[key]}
                       onCommit={(v) => change([v === undefined ? { op: "delete", path: ["network", key] } : { op: "set", path: ["network", key], value: v }])} />
              ))}
            </div>
          </section>
          <section>
            <h2>hosts</h2>
            {hosts.map((h, i) => (
              <HostCard key={`${i}-${h?.name}`} index={i} host={h} schemas={schemas} netType={String(net.type ?? "")}
                        problems={forHost(state.errors, h)} warnings={forHost(state.warnings, h)}
                        onChange={change}
                        onRemove={() => window.confirm(`Remove ${h?.name ?? "this host"} from ${fileLabel}? Its VM isn't touched.`)
                          && change([{ op: "delete", path: ["hosts", i] }])} />
            ))}
            <div className="actions">
              <select value={newType} onChange={(e) => setNewType(e.target.value)} aria-label="Type of the new host">
                {schemas.host_types.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
              <button onClick={() => change([{ op: "append", path: ["hosts"], value: {
                name: `${newType.replace("_", "-")}-new`, type: newType, vm_id: schemas.next_vm_id, ip: "",
              } }])}>Add host</button>
              <span className="muted small">Then give it an address; the checks say what else it needs.</span>
            </div>
          </section>
        </>
      ))}

      {tab === "yaml" && (
        <section>
          <textarea className="yaml-editor" value={yaml} onChange={(e) => onYaml(e.target.value)} spellCheck={false}
                    rows={Math.min(40, Math.max(12, yaml.split("\n").length + 1))} aria-label={fileLabel} />
        </section>
      )}

      <section>
        <h2>Changes</h2>
        <DiffView diff={state.diff} />
      </section>
    </>
  );
}
