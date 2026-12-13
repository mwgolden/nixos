// OpenBao's state in the header: deploys need it up and unsealed
// (docs/plans/HOME-CORE.md, section 5). Read every 30 seconds; an OpenBao
// behind an isolated network's router isn't checked.

import { useEffect, useState } from "react";
import { api, type OpenBaoHost } from "./api";

const CLASS: Record<string, string> = { active: "running", standby: "running", sealed: "missing" };

export function OpenBaoStatus() {
  const [hosts, setHosts] = useState<OpenBaoHost[] | null>(null);
  useEffect(() => {
    let alive = true;
    const read = () => api.openbao().then((d) => alive && setHosts(d.hosts)).catch(() => alive && setHosts(null));
    read();
    const timer = window.setInterval(read, 30000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);
  const checked = (hosts ?? []).filter((h) => h.state !== "unknown");
  if (!checked.length) return null;
  return (
    <span className="openbao-status">
      {checked.map((h) => (
        <span key={h.id} title={h.error ?? `${h.url}${h.version ? `, OpenBao ${h.version}` : ""}`}
              className={h.state === "sealed" || h.state === "unreachable" ? "bad" : undefined}>
          <span className={`dot state-${CLASS[h.state] ?? "stopped"}`} /> {h.id} {h.state}
        </span>
      ))}
    </span>
  );
}
