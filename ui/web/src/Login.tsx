// The login page: an account of the UI's own, its password and a code from
// the authenticator app (ui/server/users.py). Accounts are made on the
// machine the UI runs on, with ./ui.sh user add.

import { useState } from "react";
import { api, type Session } from "./api";

export function LoginPage({ session, onSignedIn }: { session: Session | null; onSignedIn: (s: Session) => void }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    api.login(name.trim(), password, code.trim())
      .then((s) => { setPassword(""); setCode(""); onSignedIn(s); })
      .catch((err: Error) => { setError(err.message); setCode(""); })
      .finally(() => setBusy(false));
  };

  if (session && session.accounts === false) {
    return (
      <section className="login">
        <h1>No accounts yet</h1>
        <p>On the machine the UI runs on, make the first one:</p>
        <pre className="snippet">./ui.sh user add &lt;name&gt;</pre>
        <p className="muted small">It asks for a password and enrols an authenticator app. Then reload this page.</p>
      </section>
    );
  }
  return (
    <form className="login" onSubmit={submit}>
      <h1>Log in</h1>
      <div className="field">
        <label htmlFor="login-name">Account</label>
        <input id="login-name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="username"
               autoFocus spellCheck={false} />
      </div>
      <div className="field">
        <label htmlFor="login-password">Password</label>
        <input id="login-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
               autoComplete="current-password" />
      </div>
      <div className="field">
        <label htmlFor="login-code">Code from your authenticator app</label>
        <input id="login-code" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric"
               autoComplete="one-time-code" maxLength={8} />
      </div>
      {error && <div className="notice error" role="alert">{error}</div>}
      <div className="actions">
        <button type="submit" disabled={busy || !name || !password || code.trim().length < 6}>
          {busy ? "Logging in…" : "Log in"}
        </button>
      </div>
    </form>
  );
}
