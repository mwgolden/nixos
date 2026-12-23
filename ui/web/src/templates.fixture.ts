// Sample data for the Templates page, shaped like the design's sample
// (docs/plans/templates-page-design/DESIGN.md): used by templates.test.ts,
// and by a local harness that draws the page without a server.

import type { TemplateCard, TemplateHost, TemplatesStatus } from "./api";

export function card(name: string, release: string, eolDays: number | null, extra: Partial<TemplateCard> = {}): TemplateCard {
  return {
    name, release, default: false, eol: null, vm_id: 0, vm_name: name, nixpkgs: {}, vm: null,
    state: { state: "checked", usable: true, in_use: true, message: "", record: { built: "", checked: "", rev: "", iso: "", run: "" } },
    hosts_on: [], hosts_asking: [], build: {}, drift: [], isos: [], pin_draft: null,
    freshness: { pin_date: null, pin_age_days: null, ahead_by: null, days_behind: null, compare_url: null, checked: null,
                 error: null, eol: null, eol_days: eolDays, hosts_behind: [], attention: false, reasons: [] },
    ...extra,
  };
}

export function host(id: string, extra: Partial<TemplateHost>): TemplateHost {
  const [network, name] = id.split(".");
  return { id, network, name, vm_id: 1, template: "nixos-2605", source: "default", release: "26.05", deployed: true,
           runs: null, skip_release_check: false, ...extra };
}

// The design's sample: nixos-2605 the default, 8 days of support left; ten
// deployed hosts not adopted, seven undeployed, all taking the default; four
// home hosts naming nixos-2611 and running it.
export function sample(): TemplatesStatus {
  const agents = ["router", "web-proxy", "gitea", "dev-workstation", "garage", "openbao", "postgres", "monitoring",
                  "tpp-collector", "gitea-runner"].map((n) => host(`agent-developer.${n}`, {}));
  const undeployed = ["lab.proxy", "lab.router", "lab.webserver-lab", "workstation-lab.gitea",
                      "workstation-lab.reverse-proxy", "workstation-lab.router", "workstation-lab.ws"]
    .map((id) => host(id, { deployed: false, vm_id: null }));
  const home = ["gitea", "ws", "nats", "openbao"].map((n) => host(`home.${n}`, {
    template: "nixos-2611", source: "host", release: "26.11", runs: "nixos-2611" }));
  return {
    proxmox: { available: true, error: null },
    default: "nixos-2605",
    templates: [
      card("nixos-2605", "26.05", 8, { default: true }),
      card("nixos-2611", "26.11", 189, { hosts_on: home.map((h, i) => ({ vmid: 100 + i, name: h.name, network: "home", asks: "nixos-2611" })) }),
    ],
    hosts: [...agents, ...undeployed, ...home],
    default_hosts: { total: 17, deployed: 10, undeployed: 7, unknown: 0 },
    not_adopted: [], undeclared: [], isos: [], iso_error: null, space: [], prerequisites: { ok: true, items: [] },
    busy: null, iso_busy: null,
  };
}

/** The sample once agent-developer is adopted on nixos-2605. */
export function adopted(): TemplatesStatus {
  const d = sample();
  d.hosts = d.hosts.map((h) => (h.network === "agent-developer" ? { ...h, runs: "nixos-2605" } : h));
  return d;
}
