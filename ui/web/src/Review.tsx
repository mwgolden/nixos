// The review drawer: what saving a draft of a network file would change,
// before anything is written. Lists the hosts it adds, removes or changes,
// the commit it makes, the checks and the diff.
//
// Then, if asked, it takes the change to a deploy. When the network folder
// is a repository, deploys use only the selected release (ui/server/runs.py,
// run_source), so that goes save, make a release, select it (with the
// same checks as the Releases page), deploy: each step shown before it's
// taken. Otherwise it's save, then deploy.

import { useEffect, useRef, useState } from "react";
import { api, type Release } from "./api";
import type { Draft } from "./draft";
import { DiffView } from "./forms";
import { ReleasePreviewView, useReleasePreview } from "./Releases";

/** What to deploy after saving: the network, or one host by name. */
export type DeployTarget = { kind: "network" } | { kind: "host"; host: string };

type Stage =
  | { name: "review" }
  | { name: "release"; target: DeployTarget | null }
  | { name: "select"; release: Release; target: DeployTarget | null };

const targetName = (t: DeployTarget, network: string) => (t.kind === "network" ? network : t.host);

export function ReviewDrawer({ draft, network, focus, canDeploy, releases, deployBlocked, onSaved, onDeploy, onClose }: {
  draft: Draft;
  network: string;
  focus?: DeployTarget | null; // the deploy the user asked for, offered first
  canDeploy: boolean; // the operator role, on a page that can start runs
  releases: boolean; // deploys use the selected release, so a deploy needs one made from this change
  deployBlocked?: string | null; // why a deploy can't start now (a run holds the network)
  onSaved: () => void;
  onDeploy?: (target: DeployTarget) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState<Stage>({ name: "review" });
  useEffect(() => { ref.current?.showModal(); }, []);
  const close = () => ref.current?.close();

  const afterSave = (target: DeployTarget | null, release: boolean) => {
    onSaved();
    if (release) setStage({ name: "release", target });
    else {
      close();
      if (target && onDeploy) onDeploy(target);
    }
  };
  const save = async (target: DeployTarget | null, release: boolean) => {
    setBusy(true);
    const ok = await draft.save();
    setBusy(false);
    if (ok) afterSave(target, release); // a refusal shows in the drawer
  };

  return (
    <dialog ref={ref} className="drawer" onClose={onClose} onCancel={onClose} aria-labelledby="review-title">
      <div className="drawer-head">
        <h2 id="review-title">
          {stage.name === "review" ? "Review changes" : stage.name === "release" ? "Make a release" : `Select ${stage.release.tag}`}
        </h2>
        <ol className="steps" aria-label="Steps">
          <li aria-current={stage.name === "review" ? "step" : undefined}>Save</li>
          {releases && <li aria-current={stage.name === "release" ? "step" : undefined}>Release</li>}
          {releases && <li aria-current={stage.name === "select" ? "step" : undefined}>Select</li>}
          <li>Deploy</li>
        </ol>
        <button className="small-button" onClick={close} aria-label="Close">×</button>
      </div>
      {stage.name === "review" && (
        <ReviewStage draft={draft} network={network} focus={focus ?? null} canDeploy={canDeploy && !!onDeploy}
                     releases={releases} deployBlocked={deployBlocked} busy={busy} onSave={save} onClose={close} />
      )}
      {stage.name === "release" && (
        <ReleaseStage summary={draft.state?.summary ?? ""} target={stage.target} network={network} onClose={close}
                      onMade={(release) => setStage({ name: "select", release, target: stage.target })} />
      )}
      {stage.name === "select" && (
        <SelectStage release={stage.release} target={stage.target} network={network} deployBlocked={deployBlocked}
                     onClose={close} onSelected={() => { close(); if (stage.target && onDeploy) onDeploy(stage.target); }} />
      )}
    </dialog>
  );
}

function ReviewStage({ draft, network, focus, canDeploy, releases, deployBlocked, busy, onSave, onClose }: {
  draft: Draft; network: string; focus: DeployTarget | null; canDeploy: boolean; releases: boolean;
  deployBlocked?: string | null; busy: boolean;
  onSave: (target: DeployTarget | null, release: boolean) => void; onClose: () => void;
}) {
  const { state } = draft;
  if (!state) return null;
  const hosts = state.changes?.hosts ?? {};
  const added = hosts.add ?? [];
  const removed = hosts.remove ?? [];
  const changed = hosts.change ?? [];
  const problems = [...state.errors, ...state.other_errors];
  const touched = [...added, ...changed];
  // One host added or changed and nothing else: offer that host's deploy too.
  const targets: DeployTarget[] = [];
  if (focus) targets.push(focus);
  if (touched.length === 1 && !removed.length && !state.changes?.network && !(focus?.kind === "host" && focus.host === touched[0])) {
    targets.push({ kind: "host", host: touched[0] });
  }
  if (focus?.kind !== "network") targets.push({ kind: "network" });
  const verb = releases ? "Save, release and deploy" : "Save and deploy";

  return (
    <>
      <div className="drawer-body">
        <p className="muted small">
          To <code>{draft.fileLabel}</code>. Nothing is written until you save
          {state.summary && <>; saving commits it as <q>{state.summary}</q></>}.
          {releases && " Deploys use the selected release, so deploying this change takes a new release made from it."}
        </p>
        {(added.length > 0 || removed.length > 0 || changed.length > 0 || state.changes?.network) && (
          <dl className="facts review-hosts">
            {state.changes?.network && <><dt>Network</dt><dd>its settings change</dd></>}
            {added.length > 0 && <><dt>Adds</dt><dd>{added.map((h) => <code key={h}>{h}</code>)}</dd></>}
            {changed.length > 0 && <><dt>Changes</dt><dd>{changed.map((h) => <code key={h}>{h}</code>)}</dd></>}
            {removed.length > 0 && <><dt>Removes</dt><dd>{removed.map((h) => <code key={h}>{h}</code>)}
              <div className="muted small">Removing a host from the file doesn't delete its VM. Destroy it from the host table.</div></dd></>}
          </dl>
        )}
        {problems.length > 0 && (
          <section className="messages error"><h3>Problems, fix them to save</h3><ul>{problems.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
        )}
        {state.warnings.length > 0 && (
          <section className="messages warn"><h3>Warnings</h3><ul>{state.warnings.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
        )}
        {draft.saveError && (
          <div className="notice error" role="alert">
            {draft.saveError.message}
            {draft.saveError.details.length > 0 && <ul>{draft.saveError.details.map((m, i) => <li key={i}>{m}</li>)}</ul>}
          </div>
        )}
        <h3>Diff</h3>
        <DiffView diff={state.diff} />
      </div>
      <div className="drawer-foot">
        <button onClick={onClose}>Keep editing</button>
        <span className="spacer" />
        {canDeploy && targets.map((t, i) => (
          <button key={`${t.kind}-${targetName(t, network)}`} className={i === 0 && focus ? "primary" : undefined}
                  onClick={() => onSave(t, releases)} disabled={!state.valid || busy || !draft.dirty || !!deployBlocked}
                  title={deployBlocked ?? undefined}>
            {verb} {targetName(t, network)}{releases ? "…" : ""}
          </button>
        ))}
        {releases && canDeploy && (
          <button onClick={() => onSave(null, true)} disabled={!state.valid || busy || !draft.dirty}>Save and release…</button>
        )}
        <button className={focus ? undefined : "primary"} onClick={() => onSave(null, false)} disabled={!state.valid || busy || !draft.dirty}>
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
    </>
  );
}

function ReleaseStage({ summary, target, network, onMade, onClose }: {
  summary: string; target: DeployTarget | null; network: string; onMade: (r: Release) => void; onClose: () => void;
}) {
  const [codeName, setCodeName] = useState("");
  const [notes, setNotes] = useState(summary);
  const [making, setMaking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const make = () => {
    setMaking(true);
    setError(null);
    api.makeRelease(codeName.trim(), notes)
      .then(onMade)
      .catch((e: Error) => setError(e.message))
      .finally(() => setMaking(false));
  };
  return (
    <>
      <div className="drawer-body">
        <div className="notice ok-notice">Saved and committed.</div>
        <p>
          A release tags the branch's head; it needs every file as committed to pass the checks.
          {target ? ` Then you select it and ${targetName(target, network)} is deployed from it.` : " Then you can select it for deploys."}
        </p>
        <div className="field-grid">
          <div className="field">
            <label htmlFor="drawer-release-name">Code name</label>
            <input id="drawer-release-name" value={codeName} onChange={(e) => setCodeName(e.target.value)} spellCheck={false}
                   placeholder="made up if empty, such as eager_turing" autoFocus />
          </div>
        </div>
        <div className="field">
          <label htmlFor="drawer-release-notes">Notes</label>
          <textarea id="drawer-release-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </div>
        {error && <div className="notice error" role="alert">{error}</div>}
      </div>
      <div className="drawer-foot">
        <button onClick={onClose} title="The change stays committed on the branch; release it later from the Releases page">Not now</button>
        <span className="spacer" />
        <button className="primary" onClick={make} disabled={making}>{making ? "Releasing…" : "Make release"}</button>
      </div>
    </>
  );
}

function SelectStage({ release, target, network, deployBlocked, onSelected, onClose }: {
  release: Release; target: DeployTarget | null; network: string; deployBlocked?: string | null;
  onSelected: () => void; onClose: () => void;
}) {
  const { preview, error, setError } = useReleasePreview(release.tag);
  const [selecting, setSelecting] = useState(false);
  const select = () => {
    setSelecting(true);
    api.selectRelease(release.tag)
      .then(onSelected)
      .catch((e: Error) => setError(e.message))
      .finally(() => setSelecting(false));
  };
  return (
    <>
      <div className="drawer-body">
        <div className={release.push_error ? "notice warn" : "notice ok-notice"}>
          Released {release.tag} <span className="code-name">{release.code_name}</span>.{release.push_error && <> {release.push_error}</>}
        </div>
        <ReleasePreviewView preview={preview} error={error} />
      </div>
      <div className="drawer-foot">
        <button onClick={onClose} title="It stays released; select it later from the Releases page">Not now</button>
        <span className="spacer" />
        <button className="primary" onClick={select}
                disabled={!preview || preview.errors.length > 0 || selecting || (!!target && !!deployBlocked)}
                title={target && deployBlocked ? deployBlocked : undefined}>
          {selecting ? "Selecting…" : target ? `Select and deploy ${targetName(target, network)}` : "Select"}
        </button>
      </div>
    </>
  );
}
