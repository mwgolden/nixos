// The Admin page (#/admin/<tab>): Tests for operators, the network
// repository for everyone (changing its remote is for admins), and
// Site settings, Secrets and Accounts for admins. Each tab is the page it replaces; the old
// addresses (#/secrets, #/accounts, #/remote) open their tab.

import { useEffect, useState } from "react";
import { AccountsPage } from "./Accounts";
import { api, type Run } from "./api";
import { RemotePage } from "./Remote";
import { RepoStatus } from "./Repo";
import { useCan } from "./Role";
import { RunTable, useStartRun } from "./Runs";
import { SecretsPage } from "./Secrets";
import { SiteSettingsTab } from "./SiteSettings";

type Tab = "tests" | "repository" | "site" | "secrets" | "accounts";

export function AdminPage({ tab }: { tab: string | undefined }) {
  const isAdmin = useCan("admin");
  const canOperate = useCan("operator");
  const tabs: { id: Tab; label: string; show: boolean }[] = [
    { id: "tests", label: "Tests", show: canOperate },
    { id: "repository", label: "Repository", show: true },
    { id: "site", label: "Site settings", show: isAdmin },
    { id: "secrets", label: "Secrets", show: isAdmin },
    { id: "accounts", label: "Accounts", show: isAdmin },
  ];
  const shown = tabs.filter((t) => t.show);
  const current = shown.find((t) => t.id === tab) ?? shown[0];
  return (
    <>
      <div className="page-head"><h1>Admin</h1></div>
      <div className="tabs" role="tablist">
        {shown.map((t) => (
          <a key={t.id} role="tab" aria-selected={t.id === current.id} href={`#/admin/${t.id}`} className="tab-link">{t.label}</a>
        ))}
      </div>
      <div className="admin-tab">
        {current.id === "tests" && <TestsTab />}
        {current.id === "repository" && <RepositoryTab admin={isAdmin} />}
        {current.id === "site" && <SiteSettingsTab />}
        {current.id === "secrets" && <SecretsPage />}
        {current.id === "accounts" && <AccountsPage />}
      </div>
    </>
  );
}

function RepositoryTab({ admin }: { admin: boolean }) {
  return (
    <>
      <section>
        <h2>Network repository</h2>
        <RepoStatus onSynced={() => {}} />
      </section>
      {admin ? <RemotePage /> : <p className="muted small">Changing the repository's remote needs the admin role.</p>}
    </>
  );
}

const SUITES = [
  { action: "validate", name: "Network files", text: "Checks every network file the way deploys do (playbooks/validate-network.yaml)." },
  { action: "test-unit", name: "Unit tests", text: "The repository's tests in tests/, with unittest (scripts/run-tests.sh). Takes a few minutes." },
  { action: "test-flake", name: "Nix flake", text: "Evaluates flake.nix, the installer's configuration, without building it (scripts/check-flake.sh). Needs Nix." },
  { action: "test-eval", name: "Host types on each template", text: "Renders a stub host of every type and evaluates its NixOS configuration against each template's nixpkgs, without building it or touching a VM (scripts/check-eval.sh). Needs Nix; a few minutes per template." },
];

function TestsTab() {
  const { start, error, starting } = useStartRun();
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () => api.runs().then((d) => alive && setRuns(d.runs)).catch((e: Error) => alive && setLoadError(e.message));
    load();
    const timer = window.setInterval(load, 3000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);
  const ours = (runs ?? []).filter((r) => SUITES.some((s) => s.action === r.action));
  const last = (action: string) => ours.find((r) => r.action === action);
  const runAll = () => SUITES.reduce<Promise<unknown>>((p, s) => p.then(() => start({ action: s.action })), Promise.resolve());
  return (
    <>
      <p className="lede">Checks that change nothing. They run like any other run: their output opens in the console below.</p>
      {error && <div className="notice error" role="alert">{error}</div>}
      <div className="table-wrap">
        <table>
          <thead><tr><th>Suite</th><th>Last run</th><th className="row-actions">
            <button className="small-button" onClick={runAll} disabled={starting}>Run all</button>
          </th></tr></thead>
          <tbody>
            {SUITES.map((s) => {
              const r = last(s.action);
              return (
                <tr key={s.action}>
                  <td><strong>{s.name}</strong><div className="muted small">{s.text}</div></td>
                  <td>{r ? <a href={`#/runs/${r.id}`}><span className={`badge ${r.status === "succeeded" ? "ok" : r.status === "failed" ? "bad" : r.status === "running" ? "run" : "warn"}`}>{r.status}</span></a>
                         : <span className="muted small">never</span>}
                    {r && <div className="muted small">{new Date(r.started).toLocaleString()}{r.user ? ` · ${r.user}` : ""}</div>}</td>
                  <td className="row-actions"><button className="small-button" onClick={() => start({ action: s.action })} disabled={starting}>Run</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <section>
        <h2>History</h2>
        {loadError && <div className="notice error">{loadError}</div>}
        {runs && ours.length === 0 && <p className="muted">No test runs yet.</p>}
        {ours.length > 0 && <RunTable runs={ours.slice(0, 30)} />}
      </section>
    </>
  );
}
