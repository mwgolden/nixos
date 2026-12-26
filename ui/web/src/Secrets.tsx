// The Secrets page, for admins: each host's secrets, where its deploy reads
// them (ui/server/secrets.py). The list shows which keys are set, never a
// value. Showing or changing values asks for a fresh code from your
// authenticator app (ui/server/app.py, step_up), unless you gave one in the
// last minutes. Values stay on this page only while a host is open.

import { useEffect, useState } from "react";
import { useAsksCode } from "./Role";
import { api, type SecretsHost, type SecretValues } from "./api";

export function SecretsPage() {
  const [hosts, setHosts] = useState<SecretsHost[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [code, setCode] = useState("");
  const asksCode = useAsksCode();
  const [open, setOpen] = useState<SecretValues | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    api.secrets()
      .then((r) => { setHosts(r.hosts); setError(null); })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);

  const close = () => { setOpen(null); setEdits({}); setReveal(false); };

  const show = (id: string) => {
    setBusy(true); setError(null); setSaved(null);
    api.readSecrets(id, code.trim())
      .then((v) => { setOpen(v); setEdits({}); setCode(""); })
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const downloadBackup = () => {
    setBusy(true); setError(null); setSaved(null);
    api.secretsBackup(code.trim())
      .then(({ name, blob }) => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = name;
        link.click();
        URL.revokeObjectURL(url);
        setCode("");
        setSaved(`Downloaded ${name}. Keep it off the UI machine, as carefully as the secrets in it.`);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const host = hosts?.find((h) => h.id === open?.id) ?? null;
  const changes = Object.fromEntries(
    Object.entries(edits).filter(([k, v]) => v !== "" && v !== (open?.values[k] ?? "")));

  const save = () => {
    if (!open) return;
    setBusy(true); setError(null);
    api.writeSecrets(open.id, changes, code.trim())
      .then((v) => {
        setCode("");
        setSaved(v.changed && v.changed.length
          ? `Saved ${v.changed.join(", ")} in ${v.where}. Deploy ${v.id} to use the new values.`
          : "Nothing changed.");
        close();
        load();
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const keys = open ? [...new Set([...(host?.keys.map((k) => k.key) ?? []), ...Object.keys(open.values)])] : [];

  return (
    <>
      <div className="page-head"><h1>Secrets</h1></div>
      <p className="lede">
        Each host's passwords and keys, where its deploy reads them. A deploy makes the ones a host is missing;
        set your own here, then deploy the host. Showing or changing values{asksCode ? " asks for a fresh code from your authenticator app, and" : ""} is
        logged with your name and the keys, never the values.
      </p>
      {asksCode && (
        <div className="field" style={{ maxWidth: 280 }}>
          <label htmlFor="secrets-code">Your code, for what you do next</label>
          <input id="secrets-code" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric"
                 maxLength={8} autoComplete="one-time-code" />
        </div>
      )}
      <div className="messages">
        {error && <div className="notice error" role="alert">{error}</div>}
        {saved && <div className="notice ok-notice" role="status">{saved}</div>}
      </div>

      <section>
        <div className="section-head">
          <h2>Backup</h2>
          <div className="section-tools">
            <button disabled={busy} onClick={downloadBackup}>Download backup…</button>
          </div>
        </div>
        <p className="muted small">
          One <code>.tar.gz</code> with everything the UI machine holds that can't be made again: every network's
          secrets (OpenBao's unseal keys and root token among them), the Proxmox token and SSH keys, the UI's
          accounts, and each host's secrets as OpenBao holds them. It isn't encrypted; keep it somewhere safe that
          is neither the UI machine nor OpenBao. {asksCode ? "Asks for a fresh code, and is logged." : "It is logged."}
        </p>
      </section>

      {loading && !hosts && <p className="muted">Loading…</p>}
      {hosts && hosts.length === 0 && (
        <p>No host has secrets yet. Hosts of types with secrets (gitea, postgres, garage, ldap, nats, monitoring, k3s_server, jupyter, spark_master, spark_driver, rabbitmq, kafka)
          appear here once they're in a network file.</p>
      )}
      {hosts && hosts.length > 0 && (
        <section>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Host</th><th>Where</th><th>Keys</th><th></th></tr></thead>
              <tbody>
                {hosts.map((h) => (
                  <tr key={h.id} className={open?.id === h.id ? "selected" : undefined}>
                    <td><code>{h.id}</code> <span className="muted small">{h.type}</span></td>
                    <td className="wrap"><code>{h.where}</code>
                      {h.error && <div className="small secret-error">{h.error}</div>}</td>
                    <td className="wrap secret-keys">
                      {h.keys.map((k) => (
                        <span key={k.key} className={`badge ${k.set ? "ok" : "warn"}`}
                              title={k.set ? "Set" : k.made ? "Not set yet: its next deploy makes it" : "Not set"}>
                          {k.key}{k.set ? "" : " · not set"}
                        </span>
                      ))}
                    </td>
                    <td className="row-actions">
                      <button className="small-button" disabled={busy}
                              onClick={() => show(h.id)}>Show…</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {open && (
        <section aria-labelledby="secret-values">
          <div className="section-head">
            <h2 id="secret-values"><code>{open.id}</code></h2>
            <div className="section-tools">
              <label className="small">
                <input type="checkbox" checked={reveal} onChange={(e) => setReveal(e.target.checked)} /> Show values
              </label>
              <button className="small-button" onClick={close}>Close</button>
            </div>
          </div>
          <p className="muted small">In <code>{open.where}</code>. Change a value and save; empty fields stay as
            they are. The host uses new values from its next deploy.</p>
          <div className="field-grid">
            {keys.map((k) => (
              <div className="field" key={k}>
                <label htmlFor={`secret-${k}`}>{k}</label>
                <input id={`secret-${k}`} type={reveal ? "text" : "password"} spellCheck={false}
                       autoComplete="off" value={edits[k] ?? open.values[k] ?? ""}
                       placeholder={open.values[k] === undefined ? "not set: its next deploy makes it" : ""}
                       onChange={(e) => setEdits({ ...edits, [k]: e.target.value })} />
              </div>
            ))}
          </div>
          <div className="actions">
            <button onClick={close}>Keep them</button>
            <button disabled={busy || Object.keys(changes).length === 0} onClick={save}
                    title={Object.keys(changes).length === 0 ? "Change a value first" : undefined}>
              Save {Object.keys(changes).length || ""} {Object.keys(changes).length === 1 ? "change" : "changes"}
            </button>
          </div>
        </section>
      )}
    </>
  );
}
