// The Certificates page: signs your SSH public key with an OpenBao SSH user
// CA, one certificate per role, and offers each as a download. Nothing is
// written on the machine the app runs on, which may not be yours (see
// ui/server/sshcert.py). Also the ~/.ssh/config and known_hosts lines that
// scripts/ssh-cert --config and --trust-hosts print.

import { useEffect, useMemo, useState } from "react";
import { api, ApiError, type SignResult, type SshAuthority, type SshNetwork } from "./api";

// Kept in the browser between visits: neither is secret.
const USER_KEY = "nixlab.ssh.user";
const PUBKEY_KEY = "nixlab.ssh.publicKey";
const KEYPATH_KEY = "nixlab.ssh.keyPath";

function stored(key: string, fallback = "") {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function store(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // private browsing: just don't remember
  }
}

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="small-button" onClick={() => {
      navigator.clipboard.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500); });
    }}>{done ? "Copied" : "Copy"}</button>
  );
}

function left(validBefore?: number) {
  if (!validBefore) return "";
  const seconds = validBefore - Date.now() / 1000;
  if (seconds <= 0) return "expired";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return `${h}h ${m}m left`;
}

function moveCommand(result: SignResult) {
  const files = result.certificates.map((c) => c.file);
  const from = files.length === 1 ? `~/Downloads/${files[0]}` : `~/Downloads/{${files.join(",")}}`;
  return `mkdir -p ${result.directory} && chmod 700 ${result.directory}\nmv ${from} ${result.directory}/`;
}

function configBlock(net: SshNetwork, keyPath: string, directory: string) {
  return [
    `Host ${net.patterns.join(" ")}`,
    `    IdentityFile ${keyPath}`,
    "    IdentitiesOnly yes",
    ...net.certificates.map((c) => `    CertificateFile ${directory}/${c}`),
    "",
  ].join("\n");
}

export function CertificatesPage() {
  const [authorities, setAuthorities] = useState<SshAuthority[] | null>(null);
  const [directory, setDirectory] = useState("~/.ssh/nixlab");
  const [loadError, setLoadError] = useState<ApiError | Error | null>(null);
  const [instance, setInstance] = useState("");
  const [user, setUser] = useState(() => stored(USER_KEY));
  const [password, setPassword] = useState("");
  const [totp, setTotp] = useState("");
  const [roles, setRoles] = useState<string[]>([]);
  const [publicKey, setPublicKey] = useState(() => stored(PUBKEY_KEY));
  const [ttl, setTtl] = useState("");
  const [keyPath, setKeyPath] = useState(() => stored(KEYPATH_KEY, "~/.ssh/id_ed25519"));
  const [signing, setSigning] = useState(false);
  const [signError, setSignError] = useState<string | null>(null);
  const [result, setResult] = useState<SignResult | null>(null);

  useEffect(() => {
    api.ssh()
      .then((d) => { setAuthorities(d.authorities); setDirectory(d.directory); setInstance(d.authorities[0]?.id ?? ""); })
      .catch(setLoadError);
  }, []);

  const ca = authorities?.find((a) => a.id === instance) ?? null;
  const admin = ca?.admins.find((a) => a.name === user.trim()) ?? null;

  // Picks the roles the network files give this login, when it's one of them.
  useEffect(() => {
    if (admin) setRoles(admin.roles.filter((r) => ca?.roles.some((x) => x.name === r)));
  }, [admin?.name, ca?.id]);

  const keyProblem = useMemo(() => {
    const k = publicKey.trim();
    if (!k) return null;
    if (k.includes("PRIVATE KEY")) return "That's a private key. Never paste it anywhere: use the .pub file next to it.";
    if (!/^(ssh-|ecdsa-|sk-)\S+ \S+/.test(k)) return "A public key looks like 'ssh-ed25519 AAAA… you@host'.";
    return null;
  }, [publicKey]);

  const canSign = !!ca && ca.tls && !!user.trim() && !!password && roles.length > 0 && !!publicKey.trim() && !keyProblem && !signing;

  const sign = () => {
    if (!ca) return;
    setSigning(true);
    setSignError(null);
    setResult(null);
    store(USER_KEY, user.trim());
    store(PUBKEY_KEY, publicKey.trim());
    api.sign({ instance: ca.id, user: user.trim(), password, totp: totp.trim(), roles, public_key: publicKey, ttl })
      .then((r) => { setResult(r); setPassword(""); setTotp(""); })
      .catch((e: Error) => setSignError(e.message))
      .finally(() => setSigning(false));
  };

  const pickFile = (file: File | undefined) => {
    if (!file) return;
    if (file.size > 16384) { setSignError("That file is too big to be a public key."); return; }
    file.text().then((t) => setPublicKey(t.trim()));
  };

  return (
    <>
      <div className="page-head"><h1>SSH certificates</h1></div>
      <p className="lede">
        Signs your SSH public key with an OpenBao SSH user CA, one short-lived certificate per role, as{" "}
        <code>scripts/ssh-cert</code> does. Download them to the machine you SSH from. Nothing is saved where this app
        runs, and your password and TOTP code go only to OpenBao.
      </p>
      {loadError && (
        <div className="notice error" role="alert">
          {loadError.message}
          {loadError instanceof ApiError && loadError.details.length > 0 && (
            <ul>{loadError.details.map((m, i) => <li key={i}>{m}</li>)}</ul>
          )}
        </div>
      )}
      {authorities && authorities.length === 0 && (
        <div className="notice warn">
          No OpenBao host in the network files has <code>ssh_user_ca: true</code>. See roles/openbao/README.md, "SSH certificates".
        </div>
      )}

      {ca && (
        <section>
          <h2>Get certificates</h2>
          {!ca.tls && <div className="notice error">{ca.url} is plain HTTP. Signing needs <code>settings.tls</code> on {ca.id}.</div>}
          <div className="field-grid">
            {authorities!.length > 1 && (
              <div className="field">
                <label htmlFor="ssh-ca">CA</label>
                <select id="ssh-ca" value={instance} onChange={(e) => setInstance(e.target.value)}>
                  {authorities!.map((a) => <option key={a.id} value={a.id}>{a.id}</option>)}
                </select>
              </div>
            )}
            <div className="field">
              <label htmlFor="ssh-user">OpenBao login</label>
              <input id="ssh-user" value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username"
                     spellCheck={false} />
              <small>{ca.url}</small>
            </div>
            <div className="field">
              <label htmlFor="ssh-password">Password</label>
              <input id="ssh-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                     autoComplete="current-password" onKeyDown={(e) => { if (e.key === "Enter" && canSign) sign(); }} />
            </div>
            {(!admin || admin.mfa) && (
              <div className="field">
                <label htmlFor="ssh-totp">TOTP code</label>
                <input id="ssh-totp" value={totp} onChange={(e) => setTotp(e.target.value)} inputMode="numeric"
                       autoComplete="one-time-code" maxLength={8}
                       onKeyDown={(e) => { if (e.key === "Enter" && canSign) sign(); }} />
                <small>{admin ? "MFA is on for this login." : "Only if MFA is on for your login."}</small>
              </div>
            )}
            <div className="field">
              <label htmlFor="ssh-ttl">Lifetime</label>
              <select id="ssh-ttl" value={ttl} onChange={(e) => setTtl(e.target.value)}>
                <option value="">The most allowed ({ca.max_ttl})</option>
                <option value="1h">1 hour</option>
                <option value="2h">2 hours</option>
                <option value="8h">8 hours</option>
              </select>
            </div>
          </div>

          <div className="field">
            <label>Roles</label>
            <div className="role-list">
              {ca.roles.map((r) => (
                <label key={r.name} className="check">
                  <input type="checkbox" checked={roles.includes(r.name)}
                         onChange={(e) => setRoles(e.target.checked ? [...roles, r.name] : roles.filter((x) => x !== r.name))} />
                  <code>{r.name}</code>
                  <span className="muted small">{r.admin ? "admin" : "operator"}</span>
                </label>
              ))}
            </div>
            <small>
              {admin
                ? `The network files give ${admin.name}: ${admin.roles.join(", ") || "no roles"}.`
                : "OpenBao signs only the roles your login has."}
            </small>
          </div>

          <div className="field" style={{ marginTop: 12 }}>
            <label htmlFor="ssh-key">Public key</label>
            <textarea id="ssh-key" rows={3} value={publicKey} onChange={(e) => setPublicKey(e.target.value)}
                      placeholder="ssh-ed25519 AAAA… you@host" spellCheck={false} />
            <small>
              The <code>.pub</code> file of the key you SSH with, such as <code>~/.ssh/id_ed25519.pub</code>. Paste it or{" "}
              <label className="file-pick">
                choose the file
                <input type="file" accept=".pub,text/plain" onChange={(e) => pickFile(e.target.files?.[0])} />
              </label>.
            </small>
            {keyProblem && <div className="notice error">{keyProblem}</div>}
          </div>

          <div className="actions">
            <button onClick={sign} disabled={!canSign}>{signing ? "Signing…" : roles.length > 1 ? `Sign ${roles.length} certificates` : "Sign"}</button>
          </div>
          {signError && <div className="notice error" role="alert">{signError}</div>}
        </section>
      )}

      {result && (
        <section>
          <h2>Your certificates</h2>
          {result.errors.map((e) => <div key={e.role} className="notice error"><code>{e.role}</code>: {e.message}</div>)}
          {result.certificates.length > 0 && (
            <>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>File</th><th>Principals</th><th>Expires</th><th></th></tr></thead>
                  <tbody>
                    {result.certificates.map((c) => (
                      <tr key={c.role}>
                        <td><code>{c.file}</code></td>
                        <td>{c.principals?.join(", ")}</td>
                        <td>
                          {c.valid_before ? new Date(c.valid_before * 1000).toLocaleString() : ""}{" "}
                          <span className="muted small">{left(c.valid_before)}</span>
                        </td>
                        <td className="row-actions">
                          <button className="small-button" onClick={() => download(c.file, c.certificate)}>Download</button>
                          <CopyButton text={c.certificate} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {result.certificates.length > 1 && (
                <div className="actions">
                  <button onClick={() => result.certificates.forEach((c) => download(c.file, c.certificate))}>Download all</button>
                </div>
              )}
              <p>Then, on the machine you SSH from, move them where your SSH config looks for them:</p>
              <pre className="snippet">{moveCommand(result)}</pre>
            </>
          )}
        </section>
      )}

      {ca && ca.networks.length > 0 && (
        <section>
          <h2>Set up SSH once</h2>
          <p className="lede">
            Which certificate each network's hosts get, for <code>~/.ssh/config</code>, and, for networks with an SSH
            host CA, a <code>~/.ssh/known_hosts</code> line so SSH trusts their hosts without asking. Add only what
            isn't there already.
          </p>
          <div className="field" style={{ maxWidth: 320 }}>
            <label htmlFor="ssh-keypath">Your private key's path</label>
            <input id="ssh-keypath" value={keyPath} spellCheck={false}
                   onChange={(e) => { setKeyPath(e.target.value); store(KEYPATH_KEY, e.target.value); }} />
          </div>
          {ca.networks.map((n) => {
            const block = configBlock(n, keyPath.trim() || "~/.ssh/id_ed25519", directory);
            return (
              <div key={n.name} className="snippet-group">
                <h3>{n.name}</h3>
                <div className="snippet-head"><span className="muted small">~/.ssh/config</span><CopyButton text={block} /></div>
                <pre className="snippet">{block}</pre>
                {n.known_hosts && (
                  <>
                    <div className="snippet-head"><span className="muted small">~/.ssh/known_hosts</span><CopyButton text={n.known_hosts + "\n"} /></div>
                    <pre className="snippet">{n.known_hosts}</pre>
                  </>
                )}
                {n.known_hosts_problem && <p className="muted small">{n.known_hosts_problem}</p>}
              </div>
            );
          })}
        </section>
      )}
    </>
  );
}
