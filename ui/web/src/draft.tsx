// A draft of one network file: edits sent to the server's preview (POST
// /api/networks/{name}/preview), which makes them in the YAML keeping its
// comments and layout and answers with the new text, its checks and its
// diff from the file on disk. Nothing is written until save(). Used by the
// editor page and by the network page's host panel.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Change, type Preview, type Schemas, type SyncResult } from "./api";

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
  const [stack, setStack] = useState({ past: [] as string[], future: [] as string[] });
  const past = useRef<string[]>([]);
  const future = useRef<string[]>([]);
  const text = useRef("");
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
        text.current = file.text;
        setState({ ...file, diff: "" });
      })
      .catch((e) => setError(e.message));
  }, [name, pull]);
  useEffect(load, [load]);

  /** Queue a preview built from the draft's text when its turn comes. before runs first, with that text. */
  const enqueue = (body: (current: string) => { text: string; changes?: Change[] }, showText: boolean,
                   before?: (current: string) => void) => {
    const mine = gen.current;
    setSaved(null);
    queue.current = queue.current.then(() => {
      if (mine !== gen.current) return;
      before?.(text.current);
      return api.preview(name, body(text.current)).then((p) => {
        if (mine !== gen.current) return;
        text.current = p.text;
        setState(p);
        setError(null);
        if (showText) setYaml(p.text);
      }).catch((e) => { if (mine === gen.current) setError(e.message); });
    });
  };

  const change = (changes: Change[]) =>
    enqueue((current) => ({ text: current, changes }), true, (current) => {
      past.current.push(current);
      future.current = [];
      publish();
    });

  // Typing in the YAML: one undo step per pause.
  const editYaml = (typed: string) => {
    setYaml(typed);
    if (typingFrom.current === null) typingFrom.current = text.current;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const from = typingFrom.current;
      typingFrom.current = null;
      enqueue(() => ({ text: typed }), false, () => {
        if (from !== null && from !== typed) {
          past.current.push(from);
          future.current = [];
          publish();
        }
      });
    }, 450);
  };

  const undo = () => {
    let to: string | undefined;
    enqueue(() => ({ text: to! }), true, (current) => {
      to = past.current.pop();
      if (to === undefined) { to = current; return; }
      future.current.push(current);
      publish();
    });
  };
  const redo = () => {
    let to: string | undefined;
    enqueue(() => ({ text: to! }), true, (current) => {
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
      const result = await api.save(name, baseHash, text.current);
      setBaseHash(result.hash);
      setState((s) => s && { ...s, text: result.text, diff: "", hash: result.hash });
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
    dirty: !!state && state.diff !== "",
    canUndo: stack.past.length > 0, canRedo: stack.future.length > 0,
    load, change, editYaml, undo, redo, save,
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
