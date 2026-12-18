// A draft of one network file, and of its hosts' application settings files
// (app-settings/<network>/<host>.yaml, docs/plans/completed/APP-SETTINGS.md): edits
// sent to the server's preview (POST /api/networks/{name}/preview), which
// makes them in the YAML keeping its comments and layout and answers with
// the new texts, their checks and their diffs from the files on disk.
// Nothing is written until save(), which commits them together. Used by the
// editor page and by the network page's host panel.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type AppSettingsDraft, type Change, type Preview, type Schemas, type SyncResult } from "./api";

/** What the draft holds: the network file's text, and the application
 * settings files it changed (null: deleted). Each undo step is one of these. */
interface Doc {
  text: string;
  apps: Record<string, string | null>;
}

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
  saveError: { message: string; details: string[] } | null;
  saved: Saved | null;
  synced: SyncResult | null;
  saving: boolean;
  dirty: boolean;
  canUndo: boolean;
  canRedo: boolean;
  load: () => void;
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
  const [stack, setStack] = useState({ past: [] as Doc[], future: [] as Doc[] });
  const past = useRef<Doc[]>([]);
  const future = useRef<Doc[]>([]);
  const doc = useRef<Doc>({ text: "", apps: {} });
  // Each application settings file's hash when it was loaded or saved ("" when there was none).
  const appBase = useRef<Record<string, string>>({});
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const gen = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const typingFrom = useRef<string | null>(null);
  const publish = () => setStack({ past: [...past.current], future: [...future.current] });

  const load = useCallback(() => {
    gen.current++;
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
        setFileLabel(file.file);
        setYaml(file.text);
        doc.current = { text: file.text, apps: {} };
        appBase.current = Object.fromEntries(Object.entries(file.app_settings ?? {}).map(([h, f]) => [h, f.hash]));
        setState({ ...file, diff: "" });
      })
      .catch((e) => setError(e.message));
  }, [name, pull]);
  useEffect(load, [load]);

  type Body = { text: string; changes?: Change[]; app_settings?: Record<string, AppSettingsDraft> };
  /** Queue a preview built from the draft when its turn comes. before runs first, with the draft. */
  const enqueue = (body: (current: Doc) => Body, showText: boolean, before?: (current: Doc) => void) => {
    const mine = gen.current;
    setSaved(null);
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
        setState(p);
        setError(null);
        if (showText) setYaml(p.text);
      }).catch((e) => { if (mine === gen.current) setError(e.message); });
    });
  };
  const step = (current: Doc) => {
    past.current.push(current);
    future.current = [];
    publish();
  };

  const change = (changes: Change[]) => enqueue((current) => ({ text: current.text, changes }), true, step);

  const changeApp = (host: string, changes: Change[]) =>
    enqueue((current) => ({
      text: current.text,
      app_settings: { ...appBody(current.apps), [host]: { text: current.apps[host] ?? undefined, changes } },
    }), false, step);

  const setAppText = (host: string, typed: string | null) =>
    enqueue((current) => ({
      text: current.text,
      app_settings: { ...appBody(current.apps), [host]: typed === null || typed.trim() === "" ? { delete: true } : { text: typed } },
    }), false, step);

  const moveApp = (from: string, to: string) =>
    enqueue((current) => {
      const moved = from in current.apps ? current.apps[from] : state?.app_settings?.[from]?.text ?? "";
      return {
        text: current.text,
        app_settings: { ...appBody(current.apps), [from]: { delete: true }, [to]: { text: moved ?? "" } },
      };
    }, false, step);

  // Typing in the YAML: one undo step per pause.
  const editYaml = (typed: string) => {
    setYaml(typed);
    if (typingFrom.current === null) typingFrom.current = doc.current.text;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const from = typingFrom.current;
      typingFrom.current = null;
      enqueue((current) => ({ text: typed, app_settings: appBody(current.apps) }), false, (current) => {
        if (from !== null && from !== typed) step({ ...current, text: from });
      });
    }, 450);
  };

  // Back to a whole earlier draft: the network file and the application settings files.
  const restore = (to: Doc): Body => ({ text: to.text, app_settings: appBody(to.apps) });
  const undo = () => {
    let to: Doc | undefined;
    enqueue(() => restore(to!), true, (current) => {
      to = past.current.pop();
      if (to === undefined) { to = current; return; }
      future.current.push(current);
      publish();
    });
  };
  const redo = () => {
    let to: Doc | undefined;
    enqueue(() => restore(to!), true, (current) => {
      to = future.current.pop();
      if (to === undefined) { to = current; return; }
      past.current.push(current);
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
      past.current = [];
      future.current = [];
      publish();
      return true;
    } catch (e) {
      setSaveError({ message: e instanceof Error ? e.message : String(e), details: e instanceof ApiError ? e.details : [] });
      return false;
    } finally {
      setSaving(false);
    }
  };

  return {
    schemas, state, fileLabel, yaml, error, saveError, saved, synced, saving,
    dirty: !!state && (state.diff !== "" || Object.values(state.app_settings ?? {}).some((f) => f.changed)),
    canUndo: stack.past.length > 0, canRedo: stack.future.length > 0,
    load, change, changeApp, setAppText, moveApp, editYaml, undo, redo, save,
  };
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
