// Making and deleting networks, from the Networks page and a network's page.
//
// New network: a name and type, with the rest suggested by the server (a
// free bridge, subnet, the router's VM ID and WAN address), checked as you
// type by a dry run of POST /api/new-network; the server writes the file
// and commits it.
//
// Delete network: admins, with Allow destroy on, the typed name and a fresh
// code. It destroys the network's VMs first (the destroy-network run, in the
// console) and deletes the file once that succeeds; with no VMs it deletes
// the file at once (POST /api/networks/{name}/delete).

import { useContext, useEffect, useRef, useState } from "react";
import { useAsksCode } from "./Role";
import { api, ApiError, type Diagram } from "./api";
import { DestroyArmed } from "./Destroy";
import { useRunConsole } from "./RunConsole";

type Fields = {
  name: string; type: "isolated" | "home"; bridge: string; cidr: string; gateway: string; nameserver: string;
  upstream: string; dhcp_start: string; dhcp_end: string; router_vm_id: string; wan_ip: string;
  dmz_bridge: string; dmz_cidr: string; dmz_gateway: string; // With a DMZ (docs/plans/NETWORK-FEATURES-UI.md, N5.2)
};

export function NewNetworkDialog({ onClose, onMade }: { onClose: () => void; onMade: (name: string) => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [f, setF] = useState<Fields>({ name: "", type: "isolated", bridge: "", cidr: "", gateway: "", nameserver: "", upstream: "",
                                       dhcp_start: "", dhcp_end: "", router_vm_id: "", wan_ip: "",
                                       dmz_bridge: "", dmz_cidr: "", dmz_gateway: "" });
  const [withDmz, setWithDmz] = useState(false);
  const [homes, setHomes] = useState<string[]>([]);
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[]; other_errors: string[]; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  useEffect(() => { ref.current?.showModal(); }, []);

  // Suggestions for the type (and upstream) picked; what the user typed stays.
  const suggest = (type: Fields["type"], upstream?: string) =>
    api.suggestNetwork(type, upstream).then((s) => {
      setHomes(s.homes);
      setF((cur) => ({
        ...cur, type, bridge: s.bridge, router_vm_id: String(s.router_vm_id ?? ""),
        cidr: s.cidr ?? (type === "home" ? "" : cur.cidr), gateway: s.gateway ?? (type === "home" ? "" : cur.gateway),
        nameserver: s.nameserver ?? (type === "home" ? "" : cur.nameserver), upstream: s.upstream ?? "",
        dhcp_start: s.dhcp_start ?? "", dhcp_end: s.dhcp_end ?? "", wan_ip: s.wan_ip ?? "",
        dmz_bridge: s.dmz_bridge ?? "", dmz_cidr: s.dmz_cidr ?? "", dmz_gateway: s.dmz_gateway ?? "",
      }));
    }).catch((e: Error) => setError(e.message));
  // Once, on opening.
  useEffect(() => { suggest("isolated"); }, []);

  const body = () => ({ ...f, router_vm_id: f.router_vm_id ? Number(f.router_vm_id) : null,
                        ...(withDmz && f.type === "isolated" ? {} : { dmz_bridge: "", dmz_cidr: "", dmz_gateway: "" }) });
  // The checks, a moment after each change of the fields.
  useEffect(() => {
    if (!/^[a-z][a-z0-9-]*$/.test(f.name)) { setCheck(null); return; }
    const t = window.setTimeout(() => {
      api.newNetwork({ ...body(), dry_run: true }).then(setCheck).catch((e: Error) => setError(e.message));
    }, 350);
    return () => window.clearTimeout(t);
  }, [f, withDmz]);

  const make = () => {
    setMaking(true);
    setError(null);
    api.newNetwork(body())
      .then((r) => { ref.current?.close(); onMade(r.name); })
      .catch((e: Error) => setError(e instanceof ApiError && e.details.length ? `${e.message} ${e.details.join(" ")}` : e.message))
      .finally(() => setMaking(false));
  };
  const set = (k: keyof Fields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const field = (k: keyof Fields, label: string, hint?: string) => (
    <label>{label}<input value={f[k]} onChange={set(k)} spellCheck={false} />{hint && <small className="muted">{hint}</small>}</label>
  );
  const problems = check ? [...check.errors, ...check.other_errors] : [];

  return (
    <dialog ref={ref} className="confirm new-network" onClose={onClose} onCancel={onClose}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (check?.valid) make(); }}>
        <h2>New network</h2>
        <p className="muted small">Makes the network's file{f.type === "isolated" ? ", with its router," : ""} and commits it. Nothing is deployed:
          deploy it from its page once it has hosts.</p>
        <label>Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value.toLowerCase() })} autoFocus spellCheck={false}
                          placeholder="lowercase letters, digits and -" /></label>
        <label>Type
          <select value={f.type} onChange={(e) => suggest(e.target.value as Fields["type"])}>
            <option value="isolated">isolated: its own bridge, behind its own router</option>
            <option value="home">home: VMs on an existing LAN</option>
          </select>
        </label>
        <div className="two-col">
          {field("bridge", "Proxmox bridge", f.type === "home" ? "It must already exist." : "Made by the router's deploy.")}
          {field("cidr", "Subnet")}
          {field("gateway", "Gateway", f.type === "isolated" ? "The router's LAN address." : undefined)}
          {field("nameserver", "DNS server")}
          {f.type === "isolated" && <>
            {field("dhcp_start", "DHCP from")}
            {field("dhcp_end", "DHCP to")}
            <label>Upstream
              <select value={f.upstream} onChange={(e) => suggest("isolated", e.target.value)}>
                {homes.map((h) => <option key={h}>{h}</option>)}
              </select>
            </label>
            {field("wan_ip", "Router's WAN address", "On the upstream network.")}
            {field("router_vm_id", "Router's VM ID")}
          </>}
        </div>
        {f.type === "isolated" && <>
          <label className="check"><input type="checkbox" checked={withDmz} onChange={(e) => setWithDmz(e.target.checked)} /> With a DMZ:
            a second bridge behind the router, for hosts reached from outside</label>
          {withDmz && (
            <div className="two-col">
              {field("dmz_bridge", "DMZ bridge", "Made by the router's deploy.")}
              {field("dmz_cidr", "DMZ subnet")}
              {field("dmz_gateway", "DMZ gateway", "The router's DMZ address.")}
            </div>
          )}
        </>}
        {error && <div className="notice error" role="alert">{error}</div>}
        {problems.length > 0 && <ul className="inline-messages error">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul>}
        {check && check.warnings.length > 0 && <ul className="inline-messages warn">{check.warnings.map((m, i) => <li key={i}>{m}</li>)}</ul>}
        {check?.valid && <details><summary>The file</summary><pre className="yaml">{check.text}</pre></details>}
        <div className="dialog-buttons">
          <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
          <button type="submit" className="primary" disabled={!check?.valid || making}>{making ? "Making…" : "Make network"}</button>
        </div>
      </form>
    </dialog>
  );
}

export function DeleteNetworkDialog({ name, onClose, onDeleted, onStarted }: {
  name: string;
  onClose: () => void;
  onDeleted: (message: string) => void; // the file is gone (there were no VMs)
  onStarted: () => void; // the destroy is running; the file goes when it succeeds
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [diagram, setDiagram] = useState<Diagram | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [code, setCode] = useState("");
  const [removeBridge, setRemoveBridge] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { setArmed } = useContext(DestroyArmed);
  const runConsole = useRunConsole();
  useEffect(() => { ref.current?.showModal(); }, []);
  useEffect(() => { api.diagram(name, true).then(setDiagram).catch((e: Error) => setReadError(e.message)); }, [name]);
  const deployed = diagram?.hosts.filter((h) => h.deployed) ?? [];
  const known = !!diagram?.deployed_known;
  const asksCode = useAsksCode();
  const ready = typed === name && (!asksCode || code.trim().length >= 6) && !busy;

  const go = () => {
    setBusy(true);
    setError(null);
    api.deleteNetwork(name, typed, code.trim(), removeBridge)
      .then((r) => {
        setArmed(false);
        ref.current?.close();
        if (r.run) { runConsole?.open(r.run.id); onStarted(); } else onDeleted(r.message ?? `Deleted ${name}.`);
      })
      .catch((e: Error) => setError(e instanceof ApiError && e.details.length ? `${e.message} ${e.details.join(" ")}` : e.message))
      .finally(() => setBusy(false));
  };

  return (
    <dialog ref={ref} className="confirm" onClose={onClose} onCancel={onClose}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (ready) go(); }}>
        <h2>Delete network {name}?</h2>
        {!diagram && !readError && <p className="muted">Reading Proxmox…</p>}
        {readError && <div className="notice warn">{readError}</div>}
        {diagram && !known && <div className="notice error">Proxmox can't be read, so it isn't known whether {name}'s VMs exist. The server refuses until it can.</div>}
        {diagram && known && (deployed.length > 0 ? (
          <div className="notice error">
            <strong>This destroys {deployed.length} VM{deployed.length === 1 ? "" : "s"}</strong>, with all their disks and data:{" "}
            {deployed.map((h) => <code key={h.id}>{h.name} </code>)}. Then, once that has succeeded, it deletes{" "}
            <code>{name}.yaml</code> and commits that. If the destroy fails, the file stays.
          </div>
        ) : (
          <div className="notice warn">None of its VMs exist, so this only deletes <code>{name}.yaml</code> (and its diagram layout) and commits that.</div>
        ))}
        {diagram?.model.type === "transit" && diagram.model.nodes.some((n) => n.kind === "attachment") && (
          <div className="notice warn">
            {name} is the transit gateway for{" "}
            {diagram.model.nodes.filter((n) => n.kind === "attachment").map((n) => n.network).join(", ")}, so its destroy
            stops before deleting anything. Remove them from its <code>attachments:</code> and redeploy their routers first.
          </div>
        )}
        {diagram?.model.nodes.some((n) => n.kind === "transit") && (
          <div className="notice warn">
            {name} is attached to transit gateway{" "}
            {diagram.model.nodes.find((n) => n.kind === "transit")?.network}. Remove it from that network's{" "}
            <code>attachments:</code> and route tables afterwards, and redeploy its gateway.
          </div>
        )}
        <p className="muted small">The files in <code>secrets/{name}/</code> stay. The release deploys use still has the network until you make a new one.</p>
        {deployed.length > 0 && (
          <label className="check"><input type="checkbox" checked={removeBridge} onChange={(e) => setRemoveBridge(e.target.checked)} />
            Also remove the network's bridges from Proxmox</label>
        )}
        <label>Type <code>{name}</code> to confirm
          <input autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} spellCheck={false} autoComplete="off" />
        </label>
        {asksCode && <label>A fresh code from your authenticator app
          <input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" maxLength={8} autoComplete="one-time-code" />
        </label>}
        {error && <div className="notice error" role="alert">{error}</div>}
        <div className="dialog-buttons">
          <button type="button" onClick={() => ref.current?.close()}>Keep it</button>
          <button type="submit" className="danger" disabled={!ready || (!!diagram && !known)}>
            {busy ? "Deleting…" : deployed.length ? "Destroy VMs and delete" : "Delete network"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
