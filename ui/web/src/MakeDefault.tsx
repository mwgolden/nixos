// Make a template the default (#/templates/default/<name>,
// docs/plans/completed/TEMPLATES-PAGE.md, 5): the effect on each group of hosts
// before anything is written, from the site settings' preview
// (ui/server/site.py): deployed hosts that take the default are pinned to the
// current one (preselected) or left to stop at their next deploy;
// undeployed ones will clone the new default; hosts that name their own
// aren't affected. Saving commits site/templates.yaml and the pinned hosts'
// lines through PUT /api/site, then offers to make and select a release.

import { useEffect, useState } from "react";
import { api, ApiError, type SitePreview, type SiteState, type TemplatesStatus } from "./api";
import { DiffView } from "./forms";
import { ReleaseSteps } from "./ReleaseSteps";
import { useCan } from "./Role";
import { defaultSplit, plural } from "./templates";

export function MakeDefaultPage({ name }: { name: string }) {
  const isAdmin = useCan("admin");
  const [status, setStatus] = useState<TemplatesStatus | null>(null);
  const [site, setSite] = useState<SiteState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pin, setPin] = useState(true);
  const [preview, setPreview] = useState<SitePreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<{ message: string; details: string[] } | null>(null);
  const [saved, setSaved] = useState<{ commit: string | null; note: string } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    if (!isAdmin) return;
    Promise.all([api.templates(), api.site()]).then(([t, s]) => { setStatus(t); setSite(s); })
      .catch((e: Error) => setLoadError(e.message));
  }, [isAdmin]);

  // The preview for the chosen option. Pinning is refused without Proxmox:
  // then the preview without pinning still gives the diffs and the split.
  useEffect(() => {
    if (!site || saved) return;
    setPreviewError(null);
    const request = { default_template: name, pin_hosts: pin, hashes: site.hashes };
    api.sitePreview(request).then(setPreview).catch((e: Error) => {
      setPreviewError(e.message);
      if (pin) api.sitePreview({ ...request, pin_hosts: false }).then(setPreview).catch(() => setPreview(null));
      else setPreview(null);
    });
  }, [site, pin, name, saved]);

  const back = <p><a href="#/templates">Back to Templates</a></p>;
  if (!isAdmin) return <>{back}<p>Changing the default template needs the admin role.</p></>;
  if (loadError) return <>{back}<div className="notice error" role="alert">{loadError}</div></>;
  if (!status || !site) return <>{back}<p className="muted">Loading…</p></>;

  const target = status.templates.find((t) => t.name === name);
  const current = status.default;
  const title = <h1>Make <code>{name}</code> the default</h1>;
  if (!target) {
    return <>{back}{title}<p>No template called <code>{name}</code> is declared in the branch's <code>site/templates.yaml</code>.</p></>;
  }
  if (current === name && !saved) return <>{back}{title}<p><code>{name}</code> is the default already.</p></>;

  const hosts = preview?.default_hosts ?? null;
  const deployed = hosts?.deployed ?? null;
  const undeployed = hosts?.undeployed ?? null;
  const own = defaultSplit(status).own;
  const ownTemplates = [...new Set(own.map((h) => h.template))].filter(Boolean);
  const ownNetworks = [...new Set(own.map((h) => h.network))];
  const pinned = preview?.pinned ?? [];
  const unusable = target.state !== null && !target.state.usable;
  const blocked = !preview || preview.errors.length > 0 || unusable || (pin && !!previewError) || saving;
  const button = !pin ? "Make default without pinning"
    : pinned.length ? `Pin ${plural(pinned.length, "host")} and make default` : "Make default";

  const save = async () => {
    if (!preview) return;
    setSaving(true); setSaveError(null);
    try {
      const got = await api.siteSave({ default_template: name, pin_hosts: pin, pinned: preview.pinned, hashes: site.hashes });
      setSaved({
        commit: got.commit,
        note: [got.commit ? `Committed as ${got.commit.slice(0, 12)}.` : "Saved.", got.commit_error, got.push_error && `Not pushed: ${got.push_error}`]
          .filter(Boolean).join(" "),
      });
    } catch (e) {
      const err = e instanceof ApiError ? e : null;
      setSaveError({ message: e instanceof Error ? e.message : String(e), details: err?.details ?? [] });
      const fresh = err?.status === 409 ? (err.body as { preview?: SitePreview } | null)?.preview : undefined;
      if (fresh) setPreview(fresh);
    } finally {
      setSaving(false);
    }
  };

  if (saved) {
    return (
      <>
        {back}
        {title}
        <div className="notice ok-notice">
          <code>{name}</code> is the default on the branch{pin && pinned.length > 0 && <>, and {plural(pinned.length, "host")} stay
          on <code>{current}</code></>}. {saved.note}
        </div>
        {selected ? (
          <div className="notice ok-notice">Selected {selected}. Deploys use it now.</div>
        ) : saved.commit ? (
          <ReleaseSteps notes={`Make ${name} the default template${pin && pinned.length ? `; keep ${plural(pinned.length, "deployed host")} on ${current}` : ""}.`}
                        onSelected={(r) => setSelected(r.tag)} onSkip={() => { window.location.hash = "#/templates"; }} />
        ) : (
          <p className="muted">Deploys use it once a release made with it is selected.</p>
        )}
      </>
    );
  }

  return (
    <div className="step-page">
      {back}
      {title}
      <p className="lede">
        {hosts ? <>{plural(hosts.all.length, "host")} take{hosts.all.length === 1 ? "s" : ""} the default</> : "Working out which hosts take the default…"}
        {deployed && undeployed && <>: {deployed.length} would need a move, {undeployed.length} would clone the new default when
          first deployed</>}. No host moves by itself.
      </p>
      {unusable && <div className="notice warn">Only a checked template can be the default, and {name} is{" "}
        {target.state?.state === "declared" ? "not built" : "not checked"}. Build and check it first.</div>}

      <section className={`group-card${deployed === null || deployed.length > 0 ? " warn-group" : ""}`} aria-labelledby="md-deployed">
        <div className="group-head">
          <h2 id="md-deployed">
            {deployed === null ? "Deployed hosts that take the default" : `${plural(deployed.length, "deployed host")} take${deployed.length === 1 ? "s" : ""} the default`}
          </h2>
          {deployed === null ? (
            <p className="flush">Proxmox can't be read{hosts?.error ? <> ({hosts.error})</> : null}, so which of them are deployed
              isn't known and they can't be pinned. Try again once it can be read.</p>
          ) : deployed.length > 0 ? (
            <p className="flush">Their VMs stay on {current}. Unless you pin them, their deploys stop, so they can't be adopted or moved.</p>
          ) : <p className="flush">None. Nothing to pin.</p>}
        </div>
        {(deployed === null || deployed.length > 0) && (
          <fieldset className="choices">
            <legend className="visually-hidden">Pin them?</legend>
            <label className="choice">
              <input type="radio" name="md-pin" checked={pin} onChange={() => setPin(true)} />
              <span><strong>Pin each host to <code>{current}</code></strong>
                <span className="muted">Adds <code>template: {current}</code> to these hosts only. They keep deploying as they do now, and
                  hosts added later get the new default.</span></span>
            </label>
            <label className="choice">
              <input type="radio" name="md-pin" checked={!pin} onChange={() => setPin(false)} />
              <span><strong>Don't pin them</strong>
                <span className="muted">Their deploys stop with "this is a template move". You'd have to pin them before you could
                  adopt them.</span></span>
            </label>
            {!pin && deployed && deployed.length > 0 && (
              <div className="notice warn small" role="status">
                Deploys of these {deployed.length} hosts stop until each is pinned or moved.
              </div>
            )}
          </fieldset>
        )}
        {deployed && deployed.length > 0 && (() => {
          // What saving would write, when pinning; else the deployed hosts it would leave.
          const list = pin && pinned.length ? pinned : deployed;
          return (
            <details className="group-list">
              <summary>Show the {plural(list.length, "host")} {pin ? "to pin" : "left unpinned"}</summary>
              <ul className="host-columns">{list.map((h) => <li key={h}><code>{h}</code></li>)}</ul>
            </details>
          );
        })()}
      </section>

      <section className="group-card" aria-labelledby="md-undeployed">
        <div className="group-row">
          <div>
            <h2 id="md-undeployed">{undeployed === null ? "Undeployed hosts that take the default"
              : `${plural(undeployed.length, "undeployed host")} take${undeployed.length === 1 ? "s" : ""} the default`}</h2>
            <p className="flush muted">
              {undeployed === null ? "Not known without Proxmox."
                : <>Their first deploy will clone <code>{name}</code>. They aren't pinned, since a pin would make them clone the old release.</>}
            </p>
          </div>
          <span className="ok-text">Nothing to do</span>
        </div>
      </section>

      <section className="group-card" aria-labelledby="md-own">
        <div className="group-row">
          <div>
            <h2 id="md-own">{plural(own.length, "host")} name{own.length === 1 ? "s" : ""} their own template</h2>
            <p className="flush muted">
              {own.length === 0 ? "None."
                : <>On {ownNetworks.join(", ")}, {ownTemplates.length === 1 ? <>all on <code>{ownTemplates[0]}</code></>
                  : <>on {ownTemplates.map((t, i) => <span key={t}>{i > 0 && ", "}<code>{t}</code></span>)}</>}. The default doesn't affect them.</>}
            </p>
          </div>
          <span className="ok-text">Nothing to do</span>
        </div>
      </section>

      {preview && preview.errors.length > 0 && (
        <section className="messages error"><h3>Problems, fix them to save</h3>
          <ul>{preview.errors.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
      )}
      {preview?.warnings.map((m, i) => <div key={i} className="notice warn">{m}</div>)}
      {preview && preview.changed && (
        <details className="group-list">
          <summary>Show the changes</summary>
          {Object.entries(preview.diffs).map(([f, d]) => <DiffView key={f} diff={d} />)}
        </details>
      )}
      {saveError && (
        <div className="notice error" role="alert">{saveError.message}
          {saveError.details.length > 0 && <ul>{saveError.details.map((m, i) => <li key={i}>{m}</li>)}</ul>}</div>
      )}
      <div className="actions step-actions">
        <button className="primary" onClick={save} disabled={blocked}
                title={unusable ? "Build and check the template first" : pin && previewError ? previewError : undefined}>
          {saving ? "Saving…" : button}
        </button>
        <a className="button-link" href="#/templates">Cancel</a>
      </div>
      <p className="muted small">
        Changes <code>site/templates.yaml</code>{pin && pinned.length > 0 && <> and the {plural(pinned.length, "host")}' entries</>}. No VM is touched.
      </p>
    </div>
  );
}
