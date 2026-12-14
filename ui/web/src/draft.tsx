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
  // Texts before each edit, and those undone; the draft's text is state.text.
  const [past, setPast] = useState<string[]>([]);
  const [future, setFuture] = useState<string[]>([]);
  const seq = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const typingFrom = useRef<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    setSaveError(null);
    setPast([]);
    setFuture([]);
    const pulled = pull ? api.sync().then(setSynced).catch(() => setSynced(null)) : Promise.resolve();
    pulled
      .then(() => Promise.all([api.network(name), api.schema()]))
      .then(([file, s]) => {
        setSchemas(s);
        setBaseHash(file.hash);
        setFileLabel(file.file);
        setYaml(file.text);
        setState({ ...file, diff: "" });
      })
      .catch((e) => setError(e.message));
  }, [name, pull]);
  useEffect(load, [load]);

  const preview = (body: { text?: string; changes?: Change[] }, showText: boolean) => {
    const mine = ++seq.current;
    setSaved(null);
    return api.preview(name, body).then((p) => {
      if (mine !== seq.current) return;
      setState(p);
      setError(null);
      if (showText) setYaml(p.text);
    }).catch((e) => mine === seq.current && setError(e.message));
  };

  const change = (changes: Change[]) => {
    if (!state) return;
    setPast((p) => [...p, state.text]);
    setFuture([]);
    preview({ text: state.text, changes }, true);
  };

  // Typing in the YAML: one undo step per pause.
  const editYaml = (text: string) => {
    setYaml(text);
    if (typingFrom.current === null && state) typingFrom.current = state.text;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const from = typingFrom.current;
      typingFrom.current = null;
      if (from !== null && from !== text) {
        setPast((p) => [...p, from]);
        setFuture([]);
      }
      preview({ text }, false);
    }, 450);
  };

  const undo = () => {
    if (!state || !past.length) return;
    const prev = past[past.length - 1];
    setPast(past.slice(0, -1));
    setFuture([...future, state.text]);
    preview({ text: prev }, true);
  };
  const redo = () => {
    if (!state || !future.length) return;
    const next = future[future.length - 1];
    setFuture(future.slice(0, -1));
    setPast([...past, state.text]);
    preview({ text: next }, true);
  };

  const save = async () => {
    if (!state) return false;
    setSaving(true);
    setSaveError(null);
    try {
      const result = await api.save(name, baseHash, state.text);
      setBaseHash(result.hash);
      setState({ ...state, diff: "", hash: result.hash });
      setSaved({ commit: result.commit, error: result.commit_error, pushError: result.push_error });
      setPast([]);
      setFuture([]);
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
    canUndo: past.length > 0, canRedo: future.length > 0,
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
