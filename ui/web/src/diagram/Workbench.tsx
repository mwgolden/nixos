// The network page's work area: the palette, the topology and the host
// panel side by side, and dragging palette items onto the topology.
// Dragging uses pointer events (it works with touch, and hit-tests the
// diagram's own boxes, not the DOM); Esc cancels. A drop opens the drop
// dialog, whose edits go to the page's draft.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Diagram, Run } from "../api";
import type { Draft } from "../draft";
import type { HostActivity } from "../RunConsole";
import { addedHost, changesFor, itemLabel, targetsFor, type PaletteItem, type Target } from "./drop";
import { HostPanel } from "./HostPanel";
import type { Pins } from "./layout";
import { NetworkGraph, type HitTest, type LastDeploy, type Mark, type MenuItem } from "./NetworkGraph";
import { paletteIcon } from "./icons";
import { DropDialog, IconImage, Palette } from "./Palette";
import { AddUseDialog } from "./Uses";
import { DmzPanel } from "./DmzPanel";
import { NetworkPanel } from "./NetworkPanel";
import { VpnPanel } from "./VpnPanel";
import { isHostSelection, partOf } from "./parts";

interface Drag { item: PaletteItem; x: number; y: number; over: Target | null; moved: boolean }

/** Add… for a dependency: which host uses another. Then AddUseDialog. */
function UseHostPicker({ hosts, onPick, onClose }: { hosts: string[]; onPick: (host: string) => void; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [host, setHost] = useState(hosts[0] ?? "");
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} className="confirm drop-dialog" onClose={onClose} onCancel={onClose}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (host) onPick(host); }}>
        <h2>Add a dependency</h2>
        <label>Which host uses another
          <select value={host} onChange={(e) => setHost(e.target.value)} autoFocus>{hosts.map((h) => <option key={h}>{h}</option>)}</select>
          {hosts.length === 0 && <small className="field-problem">This network has no hosts besides its router yet.</small>}
        </label>
        <div className="dialog-buttons">
          <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
          <button type="submit" className="primary" disabled={!host}>Next</button>
        </div>
      </form>
    </dialog>
  );
}

export function Workbench({ network, diagram, draft, selected, onSelect, activity, marks, markTitles, runs, canEdit, canRun, onDeploy,
                            onRemoveDisks, pins, onPinsChange, lastDeploy, menuFor }: {
  pins?: Pins;
  onPinsChange?: (pins: Pins) => void;
  lastDeploy?: Map<string, LastDeploy>;
  menuFor?: (hostId: string) => MenuItem[];
  network: string;
  diagram: Diagram; // the draft's diagram when there is one, else the saved file's
  draft: Draft;
  selected: string | null;
  onSelect: (id: string | null) => void;
  activity?: Map<string, HostActivity>;
  marks?: Map<string, Mark>;
  markTitles?: Map<string, string>;
  runs: Run[];
  canEdit: boolean;
  canRun: boolean;
  onDeploy: (host: string) => void;
  onRemoveDisks?: (host: string) => void;
}) {
  const d = diagram;
  const hit = useRef<HitTest | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [dialog, setDialog] = useState<{ item: PaletteItem; target: Target | null } | null>(null);
  const data = draft.state?.data;
  const schemas = draft.schemas;
  const editable = canEdit && !!schemas && !!data;

  // Worked out when the dragged item changes, not on every pointer move.
  const dragged = drag?.item ?? null;
  const targets = useMemo(() => (dragged ? targetsFor(dragged, d.model, data, schemas) : []), [dragged, d.model, data, schemas]);
  const dropState = useMemo(() => drag && {
    targets: new Map(targets.map((t) => [t.id, t])), over: drag.over?.id ?? null,
  }, [drag, targets]);

  const startDrag = useCallback((item: PaletteItem, e: React.PointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const x0 = e.clientX, y0 = e.clientY;
    const all = targetsFor(item, d.model, data, schemas);
    const find = (x: number, y: number) => {
      const id = hit.current?.(x, y, new Set(all.map((t) => t.id)));
      return all.find((t) => t.id === id) ?? null;
    };
    setDrag({ item, x: x0, y: y0, over: null, moved: false });
    const move = (ev: PointerEvent) =>
      setDrag((g) => g && { ...g, x: ev.clientX, y: ev.clientY, over: find(ev.clientX, ev.clientY),
                            moved: g.moved || Math.hypot(ev.clientX - x0, ev.clientY - y0) > 4 });
    const end = (ev: PointerEvent | null) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", key);
      setDrag(null);
      if (!ev) return;
      const over = find(ev.clientX, ev.clientY);
      if (over?.ok) setDialog({ item, target: over });
    };
    const up = (ev: PointerEvent) => end(ev);
    const key = (ev: KeyboardEvent) => { if (ev.key === "Escape") end(null); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", key);
  }, [d.model, data]);

  // A drag that's cancelled by the page going away leaves nothing behind.
  useEffect(() => () => setDrag(null), []);

  return (
    <>
      <div className={`network-work${selected ? " with-panel" : ""}${editable && d.model.type !== "transit" ? " with-palette" : ""}${drag?.moved ? " dragging" : ""}`}>
        {editable && d.model.type !== "transit" && <Palette schemas={schemas!} isolated={d.model.type === "isolated"}
                              upstream={d.model.type === "isolated" && typeof data?.network?.upstream === "string" ? data.network.upstream : null}
                              transit={d.model.nodes.find((n) => n.kind === "transit")?.network ?? null}
                              onPointerDown={startDrag} onAdd={(item) => setDialog({ item, target: null })} />}
        <NetworkGraph model={d.model} hosts={d.hosts} known={d.deployed_known} selected={selected} onSelect={onSelect}
                      activity={activity} marks={marks} markTitles={markTitles} drop={dropState} hitRef={hit}
                      pins={pins} onPinsChange={onPinsChange} lastDeploy={lastDeploy} menuFor={menuFor} />
        {partOf(selected, network) === "network" && (
          <NetworkPanel network={network} model={d.model} draft={draft} canEdit={canEdit} canRun={canRun} onDeploy={onDeploy}
                        onSelect={onSelect} onClose={() => onSelect(null)} />
        )}
        {partOf(selected, network) === "dmz" && (
          <DmzPanel network={network} model={d.model} draft={draft} canEdit={canEdit} canRun={canRun} onDeploy={onDeploy}
                    onSelect={onSelect} onClose={() => onSelect(null)} />
        )}
        {partOf(selected, network) === "vpn" && (
          <VpnPanel network={network} model={d.model} draft={draft} canEdit={canEdit} canRun={canRun} onDeploy={onDeploy}
                    onSelect={onSelect} onClose={() => onSelect(null)} />
        )}
        {isHostSelection(selected) && (
          <HostPanel network={network} hostId={selected} host={d.hosts.find((h) => h.id === selected)} known={d.deployed_known}
                     model={d.model} draft={draft} runs={runs} canEdit={canEdit} canRun={canRun}
                     appPending={(diagram.app_settings_pending ?? []).includes(selected.slice(network.length + 1))}
                     appApplied={diagram.app_settings_applied?.[selected.slice(network.length + 1)]}
                     relations={diagram.relations ?? []} suggestions={diagram.suggestions ?? []}
                     onDeploy={onDeploy} onRemoveDisks={onRemoveDisks} onClose={() => onSelect(null)} onSelect={onSelect} />
        )}
      </div>
      {drag?.moved && (
        <div className={`drag-ghost network-graph${drag.over ? (drag.over.ok ? " ok" : " no") : ""}`} style={{ left: drag.x + 14, top: drag.y + 10 }}
             aria-hidden="true">
          <strong><IconImage icon={paletteIcon(drag.item)} /> {itemLabel(drag.item)}</strong>
          {drag.over && <span>{drag.over.ok ? `to ${drag.over.label}` : drag.over.why}</span>}
          {!drag.over && <span className="muted">Esc cancels</span>}
        </div>
      )}
      {dialog?.item.kind === "use" && data && (
        dialog.target?.host
          ? <AddUseDialog network={network} name={dialog.target.host} draft={draft} onClose={() => setDialog(null)} />
          : <UseHostPicker hosts={targetsFor(dialog.item, d.model, data, schemas).map((t) => t.host!).filter(Boolean)}
                           onPick={(host) => setDialog({ item: dialog.item, target: { id: host, label: host, ok: true, host } })}
                           onClose={() => setDialog(null)} />
      )}
      {dialog && dialog.item.kind !== "use" && schemas && data && (
        <DropDialog item={dialog.item} target={dialog.target} model={d.model} data={data} text={draft.yaml} schemas={schemas}
                    onSubmit={(target, form) => {
                      draft.change(changesFor(dialog.item, target, form, data));
                      // A new VM opens its panel, where its settings and any problem are
                      // (DRAFT-DIFF-AND-COMMANDS.md D0.5); other items keep the selection.
                      const added = addedHost(dialog.item, form);
                      if (added) onSelect(`${network}.${added}`);
                    }}
                    onClose={() => setDialog(null)} />
      )}
    </>
  );
}
