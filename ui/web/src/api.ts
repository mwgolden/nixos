// The server's API (ui/server/app.py). Every call sends the session cookie;
// the server refuses anything without it.

export interface Host {
  name?: string;
  type?: string;
  vm_id?: number;
  ip?: string;
  zone?: string;
}

export interface NetworkSummary {
  name: string;
  file: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
  type: string | null;
  cidr: string | null;
  upstream: string | null;
  hosts: Host[];
  // A transit network's attachments and route tables, by name; [] elsewhere
  // (docs/plans/completed/TRANSIT-GATEWAY.md). transit: the transit network a network
  // is attached to, or null. Older servers lack them.
  attachments?: string[];
  route_tables?: string[];
  transit?: string | null;
}

export interface Overview {
  folder: string;
  networks: NetworkSummary[];
  errors: string[];
  warnings: string[];
  valid: boolean;
}

export interface Validation {
  name: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
  other_errors: string[];
  // The hosts whose template the text changes from the file on disk; each needs a move.
  template_changes?: { host: string; old: string | null; new: string | null }[];
}

/** A path element: a key, a list index, or a selector naming a list item by some of its keys. */
export type PathPart = string | number | Record<string, string | number | null>;

/** One change of the structural diff (ui/server/structure.py; DRAFT-DIFF-AND-COMMANDS.md S1.2).
 * A path under ["app_settings", host] is in that host's application settings file. */
export interface StructureEntry {
  path: PathPart[];
  kind: "add" | "remove" | "change" | "move";
  old: unknown; // a move's: its old index
  new: unknown; // a move's: its new index
  label: string;
}

export interface NetworkFile extends Validation {
  file: string;
  text: string;
  hash: string;
  data: any;
  app_settings?: Record<string, AppSettingsFile>; // by host name
  hosts_yaml?: Record<string, string>; // each host's entry as the file writes it, by host name
  blocks_yaml?: BlocksYaml; // the DMZ's and the router's VPN's blocks as the file writes them
}

/** A host's application settings file (docs/plans/completed/APP-SETTINGS.md), on disk and in the draft. */
export interface AppSettingsFile {
  file: string; // app-settings/<network>/<host>.yaml
  text: string; // the draft's, "" when it doesn't exist
  hash: string; // the file on disk's, "" when there's none
  exists: boolean; // in the draft
  changed: boolean; // the draft differs from the disk
  diff: string;
  values: Record<string, any>;
}

/** How a host type takes application settings: roles/<type>/app-settings.yml with its catalogue. */
export interface AppSettingsSpec {
  option: string;
  depth: number | "any";
  docs?: string;
  reserved: { path: string[]; use?: string }[];
  not_secret: string[][];
  refuse_values?: { pattern: string; why?: string };
  catalogue: { application: string; version: string; keys: Record<string, Record<string, "bool" | "int" | "string">> } | null;
}

/** A draft of one host's application settings for a preview. */
export interface AppSettingsDraft {
  text?: string;
  changes?: Change[];
  delete?: boolean;
}

export interface Preview extends Validation {
  text: string;
  hash: string;
  diff: string;
  data: any;
  summary?: string | null; // the commit message's first line saving would use; null when nothing changed
  message?: string | null; // the whole commit message: the summary, then the structural diff's labels
  changes?: { network: boolean; hosts: { add?: string[]; remove?: string[]; change?: string[] }; app_settings?: string[];
             structure?: StructureEntry[] };
  app_settings?: Record<string, AppSettingsFile>; // by host name
  hosts_yaml?: Record<string, string>; // each host's entry as the text writes it, by host name
  blocks_yaml?: BlocksYaml; // the DMZ's and the router's VPN's blocks as the text writes them
}

export interface DmzSuggestion { bridge: string; cidr: string; gateway: string; dhcp_start: string; dhcp_end: string }
/** endpoint: the router's wan_ip, what clients get without one; peer_ip: the next free address; exists: the router has a VPN. */
export interface VpnSuggestion { cidr: string; port: number; endpoint: string; peer_ip: string; exists: boolean }

/** The DMZ's block and the router's VPN as YAML, for their panels' YAML tabs; null without one. */
export interface BlocksYaml { network?: string | null; dmz: string | null; vpn: string | null }

export interface Change {
  // yaml: value is YAML text that replaces the list item at path, such as ["hosts", 2], or the
  // mapping at a key's path, such as ["network", "dmz"] (ui/server/editor.py).
  op: "set" | "delete" | "append" | "yaml";
  path: PathPart[]; // keys, indexes, or selectors naming a list item (editor.resolve)
  value?: unknown;
}

export interface SchemaProp {
  type: string | string[];
  description?: string;
  default?: unknown;
  enum?: (string | number)[];
  minimum?: number;
  maximum?: number;
  items?: SchemaProp;
  properties?: Record<string, SchemaProp>;
  additionalProperties?: boolean | SchemaProp;
  // Read by the forms only (networks/README.md, "Form hints"; checked by tests/test_schema.py):
  "x-advanced"?: boolean; // behind "Show advanced settings"
  "x-visible-if"?: Record<string, unknown>; // shown only when these settings have these values
  "x-format"?: "duration"; // a number and a unit, such as 30d
  "x-units"?: string[];
  "x-host-ref"?: string | string[]; // the name of a host of this type (or of one of these) on the network
  "x-suggest"?: "postgres-packages" | "postgres-sql"; // a list of names, with suggestions from a catalogue
  "x-suggest-from"?: string; // on a list of strings: offer the names in this other list setting beside it
  "x-upstream"?: boolean; // with x-host-ref: the upstream network's hosts of that type too, as <upstream>.<host>
  "x-kinds"?: Record<string, ToolKind>; // on a list's items: its kinds of entry (settings.tools)
}

/** One kind of entry in a list with x-kinds: its label and its keys, the one that names the kind first. */
export interface ToolKind {
  label: string;
  properties: Record<string, SchemaProp>;
}

/** One release's and major version's PostgreSQL extensions (roles/postgres/extensions.<release>.json). */
export interface PgExtensions {
  packages: string[]; // the packages nixpkgs has for that version
  contrib: string[]; // the SQL names the server ships with
  sql: Record<string, string[]>; // each package's SQL names, when known
}

/** A setting naming another host, one of types, that a new host needs:
 * always, or only when the network has several such hosts. */
export interface RequiredRef { key: string; types: string[]; when: "always" | "several" }

export interface Schemas {
  host_types: string[];
  data_disk_types?: string[]; // types that must have a data_disk
  data_disk_mounts?: Record<string, string>; // each type's path for its first disk (docs/plans/completed/DATA-DISK.md)
  data_disk_default_mount?: string; // the first disk's mount on other types
  data_disks_max?: number; // how many data disks a host may have
  swap_refused_types?: string[]; // types that can't have swap: (docs/plans/completed/SWAP.md)
  settings: Record<string, { description: string; properties: Record<string, SchemaProp> }>;
  // What a new host of each type must name in its settings to pass the checks
  // (required_host_refs; DRAFT-DIFF-AND-COMMANDS.md D0.4).
  required_refs?: Record<string, RequiredRef[]>;
  // Blocks of the network: mapping the forms edit (docs/plans/NETWORK-FEATURES-UI.md): the DMZ.
  network?: {
    dmz?: { description: string; properties: Record<string, SchemaProp> } | null;
    security?: { description: string; properties: Record<string, SchemaProp> } | null;
  };
  app_settings?: Record<string, AppSettingsSpec>; // the types that take application settings
  next_vm_id: number;
  postgres_extensions?: Record<string, Record<string, PgExtensions>>; // by release, then major version
  templates?: { name: string; release: string }[]; // the branch's site/templates.yaml
  default_template?: string | null;
}

export interface FileCommit {
  commit: string;
  short: string;
  subject: string;
  author: string;
  date: string;
  network: boolean; // whether the network: block changed
  hosts: { add?: string[]; remove?: string[]; change?: string[] };
  app_settings?: string[]; // hosts whose application settings it changed
}

export interface DiagramNode {
  id: string;
  kind: "upstream" | "gateway" | "router" | "host" | "router_ref" | "upstream_host" | "vpn" | "ca" | "empty"
    | "transit" | "transit_host" | "attachment";
  group: string | null;
  shape: "box" | "circle" | "stadium";
  lines: string[];
  pending: boolean;
  host?: string;
  name?: string;
  type?: string;
  deployed?: boolean;
  network?: string; // router_ref, upstream, upstream_host, transit, transit_host and attachment: the network it opens
  // transit (the gateway a network is attached to) and attachment (a network on a transit network's diagram)
  vlan?: number;
  link?: string;
  address?: string;
  peer?: string;
  route_table?: string;
  subnets?: string[]; // attachment
  router?: string; // attachment: its router's host ID
  reached_from?: string[]; // isolated networks whose upstream rules name this host
  deploy_blocked?: string[]; // why deploying it stops, though the files are valid
  // Structured fields beside lines (network_diagram_model, docs/plans/completed/NETWORK-MAP-LOOK.md 2.6): on hosts,
  // the router, router_ref and upstream_host. Older models lack them; the UI falls back to lines.
  vm_id?: number;
  ip?: string; // a router_ref's: its WAN address
  fqdn?: string;
  zone?: "lan" | "dmz";
  ports?: { proto: string; port: number | string }[];
  services?: DiagramService[];
  hardware?: DiagramHardware;
  interfaces?: { name: string; role: "wan" | "lan" | "dmz" | "transit"; ip: string; bridge: string; vlan?: number }[]; // the router's
  // The router's DMZ and VPN in short, null without one (docs/plans/NETWORK-FEATURES-UI.md).
  dmz?: { cidr: string; bridge: string } | null;
  vpn?: { cidr: string; peers: number } | null;
  // The vpn node's: its settings (address: the router's on the VPN; endpoint: host:port) and peers.
  cidr?: string;
  port?: number;
  endpoint?: string;
  peers?: { name: string; ip: string; own_key: boolean }[];
}

/** What reaches a host: a proxy route to it, a port forward to it, or DMZ access to it. */
export type DiagramService =
  | { kind: "route"; name: string; proto: string; port: number; fqdn: string; external: boolean }
  | { kind: "forward"; name: string; proto: string; port: number; wan_port: number; from?: string[] } // from: its sources as the file names them; empty for anyone
  | { kind: "reach"; name: string; proto: string; port: number | string; from: string };

/** A VM's size as its network file sets it; null where it keeps its own (its template's). */
export interface DiagramHardware {
  cpu: string | null;
  cores: number | null;
  memory_mb: number | null;
  data_disks: DiagramDisk[]; // in slot order
  swap?: DiagramSwap | null; // null without swap: (docs/plans/completed/SWAP.md)
  template: string | null;
}

/** A host's swap as the file sets it. */
export interface DiagramSwap {
  kind: "file" | "zram";
  size_mb: number;
  swappiness: number | null;
  path: string; // "/swapfile", or "" for zram
}

/** A data disk as the file sets it: default when it is mounted where its type puts it. */
export interface DiagramDisk {
  size_gb: number;
  mount: string;
  default: boolean;
  remove: boolean;
}

export interface DiagramEdge {
  from: string;
  to: string;
  kind: "link" | "flow" | "blocked" | "uses";
  lines: string[];
}

/** A box hosts sit in. The fields beside lines are missing from older models. */
export interface DiagramGroup {
  id: string;
  lines: string[];
  zone?: "home" | "lan" | "dmz" | "transit";
  cidr?: string;
  bridge?: string;
  gateway?: string;
  dhcp?: { start: string; end: string } | null;
  // The DMZ's: its hosts, and what they may reach on the LAN (docs/plans/NETWORK-FEATURES-UI.md).
  hosts?: string[];
  rules?: { name: string; src: string; dst: string; proto: string; port: number | string }[];
}

export interface DiagramModel {
  network: string;
  type: string;
  groups: DiagramGroup[];
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  pending: string[];
  route_tables?: TransitRouteTable[]; // a transit network's
}

/** A transit network's route table, with its effective routes (transit_effective_routes). */
export interface TransitRouteTable {
  name: string;
  kernel_table: number;
  associations: string[];
  propagations: string[];
  routes: { cidr: string; target: string; source: "propagated" | "static"; origin: string }[];
}

/** Where a transit gateway's table sends a packet (transit_lookup). */
export interface TransitLookupStep {
  table: string;
  route: { cidr: string; target: string; source: string; origin: string } | null;
  result: string; // a network, "blackhole" or "no route"
}

export interface TransitLookup {
  src: { host: string | null; network: string | null; ip: string };
  dst: { host: string | null; network: string | null; ip: string };
  forward: TransitLookupStep;
  back: TransitLookupStep | null;
  ok: boolean;
  problem: string;
}

export interface HostState {
  id: string;
  name: string;
  type: string;
  vm_id: number;
  ip: string;
  zone: string;
  deployed: boolean | null;
  status: string | null;
  core?: boolean; // core: true, on the home network: never deleted with its network
  template?: string | null; // what its file asks for: its own, its network's or the default
  release?: string | null;
  runs?: string | null; // what its VM's tpl- tag says it runs; null if not deployed, adopted or known
  runs_release?: string | null;
  // Move pending (docs/plans/completed/MOVE-HOST.md, 3.4): its entry is on this network,
  // its VM still tagged for this one. null when it isn't, or Proxmox isn't read.
  move_from?: string | null;
}

export interface ProxmoxState {
  available: boolean;
  error: string | null;
  age: number;
}

export interface Diagram {
  name: string;
  deployed_known: boolean;
  model: DiagramModel;
  hosts: HostState[];
  proxmox: ProxmoxState;
  // Hosts whose saved application settings differ from what their last deploy installed,
  // and that deploy: its run and what it changed.
  app_settings_pending?: string[];
  app_settings_applied?: Record<string, { run: string; finished: string | null; lines: string[] }>;
  // What its hosts use and are used by, and relationships found but not
  // declared (docs/plans/completed/HOST-DEPENDENCIES.md).
  relations?: Relation[];
  suggestions?: Suggestion[];
  // VMs still tagged for this network whose entry moved to another (a move pending).
  moved_out?: { id: string; name: string; vm_id: number; to: string }[];
  // A draft's diagram drawn with problems (DRAFT-DIFF-AND-COMMANDS.md D0.2):
  // every check's message, those about each host by its ID, and the hosts
  // that had to be left out for the rest to be drawn.
  errors?: string[];
  problems?: Record<string, string[]>;
  left_out?: string[];
}

/** An edge of host_relations (plugins/filter/network_config.py). */
export interface Relation {
  from: string; // host IDs
  to: string;
  port: number | null;
  proto: string;
  source: "uses" | "router" | "secrets" | "pki" | "runner" | "cluster" | "rolling" | "service" | "proxy" | "monitoring";
  why: string;
  where: string;
  order: boolean;
  opened?: "none needed" | "reach" | "expose" | ""; // uses edges: what lets it through; "" nothing yet
  blocked?: string; // uses edges that nothing opens: what to add
}

/** A finding of host_relations_suggested: a relationship nothing declares. */
export interface Suggestion {
  from: string;
  to: string;
  key: string;
  ignored: boolean;
  evidence: { where: string; key: string; value: string; port: number | null; what: string }[];
}

export interface Run {
  id: string;
  action: string;
  playbook: string;
  network: string | null;
  host: string | null;
  template?: string | null;
  snapshot?: string | null;
  iso?: string | null;
  options: Record<string, boolean | number>;
  command: string[];
  started: string;
  finished: string | null;
  status: "running" | "cancelling" | "succeeded" | "failed" | "cancelled" | "interrupted";
  rc: number | null;
  pid: number | null;
  user?: string | null; // the account that started it
  hint?: { kind: string; host: string; message: string }; // why a failed run stopped, when it's known
  then?: string; // what's done once it succeeds, such as deleting a network's file
  then_result?: string;
  then_error?: string;
  // Which network files it read: a release, or a folder that isn't a repository.
  release?: { tag: string; commit: string; code_name: string };
  network_files?: string;
  code_commit?: string;
  code_dirty?: boolean;
  warnings?: string[];
}

export interface RunEvent {
  seq: number;
  time: number;
  type: "playbook" | "play" | "task" | "start" | "result" | "stats";
  task?: string;
  task_id?: string;
  host?: string;
  play?: string;
  status?: "ok" | "failed" | "skipped" | "unreachable";
  changed?: boolean;
  ignored?: boolean;
  msg?: string | null;
  handler?: boolean;
  hosts?: Record<string, Record<string, number>>;
  // What a deploy changed in a host's application settings (roles/nixos_base).
  app_settings?: AppSettingsChange;
}

export interface AppSettingsChange {
  host: string;
  changed: boolean;
  lines: string[];
  values?: Record<string, any>;
}

export interface RunUpdate {
  output: string;
  events: RunEvent[];
  run: Run;
}

export interface LockStatus {
  template: string | null;
  networks: Record<string, string | null>;
  runs: string[];
}

export interface RunRequest {
  action: string;
  network?: string;
  host?: string;
  confirm?: string;
  template?: string; // template-build and template-check
  snapshot?: string; // snapshot-remove and snapshot-rollback
  iso?: string; // iso-upload, and template-build from an ISO in build/
  options?: Record<string, boolean | number>; // on/off options, and deploy-network's parallel (1 to 8)
  code?: string; // a fresh code from the authenticator app, for destroys and rebuilds
  source?: string; // move-host: the network the host comes from
}

/** A host's move to another network (POST /api/networks/{src}/move/preview). */
export interface MoveRequest {
  host: string;
  network: string;
  ip?: string | null;
  zone?: string;
  gitea?: string | null;
  declined?: string[];
  hashes?: Record<string, string>;
}

export interface MoveChange {
  group: "kept" | "changed" | "dropped" | "offered" | "login" | "check";
  where: string;
  text: string;
}

export interface MovePlan {
  host: string;
  new_id: string;
  src: string;
  dst: string;
  name: string;
  ip: string | null;
  zone: string;
  refused: string[];
  blockers: string[];
  changes: MoveChange[];
  offers: { id: string; network: string; where: string; text: string; ticked: boolean }[];
}

export interface MoveFollowUp {
  host: string;
  why: string;
  command: string;
}

export interface MovePreview {
  plan: MovePlan;
  valid: boolean;
  errors: string[];
  warnings: string[];
  message: string | null;
  followups: MoveFollowUp[];
  files: Record<string, { diff: string; deleted: boolean; created: boolean }>;
  hashes: Record<string, string>;
  vm: { available: boolean; exists: boolean | null; networks: string[]; error: string | null } | null;
  busy: string[];
}

export interface MoveSaved {
  plan: MovePlan;
  paths: string[];
  commit: string | null;
  commit_error: string | null;
  push_error: string | null;
}

export type TemplateStateName = "declared" | "failed" | "foreign" | "unrecorded" | "built" | "checked" | "stale";

export interface TemplateCard {
  name: string;
  default: boolean;
  release: string;
  eol: string | null;
  vm_id: number;
  vm_name: string;
  nixpkgs: { rev?: string; date?: string; branch?: string };
  vm: { vmid: number; name: string; status: string; template: boolean; tags: string } | null;
  // null when Proxmox can't be read.
  state: {
    state: TemplateStateName;
    usable: boolean;
    in_use: boolean;
    message: string;
    record: { built: string; checked: string; rev: string; iso: string; run: string };
  } | null;
  error?: string;
  // Hosts whose VMs carry tpl-<name>, and what their files ask for.
  hosts_on: { vmid: number; name: string; network: string | null; asks: string | null }[];
  // Build settings: its own (set in its entry) or inherited, and where from.
  build: Record<string, { value: string | number | null; own: boolean; inherited: string | number | null; from: string }>;
  // Settings the file has now that its VM wasn't built with: they apply at its next build.
  drift: { key: string; file: string | number; vm: string | number }[];
  freshness: TemplateFreshness | null;
  // Its installer ISOs, in build/ or Proxmox's ISO storage.
  isos: IsoInfo[];
  // The daily check's draft of a newer pin (ui/server/pindrafts.py), or null.
  pin_draft?: PinDraft | null;
}

/** An installer ISO (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11, "ISO states"). */
export interface IsoInfo {
  name: string;
  template: string; // from its record or its name; "" when neither says
  local: boolean; // in build/
  uploaded: boolean | null; // in Proxmox's ISO storage; null when that couldn't be read
  state: "current" | "stale" | "unknown"; // its pin against its template's; unknown: no record
  rev: string | null;
  built: string | null;
  size_mb: number | null;
  built_from: string[]; // templates whose VM was built from it
  kept: string | null; // why a clean-up keeps it
}

/** How current a template is (docs/plans/completed/NIXOS-TEMPLATES.md, 3.10). */
export interface TemplateFreshness {
  pin_date: string | null;
  pin_age_days: number | null;
  ahead_by: number | null; // commits on the branch since the pin; null when GitHub was never read
  days_behind: number | null;
  compare_url: string | null;
  checked: string | null; // when GitHub was last read
  error: string | null; // GitHub couldn't be read: the rest is what it last knew
  eol: string | null;
  eol_days: number | null;
  hosts_behind: string[];
  attention: boolean;
  reasons: string[];
}

export interface PinBlock { branch: string; rev: string; narHash: string; date: string }

// A draft the daily pin check wrote: from the pin it was made against to the
// branch's head when it was found (found, then checked, ISO times).
export interface PinDraft {
  from: Partial<PinBlock>;
  to: PinBlock;
  compare_url: string | null;
  found: string;
  checked: string;
  ahead_by: number | null;
}

// Update pin...'s answer: from POST .../pin, or from .../pin-draft (Review).
export interface PinOffer {
  old: Partial<PinBlock>;
  new: PinBlock;
  unchanged: boolean;
  compare_url: string | null;
  draft?: { found: string; checked: string; ahead_by: number | null };
}

export interface MoveSnapshot {
  vmid: number;
  host: string; // the VM's name
  network: string | null;
  declared: boolean; // the selected release's files declare this VM: it can be removed or rolled back here
  name: string;
  taken: number; // seconds since the epoch
  age_days: number | null;
  old: boolean;
  description: string;
  // The move it was taken before, from its description (or, for to, its name); null where neither says.
  from: string | null; // "its channel" for a host that had no template
  to: string | null;
  generation: number | null;
}

export interface MoveSnapshots {
  proxmox: { available: boolean; error: string | null };
  snapshots: MoveSnapshot[];
  errors: string[];
  old_days: number;
}

export interface UpdatePlan {
  template: string;
  release: string | null; // the selected release the runs read
  error: string | null;
  networks: {
    network: string;
    hosts: string[]; // to update, in this order
    current: string[]; // on the pin already
    skipped: string[]; // left out, with why
    refused: string[]; // asked to move to another release: the network's run would refuse
    others: string[]; // on other templates, left alone
  }[];
}

export interface TemplateDraft {
  name: string;
  request: { name: string; branch: string; entry: Record<string, string | number>; form: Record<string, unknown> };
  // Written by the check run: the pin, and whether every host type evaluates on it. null until it finishes.
  result: { pin: { branch: string; rev: string; narHash: string; date: string }; eval_ok: boolean; checked: string;
            run: string; types_ok?: string[]; types_failed?: string[] } | null;
}

export interface NewTemplateForm {
  branches: { branch: string; release: string; checked: boolean; declared: string[] }[];
  error: string | null; // GitHub couldn't be read
  templates: string[];
  vm_id_range: [number, number];
  vm_id: number | null; // suggested
  build: Record<string, { value: string | number | null; from: string }>;
  drafts: TemplateDraft[];
}

export interface SiteField {
  key: string; // dotted for nested settings: template_build.address
  type: string;
  description: string;
  enum?: string[];
  minimum?: number;
  maximum?: number;
  value: unknown; // what deploys get
  site: unknown; // set in site/proxmox.yaml, or null
  default: unknown; // proxmox/defaults.yaml's, or null
  from: string; // "site", "default" or "unset"
}

export interface SiteState {
  fields: SiteField[];
  default_template: string | null;
  templates: { name: string; release: string }[];
  errors: string[];
  hashes: Record<string, string>;
  folder: string;
}

export interface SiteRequest {
  values?: Record<string, unknown>;
  default_template?: string;
  pin_hosts?: boolean;
  pinned?: string[]; // the preview's, with pin_hosts: the save is refused if they've changed since
  hashes?: Record<string, string>;
}

/** The hosts that take the default (neither they nor their network names a template), as network.host. */
export interface DefaultHosts {
  all: string[];
  deployed: string[] | null; // null, with error, when Proxmox can't be read
  undeployed: string[] | null;
  error: string | null;
}

export interface SitePreview {
  diffs: Record<string, string>;
  errors: string[];
  warnings: string[];
  template_changes: { host: string; old: string | null; new: string | null }[];
  pinned: string[]; // the deployed hosts (network.host) Pin current hosts sets template: on
  default_hosts: DefaultHosts | null; // when the default changes
  old_default: string | null;
  new_default: string | null;
  changed: boolean;
}

/** What setting template: on chosen hosts writes (Move hosts, docs/plans/completed/TEMPLATES-PAGE.md, decision 2). */
export interface HostTemplatesPreview {
  diffs: Record<string, string>;
  errors: string[];
  template_changes: { host: string; old: string | null; new: string | null }[];
  hosts: string[];
  template: string;
  changed: boolean;
  hashes: Record<string, string>; // the files it changes, as read: the save is refused if they've changed since
}

/** A host in the selected release's files, with its template (docs/plans/completed/TEMPLATES-PAGE.md, 4.2). */
export interface TemplateHost {
  id: string; // network.host
  network: string;
  name: string;
  vm_id: number | null;
  template: string | null; // what it resolves to
  source: "host" | "network" | "default"; // where that comes from
  release: string | null; // the template's
  deployed: boolean | null; // a VM has its vm_id and name; null without Proxmox
  runs: string | null; // its VM's tpl- tag: null when not adopted or not deployed
  skip_release_check: boolean;
}

export interface TemplatesStatus {
  proxmox: { available: boolean; error: string | null };
  default: string | null;
  templates: TemplateCard[];
  hosts: TemplateHost[];
  // The hosts taking the default, split; unknown without Proxmox.
  default_hosts: { total: number; deployed: number; undeployed: number; unknown: number };
  not_adopted: { vmid: number; name: string; network: string | null }[];
  undeclared: { name: string; hosts: { vmid: number; name: string }[] }[];
  isos: IsoInfo[];
  iso_error: string | null; // Proxmox's ISO storage couldn't be read
  space: { what: string; path: string; free_gb: number; min_gb: number; ok: boolean }[];
  prerequisites: { ok: boolean; items: { ok: boolean; text: string }[] };
  busy: string | null;
  iso_busy: string | null; // an ISO build or clean-up is going
  pin_draft_error?: string | null; // the drafts' folder couldn't be read
}

export interface SshNetwork {
  name: string;
  type: string;
  patterns: string[];
  certificates: string[];
  known_hosts: string | null;
  known_hosts_problem: string | null;
}

export interface SshAuthority {
  id: string;
  url: string;
  tls: boolean;
  max_ttl: string;
  roles: { name: string; admin: boolean }[];
  admins: { name: string; roles: string[]; mfa: boolean }[];
  networks: SshNetwork[];
}

export interface SignRequest {
  instance: string;
  user: string;
  password: string;
  totp: string;
  roles: string[];
  public_key: string;
  ttl: string;
}

export interface SignedCertificate {
  role: string;
  file: string;
  certificate: string;
  key_id?: string;
  principals?: string[];
  valid_after?: number;
  valid_before?: number;
}

export interface SignResult {
  certificates: SignedCertificate[];
  errors: { role: string; message: string }[];
  directory: string;
}

export interface RepoState {
  git: boolean;
  reason?: string;
  branch?: string | null;
  head?: { commit: string; short: string; subject: string; author: string; date: string } | null;
  changed?: { status: string; path: string }[];
  remote?: { name: string; url: string } | null;
  upstream?: string | null;
  ahead?: number | null;
  behind?: number | null;
}

export interface Commit { short: string; subject: string; author: string }

export interface RemoteStatus {
  reason: string | null;
  name: string;
  url: string | null;
  public_key: string | null;
  gitea_hosts: string[];
}

export type RemoteChange =
  | { kind: "gitea"; host: string; repo: string }
  | { kind: "url"; url: string }
  | { kind: "none" };

export interface RemoteResult {
  url: string | null;
  was?: string;
  branch?: string;
  said?: string[];
  warning?: string | null;
  error?: string | null;
  diverged?: { ours: Commit[]; theirs: Commit[] } | null;
  pulled?: number;
  pushed?: number;
}

export interface SyncResult {
  state: RepoState;
  pulled: number;
  pushed: number;
  diverged: { ours: Commit[]; theirs: Commit[] } | null;
  error: string | null;
  warning: string | null;
}

export interface Release {
  tag: string;
  commit: string;
  code_name: string;
  made_by: string;
  code_commit: string;
  notes: string;
  date: string;
  moved?: string | null;
  on_remote?: boolean | null;
  push_error?: string | null;
}

export interface Selected { tag: string; commit: string; code_name: string; by: string; at: string; path: string }

export interface ReleasePreview {
  release: Release;
  errors: string[];
  warnings: string[];
  current: Selected | null;
  diff: string;
  older: boolean;
  dropped_hosts: string[];
  app_settings_hosts?: string[]; // host IDs whose application settings it changes
}

export interface AccountsState {
  accounts: { name: string; role: string; created: string; password_changed: string }[];
  sessions: { id: string; user: string; role: string; created: number; seen: number }[];
  roles: string[];
}

export interface OpenBaoHost { id: string; url: string; state: string; version: string | null; error: string | null }
// A token the daily renewal (playbooks/openbao-renew-tokens.yaml) warns about.
export interface OpenBaoTokenWarning { openbao: string; name: string; file: string; message: string }

// Hosts' secrets (ui/server/secrets.py). The listing never holds values.
export interface SecretsHost {
  id: string;
  network: string;
  name: string;
  type: string;
  where: string;
  keys: { key: string; set: boolean; made: boolean }[];
  error: string | null;
}

export interface SecretValues {
  id: string;
  where: string;
  values: Record<string, string>;
  changed?: string[];
}

/** A change of a draft that couldn't be replayed on the file as it is now (ui/server/rebase.py). */
export interface RebaseConflict {
  step: number; // the index of its step, oldest first
  kind: "changes" | "app" | "text" | "app_text" | "move_app";
  path: PathPart[];
  reason: "changed" | "gone" | "text";
  mine: unknown;
  theirs: unknown;
  message: string;
  change?: Change; // the change itself, for Keep mine
  host?: string; // an application settings file's host
}

/** A draft replayed on the file as it is on disk now (POST /api/networks/{name}/rebase, C4.1). */
export interface RebaseResult {
  text: string;
  apps: Record<string, string | null>; // application settings files that differ from disk
  replayed: number; // steps with every change applied
  steps: number;
  conflicts: RebaseConflict[];
  theirs: StructureEntry[]; // what changed on disk since the draft was started
  hash: string; // the file on disk's
  base_text: string;
  base_apps: Record<string, string>;
  app_hashes: Record<string, string>;
}

export class ApiError extends Error {
  // body: the response's JSON, when it was JSON (a 409 from PUT /api/site carries the new preview).
  constructor(public status: number, message: string, public details: string[] = [], public body: unknown = null) {
    super(message);
  }
}

export interface Session {
  signed_in: boolean;
  accounts?: boolean;
  user?: string;
  role?: "admin" | "operator" | "viewer";
  asks_code?: boolean; // false: the login's code counts for the session
}

// The checks the server runs by itself (ui/server/checks.py; docs/plans/SCHEDULED-CHECKS.md).
export type CheckSeverity = "bad" | "warn" | "info";
export interface CheckItem {
  id: string;
  check: string;
  severity: CheckSeverity;
  subject: string; // a host ID (lab.db), a network (lab), proxmox, openbao:<host ID>, ui...
  text: string;
  link?: string; // a route in the UI, #/...
  since: number; // seconds since the epoch: when it was first seen
  stale_from?: number; // the check's last run failed: this is from its last good run, then
}
export interface CheckState {
  name: string;
  title: string;
  description: string;
  enabled_here: boolean;
  enabled: boolean;
  interval: number; // seconds
  ran_at: number | null;
  ok_at: number | null;
  took: number | null;
  error: string | null;
  running: boolean;
  items: CheckItem[];
  dismissed: (CheckItem & { dismissed_by?: string; dismissed_at?: number })[];
}
export interface ChecksView { checks: CheckState[]; scheduler: boolean; now: number }
// A proxy site's last result from the sites check (ui/server/check_sites.py), by its name.
export interface SiteResult {
  state: "answers" | "refused" | "timeout" | "error" | "untrusted" | "wrong-name" | "expired" | "not-checked";
  status?: number | null;
  days_left?: number | null;
  detail?: string | null;
  why?: string | null; // not-checked: why
  checked: number; // seconds since the epoch
}
export interface CheckSetting { name: string; title: string; default_interval: number; enabled: boolean; interval: number }

// Sent when a request finds the session gone, so the app shows the login page.
export const SIGNED_OUT = "nixlab-signed-out";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { credentials: "same-origin", ...init });
  if (response.status === 401 && path !== "/api/login") window.dispatchEvent(new Event(SIGNED_OUT));
  if (!response.ok) {
    let message = await response.text();
    let details: string[] = [];
    let body: unknown = null;
    try {
      body = JSON.parse(message);
      const parsed = body as { detail?: string; errors?: string[] };
      message = parsed.detail ?? message;
      details = parsed.errors ?? [];
    } catch {
      // plain text from the access checks
    }
    throw new ApiError(response.status, message.trim(), details, body);
  }
  return response.json() as Promise<T>;
}

// A file from the server, for a download: its name and contents. Errors as call() has them.
async function download(path: string, init: RequestInit): Promise<{ name: string; blob: Blob }> {
  const response = await fetch(path, { credentials: "same-origin", ...init });
  if (response.status === 401) window.dispatchEvent(new Event(SIGNED_OUT));
  if (!response.ok) {
    let message = await response.text();
    try {
      message = JSON.parse(message).detail ?? message;
    } catch {
      // plain text
    }
    throw new ApiError(response.status, message.trim());
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "nixlab-backup.tar.gz";
  return { name, blob: await response.blob() };
}

const sendJson = (method: string, body: unknown): RequestInit =>
  ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  session: () => call<Session>("/api/session"),
  checks: () => call<ChecksView>("/api/checks"),
  checkSites: () => call<{ sites: Record<string, SiteResult>; ran_at: number | null }>("/api/checks/sites"),
  checkNow: (name: string) => call<ChecksView>(`/api/checks/${encodeURIComponent(name)}/run`, { method: "POST" }),
  dismissCheckItem: (check: string, id: string) => call<ChecksView>("/api/checks/dismiss", sendJson("POST", { check, id })),
  restoreCheckItem: (check: string, id: string) => call<ChecksView>("/api/checks/restore", sendJson("POST", { check, id })),
  checkSettings: () => call<{ checks: CheckSetting[] }>("/api/checks/settings"),
  setCheck: (check: string, change: { enabled?: boolean; interval?: number }) =>
    call<{ checks: CheckSetting[] }>("/api/checks/settings", sendJson("PUT", { check, ...change })),
  unseal: (id: string, code: string) =>
    call<{ id: string; state: string }>(`/api/openbao/${encodeURIComponent(id)}/unseal`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
    }),
  secrets: () => call<{ hosts: SecretsHost[] }>("/api/secrets"),
  secretsBackup: (code: string) =>
    download("/api/secrets/backup", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
    }),
  readSecrets: (id: string, code: string) =>
    call<SecretValues>(`/api/secrets/${encodeURIComponent(id)}/read`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
    }),
  writeSecrets: (id: string, values: Record<string, string>, code: string) =>
    call<SecretValues>(`/api/secrets/${encodeURIComponent(id)}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ values, code }),
    }),
  remote: () => call<RemoteStatus>("/api/remote"),
  changeRemote: (change: RemoteChange, code: string) =>
    call<RemoteResult>("/api/remote", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...change, code }),
    }),
  openbao: (refresh = false) => call<{ hosts: OpenBaoHost[]; tokens?: OpenBaoTokenWarning[] }>(`/api/openbao${refresh ? "?refresh=true" : ""}`),
  login: (name: string, password: string, code: string) =>
    call<Session>("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, password, code }),
    }),
  logout: () => call<Session>("/api/logout", { method: "POST" }),
  accounts: () => call<AccountsState>("/api/accounts"),
  enrolAccount: () => call<{ secret: string; uri: string; qr_svg: string | null }>("/api/accounts/enrol", { method: "POST" }),
  addAccount: (body: { name: string; role: string; password: string; secret: string; app_code: string; code: string }) =>
    call<AccountsState>("/api/accounts", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  removeAccount: (name: string, code: string) =>
    call<AccountsState>(`/api/accounts/${encodeURIComponent(name)}/remove`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
    }),
  setRole: (name: string, role: string, code: string) =>
    call<AccountsState>(`/api/accounts/${encodeURIComponent(name)}/role`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role, code }),
    }),
  endSession: (id: string) => call<AccountsState>(`/api/accounts/sessions/${encodeURIComponent(id)}/end`, { method: "POST" }),
  networks: () => call<Overview>("/api/networks"),
  network: (name: string) => call<NetworkFile>(`/api/networks/${encodeURIComponent(name)}`),
  transitLookup: (name: string, src: string, dst: string) =>
    call<TransitLookup>(`/api/networks/${encodeURIComponent(name)}/transit/lookup?src=${encodeURIComponent(src)}&dst=${encodeURIComponent(dst)}`),
  diagram: (name: string, refresh = false) =>
    call<Diagram>(`/api/networks/${encodeURIComponent(name)}/diagram${refresh ? "?refresh=true" : ""}`),
  schema: () => call<Schemas>("/api/schema"),
  layout: (name: string) => call<{ positions: Record<string, { x: number; y: number }> }>(`/api/networks/${encodeURIComponent(name)}/layout`),
  saveLayout: (name: string, positions: Record<string, { x: number; y: number }>) =>
    call<{ positions: Record<string, { x: number; y: number }>; commit: string | null; commit_error: string | null }>(
      `/api/networks/${encodeURIComponent(name)}/layout`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ positions }),
    }),
  suggestNetwork: (type: string, upstream?: string) =>
    call<{ type: string; bridge: string; homes: string[]; router_vm_id: number; cidr?: string; gateway?: string; nameserver?: string;
           dhcp_start?: string; dhcp_end?: string; upstream?: string | null; wan_ip?: string;
           dmz_bridge?: string; dmz_cidr?: string; dmz_gateway?: string }>(
      `/api/new-network/suggest?type=${encodeURIComponent(type)}${upstream ? `&upstream=${encodeURIComponent(upstream)}` : ""}`),
  // A new DMZ's or VPN's values, from the page's draft (docs/plans/NETWORK-FEATURES-UI.md): only suggestions.
  suggestDmz: (name: string, text?: string) =>
    call<DmzSuggestion>(`/api/networks/${encodeURIComponent(name)}/dmz/suggest`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    }),
  suggestVpn: (name: string, text?: string) =>
    call<VpnSuggestion>(`/api/networks/${encodeURIComponent(name)}/vpn/suggest`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    }),
  // A VPN peer's client file (docs/plans/NETWORK-FEATURES-UI.md, section 4): a key the deploy made needs an admin and a code.
  vpnClient: (name: string, peer: string, code: string) =>
    call<{ peer: string; own_key: boolean; file: string; text: string; qr_svg: string | null }>(
      `/api/networks/${encodeURIComponent(name)}/vpn/peers/${encodeURIComponent(peer)}/client`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
      }),
  newNetwork: (body: Record<string, unknown>) =>
    call<{ name: string; valid: boolean; errors: string[]; warnings: string[]; other_errors: string[]; text: string }>("/api/new-network", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  deleteNetwork: (name: string, confirm: string, code: string, removeBridge: boolean) =>
    call<{ run: Run | null; deleted: boolean; message?: string; destroying?: string[] }>(
      `/api/networks/${encodeURIComponent(name)}/delete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm, code, remove_bridge: removeBridge }),
    }),
  diagramPreview: (name: string, text: string) =>
    call<Diagram>(`/api/networks/${encodeURIComponent(name)}/diagram/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    }),
  history: (name: string) =>
    call<{ commits: FileCommit[]; repository: boolean }>(`/api/networks/${encodeURIComponent(name)}/history`),
  repo: () => call<RepoState>("/api/repo"),
  sync: () => call<SyncResult>("/api/repo/sync", { method: "POST" }),
  releases: (fetch = true) => call<{ releases: Release[]; error: string | null }>(`/api/releases?fetch=${fetch}`),
  makeRelease: (codeName: string, notes: string) =>
    call<Release>("/api/releases", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code_name: codeName, notes }),
    }),
  selected: () => call<{ selected: Selected | null; branch_ahead: number | null }>("/api/releases/selected"),
  previewRelease: (tag: string) => call<ReleasePreview>(`/api/releases/${encodeURIComponent(tag)}/preview`),
  selectRelease: (tag: string) =>
    call<ReleasePreview & { selected: Selected }>(`/api/releases/${encodeURIComponent(tag)}/select`, { method: "POST" }),
  movePreview: (src: string, body: MoveRequest) =>
    call<MovePreview>(`/api/networks/${encodeURIComponent(src)}/move/preview`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  moveSave: (src: string, body: MoveRequest) =>
    call<MoveSaved>(`/api/networks/${encodeURIComponent(src)}/move`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  preview: (name: string, body: { text?: string; changes?: Change[]; app_settings?: Record<string, AppSettingsDraft> }) =>
    call<Preview>(`/api/networks/${encodeURIComponent(name)}/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  rebase: (name: string, body: { base_text: string; base_apps: Record<string, string | null>; steps: unknown[] }) =>
    call<RebaseResult>(`/api/networks/${encodeURIComponent(name)}/rebase`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  save: (name: string, baseHash: string, text: string,
         appSettings: Record<string, { base_hash: string; text: string | null }> = {}) =>
    call<{ name: string; hash: string; text: string; commit: string | null; commit_error: string | null; push_error: string | null;
           app_settings: Record<string, AppSettingsFile> }>(
      `/api/networks/${encodeURIComponent(name)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ base_hash: baseHash, text, app_settings: appSettings }),
    }),
  templates: (refresh = false) => call<TemplatesStatus>(`/api/templates${refresh ? "?refresh=true" : ""}`),
  snapshots: () => call<MoveSnapshots>("/api/snapshots"),
  templatesAttention: () => call<{ count: number; templates: { name: string; reasons: string[] }[] }>("/api/templates-attention"),
  pinTemplate: (name: string) =>
    call<PinOffer>(`/api/templates/${encodeURIComponent(name)}/pin`, { method: "POST" }),
  reviewPinDraft: (name: string) =>
    call<PinOffer>(`/api/templates/${encodeURIComponent(name)}/pin-draft`, { method: "POST" }),
  dismissPinDraft: (name: string) =>
    call<{ name: string; removed: boolean }>(`/api/templates/${encodeURIComponent(name)}/pin-draft`, { method: "DELETE" }),
  savePin: (name: string) =>
    call<{ name: string; pin: PinBlock; commit: string | null; commit_error: string | null; push_error: string | null }>(
      `/api/templates/${encodeURIComponent(name)}/pin`, { method: "PUT" }),
  site: () => call<SiteState>("/api/site"),
  sitePreview: (body: SiteRequest) => call<SitePreview>("/api/site/preview", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }),
  siteSave: (body: SiteRequest) =>
    call<{ commit: string | null; commit_error: string | null; push_error: string | null; pinned?: string[]; unchanged?: boolean }>(
      "/api/site", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  newTemplateForm: () => call<NewTemplateForm>("/api/templates/new"),
  newTemplateCheck: (body: Record<string, unknown>) =>
    call<{ name: string; run: Run }>("/api/templates/new", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  newTemplateDraft: (name: string) => call<TemplateDraft>(`/api/templates/new/${encodeURIComponent(name)}`),
  newTemplateSave: (name: string) =>
    call<{ name: string; commit: string | null; commit_error: string | null; push_error: string | null }>(
      `/api/templates/new/${encodeURIComponent(name)}`, { method: "PUT" }),
  editTemplate: (name: string, build: Record<string, string | number | null>) =>
    call<{ name: string; commit: string | null; commit_error: string | null; push_error: string | null; unchanged?: boolean }>(
      `/api/templates/${encodeURIComponent(name)}/settings`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ build }),
      }),
  newTemplateDiscard: (name: string) =>
    call<{ discarded: string }>(`/api/templates/new/${encodeURIComponent(name)}`, { method: "DELETE" }),
  moveOrder: () => call<{ order: Record<string, string[]>; release: string | null; error: string | null }>("/api/templates-move-order"),
  hostTemplatesPreview: (body: { template: string; hosts: string[] }) =>
    call<HostTemplatesPreview>("/api/site/host-templates/preview", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  hostTemplatesSave: (body: { template: string; hosts: string[]; hashes: Record<string, string> }) =>
    call<{ commit: string | null; commit_error: string | null; push_error: string | null; unchanged?: boolean; hosts: string[] }>(
      "/api/site/host-templates", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  updatePlan: (name: string) => call<UpdatePlan>(`/api/templates/${encodeURIComponent(name)}/update-plan`),
  locks: () => call<LockStatus>("/api/locks"),
  runs: (network?: string) =>
    call<{ runs: Run[] }>(`/api/runs${network ? `?network=${encodeURIComponent(network)}` : ""}`),
  run: (id: string) => call<Run>(`/api/runs/${encodeURIComponent(id)}`),
  startRun: (request: RunRequest) =>
    call<Run>("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }),
  cancelRun: (id: string) => call<Run>(`/api/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  streamUrl: (id: string) => `/api/runs/${encodeURIComponent(id)}/stream`,
  ssh: () => call<{ authorities: SshAuthority[]; directory: string }>("/api/ssh"),
  sign: (request: SignRequest) =>
    call<SignResult>("/api/ssh/sign", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }),
  validate: (name: string, text: string) =>
    call<Validation>("/api/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, text }),
    }),
};
