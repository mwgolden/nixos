// The network editor: forms for the network and each host, built from
// networks/schema/, and the raw YAML. Every edit goes to the server, which
// makes it in the YAML keeping comments and layout, and answers with the
// new text, its checks and its diff from the file on disk. Nothing is
// written until Save.

import { useEffect, useRef, useState } from "react";
import type { Change, Schemas } from "./api";
import { SaveNotices, useDraft, useUndoKeys, type Draft } from "./draft";
import { AppSettings } from "./diagram/AppSettings";
import { ReviewDrawer } from "./Review";
import { DiffView, Field, HostFields, NETWORK_FIELDS, templateSpec, type Json } from "./forms";
import { SyncNotice } from "./Repo";
import { useCan } from "./Role";

function HostCard({
  index, host, schemas, problems, warnings, onChange, onRemove, netType, netTemplate, focus, hosts, draft, network, canEdit,
}: {
  netTemplate?: string;
  draft: Draft;
  network: string;
  canEdit: boolean;
  hosts: Json[];
  netType: string;
  focus: boolean;
  index: number;
  host: Json;
  schemas: Schemas;
  problems: string[];
  warnings: string[];
  onChange: (changes: Change[]) => void;
  onRemove: () => void;
}) {
  const type: string = host?.type ?? "";
  const [open, setOpen] = useState(problems.length > 0 || focus);
  useEffect(() => { if (problems.length) setOpen(true); }, [problems.length]);
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => { if (focus) ref.current?.scrollIntoView({ block: "start" }); }, [focus]);

  return (
    <details ref={ref} className={`host-card${problems.length ? " has-errors" : ""}`} open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <strong>{host?.name || "(no name)"}</strong> <span className="muted">{type}</span>
        {host?.vm_id !== undefined && <span className="muted"> · VM {String(host.vm_id)}</span>}
        {host?.ip && <span className="muted"> · {String(host.ip)}</span>}
        {problems.length > 0 && <span className="badge bad">{problems.length} problem{problems.length > 1 ? "s" : ""}</span>}
        {problems.length === 0 && warnings.length > 0 && <span className="badge warn">warnings</span>}
      </summary>
      {problems.length > 0 && <ul className="inline-messages error">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      {warnings.length > 0 && <ul className="inline-messages warn">{warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      <HostFields index={index} host={host} schemas={schemas} netType={netType} netTemplate={netTemplate} onChange={onChange}
                  problems={[...problems, ...warnings]} hosts={hosts} />
      <p className="muted small">expose:, proxy: and reach: are edited in the YAML tab.</p>
      {host?.name && (
        <AppSettings network={network} host={String(host.name)} type={type} draft={draft}
                     spec={schemas.app_settings?.[type]} canEdit={canEdit} />
      )}
      <button className="danger small-button" onClick={onRemove}>Remove {host?.name || "host"} from the file</button>
    </details>
  );
}

export function EditorPage({ name }: { name: string }) {
  const draft = useDraft(name, { pull: true });
  const { schemas, state, fileLabel, yaml, error, change } = draft;
  const [tab, setTab] = useState<"form" | "yaml">("form");
  const [newType, setNewType] = useState("webserver");
  const [reviewing, setReviewing] = useState(false);
  const canEdit = useCan("operator");
  useUndoKeys(draft);
  // #/networks/<name>/edit/<host>: open that host's card and scroll to it.
  const focusHost = decodeURIComponent(window.location.hash.split("/")[4] ?? "");

  if (error && !state) return <div className="notice error" role="alert">{error}</div>;
  if (!state || !schemas) return <p className="muted">Loading…</p>;

  const hosts: Json[] = Array.isArray(state.data?.hosts) ? state.data.hosts : [];
  const net = state.data?.network ?? {};
  const forHost = (list: string[], host: Json) => list.filter((m) => host?.name && m.includes(`host ${host.name} (network`));
  // Messages about a host's application settings file show in its card, with the file.
  const appFile = (list: string[], host: Json) =>
    list.filter((m) => host?.name && m.startsWith(`app-settings/${name}/${host.name}.yaml`));
  const hostMessages = new Set(hosts.flatMap((h) => [...forHost(state.errors, h), ...forHost(state.warnings, h),
                                                      ...appFile(state.errors, h), ...appFile(state.warnings, h)]));
  const otherErrors = state.errors.filter((m) => !hostMessages.has(m));
  const otherWarnings = state.warnings.filter((m) => !hostMessages.has(m));
  const dirty = draft.dirty;

  return (
    <>
      <p className="crumbs"><a href="#/">Networks</a> / <a href={`#/networks/${name}`}>{name}</a> / edit</p>
      <div className="page-head">
        <h1>Edit {name}</h1>
        <div className="section-tools">
          {state.valid ? <span className="badge ok">valid</span> : <span className="badge bad">problems</span>}
          {canEdit ? <>
            <button onClick={draft.undo} disabled={!draft.canUndo} title="Undo (Ctrl+Z)">Undo</button>
            <button onClick={draft.redo} disabled={!draft.canRedo} title="Redo (Ctrl+Shift+Z)">Redo</button>
            <button onClick={draft.load} disabled={!dirty}>Discard changes</button>
            <button className="primary" onClick={() => setReviewing(true)} disabled={!dirty}>Review and save…</button>
          </> : <span className="muted small">Saving needs the operator role; you can try changes and see their checks.</span>}
        </div>
      </div>
      <p className="lede">
        Changes keep the file's comments and layout. Nothing is written until you save, and a file with problems
        can't be saved, since every deploy checks all the network files.
      </p>
      <SyncNotice result={draft.synced} />
      <SaveNotices draft={draft} />
      {reviewing && <ReviewDrawer draft={draft} network={name} canDeploy={false} releases={false} onSaved={() => {}} onClose={() => setReviewing(false)} />}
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
              <Field spec={templateSpec(schemas, schemas.default_template,
                       "The NixOS template for the network's hosts that don't name their own. Empty: site/templates.yaml's default. Changing it on hosts that exist needs a move for each.",
                       net.template)}
                     value={net.template ?? ""}
                     onCommit={(v) => change([v === undefined || v === "" ? { op: "delete", path: ["network", "template"] } : { op: "set", path: ["network", "template"], value: v }])} />
            </div>
          </section>
          <section>
            <h2>hosts</h2>
            {hosts.map((h, i) => (
              <HostCard key={`${i}-${h?.name}`} index={i} host={h} schemas={schemas} netType={String(net.type ?? "")}
                        netTemplate={typeof net.template === "string" ? net.template : undefined}
                        focus={!!focusHost && h?.name === focusHost} hosts={hosts}
                        problems={forHost(state.errors, h)} warnings={forHost(state.warnings, h)}
                        onChange={change} draft={draft} network={name} canEdit={canEdit}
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
          <textarea className="yaml-editor" value={yaml} onChange={(e) => draft.editYaml(e.target.value)} spellCheck={false}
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
