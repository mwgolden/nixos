// Replaying a draft on the file as it is on disk now
// (docs/plans/DRAFT-DIFF-AND-COMMANDS.md, 3.4 and C4.2): after a save was
// refused because the file changed, or for a draft this tab kept from
// before it changed. The server replays the steps (POST …/rebase); this
// shows what changed on disk, what was replayed and each conflict, with
// Keep mine or Keep theirs, and makes the result the draft.

import { useEffect, useRef, useState } from "react";
import type { RebaseConflict, RebaseResult } from "./api";
import type { Draft } from "./draft";
import { entryText, groupEntries, pathText } from "./structure";

const show = (v: unknown) => (v === null || v === undefined ? "none" : typeof v === "string" ? v : JSON.stringify(v));

/** What a conflict is about, in a few words. */
export function conflictTitle(c: RebaseConflict): string {
  // A host's own entry as the rest of the UI names it: postgres: settings.port.
  const [top, at] = c.path;
  const named = top === "hosts" && at !== null && typeof at === "object" && typeof at.name === "string";
  const where = named ? [at.name, pathText(c.path.slice(2))].filter(Boolean).join(": ") : pathText(c.path);
  const host = c.host ? `${c.host}'s application settings` : "";
  if (c.kind === "text") return "YAML typed in the editor";
  if (c.kind === "app_text" || c.kind === "move_app") return host || "application settings";
  return [host, where].filter(Boolean).join(": ") || "the file";
}

/** Whether Keep mine can be offered: a change that can be made on the new file. */
export const canKeepMine = (c: RebaseConflict) => !!c.change && c.reason === "changed";

export function RebaseDialog({ draft, which, onClose }: { draft: Draft; which: "stale" | "draft"; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [result, setResult] = useState<RebaseResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mine, setMine] = useState<Set<number>>(new Set());
  useEffect(() => { ref.current?.showModal(); }, []);
  useEffect(() => {
    draft.rebase(which).then(setResult).catch((e) => setError(e instanceof Error ? e.message : String(e)));
    // Once, when it opens: the draft's later renders don't replay it again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const toggle = (i: number) => setMine((m) => { const n = new Set(m); if (n.has(i)) n.delete(i); else n.add(i); return n; });
  const use = () => {
    if (!result) return;
    draft.adopt(result, result.conflicts.filter((_, i) => mine.has(i)), which);
    ref.current?.close();
  };
  const theirs = result ? groupEntries(result.theirs) : [];
  return (
    // Its close and cancel stop here: React passes them on to the review drawer it's opened from, which would close too.
    <dialog ref={ref} className="confirm rebase-dialog" aria-labelledby="rebase-title"
            onClose={(e) => { e.stopPropagation(); onClose(); }} onCancel={(e) => e.stopPropagation()}>
      <h2 id="rebase-title">Replay {which === "stale" ? "the kept draft" : "your changes"} on the file as it is now</h2>
      {!result && !error && <p className="muted">Replaying…</p>}
      {error && <div className="notice error" role="alert">{error}</div>}
      {result && <>
        <p>
          <code>{draft.fileLabel}</code> changed on disk since {which === "stale" ? "that draft was" : "you"} started.{" "}
          {result.replayed} of {result.steps} step{result.steps === 1 ? "" : "s"} replayed on it without a conflict
          {result.conflicts.length ? `; ${result.conflicts.length} change${result.conflicts.length === 1 ? "" : "s"} conflict.` : "."}
        </p>
        {theirs.length > 0 && (
          <details className="review-changes" open={theirs.length < 4}>
            <summary>What changed on disk</summary>
            {theirs.map((g) => (
              <div key={g.host ?? ""} className="review-change-group">
                <h4>{g.host === null ? "The network" : <code>{g.host}</code>}</h4>
                <ul>{g.entries.map((e, i) => <li key={i} className={`change-${e.kind}`}>{entryText(e)}</li>)}</ul>
              </div>
            ))}
          </details>
        )}
        {result.conflicts.length > 0 && (
          <section className="rebase-conflicts">
            <h3>Conflicts</h3>
            <p className="muted small">Each keeps what's on disk unless you keep yours.</p>
            <ul>
              {result.conflicts.map((c, i) => (
                <li key={i}>
                  <strong>{conflictTitle(c)}</strong>
                  {c.reason !== "changed" && <div className="small">{c.message}</div>}
                  {c.reason === "changed" && (
                    <div className="rebase-sides small">
                      <span>Changed on disk too: <code>{show(c.theirs)}</code></span>
                      <span>Yours: <code>{show(c.mine)}</code></span>
                    </div>
                  )}
                  {canKeepMine(c) ? (
                    <div className="rebase-choice" role="radiogroup" aria-label={`Which to keep for ${conflictTitle(c)}`}>
                      <label className="check"><input type="radio" checked={!mine.has(i)} onChange={() => mine.has(i) && toggle(i)} /> Keep theirs</label>
                      <label className="check"><input type="radio" checked={mine.has(i)} onChange={() => !mine.has(i) && toggle(i)} /> Keep mine</label>
                    </div>
                  ) : (
                    <div className="muted small">
                      {c.reason === "gone" ? "What it changed isn't in the file any more, so it's left out."
                        : "Left out: make it again on the new file if you still want it."}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}
        <p className="muted small">Nothing is saved: the result becomes your draft, to review and save as usual.</p>
      </>}
      <div className="dialog-buttons">
        <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
        <button type="button" className="primary" onClick={use} disabled={!result}>Use this draft</button>
      </div>
    </dialog>
  );
}

/** A draft this tab kept from before the file changed on disk: not applied, to replay on the file or drop. */
export function StaleDraftNotice({ draft }: { draft: Draft }) {
  const [open, setOpen] = useState(false);
  const { stale } = draft;
  if (!stale) return null;
  const when = new Date(stale.at).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
  return (
    <div className="notice warn" role="status">
      This tab kept a draft from {when} ({stale.steps} step{stale.steps === 1 ? "" : "s"}), made before{" "}
      <code>{draft.fileLabel}</code> changed on disk, so it isn't applied.
      <span className="actions">
        {stale.rebasable && <button className="small-button" onClick={() => setOpen(true)}
                                    title={draft.dirty ? "Your edits since are replaced by the result" : undefined}>Replay it on the file…</button>}
        <button className="small-button" onClick={draft.dropStale}>Drop it</button>
      </span>
      {open && <RebaseDialog draft={draft} which="stale" onClose={() => setOpen(false)} />}
    </div>
  );
}
