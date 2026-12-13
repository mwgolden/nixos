// The template page: VM 110, what was cloned from it, the ISOs on hand,
// bootstrap.sh's prerequisite checks, and building or rebuilding it.

import { useContext, useEffect, useState } from "react";
import { api, type TemplateStatus } from "./api";
import { DESTROY_OFF_TITLE, DestroyArmed } from "./Destroy";
import { useCan } from "./Role";
import { ConfirmDialog, useStartRun } from "./Runs";

export function TemplatePage() {
  const [data, setData] = useState<TemplateStatus | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  const [confirming, setConfirming] = useState(false);
  const { start, error: startError, starting } = useStartRun();
  const { armed, setArmed } = useContext(DestroyArmed);
  const canBuild = useCan("admin");

  const load = (refresh = false) => {
    setLoading(true);
    api.template(refresh).then((d) => { setData(d); setError(null); }).catch(setError).finally(() => setLoading(false));
  };
  useEffect(() => load(), []);

  const exists = data?.state === "vm" || data?.state === "template";
  const clones = data?.clones.clones ?? [];
  const blocked = !data || !!data.busy || !data.prerequisites.ok || !data.proxmox.available
    || (exists && (!data.clones.known || clones.length > 0));

  return (
    <>
      <div className="page-head">
        <h1>Template</h1>
        <button onClick={() => load(true)} disabled={loading}>{loading ? "Checking…" : "Check again"}</button>
      </div>
      <p className="lede">
        Every VM is a clone of the NixOS template. Building it makes the installer ISO with Nix, uploads it, installs
        NixOS on a new VM and converts that into the template: <code>./bootstrap.sh</code>, as from a terminal.
      </p>
      {error && <div className="notice error" role="alert">{error.message}</div>}
      {startError && <div className="notice error" role="alert">{startError}</div>}
      {data && (
        <>
          <section>
            <h2>VM {data.vm_id}</h2>
            {!data.proxmox.available ? (
              <div className="notice warn">{data.proxmox.error}</div>
            ) : (
              <dl className="facts wide">
                <dt>State</dt>
                <dd>
                  {data.state === "missing" && "missing: no VM has this ID"}
                  {data.state === "vm" && <>a VM ({data.vm?.name}), not a template: an earlier build may have stopped part way</>}
                  {data.state === "template" && <>a template ({data.vm?.name})</>}
                </dd>
                <dt>Cloned from it</dt>
                <dd>
                  {!exists ? "—" : !data.clones.known ? data.clones.error : clones.length === 0 ? "nothing" : `${clones.length} VMs that are or may be linked clones`}
                </dd>
              </dl>
            )}
            {data.busy && <div className="notice warn">{data.busy}</div>}
          </section>

          <section>
            <h2>Build</h2>
            {exists && clones.length > 0 && (
              <div className="notice warn">
                <p className="flush">
                  The template can't be rebuilt from here while these VMs exist. Proxmox won't delete a template whose disk
                  linked clones use, and on LVM-thin storage it doesn't say which VMs those are, so every VM this project
                  deployed counts. Destroy them first, or, if you know they're full clones, rebuild from a terminal with{" "}
                  <code>./bootstrap.sh --force</code>.
                </p>
                <ul>{clones.map((c) => <li key={c.vmid}>{c.name} ({c.vmid}): {c.why}</li>)}</ul>
              </div>
            )}
            <div className="actions">
              {!canBuild ? <span className="muted small">Building the template needs the admin role.</span> : exists ? (
                <button className="danger" disabled={blocked || starting || !armed} title={armed ? undefined : DESTROY_OFF_TITLE}
                        onClick={() => setConfirming(true)}>
                  Rebuild template…
                </button>
              ) : (
                <button disabled={blocked || starting} onClick={() => start({ action: "template-build" })}>Build template</button>
              )}
              {!data.prerequisites.ok && <span className="muted small">Fix the missing prerequisites below first.</span>}
            </div>
          </section>

          <section>
            <h2>Prerequisites</h2>
            <ul className="checks">
              {data.prerequisites.items.map((i, n) => (
                <li key={n} className={i.ok ? "ok" : "bad"}><span aria-hidden>{i.ok ? "✓" : "✗"}</span> {i.text}</li>
              ))}
            </ul>
          </section>

          <section>
            <h2>Installer ISOs</h2>
            <p className="muted small">
              In <code>build/</code>, newest first. Proxmox doesn't record which one built the template; a build names
              the ISO after its Nix store hash, so an unchanged configuration gives the same name.
            </p>
            {data.isos.length === 0 ? <p>None yet.</p> : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>File</th><th>Size</th><th>Built</th></tr></thead>
                  <tbody>
                    {data.isos.map((i) => (
                      <tr key={i.name}><td><code>{i.name}</code></td><td className="num">{i.size_mb} MB</td>
                        <td>{new Date(i.built).toLocaleString()}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {confirming && (
            <ConfirmDialog
              title={`Rebuild VM ${data.vm_id}?`}
              name={data.name}
              action="Rebuild template"
              onClose={() => setConfirming(false)}
              onConfirm={(typed, code) => {
                setConfirming(false);
                setArmed(false);
                start({ action: "template-build", confirm: typed, code, options: { force: true } });
              }}
            >
              <p>This destroys VM {data.vm_id} and builds the template again. VMs cloned from it before keep running.</p>
            </ConfirmDialog>
          )}
        </>
      )}
    </>
  );
}
