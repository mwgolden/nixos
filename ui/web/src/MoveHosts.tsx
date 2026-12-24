// Move hosts to a template (#/templates/move/<target>?hosts=,
// docs/plans/completed/TEMPLATES-PAGE.md, 5 and decision 2): the hosts that can move,
// with checkboxes, and those that can't, with why. Confirming sets
// template: <target> on the ticked hosts in one commit (PUT
// /api/site/host-templates), then makes and selects a release
// (ReleaseSteps.tsx), then moves them one at a time: each move-template.yaml
// run is confirmed by typing its host's name, and the next is offered only
// once the last has succeeded. One host is ticked to start with (decision 4):
// the first in the move order (ui/server/template.py, move_order).

import { useEffect, useState, type ReactNode } from "react";
import { api, type HostTemplatesPreview, type Run, type TemplateHost, type TemplatesStatus } from "./api";
import { DiffView } from "./forms";
import { ReleaseSteps } from "./ReleaseSteps";
import { useCan } from "./Role";
import { ConfirmDialog, useStartRun } from "./Runs";
import { canMove, hostState, plural } from "./templates";

type Stage = "choose" | "release" | "moving";
type Progress = { run: Run | null; status: "waiting" | "running" | "succeeded" | "failed" };

export function MoveHostsPage({ target, query }: { target: string; query: URLSearchParams }) {
  const isAdmin = useCan("admin");
  const [data, setData] = useState<TemplatesStatus | null>(null);
  const [order, setOrder] = useState<Record<string, string[]> | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [ticked, setTicked] = useState<Set<string> | null>(null);
  const [stage, setStage] = useState<Stage>("choose");
  const [preview, setPreview] = useState<HostTemplatesPreview | null>(null);
  const [saveError, setSaveError] = useState<{ message: string; details: string[] } | null>(null);
  const [saving, setSaving] = useState(false);
  const [commit, setCommit] = useState<string | null>(null);
  const [queue, setQueue] = useState<TemplateHost[]>([]);
  const [progress, setProgress] = useState<Record<string, Progress>>({});
  const [confirming, setConfirming] = useState<TemplateHost | null>(null);
  const { start, error: startError, starting } = useStartRun();

  useEffect(() => {
    if (!isAdmin) return;
    Promise.all([api.templates(), api.moveOrder().catch(() => null)])
      .then(([d, o]) => { setData(d); setOrder(o?.order ?? null); })
      .catch((e: Error) => setLoadError(e.message));
  }, [isAdmin]);

  const movable = data ? data.hosts.filter((h) => canMove(h, target, data).ok) : [];
  const rank = (id: string) => {
    for (const ids of Object.values(order ?? {})) { const i = ids.indexOf(id); if (i >= 0) return i; }
    return Number.MAX_SAFE_INTEGER;
  };
  const inOrder = (hs: TemplateHost[]) => [...hs].sort((a, b) => a.network.localeCompare(b.network) || rank(a.id) - rank(b.id));

  // The first ticking: ?hosts= when given, else the first host in the move order (decision 4).
  useEffect(() => {
    if (!data || ticked) return;
    const asked = (query.get("hosts") ?? "").split(",").filter((id) => movable.some((h) => h.id === id));
    const first = inOrder(movable)[0];
    setTicked(new Set(asked.length ? asked : first ? [first.id] : []));
  }, [data, order]);

  // Follow the running move until it finishes.
  const running = Object.entries(progress).find(([, p]) => p.status === "running");
  useEffect(() => {
    if (!running || !running[1].run) return;
    const [id, p] = running;
    const timer = setInterval(() => {
      api.run(p.run!.id).then((r) => {
        if (r.status === "running" || r.status === "cancelling") return;
        setProgress((all) => ({ ...all, [id]: { run: r, status: r.status === "succeeded" ? "succeeded" : "failed" } }));
      }).catch(() => undefined);
    }, 3000);
    return () => clearInterval(timer);
  }, [running?.[0], running?.[1].run?.id]);

  const back = <p><a href="#/templates">Back to Templates</a></p>;
  const title = <h1>Move hosts to <code>{target}</code></h1>;
  if (!isAdmin) return <>{back}{title}<p>Moving hosts needs the admin role.</p></>;
  if (loadError) return <>{back}{title}<div className="notice error" role="alert">{loadError}</div></>;
  if (!data || !ticked) return <>{back}{title}<p className="muted">Loading…</p></>;
  const card = data.templates.find((t) => t.name === target);
  if (!card) return <>{back}{title}<p>No template called <code>{target}</code> is declared in the selected release.</p></>;

  const chosen = inOrder(movable.filter((h) => ticked.has(h.id)));
  const others = data.hosts.filter((h) => !movable.includes(h));
  const groups = groupOthers(others, data, target);
  const from = [...new Set(chosen.map((h) => h.runs))].join(", ") || "what it runs";

  const save = async () => {
    setSaving(true); setSaveError(null);
    try {
      const body = { template: target, hosts: chosen.map((h) => h.id) };
      const p = await api.hostTemplatesPreview(body);
      setPreview(p);
      if (p.errors.length) { setSaveError({ message: "Not saved: the network files would have problems.", details: p.errors }); return; }
      const got = await api.hostTemplatesSave({ ...body, hashes: p.hashes });
      setCommit(got.commit);
      setQueue(chosen);
      setProgress(Object.fromEntries(chosen.map((h) => [h.id, { run: null, status: "waiting" as const }])));
      setStage(got.commit ? "release" : "moving");
    } catch (e) {
      setSaveError({ message: e instanceof Error ? e.message : String(e), details: [] });
    } finally {
      setSaving(false);
    }
  };

  if (stage !== "choose") {
    const next = queue.find((h) => progress[h.id]?.status === "waiting");
    const failed = queue.find((h) => progress[h.id]?.status === "failed");
    const busy = queue.some((h) => progress[h.id]?.status === "running");
    return (
      <div className="step-page">
        {back}
        {title}
        <div className="notice ok-notice">
          <code>template: {target}</code> is set on {queue.map((h, i) => <span key={h.id}>{i > 0 && ", "}<code>{h.id}</code></span>)}
          {commit ? <>, committed as {commit.slice(0, 12)}.</> : "."}
        </div>
        {stage === "release" ? (
          <ReleaseSteps notes={`Move ${queue.map((h) => h.id).join(", ")} to ${target}.`}
                        onSelected={() => setStage("moving")}
                        onSkip={() => { window.location.hash = "#/templates"; }} />
        ) : (
          <section className="step-section">
            <h2>Move them, one at a time</h2>
            <p className="lede">Check each host once its move has finished, before moving the next.</p>
            <ol className="move-queue">
              {queue.map((h) => {
                const p = progress[h.id];
                return (
                  <li key={h.id}>
                    <code>{h.id}</code>{" "}
                    <span className={`badge ${p.status === "succeeded" ? "ok" : p.status === "failed" ? "bad" : p.status === "running" ? "run" : "plain"}`}>
                      {p.status === "waiting" ? "not moved yet" : p.status === "running" ? "moving" : p.status === "succeeded" ? "moved" : "failed"}
                    </span>
                    {p.run && <> <a href={`#/runs/${p.run.id}`}>its run</a></>}
                  </li>
                );
              })}
            </ol>
            {startError && <div className="notice error" role="alert">{startError}</div>}
            {failed ? (
              <div className="notice error" role="alert">
                {failed.id}'s move failed, so the rest wait. Its run says what happened; a failed move goes back to the
                generation it ran. The others' deploys stop until they're moved, or their <code>template:</code> line is
                put back.
              </div>
            ) : next ? (
              <div className="actions">
                <button className="primary" onClick={() => setConfirming(next)} disabled={busy || starting}
                        title={busy ? "Wait for the move that's running to finish" : undefined}>
                  {queue.indexOf(next) === 0 ? `Move ${next.id}…` : `Move next: ${next.id}…`}
                </button>
                {busy && <span className="muted small">Waiting for the move that's running.</span>}
              </div>
            ) : !busy ? (
              <div className="notice ok-notice">Every host here has moved to {target}.</div>
            ) : null}
            {next && !failed && queue.some((h) => progress[h.id]?.status === "waiting" && h !== next) && (
              <p className="muted small">Until each host here has moved, its deploys stop: its file asks for {target}, and its VM
                runs another.</p>
            )}
          </section>
        )}
        {confirming && (
          <ConfirmDialog
            title={`Move ${confirming.id} to ${target}?`}
            name={confirming.name}
            action={`Move ${confirming.name}`}
            onClose={() => setConfirming(null)}
            onConfirm={async (typed, code) => {
              const h = confirming;
              setConfirming(null);
              const run = await start({ action: "template-move", network: h.network, host: h.name, confirm: typed, code });
              if (run) setProgress((all) => ({ ...all, [h.id]: { run, status: "running" } }));
            }}
          >
            <p>
              This moves {confirming.id} from {confirming.runs} to {target} in place, with the selected release's files: it
              builds the new system, snapshots the VM's disks, switches, reboots and checks it. If a step after the switch
              fails, it goes back to the generation it ran and checks it again. The snapshot is kept either way.
            </p>
          </ConfirmDialog>
        )}
      </div>
    );
  }

  return (
    <div className="step-page">
      {back}
      {title}
      {movable.length === 0 ? (
        <p className="lede">No host can move to {target} yet. Each group below says what it needs first.</p>
      ) : (
        <>
          <p className="lede">Try one host first, then move the rest once it has proved itself.</p>
          <div className="section-head step-section">
            <h2>{plural(movable.length, "host")} can move</h2>
            <div className="section-tools">
              <button onClick={() => setTicked(new Set(movable.map((h) => h.id)))}>Select all {movable.length}</button>
            </div>
          </div>
          <div className="group-card">
            <ul className="move-choices">
              {inOrder(movable).map((h) => (
                <li key={h.id}>
                  <label>
                    <input type="checkbox" checked={ticked.has(h.id)}
                           onChange={() => setTicked((t) => { const n = new Set(t!); if (n.has(h.id)) n.delete(h.id); else n.add(h.id); return n; })} />
                    <code>{h.id}</code> <span className="muted">{h.vm_id}</span>
                  </label>
                </li>
              ))}
            </ul>
          </div>
          <h2 className="step-section">For each host</h2>
          <ol className="move-steps">
            <li>Its <code>template:</code> line is set to <code>{target}</code>, in one commit with the others ticked, and a
              release with it is made and selected. Until the host has moved, its deploys stop.</li>
            <li>Its move checks that the VM exists and is adopted, and stops with nothing changed if not.</li>
            <li>It takes a snapshot of the VM's disks, and keeps it so you can roll back.</li>
            <li>It upgrades the VM in place, from {from} to <code>{target}</code>. If a step after the switch fails, it goes back
              to the generation it ran.</li>
          </ol>
          <p className="muted small">The hosts move one at a time, in the order above, each confirmed by typing its name.</p>
          {preview && Object.keys(preview.diffs).length > 0 && (
            <details className="group-list"><summary>Show the changes</summary>
              {Object.entries(preview.diffs).map(([f, d]) => <DiffView key={f} diff={d} />)}</details>
          )}
          {saveError && (
            <div className="notice error" role="alert">{saveError.message}
              {saveError.details.length > 0 && <ul>{saveError.details.map((m, i) => <li key={i}>{m}</li>)}</ul>}</div>
          )}
          <div className="actions step-actions">
            <button className="primary" onClick={save} disabled={chosen.length === 0 || saving}
                    title={chosen.length === 0 ? "Tick at least one host" : undefined}>
              {saving ? "Saving…" : `Move ${plural(chosen.length, "host")}`}
            </button>
            <a className="button-link" href="#/templates">Cancel</a>
            <span className="muted small">Then a release, then <code>move-template.yaml</code> for each</span>
          </div>
        </>
      )}

      {groups.length > 0 && (
        <>
          <h2 className="step-section">{movable.length ? "Not part of this move" : "The hosts on other templates"}</h2>
          {groups.map((g) => (
            <section key={g.title} className="group-card">
              <div className="group-row">
                <div>
                  <h3 className="flush">{g.title}</h3>
                  <p className="flush muted">{g.text}</p>
                </div>
                {g.action ?? (g.done && <span className="ok-text">Nothing to do</span>)}
              </div>
            </section>
          ))}
        </>
      )}
    </div>
  );
}

/** The hosts that can't move, grouped by why, with each group's next step (DESIGN.md, pages 6 and 7). */
function groupOthers(hosts: TemplateHost[], data: TemplatesStatus, target: string) {
  const out: { title: string; text: ReactNode; done?: boolean; action?: ReactNode }[] = [];
  const by = (s: string) => hosts.filter((h) => hostState(h) === s);
  const unadopted = by("not-adopted");
  if (unadopted.length) {
    const nets = [...new Set(unadopted.map((h) => h.network))];
    out.push({
      title: `${plural(unadopted.length, "host")} ${unadopted.length === 1 ? "isn't" : "aren't"} adopted yet`,
      text: <>A host can't move until it's adopted: deploy it on the release it runs now. On {nets.join(", ")}.</>,
      action: <a className="button-link" href="#/templates/hosts?filter=not-adopted">Adopt hosts…</a>,
    });
  }
  const undeployed = by("not-deployed");
  if (undeployed.length) {
    const takers = undeployed.filter((h) => h.source === "default");
    out.push({
      title: `${plural(undeployed.length, "host")} ${undeployed.length === 1 ? "has" : "have"} no VM yet`,
      text: <>A move only upgrades an existing VM.{takers.length > 0 && <> {takers.length === undeployed.length ? "These take" : `${takers.length} take`} the
        default, so their first deploy clones {data.default}.</>}</>,
      done: true,
    });
  }
  const there = hosts.filter((h) => hostState(h) === "adopted" && h.runs === target);
  if (there.length) {
    out.push({ title: `${plural(there.length, "host")} ${there.length === 1 ? "is" : "are"} already on it`,
               text: there.map((h) => h.id).join(", "), done: true });
  }
  const refused = hosts.filter((h) => hostState(h) === "adopted" && h.runs !== target);
  for (const h of refused) {
    const why = canMove(h, target, data);
    if (!why.ok) out.push({ title: h.id, text: why.reason });
  }
  const unknown = by("unknown");
  if (unknown.length) {
    out.push({ title: `${plural(unknown.length, "host")} whose state isn't known`, text: "Proxmox can't be read, so whether they're deployed isn't known." });
  }
  return out;
}
