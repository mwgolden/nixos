// The network repository: its state (branch, last commit, remote, ahead and
// behind, files not committed) with a Sync button, and a sync's result: what
// was pulled and pushed, or, when both sides have commits, each side's
// (nothing is merged; see ui/server/repo.py).

import { useState } from "react";
import { api, type Commit, type RepoState, type SyncResult } from "./api";
import { useLoad } from "./load";
import { useCan } from "./Role";

export function SyncNotice({ result }: { result: SyncResult | null }) {
  if (!result) return null;
  return <>{result.warning && <div className="notice error" role="alert">{result.warning}</div>}<SyncOutcome result={result} /></>;
}

function SyncOutcome({ result }: { result: SyncResult }) {
  if (result.diverged) {
    const list = (items: Commit[]) => <ul>{items.map((c) => <li key={c.short}><code>{c.short}</code> {c.subject} <span className="muted small">{c.author}</span></li>)}</ul>;
    return (
      <div className="notice error" role="alert">
        {result.error}
        <div className="diverged"><div><strong>Only here</strong>{list(result.diverged.ours)}</div>
          <div><strong>Only on the remote</strong>{list(result.diverged.theirs)}</div></div>
      </div>
    );
  }
  if (result.error) return <div className="notice warn">{result.error}</div>;
  if (result.pulled || result.pushed) {
    return <div className="notice ok-notice">
      {[result.pulled ? `Pulled ${result.pulled} commit${result.pulled === 1 ? "" : "s"}` : "",
        result.pushed ? `pushed ${result.pushed}` : ""].filter(Boolean).join(", ")}.
    </div>;
  }
  return null;
}

/** The network folder's git state, or why it isn't a repository. */
export function RepoStatus({ folder, onSynced }: { folder?: string; onSynced: () => void }) {
  const { data, error, reload } = useLoad<RepoState>(api.repo, []);
  const [syncing, setSyncing] = useState(false);
  const canOperate = useCan("operator");
  const isAdmin = useCan("admin");
  const [result, setResult] = useState<SyncResult | null>(null);
  const doSync = () => {
    setSyncing(true);
    api.sync()
      .then((r) => { setResult(r); reload(); if (r.pulled) onSynced(); })
      .catch((e: Error) => setResult({ state: data!, pulled: 0, pushed: 0, diverged: null, error: e.message, warning: null }))
      .finally(() => setSyncing(false));
  };
  if (error) return <div className="notice warn">Couldn't read the network repository: {error.message}</div>;
  if (!data) return null;
  if (!data.git) return <p className="muted small">{data.reason}</p>;
  const changed = data.changed ?? [];
  const sync =
    data.ahead == null ? (data.remote ? "not tracking a remote branch" : "no remote")
      : data.ahead === 0 && data.behind === 0 ? `up to date with ${data.upstream}`
        : [data.ahead ? `${data.ahead} to push` : "", data.behind ? `${data.behind} to pull` : ""].filter(Boolean).join(", ")
          + ` (${data.upstream}, as last fetched)`;
  return (
    <section className="repo-status">
      <div>
        <strong>{folder ?? "Network files"}</strong> on <code>{data.branch ?? "(no branch)"}</code>
        {data.head
          ? <> · <code title={data.head.commit}>{data.head.short}</code> {data.head.subject}{" "}
              <span className="muted small">{data.head.author}, {new Date(data.head.date).toLocaleString()}</span></>
          : <> · <span className="muted">no commits yet</span></>}
      </div>
      <div className="muted small repo-sync">
        <span>{sync}{data.remote && <> · <code>{data.remote.url}</code></>}</span>
        <span className="repo-sync-tools">
          {isAdmin && <a href="#/admin/repository">{data.remote ? "Change remote" : "Set up a remote"}</a>}
          {data.remote && canOperate && <button className="small-button" onClick={doSync} disabled={syncing}>{syncing ? "Syncing…" : "Sync"}</button>}
        </span>
      </div>
      <SyncNotice result={result} />
      {changed.length > 0 && (
        <details>
          <summary>{changed.length} file{changed.length === 1 ? "" : "s"} not committed</summary>
          <ul>{changed.map((c) => <li key={c.path}><code>{c.status}</code> {c.path}</li>)}</ul>
        </details>
      )}
    </section>
  );
}
