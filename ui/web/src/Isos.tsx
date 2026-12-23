// Installer ISOs on the Templates page (ui/server/template.py, isos): each
// with its state, and the ISO runs (ui/server/runs.py): upload, delete and
// build a template from one (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11, "Building
// the ISO"). Operators build, upload, delete and clean up (decision 16);
// building a template from an ISO is an admin's.

import { Fragment, useContext } from "react";
import type { IsoInfo, RunRequest, TemplateCard, TemplatesStatus } from "./api";
import { DESTROY_OFF_TITLE, DestroyArmed } from "./Destroy";
import { useCan } from "./Role";

const ISO_STATES: Record<IsoInfo["state"], [string, string, string]> = {
  current: ["current", "ok", "Built from its template's pin."],
  stale: ["stale", "warn", "Its template's pin has moved since it was built, or the template is no longer declared."],
  unknown: ["unknown", "plain", "No record of the pin it was built from (build/<iso>.json)."],
};

function builtWhen(stamp: string | null) {
  if (!stamp) return null;
  const d = new Date(stamp);
  return Number.isNaN(d.getTime()) ? stamp : d.toLocaleString();
}

/** The ISOs, as a list, with what the role may do to each. card: the
 * template they're for, which offers building it from a current one. */
export function IsoList({ isos, card, data, start, starting, onBuildFrom }: {
  isos: IsoInfo[];
  card?: TemplateCard;
  data: TemplatesStatus;
  start: (r: RunRequest) => void;
  starting: boolean;
  onBuildFrom?: (iso: IsoInfo) => void;
}) {
  const canOperate = useCan("operator");
  const isAdmin = useCan("admin");
  const { armed } = useContext(DestroyArmed);
  const isoBusy = data.iso_busy ?? undefined;
  const state = card?.state?.state;
  const exists = state !== undefined && state !== "declared" && state !== "failed" && state !== "foreign";
  const buildBlocked = data.busy ?? (!data.proxmox.available ? "Proxmox can't be read." : undefined)
    ?? (!data.prerequisites.ok ? "Fix the missing prerequisites on the Build environment tab first." : undefined);

  const remove = (iso: IsoInfo) => {
    const where = [iso.local && "build/", iso.uploaded && "Proxmox's ISO storage"].filter(Boolean).join(" and ");
    if (!window.confirm(`Delete ${iso.name} from ${where || "build/"}? Building it again gives it back.`)) return;
    start({ action: "iso-delete", iso: iso.name });
  };

  return (
    <ul className="iso-list">
      {isos.map((iso) => {
        const [label, tone, why] = ISO_STATES[iso.state];
        const usable = !!card && iso.local && iso.state === "current" && iso.template === card.name;
        return (
          <li key={iso.name}>
            <div className="iso-name">
              <code>{iso.name}</code>{" "}
              <span className={`badge ${tone}`} title={why}>{label}</span>{" "}
              {iso.uploaded === true && <span className="badge run">on Proxmox</span>}
            </div>
            <div className="muted small">
              {[iso.local ? (iso.size_mb !== null ? `${iso.size_mb.toLocaleString()} MB` : "in build/") : "only on Proxmox",
                builtWhen(iso.built) && `built ${builtWhen(iso.built)}`,
                iso.rev && `pin ${iso.rev.slice(0, 7)}`,
                iso.uploaded === false && "not uploaded",
                iso.built_from.length > 0 && `${iso.built_from.join(", ")} was built from it`,
                iso.kept && !iso.built_from.length && "kept by Clean up"].filter(Boolean).join(" · ")}
            </div>
            {canOperate && (
              <div className="iso-actions">
                {iso.local && iso.uploaded === false && (
                  <button className="small-button" disabled={starting} onClick={() => start({ action: "iso-upload", iso: iso.name })}>
                    Upload
                  </button>
                )}
                {isAdmin && usable && onBuildFrom && (exists ? (
                  <button className="small-button danger" disabled={starting || !!buildBlocked || !armed}
                          title={!armed ? DESTROY_OFF_TITLE : buildBlocked} onClick={() => onBuildFrom(iso)}>
                    Rebuild template from this ISO…
                  </button>
                ) : state && state !== "foreign" ? (
                  <button className="small-button" disabled={starting || !!buildBlocked} title={buildBlocked}
                          onClick={() => start({ action: "template-build", template: card!.name, iso: iso.name })}>
                    Build template from this ISO
                  </button>
                ) : null)}
                <button className="small-button" onClick={() => remove(iso)}
                        disabled={starting || !!isoBusy || iso.built_from.length > 0}
                        title={iso.built_from.length > 0 ? `Kept: ${iso.built_from.join(", ")} was built from it.` : isoBusy}>
                  Delete
                </button>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Build ISO on a card: the template's current pin, into build/. */
export function BuildIsoButton({ t, data, start, starting }: {
  t: TemplateCard;
  data: TemplatesStatus;
  start: (r: RunRequest) => void;
  starting: boolean;
}) {
  const canOperate = useCan("operator");
  if (!canOperate) return null;
  const low = data.space.filter((s) => !s.ok);
  const blocked = data.iso_busy
    ?? (low.length ? `Too little free space (${low.map((s) => `${s.what} ${s.free_gb} GB, needs ${s.min_gb}`).join("; ")}). Clean up first.` : null)
    ?? (!data.prerequisites.ok ? "Fix the missing prerequisites on the Build environment tab first." : null);
  const has = t.isos.some((i) => i.local && i.state === "current");
  return (
    <button disabled={starting || !!blocked} title={blocked ?? undefined}
            onClick={() => start({ action: "iso-build", template: t.name })}>
      {has ? "Build ISO again" : "Build ISO"}
    </button>
  );
}

/** The page's ISO section: free space, Clean up, and the ISOs on no card. */
export function IsoSection({ data, start, starting }: {
  data: TemplatesStatus;
  start: (r: RunRequest) => void;
  starting: boolean;
}) {
  const canOperate = useCan("operator");
  const declared = new Set(data.templates.map((t) => t.name));
  const others = data.isos.filter((i) => !declared.has(i.template));
  const clean = () => {
    if (!window.confirm("Clean up? For each template it keeps the newest ISO for its pin and the one its VM was built "
                        + "from, and removes every other installer ISO from build/ and from Proxmox. Then it removes "
                        + "Nix store paths older than 14 days.")) return;
    start({ action: "iso-clean" });
  };
  return (
    <section>
      <div className="section-head">
        <h2>Installer ISOs</h2>
        {canOperate && (
          <div className="section-tools">
            <button onClick={clean} disabled={starting || !!data.iso_busy} title={data.iso_busy ?? undefined}>Clean up</button>
          </div>
        )}
      </div>
      <p className="muted small">
        Each template's ISOs are on its card. An ISO is current when it was built from its template's pin, and a
        template build uses only a current one. Every successful ISO build cleans up afterwards: it keeps, for each
        template, the newest current ISO and the one its VM was built from.
      </p>
      {data.iso_busy && <div className="notice warn">{data.iso_busy}</div>}
      {data.iso_error && <div className="notice warn">{data.iso_error}</div>}
      {data.space.length > 0 && (
        <dl className="facts iso-space">
          {data.space.map((s) => (
            <Fragment key={s.what}>
              <dt>Free in {s.what}</dt>
              <dd>
                {s.free_gb.toLocaleString()} GB{" "}
                {s.ok ? <span className="muted small">(a build needs {s.min_gb})</span>
                  : <span className="badge warn">below {s.min_gb} GB: Clean up</span>}
                <span className="muted small"> · <code>{s.path}</code></span>
              </dd>
            </Fragment>
          ))}
        </dl>
      )}
      <h3>Not for a declared template</h3>
      {others.length === 0 ? <p className="muted small">None: every ISO belongs to a template above.</p>
        : <IsoList isos={others} data={data} start={start} starting={starting} />}
    </section>
  );
}
