// The Releases page: the network repository's releases, making one from the
// branch's head, and choosing which one deploys use (docs/plans/HOME-CORE.md,
// 3.4). Selecting shows the release's checks against today's code, its diff
// from the selected one, and whether it's a rollback, before anything changes.

import { useEffect, useState } from "react";
import { api, type Release, type ReleasePreview, type Selected } from "./api";
import { DiffView } from "./forms";
import { useCan } from "./Role";

export function when(iso: string) {
  return iso ? new Date(iso).toLocaleString() : "";
}

/** A release's checks against today's code and its diff from the selected one, for choosing it. */
export function useReleasePreview(tag: string | null) {
  const [preview, setPreview] = useState<ReleasePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setPreview(null);
    setError(null);
    if (tag) api.previewRelease(tag).then(setPreview).catch((e: Error) => setError(e.message));
  }, [tag]);
  return { preview, error, setError };
}

/** What selecting a release would do: its checks, a rollback, hosts it drops, and its diff. */
export function ReleasePreviewView({ preview, error }: { preview: ReleasePreview | null; error: string | null }) {
  const r = preview?.release;
  return (
    <>
      {error && <div className="notice error" role="alert">{error}</div>}
      {!preview && !error && <p className="muted">Checking…</p>}
      {preview && r && (
        <>
          <p className="muted small">Made by {r.made_by} on {when(r.date)}, from code {r.code_commit.slice(0, 12)}.</p>
          {r.notes && <p className="release-notes">{r.notes}</p>}
          {preview.errors.length > 0 && (
            <div className="notice error">
              It fails today's checks, so it can't be selected:
              <ul>{preview.errors.map((m, i) => <li key={i}>{m}</li>)}</ul>
            </div>
          )}
          {preview.warnings.length > 0 && (
            <div className="notice warn"><ul>{preview.warnings.map((m, i) => <li key={i}>{m}</li>)}</ul></div>
          )}
          {preview.older && (
            <div className="notice warn">
              This is older than the selected release ({preview.current?.tag}): a rollback of the network files, not of
              data. Disks keep what's on them.
            </div>
          )}
          {preview.dropped_hosts.length > 0 && (
            <div className="notice warn">
              These hosts are in the selected release but not this one. The next deploy of their network finds them
              orphaned and asks before deleting them: {preview.dropped_hosts.map((h) => <code key={h}>{h} </code>)}
            </div>
          )}
          {(preview.app_settings_hosts ?? []).length > 0 && (
            <div className="notice">
              It changes the application settings of {preview.app_settings_hosts!.map((h) => <code key={h}>{h} </code>)}.
              They apply when each is next deployed.
            </div>
          )}
          {preview.current
            ? <><h3>Changes from {preview.current.tag}</h3><DiffView diff={preview.diff} /></>
            : <p>No release is selected yet: deploys will use this one.</p>}
        </>
      )}
    </>
  );
}

function SelectDialog({ tag, onClose, onSelected }: { tag: string; onClose: () => void; onSelected: () => void }) {
  const { preview, error, setError } = useReleasePreview(tag);
  const [selecting, setSelecting] = useState(false);

  const select = () => {
    setSelecting(true);
    api.selectRelease(tag)
      .then(() => { onSelected(); onClose(); })
      .catch((e: Error) => setError(e.message))
      .finally(() => setSelecting(false));
  };

  const r = preview?.release;
  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-label={`Select ${tag}`}>
      <div className="dialog-box">
        <h2>Select {tag}{r?.code_name && <> <span className="code-name">{r.code_name}</span></>}?</h2>
        <ReleasePreviewView preview={preview} error={error} />
        <div className="actions">
          <button onClick={onClose}>Cancel</button>
          <button onClick={select} disabled={!preview || preview.errors.length > 0 || selecting}>
            {selecting ? "Selecting…" : "Select"}
          </button>
        </div>
      </div>
    </div>
  );
}

export function ReleasesPage() {
  const [releases, setReleases] = useState<Release[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [status, setStatus] = useState<{ selected: Selected | null; branch_ahead: number | null } | null>(null);
  const [codeName, setCodeName] = useState("");
  const [notes, setNotes] = useState("");
  const [making, setMaking] = useState(false);
  const [makeError, setMakeError] = useState<string | null>(null);
  const [made, setMade] = useState<Release | null>(null);
  const [selecting, setSelecting] = useState<string | null>(null);
  const canRelease = useCan("operator");

  const load = () => {
    api.releases().then((d) => { setReleases(d.releases); setListError(d.error); }).catch((e: Error) => setListError(e.message));
    api.selected().then(setStatus).catch(() => setStatus(null));
  };
  useEffect(load, []);

  const make = (thenSelect: boolean) => {
    setMaking(true);
    setMakeError(null);
    setMade(null);
    api.makeRelease(codeName.trim(), notes)
      .then((r) => {
        setMade(r);
        setCodeName("");
        setNotes("");
        load();
        if (thenSelect) setSelecting(r.tag);
      })
      .catch((e: Error) => setMakeError(e.message))
      .finally(() => setMaking(false));
  };

  const selected = status?.selected ?? null;
  return (
    <>
      <div className="page-head"><h1>Releases</h1></div>
      <p className="lede">
        Deploys use only the selected release of the network files, never the branch you edit. A release is a tag on
        the network repository; making one checks every file as committed.
      </p>

      <section className="repo-status">
        {selected
          ? <div>Deploys use <strong>{selected.tag}</strong> <span className="code-name">{selected.code_name}</span>{" "}
              <span className="muted small">selected {when(selected.at)}{selected.by && ` by ${selected.by}`}</span>
              {status?.branch_ahead ? <div className="muted small">The branch has {status.branch_ahead} commit
                {status.branch_ahead === 1 ? "" : "s"} not in it.</div> : null}
            </div>
          : <div><strong>No release is selected.</strong> Make one below and select it before deploying.</div>}
      </section>

      {canRelease && <section>
        <h2>Make a release</h2>
        <p className="muted small">From the branch's head. It needs everything committed and every file passing the checks.</p>
        <div className="field-grid">
          <div className="field">
            <label htmlFor="release-name">Code name</label>
            <input id="release-name" value={codeName} onChange={(e) => setCodeName(e.target.value)} spellCheck={false}
                   placeholder="made up if empty, such as eager_turing" />
          </div>
        </div>
        <div className="field">
          <label htmlFor="release-notes">Notes</label>
          <textarea id="release-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </div>
        <div className="actions">
          <button onClick={() => make(false)} disabled={making}>{making ? "Releasing…" : "Release"}</button>
          <button onClick={() => make(true)} disabled={making}>Release and select…</button>
        </div>
        {makeError && <div className="notice error" role="alert">{makeError}</div>}
        {made && (
          <div className={made.push_error ? "notice warn" : "notice ok-notice"}>
            Released {made.tag} <span className="code-name">{made.code_name}</span>.{made.push_error && <> {made.push_error}</>}
          </div>
        )}
      </section>}

      <section>
        <h2>All releases</h2>
        {listError && <div className="notice warn">{listError}</div>}
        {releases && releases.length === 0 && <p>No releases yet.</p>}
        {releases && releases.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Release</th><th>Made</th><th>Notes</th><th></th></tr></thead>
              <tbody>
                {releases.map((r) => (
                  <tr key={r.tag} className={selected?.tag === r.tag ? "selected" : undefined}>
                    <td>
                      <code>{r.tag}</code> <span className="code-name">{r.code_name}</span>
                      {selected?.tag === r.tag && <span className="badge ok">selected</span>}
                      {r.on_remote === false && <div className="muted small">not on the remote yet</div>}
                      {r.moved && <div className="notice error small">{r.moved}</div>}
                    </td>
                    <td><span className="small">{when(r.date)}</span><div className="muted small">{r.made_by}</div></td>
                    <td className="wrap small">{r.notes}</td>
                    <td className="row-actions">
                      {selected?.tag !== r.tag && canRelease && (
                        <button className="small-button" disabled={!!r.moved} onClick={() => setSelecting(r.tag)}>Select…</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selecting && <SelectDialog tag={selecting} onClose={() => setSelecting(null)} onSelected={load} />}
    </>
  );
}
