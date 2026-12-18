# Plan: UI improvements from the design spec

The [design spec](https://claude.ai/artifact/HfSvBR9222XeJjRuwTQ83d) describes a control UI built around one screen: a live topology, a palette to drag things onto it, a panel that configures whatever is selected, and a run console that stays on screen. The web UI in `ui/web` already does most of what the spec asks, but spread across separate pages. This plan brings the spec's layout and interactions to the UI we have. It does not rebuild it.

The `ui-improvements` branch holds this work and nothing else.

## Progress

- **Step 1, d3 canvas, read-only: done.** `src/diagram/NetworkGraph.tsx` draws the network as SVG, with the fixed layout moved into `src/diagram/layout.ts` and the state rules into `src/diagram/state.ts`, both shared with the React Flow view. Zoom and pan (d3-zoom), Fit and +/− buttons, a minimap once part of the network is off screen, hover to highlight a host's edges and neighbours, select by click or Enter, arrow keys to pan, + and − to zoom, 0 to fit, Esc to clear. The network page draws it by default; "Classic view" switches back to React Flow. Checked against all four network files in light and dark mode, with a stand-alone page and headless Chrome; not yet in the running app.
- **Step 2, host panel: done.** Selecting a host opens `src/diagram/HostPanel.tsx` beside the canvas (resizable, kept per browser; below the canvas on narrow screens), with its state, Deploy host, Open in editor, a Settings tab (the editor's host form, read-only for viewers, its problems and the traffic that involves it) and a History tab (its runs, and the commits of the network file that added, removed or changed it, from the new `GET /api/networks/{name}/history`). Edits go to a draft of the file shown above the canvas with Undo, Redo, Discard and Save. The editor's form fields moved to `src/forms.tsx` and its preview and save logic to `useDraft` in `src/draft.tsx`, which both pages use; the editor gained Undo and Redo, and `#/networks/<name>/edit/<host>` opens on that host. The canvas refits when the panel opens unless you've moved the view.
- **Step 3, forms from the schema: done.** `src/forms.tsx` now has an (i) tooltip on every field (its description, allowed values, range and default, placed against the window), a reset arrow on every optional field that's set, toggles, segmented choices for short enums, number-and-unit durations, chips for lists of text, sub-forms with add, remove and reorder for lists of mappings and for mappings (nested, as postgres users' schemas are), name/value rows for mappings of text, a host picker, "Show advanced settings", settings that apply only when another is on, the checks' messages at their fields, out-of-range numbers flagged as you type, and "Other values (from the file)". The schemas gained `x-advanced`, `x-visible-if`, `x-format`/`x-units` and `x-host-ref`, and item properties for monitoring's `scrape`, openbao's `admins` and postgres's `schemas` and `users` (documented in networks/README.md, checked by `tests/test_schema.py`). No setting refers to a secret today, so there's no secret picker. Edits in a draft now run one after another, so quick edits can't overwrite each other, and the diff view's lines no longer run into each other.
- **Step 4, review drawer: done.** `src/Review.tsx` opens from "Review and save…" (the draft bar above the canvas, and the editor) and from any deploy button while there are unsaved edits. It shows the hosts the draft adds, removes or changes, the commit message saving would use (the preview now returns `summary` and `changes`), the checks and the diff. With the network folder a repository it goes Save, Release (code name, notes from the commit), Select (the Releases page's checks, now `ReleasePreviewView`), then the deploy (decision 6); without one, Save then deploy. The network page says which release deploys use and how many changes aren't in it.
- **Step 5, run console: done.** `src/RunConsole.tsx` docks a console at the bottom of every page with a tab per run started from the UI, instead of leaving for the run page. Each shows the playbook, elapsed time, hosts, release and command line, a Stop button, PLAY RECAP as a row per host (a click shows only that host's lines), the output coloured by Ansible's result (ok, changed, failed, skipped), and Follow, search, Copy and Download .txt. It resizes, goes full screen or hides. On the topology, hosts pulse while a run works on them and turn green or red at their recap. The run page keeps its task grid and uses the same log view. The release prompt after a deploy isn't needed (decision 6).
- **Step 6, palette and drag and drop: done.** `src/diagram/Palette.tsx` lists the host types (a new VM) and three services (web route, port forward, DMZ access) beside the canvas, for operators. Dragging one (pointer events, with touch) outlines where it can go and dims the rest, says why a target won't take it, and Esc cancels; dropping, or Add… with a picker for where, opens a dialog with a name, the next VM ID and a free address suggested (`src/diagram/drop.ts`). The edit goes to the draft, and while there is one the canvas draws the draft's diagram from the new `POST /api/networks/{name}/diagram/preview`, with unsaved and edited badges. Undo and redo (Ctrl+Z, Ctrl+Shift+Z) came with the draft in step 2. `/api/schema` names the types that need a data disk (`DATA_DISK_TYPES` in network_config.py).
- **Step 7, the rest of the canvas: done.** Operators drag hosts to new places; positions go in `<name>.layout.json` beside the network file through `GET`/`PUT /api/networks/{name}/layout`, committed like a save (decision 5), and Re-layout clears them. `/` searches hosts and Enter selects the first match. "Last deploy" colours hosts by their last deploy from the UI (green, red, grey), also in each host's tooltip. Right-click, Shift+F10 or the menu key opens a host's menu: its settings, Deploy host, Verify network, its changes, Open in editor, and Destroy host (behind Allow destroy and the usual confirmation). React Flow, `Topology.tsx` and the Classic view are gone (the bundle shrank from 558 to 446 kB). A layout commit counts as an unreleased change like any other commit to the network repository.
- **Step 8, Allow destroy: done.** The switch also turns itself off after 10 minutes without a click or key press, and says so in its tooltip. It was already red when on, off on every page load, and off as soon as a destroy starts (sooner than the spec's "when the run finishes"). Turning it on isn't logged: the switch lives in the browser, and every destroy run is already recorded with who started it.
- **Step 9, Admin page: done.** `#/admin/<tab>` (`src/Admin.tsx`) replaces the Secrets and Accounts nav links with one Admin link: Tests (operators), Repository (everyone sees the network repository's state; changing its remote stays admin only), Secrets and Accounts (admins). `#/secrets`, `#/accounts` and `#/remote` open their tab. Tests runs three suites as ordinary runs, in the console, with their last result and a history: the network files (`validate`), the unit tests (`scripts/run-tests.sh`, unittest, which the repository uses instead of pytest) and the flake (`scripts/check-flake.sh`, `nix flake check --no-build --impure` with the installer's key from `proxmox/.env`; it says so when Nix isn't installed). `RepoStatus` moved to `Repo.tsx` and `useLoad` to `load.ts`.
- **Step 10, docs: done.** ui/README.md (a Topology section; the run console, the Tests tab and the Admin tabs), the README's Web UI section, and networks/README.md ("For the web UI": the layout files and the schemas' form hints). The `ui-frontend` and `d3-network-diagram` skills in `.claude/` describe the new code.

Checked throughout with the real server on a scratch copy of the network files (a git repository, its own accounts, a fake Proxmox and stand-in playbooks), driven by headless Chrome: never against Proxmox, OpenBao or a real VM.

## 1. Where the spec and this repository differ

The spec was written without this repository in front of it. Where they disagree, the repository's existing choices stand unless section 4 changes them.

| Spec says | This repository | Plan |
|---|---|---|
| Svelte + D3 | React 19 + React Flow | Stay on React. Replace React Flow with d3 modules for the canvas only (`d3-network-diagram` skill). |
| Roles stacked on hosts | One host type per VM (`type:` in `networks/<name>.yaml`) | The palette holds **host types** (a new VM) and **services** (proxy routes, port forwards, DMZ access), as the d3 skill describes. |
| `roles/*/meta/ui.yml` schemas | `networks/schema/<type>.json`, kept in step with role defaults by `tests/test_schema.py` | Extend the existing JSON Schemas with the keys the form generator needs (section 2.3). No second schema format. |
| Secrets in age, `.tar.age` bundle | OpenBao, with backup download (S12.6) | Keep OpenBao. The spec's Secrets tab maps onto the existing Secrets page. |
| CalVer releases | Release tags with code names (`ui/server/releases.py`) | Keep the existing scheme. |
| No YAML editor in the browser | Editor has a YAML tab for what forms don't cover | Keep the YAML tab as the fallback. Shrink what needs it. |
| Every save is a commit | Saves already commit (`repo.commit_file`) | Already done. |
| Proxmox VMs not provisioned from the UI | Deploy creates VMs | Keep. |

## 2. What changes

### 2.1 Topology canvas in d3 (spec: Topology canvas)

Replace the fixed React Flow layout in [Topology.tsx](../../../ui/web/src/Topology.tsx) with an SVG view drawn with d3, with the same props, so the network page can switch between the two until the d3 one covers everything.

- Networks as padded hulls around their hosts, hosts as cards with a state dot and type badge, links between them.
- Zoom, pan, Fit, a minimap; drag to pin a host, positions saved per network; Re-layout clears the pins.
- Hover a host: name, IP, type, state, last run and its result. Hover a link: interface, ports.
- `/` focuses a search that highlights matching hosts.
- Status overlay: colour by last deploy result, amber outline for unsaved changes.
- Right-click (and a keyboard equivalent): Deploy host, Validate, Destroy host (needs Allow destroy), View diff.

### 2.2 Host panel beside the canvas (spec: Host configuration panel)

Selecting a host opens a resizable right-hand panel on the network page, instead of sending you to the Editor page. The canvas stays visible.

- Header: name, IP, state, and Deploy, Validate and View diff.
- **Settings** tab: the host's common fields and its type's settings, from the schema (the Editor's existing form, moved).
- **History** tab: runs and commits that touched this host, each linking to its log and diff.
- The Editor page stays, for the network-level fields and the YAML tab.

### 2.3 Forms from the schema (spec: Field types, Behaviour)

Grow the Editor's form generator ([Editor.tsx](../../../ui/web/src/Editor.tsx) `fromSchema`) so fewer settings need the YAML tab.

- Every field gets an (i) tooltip from its schema `description`, default and allowed values.
- Defaults show as placeholders; a field writes only once changed; a reset arrow returns it to the default.
- New controls: chip input for lists of strings, a repeatable sub-form for lists of objects, a host picker, a secret picker (over OpenBao paths), number plus unit for durations.
- Schema keys added to `networks/schema/*.json` where needed: `x-advanced` (behind Show advanced), `x-visible-if`, `x-host-ref`, `x-secret-ref`. `tests/test_schema.py` keeps checking them against role defaults.
- Settings the schema doesn't describe are listed read-only as "Other values (from the file)", so they are never dropped.

### 2.4 Palette and drag and drop (spec: Role and service palette)

A collapsible palette on the left of the network page lists host types and services, from the schemas' `title` and `description`. Dragging one onto the canvas makes a **draft**: a preview through the editor's existing `POST /api/networks/{name}/preview`, shown as an amber host or edge, with its form open in the panel. Valid drop targets glow; invalid ones dim with the reason. Nothing is written until Save. Undo and redo (Ctrl+Z, Ctrl+Shift+Z) cover drops and form edits until then.

### 2.5 Review drawer (spec: Review drawer)

Save and Deploy open one drawer that lists the files and lines that will change (the editor's diff), with the checks. Deploy from the drawer saves, commits, then starts the run.

### 2.6 Run console drawer (spec: Running playbooks)

Runs open in a bottom drawer on whichever page started them, one tab per run, instead of leaving for the Run page. The Run page stays for history and links.

- Ansible's colours (ok, changed, failed, skipped); `no_log` stays hidden.
- PLAY RECAP as one row per host; clicking a host filters the log to it.
- Follow, search, copy, download as `.txt`.
- On the canvas, hosts pulse while a run touches them and turn green or red at their recap.
- After a deploy that added or removed a host, offer to make a release.

### 2.7 Allow destroy (spec: Destroy switch)

Already off on reload and once a destroy starts. Add: off after 10 minutes idle, and red when on.

### 2.8 Admin page (spec: Admin page)

Gather the admin pages under one `#/admin` page with tabs: **Secrets**, **Accounts** (passwords live here), **Repository** (the remote page and sync status), and a new **Tests** tab that runs `validate-network.yaml`, `nix flake check` and `pytest`, with history. The header nav loses its separate Secrets and Accounts links.

## 3. Steps

Each step ends usable, with `npm run build` passing and the server tests green.

1. **d3 canvas, read-only** (2.1, without context menu): beside React Flow behind a toggle.
2. **Host panel** (2.2), with the current form.
3. **Form generator** (2.3): tooltips, placeholders and reset, new controls, schema keys.
4. **Review drawer and Save from the network page** (2.5).
5. **Run console drawer** (2.6) and canvas run state; release prompt.
6. **Palette, drag and drop, undo** (2.4).
7. **Context menu, search, status overlay** (rest of 2.1); remove React Flow.
8. **Allow destroy idle timeout** (2.7).
9. **Admin page and Tests tab** (2.8).
10. **Docs**: README Web UI section, `ui/README.md`, the `ui-frontend` and `d3-network-diagram` skills.

## 4. Decisions

Settled on 2026-12-13:

1. **d3.** Add the d3 modules the canvas uses (`d3-force`, `d3-zoom`, `d3-selection`, `d3-drag`, `d3-shape`, `d3-polygon`), not the whole bundle. Drop `@xyflow/react` at step 7.
2. **Editing on the network page.** Host settings move into the panel beside the canvas. The Editor page keeps network-level fields and the YAML tab.
3. **One Admin page** with tabs: Secrets, Accounts, Repository, Tests.
4. **Tests tab** offers `validate-network.yaml`, `nix flake check` and `pytest`, with history.
5. **Saved node positions** go in the network repository, `networks/<name>.layout.json`, committed like any other save.
6. **Releases come before deploys** (added while building step 4). The spec offers a release after a deploy, but here deploys use only the selected release when the network folder is a repository (HOME-CORE.md), so the drawer goes save, release, select, deploy, showing each step's checks, and the release prompt in 2.6 isn't needed.
