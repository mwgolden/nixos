// The Accounts page, for admins: the UI's accounts and their roles, adding
// one (its authenticator app is enrolled before it's saved), removing one,
// and the sessions open now. Every change asks again for a fresh code of your
// own (ui/server/app.py, step_up), unless you gave one in the last minutes.

import { useEffect, useState } from "react";
import { useAsksCode } from "./Role";
import { api, type AccountsState } from "./api";

function when(seconds: number) {
  return new Date(seconds * 1000).toLocaleString();
}

export function AccountsPage() {
  const [state, setState] = useState<AccountsState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const asksCode = useAsksCode();
  const [enrol, setEnrol] = useState<{ secret: string; uri: string; qr_svg: string | null } | null>(null);
  const [name, setName] = useState("");
  const [role, setRole] = useState("operator");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [appCode, setAppCode] = useState("");

  const load = () => api.accounts().then(setState).catch((e: Error) => setError(e.message));
  useEffect(() => { load(); }, []);

  const act = (p: Promise<AccountsState>) => {
    setError(null);
    return p.then((s) => { setState(s); setCode(""); return true; })
      .catch((e: Error) => { setError(e.message); return false; });
  };

  const create = () => {
    if (!enrol) return;
    act(api.addAccount({ name: name.trim(), role, password, secret: enrol.secret, app_code: appCode.trim(), code }))
      .then((ok) => { if (ok) { setEnrol(null); setName(""); setPassword(""); setAgain(""); setAppCode(""); } });
  };

  return (
    <>
      <div className="page-head"><h1>Accounts</h1></div>
      <p className="lede">
        The UI's own accounts, kept on the machine it runs on.{asksCode && " Changes here ask for a fresh code from your own authenticator app."} A lost password or app is reset there: <code>./ui.sh user reset &lt;name&gt;</code>.
      </p>
      {asksCode && (
        <div className="field" style={{ maxWidth: 280 }}>
          <label htmlFor="my-code">Your code, for the change you make next</label>
          <input id="my-code" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" maxLength={8}
                 autoComplete="one-time-code" />
        </div>
      )}
      {error && <div className="notice error" role="alert">{error}</div>}

      {state && (
        <section>
          <h2>Accounts</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Name</th><th>Role</th><th>Made</th><th>Password changed</th><th></th></tr></thead>
              <tbody>
                {state.accounts.map((a) => (
                  <tr key={a.name}>
                    <td>{a.name}</td>
                    <td>
                      <select value={a.role} aria-label={`Role of ${a.name}`}
                              onChange={(e) => act(api.setRole(a.name, e.target.value, code))}>
                        {state.roles.map((r) => <option key={r} value={r}>{r}</option>)}
                      </select>
                    </td>
                    <td className="small">{a.created}</td>
                    <td className="small">{a.password_changed}</td>
                    <td className="row-actions">
                      <button className="small-button danger" onClick={() => {
                        if (window.confirm(`Delete the account ${a.name}? Its sessions end now.`)) act(api.removeAccount(a.name, code));
                      }}>Delete…</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section>
        <h2>Add an account</h2>
        {!enrol ? (
          <>
            <div className="field-grid">
              <div className="field">
                <label htmlFor="new-name">Name</label>
                <input id="new-name" value={name} onChange={(e) => setName(e.target.value)} spellCheck={false} />
              </div>
              <div className="field">
                <label htmlFor="new-role">Role</label>
                <select id="new-role" value={role} onChange={(e) => setRole(e.target.value)}>
                  {(state?.roles ?? ["viewer", "operator", "admin"]).map((r) => <option key={r} value={r}>{r}</option>)}
                </select>
              </div>
              <div className="field">
                <label htmlFor="new-password">Password (12 characters or more)</label>
                <input id="new-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                       autoComplete="new-password" />
              </div>
              <div className="field">
                <label htmlFor="new-again">Password again</label>
                <input id="new-again" type="password" value={again} onChange={(e) => setAgain(e.target.value)}
                       autoComplete="new-password" />
              </div>
            </div>
            {again && again !== password && <div className="notice warn">The passwords don't match.</div>}
            <div className="actions">
              <button disabled={!name.trim() || password.length < 12 || again !== password}
                      onClick={() => api.enrolAccount().then(setEnrol).catch((e: Error) => setError(e.message))}>
                Next: their authenticator app
              </button>
            </div>
          </>
        ) : (
          <>
            <p>On {name.trim()}'s phone, scan this with an authenticator app, or enter the secret.</p>
            {enrol.qr_svg
              ? <img className="qr" alt="QR code for the authenticator app"
                     src={`data:image/svg+xml;base64,${btoa(enrol.qr_svg)}`} />
              : <p className="muted small">qrencode isn't installed where the UI runs, so there's no QR code.</p>}
            <p><code>{enrol.secret.match(/.{1,4}/g)?.join(" ")}</code></p>
            <div className="field" style={{ maxWidth: 280 }}>
              <label htmlFor="app-code">A code from that app, to check it worked</label>
              <input id="app-code" value={appCode} onChange={(e) => setAppCode(e.target.value)} inputMode="numeric"
                     maxLength={8} />
            </div>
            <div className="actions">
              <button onClick={() => setEnrol(null)}>Back</button>
              <button onClick={create} disabled={appCode.trim().length < 6}>Make the account</button>
            </div>
          </>
        )}
      </section>

      {state && (
        <section>
          <h2>Sessions open now</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Account</th><th>Role</th><th>Since</th><th>Last seen</th><th></th></tr></thead>
              <tbody>
                {state.sessions.map((s) => (
                  <tr key={s.id}>
                    <td>{s.user}</td><td>{s.role}</td><td className="small">{when(s.created)}</td>
                    <td className="small">{when(s.seen)}</td>
                    <td className="row-actions">
                      <button className="small-button" onClick={() => act(api.endSession(s.id))}>End</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
