// A host's application settings (docs/plans/completed/APP-SETTINGS.md): its values for
// the application's own configuration, such as gitea's app.ini, kept in
// app-settings/<network>/<host>.yaml beside the network file. Shown in the
// host panel and the editor. Edits go to the page's draft with the network
// file's, through the same review and save; a deploy of the host applies
// them. Keys the role sets itself are listed, read-only, with the network
// file setting to use instead. Viewers see everything and change nothing.

import { useEffect, useMemo, useState } from "react";
import type { AppSettingsSpec, Change } from "../api";
import type { Draft } from "../draft";

type Kind = "string" | "int" | "bool";
type Row = { path: string[]; value: unknown };

/** Every value with its path, depth levels deep ("any": as deep as it goes). */
function rows(values: Record<string, any>, depth: number | "any", path: string[] = []): Row[] {
  const out: Row[] = [];
  for (const [k, v] of Object.entries(values ?? {})) {
    const here = [...path, k];
    if (v && typeof v === "object" && !Array.isArray(v) && (depth === "any" || here.length < depth)) out.push(...rows(v, depth, here));
    else out.push({ path: here, value: v });
  }
  return out;
}

const shown = (path: string[], depth: number | "any") =>
  depth === 2 && path.length === 2 ? `[${path[0]}] ${path[1]}` : path.join(".");
const kindOf = (v: unknown): Kind => (typeof v === "boolean" ? "bool" : typeof v === "number" ? "int" : "string");
const asText = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

/** The typed text as the kind's value, or null when it isn't one. */
function parse(text: string, kind: Kind): unknown {
  if (kind === "bool") return text === "true" ? true : text === "false" ? false : null;
  if (kind === "int") return /^-?\d+(\.\d+)?$/.test(text.trim()) ? Number(text.trim()) : null;
  return text;
}

export function AppSettings({ network, host, type, draft, spec, canEdit, pending, applied }: {
  network: string;
  host: string;
  type: string;
  draft: Draft;
  spec: AppSettingsSpec | undefined;
  canEdit: boolean;
  pending?: boolean; // saved values differ from what the last deploy installed
  applied?: { run: string; finished: string | null; lines: string[] };
}) {
  const [raw, setRaw] = useState(false);
  const file = draft.state?.app_settings?.[host];
  const label = file?.file ?? `app-settings/${network}/${host}.yaml`;
  if (!spec) return null;
  const depth = spec.depth;
  const list = rows(file?.values ?? {}, depth);
  const mine = (msgs: string[] | undefined) => (msgs ?? []).filter((m) => m.startsWith(`${label}:`) || m.startsWith(`${label} `));
  const errors = mine(draft.state?.errors);
  const warnings = mine(draft.state?.warnings);
  const set = (path: string[], value: unknown): Change => ({ op: "set", path, value });

  return (
    <section className="app-settings" aria-label={`${host}'s application settings`}>
      <h3>
        Application settings{" "}
        {file?.changed && <span className="badge warn">unsaved</span>}
        {!file?.changed && pending && <span className="badge warn" title="Saved, but not on the VM yet">not applied</span>}
      </h3>
      <p className="muted small">
        {type}'s own configuration, merged into <code>{spec.option}</code> when {host} is deployed. In{" "}
        <code>{label}</code>, beside the network file.
        {spec.docs && <> <a href={spec.docs} target="_blank" rel="noreferrer">Its settings</a>.</>}
        {spec.catalogue && <> Checked against {spec.catalogue.application} {spec.catalogue.version}'s.</>}
      </p>
      {errors.length > 0 && <ul className="inline-messages error">{errors.map((m, i) => <li key={i}>{m.slice(label.length + 2)}</li>)}</ul>}
      {warnings.length > 0 && <ul className="inline-messages warn">{warnings.map((m, i) => <li key={i}>{m.slice(label.length + 2)}</li>)}</ul>}
      {!file?.changed && pending && (
        <div className="notice warn">Saved, but {host} hasn't been deployed with them yet: deploy it to apply them.</div>
      )}

      {raw ? <RawYaml host={host} text={file?.text ?? ""} canEdit={canEdit} draft={draft} onDone={() => setRaw(false)} /> : (
        <>
          {list.length === 0 ? <p className="muted small">None: {host} runs with the role's settings.</p> : (
            <div className="kv app-settings-rows">
              {list.map((r) => (
                <ValueRow key={r.path.join("\u0000")} row={r} depth={depth} spec={spec} canEdit={canEdit}
                          onCommit={(v) => draft.changeApp(host, [set(r.path, v)])}
                          onRemove={() => draft.changeApp(host, [{ op: "delete", path: r.path }])} />
              ))}
            </div>
          )}
          {canEdit && <AddRow spec={spec} existing={list} onAdd={(path, v) => draft.changeApp(host, [set(path, v)])} />}
        </>
      )}
      <div className="actions">
        <button type="button" className="link-button small" onClick={() => setRaw(!raw)}>
          {raw ? "Back to the list" : canEdit ? "Edit as YAML" : "Show the YAML"}
        </button>
        {canEdit && file?.exists && (
          <button type="button" className="link-button small danger-text" onClick={() => draft.setAppText(host, null)}>
            Remove them all
          </button>
        )}
      </div>

      {spec.reserved.length > 0 && (
        <details className="small">
          <summary>Set by the {type} role ({spec.reserved.length})</summary>
          <ul className="panel-list">
            {spec.reserved.map((r) => (
              <li key={r.path.join(".")}>
                <code>{r.path.length === 1 ? `[${r.path[0]}]` : shown(r.path, depth)}</code>{" "}
                <span className="muted">{r.use ? <>use <code>{r.use}</code> in the host's entry</> : "not changeable"}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {applied && (
        <p className="muted small">
          Last deployed by <a href={`#/runs/${applied.run}`}>{applied.run}</a>
          {applied.lines.length > 0 ? ", which changed:" : ", which changed none of them."}
        </p>
      )}
      {applied && applied.lines.length > 0 && <pre className="app-settings-diff">{applied.lines.join("\n")}</pre>}
    </section>
  );
}

function ValueRow({ row, depth, spec, canEdit, onCommit, onRemove }: {
  row: Row; depth: number | "any"; spec: AppSettingsSpec; canEdit: boolean;
  onCommit: (v: unknown) => void; onRemove: () => void;
}) {
  const kind = kindOf(row.value);
  const [local, setLocal] = useState(asText(row.value));
  useEffect(() => setLocal(asText(row.value)), [row.value]);
  const name = shown(row.path, depth);
  const commit = () => {
    if (local === asText(row.value)) return;
    const v = parse(local, kind);
    if (v !== null) onCommit(v);
  };
  const known = depth === 2 ? spec.catalogue?.keys?.[row.path[0]]?.[row.path[1]] : undefined;
  return (
    <div className="kv-row">
      <code title={known ? `${known} in ${spec.catalogue?.application}` : undefined}>{name}</code>
      {kind === "bool" ? (
        <select aria-label={name} value={local} disabled={!canEdit}
                onChange={(e) => { setLocal(e.target.value); onCommit(e.target.value === "true"); }}>
          <option value="true">true</option>
          <option value="false">false</option>
        </select>
      ) : (
        <input aria-label={name} value={local} spellCheck={false} readOnly={!canEdit} inputMode={kind === "int" ? "numeric" : undefined}
               aria-invalid={parse(local, kind) === null} onChange={(e) => setLocal(e.target.value)}
               onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") commit(); }} />
      )}
      {canEdit
        ? <button type="button" className="small-button" onClick={onRemove} aria-label={`Remove ${name}`} title="Remove it: the default applies again">×</button>
        : <span />}
    </div>
  );
}

/** A new value: its section and key (suggested from the catalogue), its kind and value. */
function AddRow({ spec, existing, onAdd }: { spec: AppSettingsSpec; existing: Row[]; onAdd: (path: string[], v: unknown) => void }) {
  const depth = spec.depth;
  const [section, setSection] = useState("");
  const [key, setKey] = useState("");
  const [text, setText] = useState("");
  const keys = spec.catalogue?.keys ?? {};
  const suggested = depth === 2 ? keys[section.trim()]?.[key.trim()] : undefined;
  const [kind, setKind] = useState<Kind>("string");
  useEffect(() => { if (suggested) setKind(suggested); }, [suggested]);
  const path = depth === 2 ? [section.trim(), key.trim()] : depth === 1 ? [key.trim()] : key.trim().split(".");
  const value = parse(text, kind);
  const taken = existing.some((r) => r.path.join("\u0000") === path.join("\u0000"));
  const ready = path.every((p) => p !== "") && value !== null && !taken;
  const ids = useMemo(() => Math.random().toString(36).slice(2), []);
  const add = () => {
    if (!ready) return;
    onAdd(path, value);
    setKey(""); setText("");
  };
  return (
    <div className="kv-row app-settings-add">
      <div className="app-settings-name">
        {depth === 2 && (
          <>
            <input aria-label="Section" placeholder="section" value={section} spellCheck={false} list={`sections-${ids}`}
                   onChange={(e) => setSection(e.target.value)} />
            <datalist id={`sections-${ids}`}>{Object.keys(keys).map((s) => <option key={s} value={s} />)}</datalist>
          </>
        )}
        <input aria-label="Key" placeholder={depth === 2 ? "KEY" : "key"} value={key} spellCheck={false} list={`keys-${ids}`}
               onChange={(e) => setKey(e.target.value)} />
        <datalist id={`keys-${ids}`}>{Object.keys(keys[section.trim()] ?? {}).map((k) => <option key={k} value={k} />)}</datalist>
      </div>
      <div className="app-settings-value">
        <select aria-label="Kind of value" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          <option value="string">text</option>
          <option value="int">number</option>
          <option value="bool">true/false</option>
        </select>
        {kind === "bool" ? (
          <select aria-label="Value" value={text} onChange={(e) => setText(e.target.value)}>
            <option value="">choose…</option>
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
        ) : (
          <input aria-label="Value" placeholder="value" value={text} spellCheck={false} aria-invalid={text !== "" && value === null}
                 onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") add(); }} />
        )}
      </div>
      <button type="button" className="small-button" onClick={add} disabled={!ready}
              title={taken ? "It's already set: change it above" : undefined}>Add</button>
    </div>
  );
}

function RawYaml({ host, text, canEdit, draft, onDone }: { host: string; text: string; canEdit: boolean; draft: Draft; onDone: () => void }) {
  const [local, setLocal] = useState(text);
  useEffect(() => setLocal(text), [text]);
  return (
    <div className="field">
      <textarea className="yaml-editor" rows={Math.max(6, local.split("\n").length + 1)} value={local} readOnly={!canEdit}
                spellCheck={false} aria-label={`${host}'s application settings as YAML`} onChange={(e) => setLocal(e.target.value)} />
      {canEdit && (
        <div className="actions">
          <button type="button" className="small-button" disabled={local === text}
                  onClick={() => { draft.setAppText(host, local); onDone(); }}>Use this</button>
          <button type="button" className="small-button" disabled={local === text} onClick={() => setLocal(text)}>Undo typing</button>
        </div>
      )}
    </div>
  );
}
