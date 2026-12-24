// The Templates page's Overview (docs/plans/completed/TEMPLATES-PAGE.md, 5): what needs
// attention first, with its steps in order (attention() in templates.ts),
// then a quieter card for each newer pin the daily check drafted, then one
// row per template with one next step. Each template's details and other
// actions are in its panel below the table (Template.tsx, TemplatePanel).

import type { ReactNode } from "react";
import type { TemplateCard, TemplatesStatus } from "./api";
import {
  attention, daysText, nearEnd, newerTemplate, plural, supportDays, templateNextStep, type Attention, type AttentionStep, type TemplateStep,
} from "./templates";

export interface OverviewActions {
  isAdmin: boolean;
  starting: boolean;
  onNewTemplate: () => void;
  onReviewDraft: (t: TemplateCard) => void;
  onDismissDraft: (t: TemplateCard) => void;
  /** Runs or opens a step that isn't a link; blocked says why it can't, or null. */
  onStep: (t: TemplateCard, step: Exclude<TemplateStep, null>) => void;
  blocked: (t: TemplateCard, step: Exclude<TemplateStep, null>) => string | null;
}

const enc = encodeURIComponent;

export function AttentionSection({ data, actions }: { data: TemplatesStatus; actions: OverviewActions }) {
  const items = attention(data);
  const drafts = data.templates.filter((t) => t.pin_draft);
  if (items.length === 0 && drafts.length === 0) return null;
  return (
    <section>
      <h2>Needs attention</h2>
      {items.map((a) => <AttentionCard key={a.template.name} a={a} data={data} actions={actions} />)}
      {drafts.map((t) => <PinDraftCard key={t.name} t={t} actions={actions} />)}
    </section>
  );
}

function AttentionCard({ a, data, actions }: { a: Attention; data: TemplatesStatus; actions: OverviewActions }) {
  const t = a.template;
  const name = <code>{t.name}</code>;
  const when = a.days < 0 ? daysText(a.days) : `in ${daysText(a.days)}`;
  const eol = t.freshness?.eol;
  const split = a.split;
  const on = data.hosts.filter((h) => h.runs === t.name || h.template === t.name);
  return (
    <div className="attention" role="status">
      <div className="attention-head">
        <h3>{a.isDefault ? "Your default template" : <>{name}</>} {a.days < 0 ? `lost support ${daysText(-a.days)} ago` : `loses support in ${daysText(a.days)}`}</h3>
        <p className="flush">
          {name} is expected to end {eol ?? when}
          {split ? (
            <>, and <a href="#/templates/hosts?filter=default">{plural(split.total, "host")}</a> take{split.total === 1 ? "s" : ""} the
              default{split.unknown.length === 0
                ? <>: {split.deployed.length} would need a move, {split.undeployed.length} would clone the new default when first deployed.</>
                : <>. Which of them are deployed isn't known without Proxmox.</>}</>
          ) : <>, and {plural(on.length, "host")} run{on.length === 1 ? "s" : ""} it or ask for it.</>}
        </p>
      </div>
      <ol className="attention-steps">
        {a.steps.map((s, i) => <StepRow key={s.kind} n={i + 1} step={s} a={a} actions={actions} known={data.proxmox.available} />)}
      </ol>
    </div>
  );
}

function StepRow({ n, step, a, actions, known }: {
  n: number; step: AttentionStep; a: Attention; actions: OverviewActions; known: boolean;
}) {
  const split = a.split;
  let title: ReactNode, text: ReactNode, right: ReactNode = null;
  switch (step.kind) {
    case "make-default":
      title = <>Make <code>{step.target}</code> the default</>;
      text = split && split.unknown.length === 0
        ? <>New hosts and the {split.undeployed.length} undeployed ones will clone it. The {split.deployed.length} deployed hosts get a
          pin, so they keep deploying.</>
        : <>New hosts and undeployed ones will clone it. Deployed hosts get a pin, so they keep deploying.</>;
      right = actions.isAdmin && <a className="button-link primary" href={`#/templates/default/${enc(step.target)}`}>Make default…</a>;
      break;
    case "adopt": {
      const nets = [...new Set(step.hosts.map((h) => h.network))];
      title = <>Adopt the {step.hosts.length} {nets.length === 1 ? <code>{nets[0]}</code> : null} host{step.hosts.length === 1 ? "" : "s"}</>;
      text = "Deploy each one on the release it runs now. A host can't move until it's adopted.";
      right = <a className="button-link" href="#/templates/hosts?filter=not-adopted">Adopt hosts…</a>;
      break;
    }
    case "move":
      title = <>Move them to <code>{step.target}</code></>;
      text = "Upgrades each VM in place, after a snapshot.";
      right = step.waitingFor !== null ? <span className="muted">Waiting for step {step.waitingFor}</span>
        : !known ? <span className="muted">Not known without Proxmox</span>
        : step.movable.length === 0 ? <span className="muted">No host can move yet</span>
        : actions.isAdmin && <a className="button-link" href={`#/templates/move/${enc(step.target)}`}>Move hosts…</a>;
      break;
    case "new-template":
      title = "Declare and build a newer template";
      text = "No declared template is on a later release.";
      right = actions.isAdmin && <button onClick={actions.onNewTemplate}>New template…</button>;
      break;
  }
  return (
    <li className="attention-step">
      <span className="step-number" aria-hidden>{n}</span>
      <div className="step-text"><strong>{title}</strong><div className="muted">{text}</div></div>
      <div className="step-action">{right}</div>
    </li>
  );
}

function PinDraftCard({ t, actions }: { t: TemplateCard; actions: OverviewActions }) {
  const d = t.pin_draft!;
  return (
    <div className="quiet-card">
      <div>
        <strong>A newer pin is ready for <code>{t.name}</code></strong>
        <div className="muted">
          <code title={d.to.rev}>{d.to.rev.slice(0, 12)}</code>, {d.to.date}.
          {d.ahead_by != null && <> {d.compare_url
            ? <a href={d.compare_url} target="_blank" rel="noreferrer">{d.ahead_by.toLocaleString()} commits</a>
            : `${d.ahead_by.toLocaleString()} commits`} after the current pin.</>}
        </div>
      </div>
      {actions.isAdmin ? (
        <div className="actions flush">
          <button onClick={() => actions.onDismissDraft(t)} disabled={actions.starting}
                  title="Removes the draft. The next daily check drafts it again while the pin is behind.">Dismiss</button>
          <button onClick={() => actions.onReviewDraft(t)} disabled={actions.starting}>Review pin…</button>
        </div>
      ) : <span className="muted small">Saving it needs the admin role.</span>}
    </div>
  );
}

const STEP_LABEL: Record<Exclude<TemplateStep, null>, string> = {
  build: "Build template", "build-again": "Build again", check: "Check template", "check-adopt": "Check and adopt",
  "make-default": "Make default…", adopt: "Adopt hosts…", move: "Move hosts…", "review-pin": "Review pin…",
  "update-hosts": "Update hosts…",
};

export function TemplatesTable({ data, actions }: { data: TemplatesStatus; actions: OverviewActions }) {
  return (
    <section>
      <h2>Templates</h2>
      <div className="table-wrap">
        <table className="templates-table">
          <thead><tr><th>Template</th><th>Support left</th><th>Pin</th><th>Hosts</th><th>Next step</th></tr></thead>
          <tbody>
            {data.templates.map((t) => <TemplateRow key={t.name} t={t} data={data} actions={actions} />)}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function TemplateRow({ t, data, actions }: { t: TemplateCard; data: TemplatesStatus; actions: OverviewActions }) {
  const f = t.freshness;
  const days = supportDays(t);
  const step = templateNextStep(t, data);
  const checked = t.state?.record?.checked;
  const takers = t.default ? data.default_hosts : null;
  const newer = newerTemplate(data, t.name);
  const link = step === "make-default" ? `#/templates/default/${enc(t.name)}`
    : step === "adopt" ? "#/templates/hosts?filter=not-adopted"
    : step === "move" && newer ? `#/templates/move/${enc(newer.name)}` : null;
  const why = step && !link ? actions.blocked(t, step) : null;
  return (
    <tr>
      <td>
        <code className="template-name">{t.name}</code>{t.default && <> <span className="badge run">default</span></>}
        <div className="small">
          {t.state === null ? <span className="muted">State unknown without Proxmox</span>
            : t.state.state === "checked" ? <span className="ok-text">Checked{checked ? ` ${relative(checked)}` : ""}</span>
            : <span className="warn-text">{STATE_WORDS[t.state.state] ?? t.state.state}</span>}
        </div>
      </td>
      <td>
        {days === null ? <span className="muted">unknown</span>
          : <strong className={nearEnd(t) ? "warn-text" : undefined}>{daysText(days)}</strong>}
        {f?.eol && <div className="muted small">to {f.eol}</div>}
      </td>
      <td>
        {f?.pin_age_days != null ? <>{plural(f.pin_age_days, "day")} old</> : <span className="muted">—</span>}
        <div className="muted small">
          {!f || f.ahead_by === null ? (f?.error ?? "not compared yet")
            : f.ahead_by === 0 ? "at the branch head"
            : f.compare_url ? <a href={f.compare_url} target="_blank" rel="noreferrer">{f.ahead_by.toLocaleString()} commits behind</a>
            : `${f.ahead_by.toLocaleString()} commits behind`}
        </div>
      </td>
      <td>
        {t.state === null ? <span className="muted">Unknown without Proxmox</span>
          : t.hosts_on.length ? <>{t.hosts_on.length} running it</> : <span>None confirmed</span>}
        {takers && takers.total > 0 && <div className="muted small">{takers.total} take it as the default</div>}
      </td>
      <td>
        {!step ? <span className="muted">Nothing to do</span>
          : link ? (step === "make-default" || step === "move") && !actions.isAdmin ? <span className="muted">{STEP_LABEL[step].replace("…", "")}</span>
            : <a className="button-link" href={link}>{STEP_LABEL[step]}</a>
          : !actions.isAdmin ? <span className="muted">{STEP_LABEL[step].replace("…", "")}</span>
          : <>
              <button onClick={() => actions.onStep(t, step)} disabled={!!why || actions.starting} title={why ?? undefined}>
                {STEP_LABEL[step]}
              </button>
              {why && <div className="muted small locked-reason">{why}</div>}
            </>}
      </td>
    </tr>
  );
}

const STATE_WORDS: Record<string, string> = {
  declared: "Not built", failed: "Build stopped", foreign: "Not ours", unrecorded: "Not adopted", built: "Not checked",
  stale: "Older pin",
};

function relative(stamp: string): string {
  const d = new Date(stamp);
  if (Number.isNaN(d.getTime())) return "";
  const days = Math.floor((Date.now() - d.getTime()) / 86_400_000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}
