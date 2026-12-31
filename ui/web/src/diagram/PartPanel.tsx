// What the DMZ's and the VPN's panels share (docs/plans/NETWORK-FEATURES-UI.md):
// the panel's frame beside the topology, its tabs, and the block of the file
// as YAML. They're parts of the network, not VMs: no state dot, no VM ID,
// and the deploy they need is the router's.

import { useEffect, useRef, useState } from "react";
import type { DiagramModel } from "../api";
import type { Draft } from "../draft";

export interface PartPanelProps {
  network: string;
  model: DiagramModel;
  draft: Draft;
  canEdit: boolean;
  canRun: boolean;
  onDeploy: (host: string) => void; // the router's name
  onSelect: (id: string | null) => void; // a host's ID, to open its panel
  onClose: () => void;
}

/** The router's entry in the draft: its index in hosts and its name; index -1 without one. */
export function draftRouter(draft: Draft): { index: number; name: string } {
  const hosts: { type?: unknown; name?: unknown }[] = Array.isArray(draft.state?.data?.hosts) ? draft.state!.data.hosts : [];
  const index = hosts.findIndex((h) => h?.type === "router");
  return { index, name: index >= 0 ? String(hosts[index]?.name ?? "") : "" };
}

export function PartFrame<T extends string>({ label, title, sub, tabs, tab, setTab, actions, onClose, children }: {
  label: string; // the panel's accessible name
  title: string;
  sub: React.ReactNode;
  tabs: [T, string][];
  tab: T;
  setTab: (t: T) => void;
  actions?: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [title]);
  return (
    <aside className="host-panel part-panel" aria-label={label}
           onKeyDown={(e) => { if (e.key === "Escape" && !["INPUT", "TEXTAREA"].includes((e.target as HTMLElement).tagName)) onClose(); }}>
      <div className="panel-head">
        <div>
          <div className="panel-title">
            <h2 ref={heading} tabIndex={-1}>{title}</h2>
            {actions}
          </div>
          <div className="muted small">{sub}</div>
        </div>
        <button className="small-button" onClick={onClose} aria-label="Close the panel" title="Close (Esc)">×</button>
      </div>
      <div className="tabs panel-tabs" role="tablist">
        {tabs.map(([id, text]) => <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>{text}</button>)}
      </div>
      <div className="panel-body">{children}</div>
    </aside>
  );
}

/** The router's deploy, as a host panel's Deploy host: Save and deploy… while the draft has changes. */
export function DeployRouter({ draft, router, canEdit, canRun, onDeploy }: {
  draft: Draft; router: string; canEdit: boolean; canRun: boolean; onDeploy: (host: string) => void;
}) {
  if (!canEdit || !router) return null;
  return (
    <button className="small-button" onClick={() => onDeploy(router)} disabled={!canRun && !draft.dirty}
            title={draft.dirty ? "Review and save the changes first" : !canRun ? "Not while the file has problems or a run uses the network"
              : `Deploy ${router}, which makes it`}>
      {draft.dirty ? "Save and deploy…" : "Deploy router"}
    </button>
  );
}

/** A block of the file as YAML (the server's blocks_yaml), edited as text and
 * put back in its place in the draft with the yaml change, comments and all. */
export function BlockYaml({ what, current, path, draft, canEdit, network }: {
  what: string; // "The DMZ's block", for the text around it
  current: string | null | undefined;
  path: (string | number)[];
  draft: Draft;
  canEdit: boolean;
  network: string;
}) {
  const [typed, setTyped] = useState<string | null>(null);
  const applying = useRef(false);
  useEffect(() => {
    if (applying.current) { applying.current = false; setTyped(null); }
  }, [current]);
  useEffect(() => { if (draft.error) applying.current = false; }, [draft.error]);
  if (!draft.state) return <p className="muted">Loading…</p>;
  if (current === null || current === undefined) {
    return (
      <p className="muted small">{what} isn't written as a block of settings, so it can't be edited alone. Edit it in
        the <a href={`#/networks/${network}/edit`}>editor</a>'s YAML tab.</p>
    );
  }
  const text = typed ?? current;
  const edited = typed !== null && typed !== current;
  const apply = () => {
    applying.current = true;
    draft.change([{ op: "yaml", path, value: text }]);
  };
  return (
    <>
      <p className="muted small">
        {what} in <code>{draft.fileLabel}</code>, comments included. <strong>Apply</strong> puts it in the draft; nothing else
        in the file changes.
      </p>
      {edited && draft.error && <div className="notice error" role="alert">{draft.error}</div>}
      <textarea className="yaml-editor" value={text} readOnly={!canEdit} spellCheck={false} aria-label={`${what} as YAML`} wrap="off"
                rows={Math.min(30, Math.max(8, text.split("\n").length + 1))}
                onChange={(e) => setTyped(e.target.value)}
                onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && edited) { e.preventDefault(); apply(); } }} />
      {canEdit ? (
        <div className="actions">
          <button className="primary" onClick={apply} disabled={!edited} title={edited ? "Ctrl+Enter" : "Nothing changed yet"}>Apply</button>
          <button onClick={() => setTyped(null)} disabled={!edited}>Revert</button>
          <a className="small" href={`#/networks/${network}/edit`}>The whole file in the editor</a>
        </div>
      ) : <p className="muted small">Editing it needs the operator role.</p>}
    </>
  );
}
