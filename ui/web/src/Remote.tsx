// The network repository's remote, for admins (ui/server/remote.py,
// Remotes): where commits and release tags are pushed. Gitea on a home
// network, any other SSH or HTTPS address, or none. Changing it asks for a
// fresh code from your authenticator app and is logged.

import { useEffect, useState } from "react";
import { useAsksCode } from "./Role";
import { api, type Commit, type RemoteChange, type RemoteResult, type RemoteStatus } from "./api";

type Choice = "gitea" | "url" | "none";

export function RemotePage() {
  const [data, setData] = useState<RemoteStatus | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = () => {
    setLoading(true);
    api.remote()
      .then((d) => { setData(d); setError(null); })
      .catch((e: Error) => setError(e))
      .finally(() => setLoading(false));
  };
  useEffect(reload, []);
  const [choice, setChoice] = useState<Choice>("gitea");
  const [host, setHost] = useState("");
  const [repo, setRepo] = useState("networks");
  const [url, setUrl] = useState("");
  const [code, setCode] = useState("");
  const asksCode = useAsksCode();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [result, setResult] = useState<RemoteResult | null>(null);

  const giteaHost = host || data?.gitea_hosts[0] || "";
  const change: RemoteChange =
    choice === "gitea" ? { kind: "gitea", host: giteaHost, repo: repo.trim() }
      : choice === "url" ? { kind: "url", url: url.trim() } : { kind: "none" };
  const ready = choice === "gitea" ? !!giteaHost && !!repo.trim() : choice === "url" ? !!url.trim() : !!data?.url;

  const apply = (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setFailed(null); setResult(null);
    api.changeRemote(change, code.trim())
      .then((r) => { setResult(r); setCode(""); reload(); })
      .catch((err: Error) => setFailed(err.message))
      .finally(() => setBusy(false));
  };

  return (
    <>
      <div className="page-head"><h1>Remote</h1></div>
      <p className="lede">
        Where the network repository's commits and release tags are pushed. The UI pushes after every save and
        release, and Sync pulls what others pushed. Changing it is logged.
      </p>

      {error && <div className="notice error" role="alert">Couldn't read the remote: {error.message}</div>}
      {loading && !data && <p className="muted">Loading…</p>}
      {data?.reason && <div className="notice warn">{data.reason}</div>}
      {data && !data.reason && (
        <section>
          <dl className="facts">
            <dt>Now</dt>
            <dd>{data.url ? <code>{data.url}</code>
              : <span className="muted">No remote: commits and releases are only on the UI machine.</span>}</dd>
            <dt>This machine's key</dt>
            <dd>{data.public_key
              ? <pre className="snippet remote-key">{data.public_key}</pre>
              : <span className="muted">None yet. It's made when you choose a remote.</span>}</dd>
          </dl>
          {data.public_key && (
            <p className="muted small">
              For an SSH remote elsewhere, add this key to the repository as a deploy key with write access.
            </p>
          )}
        </section>
      )}

      {data && !data.reason && (
        <section>
          <h2>Change it</h2>
          <form onSubmit={apply}>
            <div className="tabs" role="tablist">
              {(["gitea", "url", "none"] as Choice[]).map((c) => (
                <button key={c} type="button" role="tab" aria-selected={choice === c}
                        onClick={() => { setChoice(c); setResult(null); setFailed(null); }}>
                  {c === "gitea" ? "Gitea on home" : c === "url" ? "Another address" : "No remote"}
                </button>
              ))}
            </div>

            {choice === "gitea" && (data.gitea_hosts.length === 0 ? (
              <p>There's no gitea host in the network files. Add one and deploy it, or use another address.</p>
            ) : (
              <>
                <p className="muted small">
                  Makes a private repository owned by gitea's admin, adds this machine's key to it, trusts gitea's
                  SSH host key through its network's host CA, then pushes the branch and the release tags. Each
                  part is made only when it's missing.
                </p>
                <div className="field-grid">
                  <div className="field">
                    <label htmlFor="remote-host">host</label>
                    <select id="remote-host" value={giteaHost} onChange={(e) => setHost(e.target.value)}>
                      {data.gitea_hosts.map((h) => <option key={h} value={h}>{h}</option>)}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="remote-repo">repository</label>
                    <input id="remote-repo" value={repo} onChange={(e) => setRepo(e.target.value)} />
                    <small>Under gitea's admin account.</small>
                  </div>
                </div>
              </>
            ))}

            {choice === "url" && (
              <>
                <p className="muted small">
                  An SSH address (<code>git@host:owner/networks.git</code> or <code>ssh://…</code>) with this
                  machine's key added there, or an HTTPS one. The repository should be private: network files show
                  your addresses, port forwards and users. A new SSH host's key is accepted on first contact. If the
                  repository already has commits this copy doesn't, nothing is merged or pushed.
                </p>
                <div className="field-grid">
                  <div className="field">
                    <label htmlFor="remote-url">address</label>
                    <input id="remote-url" value={url} onChange={(e) => setUrl(e.target.value)}
                           placeholder="git@git.example.org:me/networks.git" spellCheck={false} />
                  </div>
                </div>
              </>
            )}

            {choice === "none" && (
              <p className="muted small">
                {data.url
                  ? <>Removes <code>{data.url}</code> as the remote. Nothing is deleted there; commits and releases
                    stay on the UI machine only until you choose a remote again.</>
                  : "There's no remote now."}
              </p>
            )}

            {asksCode && <div className="field-grid">
              <div className="field">
                <label htmlFor="remote-code">code</label>
                <input id="remote-code" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric"
                       maxLength={8} autoComplete="one-time-code" />
                <small>From your authenticator app, unless you gave one in the last few minutes.</small>
              </div>
            </div>}
            <div className="actions">
              <button type="submit" className={choice === "none" ? "danger" : undefined} disabled={busy || !ready}
                      title={ready ? undefined : choice === "none" ? "There's no remote to remove." : "Fill in the fields above."}>
                {busy ? "Working…" : choice === "gitea" ? "Use gitea" : choice === "url" ? "Use this address" : "Remove the remote"}
              </button>
            </div>
          </form>
          <div className="messages">
            {failed && <div className="notice error" role="alert">{failed}</div>}
            {result && <Outcome result={result} />}
          </div>
        </section>
      )}
    </>
  );
}

function Outcome({ result }: { result: RemoteResult }) {
  const list = (items: Commit[]) =>
    <ul>{items.map((c) => <li key={c.short}><code>{c.short}</code> {c.subject} <span className="muted small">{c.author}</span></li>)}</ul>;
  return (
    <>
      {result.warning && <div className="notice error" role="alert">{result.warning}</div>}
      {result.said && result.said.length > 0 && (
        <div className="notice ok-notice" role="status"><ul>{result.said.map((s, i) => <li key={i}>{s}</li>)}</ul></div>
      )}
      {result.diverged ? (
        <div className="notice error" role="alert">
          {result.error}
          <div className="diverged"><div><strong>Only here</strong>{list(result.diverged.ours)}</div>
            <div><strong>Only on the remote</strong>{list(result.diverged.theirs)}</div></div>
        </div>
      ) : result.error ? (
        <div className="notice warn" role="alert">{result.error}</div>
      ) : result.url ? (
        <div className="notice ok-notice" role="status">
          The remote is <code>{result.url}</code>
          {result.pushed ? `; pushed ${result.pushed} commit${result.pushed === 1 ? "" : "s"}` : ""}
          {result.pulled ? `; pulled ${result.pulled}` : ""}.
        </div>
      ) : (
        <div className="notice ok-notice" role="status">
          {result.was ? <>Removed <code>{result.was}</code>. </> : null}There's no remote now.
        </div>
      )}
    </>
  );
}
