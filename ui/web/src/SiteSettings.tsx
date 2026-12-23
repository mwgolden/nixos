// The Site settings tab of the Admin page (ui/server/site.py): the network
// repository branch's site/proxmox.yaml as a form from its schema, each
// value marked "site" (set in the file) or "default" (proxmox/defaults.yaml),
// and the default template, with Pin current hosts. Changes are reviewed
// (diffs, every network file's checks, the hosts a new default moves, a
// warning when the Proxmox API host or node changes), then saved and
// committed together. Deploys, and this UI's view of Proxmox, use them once
// a release made with them is selected.

import { useEffect, useState } from "react";
import { api, ApiError, type SitePreview, type SiteRequest, type SiteState } from "./api";
import { DiffView } from "./forms";

const show = (v: unknown) => (v === null || v === undefined || v === "" ? "" : String(v));

export function SiteSettingsTab() {
  const [state, setState] = useState<SiteState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<string[]>([]);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [defaultTemplate, setDefaultTemplate] = useState("");
  const [pinHosts, setPinHosts] = useState(true);
  const [preview, setPreview] = useState<SitePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);

  const load = () => {
    api.site().then((s) => {
      setState(s); setEdits({}); setDefaultTemplate(s.default_template ?? ""); setPreview(null); setError(null);
    }).catch((e) => setError(e.message));
  };
  useEffect(load, []);

  if (error && !state) return <div className="notice error" role="alert">{error}</div>;
  if (!state) return <p className="muted">Loading…</p>;

  const typed = (key: string, text: string): unknown => {
    const field = state.fields.find((f) => f.key === key);
    if (text === "") return null;
    if (field?.type === "integer" && /^-?\d+$/.test(text)) return Number(text);
    if (field?.type === "boolean") return text === "true";
    return text;
  };
  const request = (): SiteRequest => ({
    values: Object.fromEntries(Object.entries(edits).map(([k, v]) => [k, typed(k, v)])),
    ...(defaultTemplate && defaultTemplate !== state.default_template ? { default_template: defaultTemplate, pin_hosts: pinHosts } : {}),
    hashes: state.hashes,
  });
  const dirty = Object.keys(edits).length > 0 || (defaultTemplate !== (state.default_template ?? ""));

  const fail = (e: unknown) => {
    setError(e instanceof Error ? e.message : String(e));
    setDetails(e instanceof ApiError ? e.details : []);
  };
  const review = async () => {
    setBusy(true); setError(null); setDetails([]); setSaved(null);
    try { setPreview(await api.sitePreview(request())); } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true); setError(null); setDetails([]);
    try {
      const got = await api.siteSave({ ...request(), ...(preview?.pinned ? { pinned: preview.pinned } : {}) });
      setSaved(got.unchanged ? "Nothing changed." : `Saved${got.commit ? ` and committed as ${got.commit.slice(0, 12)}` : ""}${
        got.commit_error ? `. ${got.commit_error}` : ""}${got.push_error ? `. Not pushed: ${got.push_error}` : ""}${
        got.pinned?.length ? `. Pinned: ${got.pinned.join(", ")}` : ""}. Deploys use it once a release made with it is selected.`);
      load();
    } catch (e) {
      fail(e);
      // The hosts to pin changed since the preview: show the new one.
      const fresh = e instanceof ApiError && e.status === 409 ? (e.body as { preview?: SitePreview } | null)?.preview : undefined;
      if (fresh) setPreview(fresh);
    } finally { setBusy(false); }
  };

  const value = (key: string, site: unknown) => (key in edits ? edits[key] : show(site));
  const groups: [string, (k: string) => boolean][] = [
    ["Proxmox", (k) => ["api_host", "node", "api_user", "api_token_id", "validate_certs", "iso_storage"].includes(k)],
    ["New VMs and templates", (k) => ["cores", "memory_mb", "cpu_type", "disk_size_gb", "disk_storage", "cloudinit_storage"].includes(k)],
    ["The template build", (k) => k.startsWith("template_build") || ["install_disk", "template_check_vm_id",
                                                                     "iso_build_min_free_gb", "nix_build_min_free_gb"].includes(k)],
  ];
  const grouped = new Set(state.fields.filter((f) => groups.some(([, test]) => test(f.key))).map((f) => f.key));
  const other = state.fields.filter((f) => !grouped.has(f.key));

  const fieldView = (f: SiteState["fields"][number]) => {
    const v = value(f.key, f.site);
    const changed = f.key in edits;
    const id = `site-${f.key}`;
    return (
      <div className="field" key={f.key}>
        <div className="field-label">
          <label htmlFor={id}>{f.key}</label>{" "}
          <span className={`badge ${changed ? "warn" : f.site !== null && f.site !== undefined ? "run" : "plain"}`}>
            {changed ? "changed" : f.site !== null && f.site !== undefined ? "site" : f.default !== null && f.default !== undefined ? "default" : "unset"}
          </span>
        </div>
        {f.type === "boolean" ? (
          <select id={id} value={v} onChange={(e) => setEdits({ ...edits, [f.key]: e.target.value })}>
            <option value="">default ({show(f.default) || "unset"})</option>
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
        ) : (
          <input id={id} value={v} spellCheck={false} inputMode={f.type === "integer" ? "numeric" : undefined}
                 placeholder={f.default !== null && f.default !== undefined ? `${show(f.default)}, the default` : "unset"}
                 onChange={(e) => setEdits({ ...edits, [f.key]: e.target.value })} />
        )}
        <small className="muted">{f.description}</small>
      </div>
    );
  };

  return (
    <>
      <p className="muted small">
        <code>site/proxmox.yaml</code> and the default template in <code>site/templates.yaml</code>, in the network
        repository's branch ({state.folder}). A setting left empty takes the code's default (<code>proxmox/defaults.yaml</code>).
        Deploys, and this UI's view of Proxmox, use these once a release made with them is selected.
      </p>
      {state.errors.length > 0 && (
        <section className="messages error"><h3>Problems in the site files</h3><ul>{state.errors.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
      )}
      {groups.map(([title, test]) => (
        <section key={title}>
          <h2>{title}</h2>
          <div className="field-grid">{state.fields.filter((f) => test(f.key)).map(fieldView)}</div>
        </section>
      ))}
      {other.length > 0 && (
        <section>
          <h2>Other</h2>
          <div className="field-grid">{other.map(fieldView)}</div>
        </section>
      )}
      <section>
        <h2>Default template</h2>
        <p className="muted small">The template a host takes when neither it nor its network names one.</p>
        <div className="field-grid">
          <div className="field">
            <label htmlFor="site-default-template">default</label>
            <select id="site-default-template" value={defaultTemplate} onChange={(e) => setDefaultTemplate(e.target.value)}>
              {state.templates.map((t) => <option key={t.name} value={t.name}>{t.name} (NixOS {t.release})</option>)}
            </select>
            <small className="muted">Only a checked template can be the default; the checks with Proxmox say so.</small>
          </div>
        </div>
        {defaultTemplate !== (state.default_template ?? "") && (
          <label className="pin-hosts">
            <input type="checkbox" checked={pinHosts} onChange={(e) => setPinHosts(e.target.checked)} />{" "}
            <strong>Pin current hosts</strong>: keep each deployed host that takes the default on{" "}
            <code>{state.default_template}</code>, by setting <code>template:</code> on the host. Networks aren't
            changed, so undeployed hosts and hosts added later clone <code>{defaultTemplate}</code>. Without it, each
            deployed host that takes the default needs a move before its next deploy, which stops for it until then.
          </label>
        )}
      </section>

      {saved && <div className="notice ok-notice">{saved}</div>}
      {error && (
        <div className="notice error" role="alert">
          {error}
          {details.length > 0 && <ul>{details.map((m, i) => <li key={i}>{m}</li>)}</ul>}
        </div>
      )}
      <div className="actions">
        <button onClick={load} disabled={busy || !dirty}>Discard changes</button>
        <button className="primary" onClick={review} disabled={busy || !dirty}>Review changes…</button>
      </div>

      {preview && (
        <section>
          <h2>Review</h2>
          {preview.warnings.map((m, i) => <div key={i} className="notice warn">{m}</div>)}
          {preview.template_changes.length > 0 && (
            <section className="messages warn">
              <h3>Hosts that move to {preview.new_default}</h3>
              <ul>{preview.template_changes.map((c) => <li key={c.host}><code>{c.host}</code>: {c.old} → {c.new}</li>)}</ul>
              <p className="flush small">Each needs a move before its next deploy, which stops for it until then.</p>
            </section>
          )}
          {preview.pinned.length > 0 && (
            <p>Pin current hosts sets <code>template: {preview.old_default}</code> on{" "}
              {preview.pinned.map((n, i) => <span key={n}>{i > 0 && ", "}<code>{n}</code></span>)}.</p>
          )}
          {(preview.default_hosts?.undeployed?.length ?? 0) > 0 && (
            <p className="muted small">Not deployed, so not pinned: their first deploy clones {preview.new_default}:{" "}
              {preview.default_hosts!.undeployed!.map((n, i) => <span key={n}>{i > 0 && ", "}<code>{n}</code></span>)}.</p>
          )}
          {preview.errors.length > 0 && (
            <section className="messages error"><h3>Problems, fix them to save</h3><ul>{preview.errors.map((m, i) => <li key={i}>{m}</li>)}</ul></section>
          )}
          {!preview.changed ? <p className="muted">Nothing changes.</p> : Object.entries(preview.diffs).map(([f, d]) => <DiffView key={f} diff={d} />)}
          <div className="actions">
            <button onClick={() => setPreview(null)}>Keep editing</button>
            <button className="primary" onClick={save} disabled={busy || !preview.changed || preview.errors.length > 0}>
              Save and commit
            </button>
          </div>
        </section>
      )}
    </>
  );
}
