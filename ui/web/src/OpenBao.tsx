// OpenBao's state in the header: deploys need it up and unsealed
// (docs/plans/HOME-CORE.md, section 5). Read every 30 seconds; an OpenBao
// behind an isolated network's router isn't checked.

import { useEffect, useState } from "react";
import { api, type OpenBaoHost } from "./api";
import { useAsksCode, useCan } from "./Role";

const CLASS: Record<string, string> = { active: "running", standby: "running", sealed: "missing" };

function UnsealButton({ id, onDone }: { id: string; onDone: () => void }) {
  const [asking, setAsking] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const asksCode = useAsksCode();
  if (!asking) return <button className="small-button" onClick={() => setAsking(true)}>Unseal…</button>;
  const go = () => {
    setBusy(true);
    setError(null);
    api.unseal(id, code.trim())
      .then(() => { setAsking(false); setCode(""); onDone(); })
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <span className="unseal">
      {asksCode && <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="your code" inputMode="numeric"
             maxLength={8} aria-label="A fresh code from your authenticator app" autoFocus />}
      <button className="small-button" onClick={go} disabled={busy || (asksCode && code.trim().length < 6)} autoFocus={!asksCode}>
        {busy ? "Unsealing…" : "Unseal"}
      </button>
      <button className="small-button" onClick={() => setAsking(false)}>Cancel</button>
      {error && <span className="bad small">{error}</span>}
    </span>
  );
}

export function OpenBaoStatus() {
  const [hosts, setHosts] = useState<OpenBaoHost[] | null>(null);
  const canUnseal = useCan("admin");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    const read = () => api.openbao(tick > 0).then((d) => alive && setHosts(d.hosts)).catch(() => alive && setHosts(null));
    read();
    const timer = window.setInterval(read, 30000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [tick]);
  const checked = (hosts ?? []).filter((h) => h.state !== "unknown");
  if (!checked.length) return null;
  return (
    <span className="openbao-status">
      {checked.map((h) => (
        <span key={h.id} title={h.error ?? `${h.url}${h.version ? `, OpenBao ${h.version}` : ""}`}
              className={h.state === "sealed" || h.state === "unreachable" ? "bad" : undefined}>
          <span className={`dot state-${CLASS[h.state] ?? "stopped"}`} /> {h.id} {h.state}
          {h.state === "sealed" && canUnseal && <> <UnsealButton id={h.id} onDone={() => setTick((t) => t + 1)} /></>}
        </span>
      ))}
    </span>
  );
}
