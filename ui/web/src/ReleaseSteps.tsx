// After a change is committed on the branch: make a release of it, then
// select it, each step shown before it's taken (as the review drawer does,
// Review.tsx). Used by the Templates page's step pages (MakeDefault.tsx,
// MoveHosts.tsx). Deploys and moves read only the selected release.

import { useState } from "react";
import { api, type Release } from "./api";
import { ReleasePreviewView, useReleasePreview } from "./Releases";

export function ReleaseSteps({ notes: initialNotes, onSelected, onSkip }: {
  notes: string;
  onSelected: (release: Release) => void;
  onSkip: () => void;
}) {
  const [release, setRelease] = useState<Release | null>(null);
  const [codeName, setCodeName] = useState("");
  const [notes, setNotes] = useState(initialNotes);
  const [making, setMaking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (release) return <SelectStep release={release} onSelected={() => onSelected(release)} onSkip={onSkip} />;
  const make = () => {
    setMaking(true);
    setError(null);
    api.makeRelease(codeName.trim(), notes).then(setRelease).catch((e: Error) => setError(e.message))
      .finally(() => setMaking(false));
  };
  return (
    <section className="step-section">
      <h2>Make a release</h2>
      <p className="lede">A release tags the branch's head, and needs every file as committed to pass the checks. Then
        you select it, and deploys and moves use it.</p>
      <div className="field-grid">
        <div className="field">
          <label htmlFor="release-steps-name">Code name</label>
          <input id="release-steps-name" value={codeName} onChange={(e) => setCodeName(e.target.value)} spellCheck={false}
                 placeholder="made up if empty, such as eager_turing" />
        </div>
      </div>
      <div className="field">
        <label htmlFor="release-steps-notes">Notes</label>
        <textarea id="release-steps-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </div>
      {error && <div className="notice error" role="alert">{error}</div>}
      <div className="actions">
        <button className="primary" onClick={make} disabled={making}>{making ? "Releasing…" : "Make release"}</button>
        <button onClick={onSkip} title="The change stays committed on the branch; release it later from the Releases page">
          Not now
        </button>
      </div>
    </section>
  );
}

function SelectStep({ release, onSelected, onSkip }: { release: Release; onSelected: () => void; onSkip: () => void }) {
  const { preview, error, setError } = useReleasePreview(release.tag);
  const [selecting, setSelecting] = useState(false);
  const select = () => {
    setSelecting(true);
    api.selectRelease(release.tag).then(onSelected).catch((e: Error) => setError(e.message))
      .finally(() => setSelecting(false));
  };
  return (
    <section className="step-section">
      <h2>Select {release.tag}</h2>
      <div className={release.push_error ? "notice warn" : "notice ok-notice"}>
        Released {release.tag} <span className="code-name">{release.code_name}</span>.{release.push_error && <> {release.push_error}</>}
      </div>
      <ReleasePreviewView preview={preview} error={error} />
      <div className="actions">
        <button className="primary" onClick={select} disabled={!preview || preview.errors.length > 0 || selecting}>
          {selecting ? "Selecting…" : `Select ${release.tag}`}
        </button>
        <button onClick={onSkip} title="It stays released; select it later from the Releases page">Not now</button>
      </div>
    </section>
  );
}
