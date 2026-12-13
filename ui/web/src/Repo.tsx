// The network repository's sync result, shown after a sync: what was pulled
// and pushed, or, when both sides have commits, each side's (nothing is
// merged; see ui/server/repo.py).

import type { Commit, SyncResult } from "./api";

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
