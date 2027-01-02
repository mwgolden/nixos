// A draft of one network file, and of its hosts' application settings files
// (app-settings/<network>/<host>.yaml, docs/plans/completed/APP-SETTINGS.md): edits
// sent to the server's preview (POST /api/networks/{name}/preview), which
// makes them in the YAML keeping its comments and layout and answers with
// the new texts, their checks and their diffs from the files on disk.
// Nothing is written until save(), which commits them together. Used by the
// editor page and by the network page's host panel.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type AppSettingsDraft, type Change, type Preview, type RebaseConflict, type RebaseResult, type Schemas, type SyncResult } from "./api";
import { describeCommand, withHostSelectors, type Command } from "./commands";

/** What the draft holds: the network file's text, and the application
 * settings files it changed (null: deleted). Each undo step is one of these. */
interface Doc {
  text: string;
  apps: Record<string, string | null>;
}

/** An undo step (DRAFT-DIFF-AND-COMMANDS.md, 3.3): the draft on its other side
 * (before it, in the undo stack; after it, in the redo stack), which is what
 * undo and redo restore, and the commands that made it, which say what it is. */
export interface Step {
  doc: Doc;
  commands: Command[];
  label: string;
  at: number; // when it was made
}

/** A step as the page shows it. */
export interface StepInfo { label: string; at: number }

/** A draft kept in the tab's sessionStorage (DRAFT-DIFF-AND-COMMANDS.md
 * C3.3), so the network page and the Editor share it and a reload keeps it:
 * the file's hash it was made on, the draft and its steps. */
export interface StoredDraft {
  v: 1; base: string; doc: Doc; past: Step[]; future: Step[]; at: number;
  // The files the draft was made on, to replay it on them as they are later (C4.2).
  baseText?: string; baseApps?: Record<string, string>;
}

/** The most steps kept with a stored draft: the oldest go first. */
const STORED_STEPS = 100;
const storeKey = (name: string, stale = false) => `nixlab.draft.${name}${stale ? ".stale" : ""}`;

/** The tab's kept draft of network name, or its stale one (made on another version of the file). */
export function readStored(name: string, stale = false): StoredDraft | null {
  try {
    const raw = sessionStorage.getItem(storeKey(name, stale));
    const d = raw ? JSON.parse(raw) : null;
    return d && d.v === 1 && typeof d.base === "string" && d.doc && typeof d.doc.text === "string" ? d : null;
  } catch {
    return null;
  }
}

function writeStored(name: string, d: StoredDraft | null, stale = false) {
  try {
    if (d) sessionStorage.setItem(storeKey(name, stale), JSON.stringify({ ...d, past: d.past.slice(-STORED_STEPS), future: d.future.slice(-STORED_STEPS) }));
    else sessionStorage.removeItem(storeKey(name, stale));
  } catch {
    // Full or unavailable: the draft is still here, only not kept.
  }
}

/** A stored draft made on another version of the file than the one on disk: kept, not applied. */
export interface StaleDraft { at: number; steps: number; base: string; rebasable: boolean }

const appBody = (apps: Doc["apps"]): Record<string, AppSettingsDraft> =>
  Object.fromEntries(Object.entries(apps).map(([h, text]) => [h, text === null ? { delete: true } : { text }]));

export interface Saved {
  commit: string | null;
  error: string | null; // saved, but not committed
  pushError: string | null;
}

export interface Draft {
  schemas: Schemas | null;
  state: Preview | null;
  fileLabel: string;
  yaml: string;
  error: string | null;
  saveError: { message: string; details: string[]; changedOnDisk?: boolean } | null;
  saved: Saved | null;
  synced: SyncResult | null;
  saving: boolean;
  dirty: boolean;
  canUndo: boolean;
  canRedo: boolean;
  /** The steps to undo, oldest first, and those to redo, the next first. */
  steps: { past: StepInfo[]; future: StepInfo[] };
  load: () => void;
  /** Throw the draft away, the one kept for this tab too, and read the file again. */
  discard: () => void;
  /** A draft kept from before the file changed on disk, not applied; null when there's none. */
  stale: StaleDraft | null;
  /** Forget the stale draft. */
  dropStale: () => void;
  /** The stale draft's steps ("stale") or this draft's ("draft", after a save was refused because the
   * file changed on disk) replayed on the file as it is now. Nothing changes until adopt(). */
  rebase: (which: "stale" | "draft") => Promise<RebaseResult>;
  /** A rebase's result becomes the draft, on the file as it is now, with the conflicts in keep done as mine. */
  adopt: (result: RebaseResult, keep: RebaseConflict[], which: "stale" | "draft") => void;
  change: (changes: Change[]) => void;
  /** Changes to a host's application settings file (made from the file on disk when the draft hasn't one). */
  changeApp: (host: string, changes: Change[]) => void;
  /** A host's application settings file as typed; "" or null deletes it. */
  setAppText: (host: string, text: string | null) => void;
  /** A removed host's application settings file, to a host the draft adds. */
  moveApp: (from: string, to: string) => void;
  editYaml: (text: string) => void;
  undo: () => void;
  redo: () => void;
  /** Undo (n > 0) or redo (n < 0) |n| steps at once. */
  goBack: (n: number) => void;
  save: () => Promise<boolean>;
}

/** pull: fast-forward the network repository first, so edits start from the remote's latest. */
export function useDraft(name: string, { pull = false }: { pull?: boolean } = {}): Draft {
  const [schemas, setSchemas] = useState<Schemas | null>(null);
  const [state, setState] = useState<Preview | null>(null);
  const [baseHash, setBaseHash] = useState("");
  const [yaml, setYaml] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<Draft["saveError"]>(null);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [synced, setSynced] = useState<SyncResult | null>(null);
  const [saving, setSaving] = useState(false);
  // The file as the server names it, such as networks/lab.yaml.
  const [fileLabel, setFileLabel] = useState(`networks/${name}.yaml`);
  // Texts before each edit, and those undone. Edits run one at a time, each
  // on the text the one before produced (text), so quick edits can't build
  // on a stale draft and lose each other. gen drops queued edits after a load.
  const [stack, setStack] = useState({ past: [] as Step[], future: [] as Step[] });
  const past = useRef<Step[]>([]);
  const future = useRef<Step[]>([]);
  const doc = useRef<Doc>({ text: "", apps: {} });
  // Each application settings file's hash when it was loaded or saved ("" when there was none).
  const appBase = useRef<Record<string, string>>({});
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const gen = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const typingFrom = useRef<string | null>(null);
  const publish = () => setStack({ past: [...past.current], future: [...future.current] });
  // Hosts renamed by edits the last preview hasn't shown yet: old name -> new.
  const renamed = useRef(new Map<string, string>());
  const pending = useRef(0); // edits queued and not answered yet
  const base = useRef(""); // the file's hash on disk when it was read, as baseHash
  // The files as read then, to replay the draft on them as they are later.
  const baseText = useRef("");
  const baseApps = useRef<Record<string, string>>({});
  const [stale, setStale] = useState<StaleDraft | null>(null);

  const load = useCallback(() => {
    gen.current++;
    renamed.current.clear();
    setError(null);
    setSaveError(null);
    past.current = [];
    future.current = [];
    publish();
    const pulled = pull ? api.sync().then(setSynced).catch(() => setSynced(null)) : Promise.resolve();
    pulled
      .then(() => Promise.all([api.network(name), api.schema()]))
      .then(([file, s]) => {
        setSchemas(s);
        setBaseHash(file.hash);
        base.current = file.hash;
        baseText.current = file.text;
        baseApps.current = diskApps(file.app_settings);
        setFileLabel(file.file);
        setYaml(file.text);
        doc.current = { text: file.text, apps: {} };
        appBase.current = Object.fromEntries(Object.entries(file.app_settings ?? {}).map(([h, f]) => [h, f.hash]));
        setState({ ...file, diff: "" });
        // The draft this tab kept: carried on when it was made on this file,
        // else kept aside until it's rebased or dropped.
        const kept = readStored(name);
        if (kept && kept.base !== file.hash) {
          // Moved aside, so this file's edits don't write over it.
          writeStored(name, kept, true);
          writeStored(name, null);
        }
        const aside = readStored(name, true);
        setStale(aside ? { at: aside.at, steps: aside.past.length, base: aside.base, rebasable: aside.baseText !== undefined } : null);
        if (kept && kept.base === file.hash) {
          past.current = kept.past;
          future.current = kept.future;
          publish();
          enqueue(() => ({ text: kept.doc.text, app_settings: appBody(kept.doc.apps) }), true);
        }
      })
      .catch((e) => setError(e.message));
  }, [name, pull]);
  useEffect(load, [load]);

  type Body = { text: string; changes?: Change[]; app_settings?: Record<string, AppSettingsDraft> };
  /** Queue a preview built from the draft when its turn comes. before runs first, with the draft. */
  const enqueue = (body: (current: Doc) => Body, showText: boolean, before?: (current: Doc) => void) => {
    const mine = gen.current;
    setSaved(null);
    pending.current++;
    queue.current = queue.current.then(() => {
      if (mine !== gen.current) return;
      before?.(doc.current);
      const b = body(doc.current);
      return api.preview(name, { ...b, app_settings: b.app_settings ?? appBody(doc.current.apps) }).then((p) => {
        if (mine !== gen.current) return;
        // The draft keeps only the application settings files that differ from the disk.
        const apps: Doc["apps"] = {};
        for (const [h, f] of Object.entries(p.app_settings ?? {})) if (f.changed) apps[h] = f.exists ? f.text : null;
        doc.current = { text: p.text, apps };
        // With no edit left in the queue the page reads the new names from this preview.
        if (pending.current === 1) renamed.current.clear();
        setState(p);
        keep(p);
        setError(null);
        if (showText) setYaml(p.text);
      }).catch((e) => { if (mine === gen.current) setError(e.message); });
    }).finally(() => { pending.current--; });
  };
  /** The draft into the tab's storage while it has changes; out of it once it has none. */
  const keep = (p: Preview) => {
    const dirty = p.diff !== "" || Object.values(p.app_settings ?? {}).some((f) => f.changed);
    writeStored(name, dirty ? { v: 1, base: base.current, doc: doc.current, past: past.current, future: future.current, at: Date.now(),
                                baseText: baseText.current, baseApps: baseApps.current } : null);
  };

  const discard = () => {
    writeStored(name, null);
    load();
  };
  const dropStale = () => {
    writeStored(name, null, true);
    setStale(null);
  };

  const rebase = (which: "stale" | "draft"): Promise<RebaseResult> => {
    const from = which === "stale" ? readStored(name, true) : null;
    if (which === "stale" && (!from || from.baseText === undefined)) return Promise.reject(new Error("There's no kept draft to replay."));
    const steps = which === "stale" ? from!.past : past.current;
    return queue.current.then(() => api.rebase(name, {
      base_text: which === "stale" ? from!.baseText! : baseText.current,
      base_apps: which === "stale" ? from!.baseApps ?? {} : baseApps.current,
      steps: steps.map((st) => ({ commands: st.commands, before: st.doc })),
    }));
  };

  const adopt = (result: RebaseResult, keep: RebaseConflict[], which: "stale" | "draft") => {
    gen.current++; // edits still queued were made on the old file
    renamed.current.clear();
    const replayedFrom = which === "stale" ? readStored(name, true)?.past ?? [] : past.current;
    base.current = result.hash;
    setBaseHash(result.hash);
    baseText.current = result.base_text;
    baseApps.current = { ...result.base_apps };
    appBase.current = { ...result.app_hashes };
    const disk: Doc = { text: result.base_text, apps: {} };
    doc.current = { text: result.text, apps: result.apps };
    // One step back to the file as it is now; the replayed steps' own snapshots were of the old file.
    past.current = [{ doc: disk, commands: replayedFrom.flatMap((st) => st.commands),
                      label: `Replay ${result.steps} step${result.steps === 1 ? "" : "s"} on the file as it is now`, at: Date.now() }];
    future.current = [];
    publish();
    setSaveError(null);
    if (which === "stale") dropStale();
    enqueue(() => ({ text: result.text, app_settings: appBody(result.apps) }), true);
    for (const c of keep) {
      if (!c.change) continue;
      if (c.host) changeApp(c.host, [c.change]);
      else change([c.change]);
    }
  };

  /** A new step from current, made by command: the redo stack goes. */
  const step = (command: Command) => (current: Doc) => {
    past.current.push({ doc: current, commands: [command], label: describeCommand(command, state?.data), at: Date.now() });
    future.current = [];
    publish();
  };

  const change = (changes: Change[]) => {
    // Hosts by name, not by index: the command then means the same after other edits.
    // A host renamed by an edit still queued is named as it will be by then.
    const named = withHostSelectors(changes, state?.data).map((c) => {
      const at = c.path[1];
      if (c.path[0] !== "hosts" || at === null || typeof at !== "object" || typeof at.name !== "string") return c;
      const now = renamed.current.get(at.name);
      return now === undefined ? c : { ...c, path: ["hosts", { ...at, name: now }, ...c.path.slice(2)] };
    });
    for (const c of named) {
      const at = c.path[1];
      if (c.op === "set" && c.path.length === 3 && c.path[0] === "hosts" && c.path[2] === "name" && typeof c.value === "string"
          && at !== null && typeof at === "object" && typeof at.name === "string") {
        for (const [from, to] of renamed.current) if (to === at.name) renamed.current.set(from, c.value);
        renamed.current.set(at.name, c.value);
      }
    }
    enqueue((current) => ({ text: current.text, changes: named }), true, step({ kind: "changes", changes: named }));
  };

  const changeApp = (host: string, changes: Change[]) =>
    enqueue((current) => ({
      text: current.text,
      app_settings: { ...appBody(current.apps), [host]: { text: current.apps[host] ?? undefined, changes } },
    }), false, step({ kind: "app", host, changes }));

  const setAppText = (host: string, typed: string | null) => {
    const gone = typed === null || typed.trim() === "";
    enqueue((current) => ({
      text: current.text,
      app_settings: { ...appBody(current.apps), [host]: gone ? { delete: true } : { text: typed } },
    }), false, step({ kind: "app_text", host, text: gone ? null : typed }));
  };

  const moveApp = (from: string, to: string) =>
    enqueue((current) => {
      const moved = from in current.apps ? current.apps[from] : state?.app_settings?.[from]?.text ?? "";
      return {
        text: current.text,
        app_settings: { ...appBody(current.apps), [from]: { delete: true }, [to]: { text: moved ?? "" } },
      };
    }, false, step({ kind: "move_app", from, to }));

  // Typing in the YAML: one undo step per pause.
  const editYaml = (typed: string) => {
    setYaml(typed);
    if (typingFrom.current === null) typingFrom.current = doc.current.text;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const from = typingFrom.current;
      typingFrom.current = null;
      enqueue((current) => ({ text: typed, app_settings: appBody(current.apps) }), false, (current) => {
        if (from !== null && from !== typed) step({ kind: "text", from, to: typed })({ ...current, text: from });
      });
    }, 450);
  };

  // Back to a whole earlier draft: the network file and the application settings files.
  const restore = (to: Doc): Body => ({ text: to.text, app_settings: appBody(to.apps) });
  // A step moves between the stacks with the draft from its other side.
  const undo = () => {
    let to: Doc | undefined;
    enqueue(() => restore(to!), true, (current) => {
      const s = past.current.pop();
      if (s === undefined) { to = current; return; }
      to = s.doc;
      future.current.push({ ...s, doc: current });
      publish();
    });
  };
  const redo = () => {
    let to: Doc | undefined;
    enqueue(() => restore(to!), true, (current) => {
      const s = future.current.pop();
      if (s === undefined) { to = current; return; }
      to = s.doc;
      past.current.push({ ...s, doc: current });
      publish();
    });
  };

  const save = async () => {
    if (!state) return false;
    setSaving(true);
    setSaveError(null);
    try {
      await queue.current; // every edit made so far is in the draft
      const apps = Object.fromEntries(Object.entries(doc.current.apps)
        .map(([h, text]) => [h, { base_hash: appBase.current[h] ?? "", text }]));
      const result = await api.save(name, baseHash, doc.current.text, apps);
      setBaseHash(result.hash);
      doc.current = { text: result.text, apps: {} };
      appBase.current = Object.fromEntries(Object.entries(result.app_settings ?? {}).map(([h, f]) => [h, f.hash]));
      setState((s) => s && {
        ...s, text: result.text, diff: "", hash: result.hash, app_settings: result.app_settings,
        summary: null, changes: { network: false, hosts: {}, app_settings: [] },
      });
      setSaved({ commit: result.commit, error: result.commit_error, pushError: result.push_error });
      base.current = result.hash;
      baseText.current = result.text;
      baseApps.current = diskApps(result.app_settings);
      writeStored(name, null);
      past.current = [];
      future.current = [];
      publish();
      return true;
    } catch (e) {
      setSaveError({
        message: e instanceof Error ? e.message : String(e), details: e instanceof ApiError ? e.details : [],
        changedOnDisk: e instanceof ApiError && e.status === 409 && (e.body as { reason?: string } | null)?.reason === "changed_on_disk",
      });
      return false;
    } finally {
      setSaving(false);
    }
  };

  return {
    schemas, state, fileLabel, yaml, error, saveError, saved, synced, saving,
    dirty: !!state && (state.diff !== "" || Object.values(state.app_settings ?? {}).some((f) => f.changed)),
    canUndo: stack.past.length > 0, canRedo: stack.future.length > 0,
    steps: { past: stack.past.map(info), future: [...stack.future].reverse().map(info) },
    load, discard, stale, dropStale, rebase, adopt, change, changeApp, setAppText, moveApp, editYaml, undo, redo, save,
    goBack: (n: number) => { for (let i = 0; i < Math.abs(n); i++) (n > 0 ? undo : redo)(); },
  };
}

const info = (s: Step): StepInfo => ({ label: s.label, at: s.at });

/** The application settings files on disk, by host, from a file's answer. */
const diskApps = (files: Record<string, { text: string; hash: string }> | undefined): Record<string, string> =>
  Object.fromEntries(Object.entries(files ?? {}).filter(([, f]) => f.hash !== "").map(([h, f]) => [h, f.text]));

/** Undo and Redo, saying which step each takes back or does again, and the
 * draft's History: every step, to go back or forward to any of them
 * (DRAFT-DIFF-AND-COMMANDS.md C3.2). small: as the draft bar's small buttons. */
export function UndoControls({ draft, small }: { draft: Draft; small?: boolean }) {
  const { past, future } = draft.steps;
  const cls = small ? "small-button" : undefined;
  const last = past[past.length - 1];
  const next = future[0];
  const ref = useRef<HTMLDetailsElement>(null);
  const go = (n: number) => { draft.goBack(n); if (ref.current) ref.current.open = false; };
  // A click anywhere else, or Escape, closes the list.
  useEffect(() => {
    const close = (e: Event) => {
      const el = ref.current;
      if (!el?.open) return;
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !el.contains(e.target as Node)) el.open = false;
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", close); };
  }, []);
  const when = (at: number) => new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return (
    <>
      <button className={cls} onClick={draft.undo} disabled={!draft.canUndo}
              title={last ? `Undo: ${last.label} (Ctrl+Z)` : "Nothing to undo"}>Undo</button>
      <button className={cls} onClick={draft.redo} disabled={!draft.canRedo}
              title={next ? `Redo: ${next.label} (Ctrl+Shift+Z)` : "Nothing to redo"}>Redo</button>
      {(past.length > 0 || future.length > 0) && (
        <details className="history-menu" ref={ref}>
          <summary className={cls ?? "button"}>History</summary>
          <ol className="host-menu" aria-label="The draft's steps">
            <li><button onClick={() => go(past.length)} disabled={!past.length}>The file as saved</button></li>
            {past.map((st, i) => {
              const back = past.length - 1 - i;
              return (
                <li key={`p${i}`}>
                  <button onClick={() => go(back)} disabled={back === 0} aria-current={back === 0 ? "step" : undefined}>
                    {st.label} <span className="muted small">{back === 0 ? "· now" : when(st.at)}</span>
                  </button>
                </li>
              );
            })}
            {future.map((st, j) => (
              <li key={`f${j}`} className="undone">
                <button onClick={() => go(-(j + 1))}>{st.label} <span className="muted small">· undone</span></button>
              </li>
            ))}
          </ol>
        </details>
      )}
    </>
  );
}

/** What the last save did, or why it failed. */
export function SaveNotices({ draft }: { draft: Draft }) {
  const { saved, saveError, fileLabel } = draft;
  return (
    <>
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
    </>
  );
}

/** Ctrl+Z and Ctrl+Shift+Z (or Ctrl+Y) for a draft, except while typing in a field, which has its own undo. */
export function useUndoKeys(draft: Draft, enabled = true) {
  const ref = useRef(draft);
  ref.current = draft;
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      const key = e.key.toLowerCase();
      if (key === "z" && !e.shiftKey) { e.preventDefault(); ref.current.undo(); }
      else if ((key === "z" && e.shiftKey) || key === "y") { e.preventDefault(); ref.current.redo(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled]);
}
