// New template… on the Templates page (ui/server/newtemplate.py): pick a
// NixOS release branch, a name, a VM ID and any build settings of its own;
// Pin and check runs scripts/template-declare.sh, which pins the branch's
// head and evaluates every host type against it with a draft of site/;
// then Save template writes it into the branch's site/templates.yaml and
// commits it. The template is then declared, not built: make and select a
// release, then Build it from its card.

import { useEffect, useState } from "react";
import { api, ApiError, type NewTemplateForm, type TemplateDraft } from "./api";
import { useRunConsole } from "./RunConsole";

const BUILD_LABELS: Record<string, string> = {
  cores: "CPU cores", memory_mb: "Memory in MB", disk_size_gb: "Root disk in GB", disk_storage: "Root disk's storage",
  cloudinit_storage: "Cloud-init drive's storage", cpu_type: "CPU type",
};
const NUMBERS = new Set(["cores", "memory_mb", "disk_size_gb"]);

const suggestName = (branch: string) => {
  const m = /^nixos-(\d\d)\.(05|11)$/.exec(branch);
  return m ? `nixos-${m[1]}${m[2]}` : "";
};

export function NewTemplateDialog({ onClose, onSaved, resume }: {
  onClose: () => void;
  onSaved: (message: string) => void;
  resume?: string; // a draft's name, to carry on with it
}) {
  const [form, setForm] = useState<NewTemplateForm | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<string[]>([]);
  const [branch, setBranch] = useState("");
  const [name, setName] = useState("");
  const [named, setNamed] = useState(false); // the name was typed, so a new release doesn't replace it
  const [vmId, setVmId] = useState("");
  const [vmName, setVmName] = useState("");
  const [build, setBuild] = useState<Record<string, string>>({});
  const [draft, setDraft] = useState<TemplateDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const runConsole = useRunConsole();
  const finished = runConsole?.finished ?? 0;

  useEffect(() => {
    api.newTemplateForm().then((f) => {
      setForm(f);
      // The newest release: the one a new template is usually for.
      const first = f.branches[0];
      if (first && !resume) { setBranch(first.branch); setName(suggestName(first.branch)); }
      if (f.vm_id !== null && !resume) setVmId(String(f.vm_id));
      if (resume) {
        const d = f.drafts.find((x) => x.name === resume);
        if (d) show(d);
      }
    }).catch((e) => setError(e.message));
  }, [resume]);

  const show = (d: TemplateDraft) => {
    setDraft(d);
    const f = d.request.form as Record<string, any>;
    setBranch(String(f.branch ?? "")); setName(String(f.name ?? "")); setNamed(true);
    setVmId(String(f.vm_id ?? "")); setVmName(String(f.vm_name ?? ""));
    setBuild(Object.fromEntries(Object.entries(f.build ?? {}).map(([k, v]) => [k, String(v ?? "")])));
  };

  // The check run writes its result into the draft: read it again as runs finish.
  useEffect(() => {
    if (!draft || draft.result) return;
    api.newTemplateDraft(draft.name).then(setDraft).catch(() => {});
  }, [finished]);

  const fail = (e: unknown) => {
    setError(e instanceof Error ? e.message : String(e));
    setDetails(e instanceof ApiError ? e.details : []);
  };

  const check = async () => {
    setBusy(true); setError(null); setDetails([]);
    const body = {
      name, branch, vm_id: Number(vmId), vm_name: vmName || null,
      build: Object.fromEntries(Object.entries(build).filter(([, v]) => v !== "")
        .map(([k, v]) => [k, NUMBERS.has(k) && /^\d+$/.test(v) ? Number(v) : v])),
    };
    try {
      const got = await api.newTemplateCheck(body);
      runConsole?.open(got.run.id);
      setDraft(await api.newTemplateDraft(got.name));
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const save = async () => {
    if (!draft) return;
    setBusy(true); setError(null); setDetails([]);
    try {
      const got = await api.newTemplateSave(draft.name);
      onSaved(`${draft.name} is declared${got.commit ? `, committed as ${got.commit.slice(0, 12)}` : ""}${
        got.commit_error ? `. ${got.commit_error}` : ""}${got.push_error ? `. Not pushed: ${got.push_error}` : ""}. ` +
        "Make and select a release, then build it from its card.");
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const discard = async () => {
    if (draft) await api.newTemplateDiscard(draft.name).catch(() => {});
    onClose();
  };

  const chosen = form?.branches.find((b) => b.branch === branch);
  const result = draft?.result;
  const editable = !draft;

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="new-template-title"
         onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className="dialog-box">
        <h2 id="new-template-title">New template</h2>
        <p className="muted small">
          A template is one NixOS release with its nixpkgs pinned. Declaring it writes it into the branch's{" "}
          <code>site/templates.yaml</code> and commits it; nothing in Proxmox changes until it's built.
        </p>
        {!form && !error && <p className="muted">Loading…</p>}
        {form && (
          <>
            {form.error && <div className="notice warn">{form.error} Type the branch instead.</div>}
            {!draft && form.drafts.length > 0 && (
              <div className="notice warn">
                Not saved yet:{" "}
                {form.drafts.map((d) => (
                  <span key={d.name}>
                    <code>{d.name}</code> ({d.result ? (d.result.eval_ok ? "checked" : "checked, with failures") : "not checked"}){" "}
                    <button className="small-button" onClick={() => show(d)}>Carry on</button>{" "}
                  </span>
                ))}
              </div>
            )}
            <div className="field-grid">
              <div className="field">
                <label htmlFor="nt-branch">release branch</label>
                {form.branches.length > 0 ? (
                  <select id="nt-branch" value={branch} disabled={!editable}
                          onChange={(e) => { setBranch(e.target.value); if (!named) setName(suggestName(e.target.value)); }}>
                    {!form.branches.some((b) => b.branch === branch) && branch && <option value={branch}>{branch}</option>}
                    {form.branches.map((b) => (
                      <option key={b.branch} value={b.branch}>
                        {b.branch}{b.checked ? ", checked by the code" : ""}{b.declared.length ? `, declared as ${b.declared.join(", ")}` : ""}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input id="nt-branch" value={branch} placeholder="nixos-27.05" disabled={!editable}
                         onChange={(e) => { setBranch(e.target.value); if (!named) setName(suggestName(e.target.value)); }} />
                )}
                <small className="muted">
                  {chosen && !chosen.checked && "The code hasn't been checked on this release: the check below shows which host types evaluate. "}
                  {chosen && chosen.declared.length > 0 && `${chosen.declared.join(", ")} is this release already. `}
                </small>
              </div>
              <div className="field">
                <label htmlFor="nt-name">name</label>
                <input id="nt-name" value={name} disabled={!editable} spellCheck={false}
                       onChange={(e) => { setName(e.target.value); setNamed(true); }} />
                <small className="muted">What hosts and networks write as template:.</small>
              </div>
              <div className="field">
                <label htmlFor="nt-vmid">vm_id</label>
                <input id="nt-vmid" value={vmId} inputMode="numeric" disabled={!editable} onChange={(e) => setVmId(e.target.value)} />
                <small className="muted">From {form.vm_id_range[0]} to {form.vm_id_range[1]}; free in Proxmox.</small>
              </div>
              <div className="field">
                <label htmlFor="nt-vmname">vm_name</label>
                <input id="nt-vmname" value={vmName} placeholder={name || "its name"} disabled={!editable} spellCheck={false}
                       onChange={(e) => setVmName(e.target.value)} />
                <small className="muted">The template VM's name in Proxmox. Empty: its name.</small>
              </div>
            </div>
            <h3>Build settings</h3>
            <p className="muted small">Empty: what it inherits, shown in each. New hosts start with these unless they set their own.</p>
            <div className="field-grid">
              {Object.entries(form.build).map(([key, b]) => (
                <div className="field" key={key}>
                  <label htmlFor={`nt-${key}`}>{key}</label>
                  <input id={`nt-${key}`} value={build[key] ?? ""} disabled={!editable} spellCheck={false}
                         placeholder={`${b.value ?? "unset"}, from ${b.from}`}
                         onChange={(e) => setBuild({ ...build, [key]: e.target.value })} />
                  <small className="muted">{BUILD_LABELS[key]}</small>
                </div>
              ))}
            </div>
          </>
        )}

        {draft && (
          <section>
            <h3>Pin and check</h3>
            {!result ? (
              <p className="muted">Pinning the head of <code>{draft.request.branch}</code> and evaluating every host type
                against it. This takes a few minutes; the run console shows it.</p>
            ) : (
              <>
                <dl className="facts">
                  <dt>Pin</dt><dd><code>{result.pin.rev.slice(0, 12)}</code> · {result.pin.date}</dd>
                  <dt>Hash</dt><dd><code>{result.pin.narHash}</code></dd>
                  <dt>Checked</dt><dd>{new Date(result.checked).toLocaleString()}</dd>
                  {result.types_ok && <><dt>Evaluate</dt><dd>{result.types_ok.length} host types</dd></>}
                </dl>
                {result.eval_ok ? (
                  <div className="notice ok-notice">Every host type evaluates on {draft.name}.</div>
                ) : (
                  <div className="notice warn">
                    {result.types_failed?.length
                      ? <>These host types don't evaluate on {draft.name}: {result.types_failed.map((t) => <code key={t}>{t} </code>)}.</>
                      : <>Some host types don't evaluate on {draft.name}.</>}{" "}
                    The run's output says why. It can still be declared; those types can't use it until their roles are
                    fixed.{result.run !== "terminal" && <> <a href={`#/runs/${result.run}`}>The run</a></>}
                  </div>
                )}
              </>
            )}
          </section>
        )}

        {error && (
          <div className="notice error" role="alert">
            {error}
            {details.length > 0 && <ul>{details.map((m, i) => <li key={i}>{m}</li>)}</ul>}
          </div>
        )}
        <div className="actions">
          <button onClick={onClose}>Close</button>
          {draft && <button onClick={discard} disabled={busy}>Discard the draft</button>}
          <span className="spacer" />
          {!draft ? (
            <button className="primary" onClick={check} disabled={busy || !form || !branch || !name || !vmId}>
              Pin and check…
            </button>
          ) : (
            <button className="primary" onClick={save} disabled={busy || !result}
                    title={result ? undefined : "Once the check has finished"}>
              Save template
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** Edit settings… on a template's card: its build settings, which apply to its next build. */
export function EditTemplateDialog({ t, onClose, onSaved }: {
  t: import("./api").TemplateCard;
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const start = Object.fromEntries(Object.entries(t.build).map(([k, b]) => [k, b.own && b.value !== null ? String(b.value) : ""]));
  const [build, setBuild] = useState<Record<string, string>>(start);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const changed = Object.keys(build).filter((k) => build[k] !== start[k]);

  const save = async () => {
    setBusy(true); setError(null); setDetails([]);
    const body = Object.fromEntries(changed.map((k) => [k, build[k] === "" ? null
      : NUMBERS.has(k) && /^\d+$/.test(build[k]) ? Number(build[k]) : build[k]]));
    try {
      const got = await api.editTemplate(t.name, body);
      onSaved(`${t.name}'s ${changed.join(", ")} changed${got.commit ? `, committed as ${got.commit.slice(0, 12)}` : ""}${
        got.commit_error ? `. ${got.commit_error}` : ""}${got.push_error ? `. Not pushed: ${got.push_error}` : ""}. ` +
        "They apply to its next build: make and select a release, then rebuild it.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setDetails(e instanceof ApiError ? e.details : []);
    } finally { setBusy(false); }
  };

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="edit-template-title"
         onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className="dialog-box">
        <h2 id="edit-template-title">Edit {t.name}</h2>
        <p className="muted small">
          Build settings apply to the template's next build only: the VM it is now keeps what it was built with, and
          so do hosts already cloned from it. Changes are committed to the branch's <code>site/templates.yaml</code>.
        </p>
        <dl className="facts">
          <dt>release</dt><dd>NixOS {t.release} <span className="muted small">· can't be changed: a new release is a new template</span></dd>
          <dt>vm_id</dt><dd><code>{t.vm_id}</code> <span className="muted small">· its VM and hosts' records use it</span></dd>
          <dt>vm_name</dt><dd><code>{t.vm_name}</code></dd>
        </dl>
        <div className="field-grid">
          {Object.entries(t.build).map(([key, b]) => (
            <div className="field" key={key}>
              <label htmlFor={`et-${key}`}>{key}</label>
              <input id={`et-${key}`} value={build[key] ?? ""} spellCheck={false}
                     placeholder={`${b.inherited ?? "unset"}, from ${b.from}`}
                     onChange={(e) => setBuild({ ...build, [key]: e.target.value })} />
              <small className="muted">{BUILD_LABELS[key]}{build[key] !== start[key] && " · changed"}</small>
            </div>
          ))}
        </div>
        {error && (
          <div className="notice error" role="alert">
            {error}
            {details.length > 0 && <ul>{details.map((m, i) => <li key={i}>{m}</li>)}</ul>}
          </div>
        )}
        <div className="actions">
          <button onClick={onClose}>Close</button>
          <span className="spacer" />
          <button className="primary" onClick={save} disabled={busy || changed.length === 0}>
            Save {changed.length ? changed.join(", ") : "settings"}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Update pin… on a template's card: the head of its branch, pinned, shown beside the pin it has, then saved. */
// fromDraft: Review on a card's pin draft, which the daily check pinned
// already, so Nix isn't asked again; "Pin the head now instead" switches to
// a fresh pin.
export function UpdatePinDialog({ t, fromDraft = false, onClose, onSaved }: {
  t: import("./api").TemplateCard;
  fromDraft?: boolean;
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const [got, setGot] = useState<import("./api").PinOffer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<string[]>([]);
  const [busy, setBusy] = useState(true);
  const [source, setSource] = useState<"draft" | "head">(fromDraft ? "draft" : "head");
  const branch = t.nixpkgs.branch ?? `nixos-${t.release}`;

  useEffect(() => {
    setBusy(true); setGot(null); setError(null); setDetails([]);
    (source === "draft" ? api.reviewPinDraft(t.name) : api.pinTemplate(t.name))
      .then(setGot).catch((e) => setError(e.message)).finally(() => setBusy(false));
  }, [t.name, source]);

  const save = async () => {
    setBusy(true); setError(null); setDetails([]);
    try {
      const r = await api.savePin(t.name);
      onSaved(`${t.name} is pinned to ${r.pin.rev.slice(0, 12)} (${r.pin.date})${r.commit ? `, committed as ${r.commit.slice(0, 12)}` : ""}${
        r.commit_error ? `. ${r.commit_error}` : ""}${r.push_error ? `. Not pushed: ${r.push_error}` : ""}. ` +
        "Its hosts are unchanged: make and select a release, then update them with Update hosts on " + t.name + "…. " +
        "Rebuilding the template is optional: new hosts take the new pin on their first deploy.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setDetails(e instanceof ApiError ? e.details : []);
    } finally { setBusy(false); }
  };

  const row = (label: string, b: Partial<import("./api").PinBlock> | undefined) => (
    <><dt>{label}</dt><dd>{b?.rev ? <code title={b.rev}>{b.rev.slice(0, 12)}</code> : "none"}{b?.date && <span className="muted"> · {b.date}</span>}</dd></>
  );

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="update-pin-title"
         onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className="dialog-box">
        <h2 id="update-pin-title">Update {t.name}'s pin</h2>
        {source === "draft" ? (
          <p className="muted small">
            The daily check pinned the head of <code>{branch}</code>
            {got?.draft?.found && <> on {new Date(got.draft.found).toLocaleDateString()}</>} and checked its hash.
            Saving puts it in the branch's <code>site/templates.yaml</code>, checked with every network file. No host
            changes: each is updated afterwards, with its own snapshot.
          </p>
        ) : (
          <p className="muted small">
            Pins the head of <code>{branch}</code> and checks its hash, then saves it in the branch's{" "}
            <code>site/templates.yaml</code>. No host changes: each is updated afterwards, with its own snapshot.
          </p>
        )}
        {busy && !got && !error && <p className="muted">{source === "draft" ? "Reading the draft…"
          : `Pinning the head of ${branch}… this takes a minute or two.`}</p>}
        {got && (
          <>
            <dl className="facts">
              {row("Now", got.old)}
              {row("New", got.new)}
            </dl>
            {got.unchanged ? <div className="notice ok-notice">{t.name} is on the head of {branch} already.</div>
              : got.compare_url && <p><a href={got.compare_url} target="_blank" rel="noreferrer">What changed on GitHub</a></p>}
          </>
        )}
        {error && (
          <div className="notice error" role="alert">
            {error}
            {details.length > 0 && <ul>{details.map((m, i) => <li key={i}>{m}</li>)}</ul>}
          </div>
        )}
        <div className="actions">
          <button onClick={onClose}>Close</button>
          {source === "draft" && (
            <button onClick={() => setSource("head")} disabled={busy}
                    title={`Pins the head of ${branch} as it is now, which takes a minute or two.`}>
              Pin the head now instead
            </button>
          )}
          <span className="spacer" />
          <button className="primary" onClick={save} disabled={busy || !got || got.unchanged}>Save pin</button>
        </div>
      </div>
    </div>
  );
}
