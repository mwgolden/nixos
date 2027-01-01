# Plan: a structural diff and a command log for network-file drafts

The web UI edits a network file through a **draft** ([ui/web/src/draft.tsx](../../ui/web/src/draft.tsx)). Each edit is a path-based change (`set`, `delete`, `append`, `yaml`; [ui/server/editor.py](../../ui/server/editor.py)), applied on the server with ruamel.yaml so comments and layout are kept. Undo and redo are stacks of whole-draft snapshots (`Doc = { text, apps }`), and the review shows a unified text diff plus which hosts were added, removed or changed (`editor.hosts_changed`).

This plan adds three things, in order:

1. **Fixes to how a draft with problems is shown** (phase 0). Today such a draft can't be seen or fixed from the topology (the report below).
2. **A structural diff**: what changed, path by path, with hosts and list entries matched by identity rather than position (phases 1 and 2).
3. **A command log**: each undo step keeps the commands that made it, so steps have labels and a history, and a save refused because the file changed on disk can be **rebased** by replaying the commands on the new file (phases 3 and 4).

Undo stays snapshot-based (decision 1).

## Progress

Started 2027-01-01, done the same day.

- **D0.1, D0.2** (one commit, as both change the draft bar's and the map's code in App.tsx): the draft bar lists its problems, each naming a host a link to its panel. The server draws a draft with problems (`Networks.draft_diagram`): first with every host, then, when a host's problem stops the inventory being built (a data disk without `storage`), without the hosts that have problems, which it names in `left_out`. Those are listed above the map as links. Cards with a problem get a **PROBLEM** mark. It answers 409 only when a file doesn't parse or the model can't be built around the problems. The host panel already listed its own problems.
- **D0.3**: the host table and the connections come from the draft's diagram, with a **problem** badge on a row whose host has one, and a row for each host left off the map (read from the draft's data, "not on the map"), which opens its panel like any other. The draft bar is on that tab too; a problem's link there opens the host's row.
- **D0.4**: `required_host_refs()` in network_config.py, served as the schemas' `required_refs`: each cluster member's `cluster` (from `CLUSTER_RULES`: `k3s_agent`, `spark_worker`, `spark_driver`) and the `x-required` settings (`gitea_runner.gitea`, `several`). `tests/test_required_refs.py` checks each is refused without it, and that no other host reference is. The add dialog has a select for each, picked when there's one choice; with none, every place is dimmed with "Add a spark_master first…". Documented in networks/README.md's form hints and the host-types skill.
- **D0.5**: **Add to the draft** of a VM selects it, so its panel opens.

Phase 0 checked in the real UI (2027-01-01): the UI server on 127.0.0.1 over a throwaway copy of the test fixtures, with a stand-in Proxmox and a throwaway account, driven in headless Chrome over its DevTools protocol. On `lab`, with no `spark_master`, **Add spark_worker…** offered nowhere, saying "Add a spark_master first". A `spark_master` added opened its panel. The worker's dialog then had **Cluster** set to it, and the worker was added without a problem, its panel opening. A webserver added on the router's address made two problems. The bar listed both, each linking to the webserver's panel, which listed them. Its card had the **PROBLEM** mark, and on **Hosts and connections** its row had "2 problems", the bar's link opening that row.
- **S1.1**: `ui/server/structure.py` (its own module, which the editor imports): `structure_diff`, `LIST_KEYS` and the entries' labels. `editor.apply` resolves selectors (`editor.resolve`) for every op, `yaml` included; a `delete` by a selector that names nothing is a no-op, one that names two items an error. Settled while building: `LIST_KEYS` follows the checks' key sets, so `uses_ignore` is by `host` alone and `data_disks` by `mount` (they have no `name`); a test keeps every identity key in its list's key set. A list whose items can't all be named (a data disk without `mount`) is matched by value.
- **S1.2**: the preview's `changes.structure` (`editor.structure_changes`), with application settings files' entries under `["app_settings", host, …]`, labelled "<host>: application settings …". Settled while building: `hosts_changed` keeps its own code rather than being derived, since it must still answer for files whose hosts can't be matched by name (two with one name, say), where the structural diff falls back to positions. A test checks that the two agree on adds, removes, changes, reorders and the network block. In the front end, `Change.path` takes selectors (`PathPart`), and `StructureEntry` is typed.
- **S1.3**: a save's commit message has the structural diff's labels as its body (`editor.commit_message`): the network's first, then each host's together, its application settings with it, at most 30 lines, the last saying how many more. The preview serves the whole message as `message`.
- **S2.1**: Review and save… has **What changes**: the network's entries, then each host's under its name, adds in green and removals in red (the labels' own + and −). The diff is folded under it, open only when there are no entries. The grouping is the pure `ui/web/src/structure.ts`, with tests. Checked in the browser: a port changed in postgres's form showed as "postgres · settings.port 5432 → 5433".
- **S2.2**: the host panel's **Unsaved changes here**, above its tabs: its entries (its application settings' too), each with **Revert**, which applies `inverseOf(entry)` as a new edit. A changed value is set back, an added one deleted, a removed key set again; a removed list item is appended back, since there's no insert (its button's title says so); a move has no revert. Checked in the browser: with postgres's port and VM ID changed, reverting the port left the VM ID's change, and Undo still had both steps.
- **S2.3**: each mark on a card has a tooltip: an edited host's says how many changes and the first three ("2 unsaved changes: vm_id 112 → 119; settings.port 5432 → 5433"), a problem's its messages, a new host's that it isn't saved. Checked in the browser.
- **C3.1**: `ui/web/src/commands.ts` (`Command`, `describeCommand`, `withHostSelectors`, tested), and `Step { doc, commands, label, at }` in draft.tsx, whose stacks now hold steps; undo and redo move a step between them with the draft from its other side. Settled while building: rather than change every caller, `draft.change` turns `["hosts", <index>, …]` into `["hosts", {name}, …]` before queueing, from the draft the caller read the index from, so the palette's, the forms' and the panels' changes all go out by name; a host without a name, or whose name two hosts share, keeps its index. A host renamed by an edit still in the queue is named as it will be (`renamed`, cleared when the queue empties). Checked in the browser: phase 0's and S2.2's checks again, and a rename and a VM ID change sent together both landed on the renamed host.
- **C3.2**: `UndoControls` in draft.tsx, on the network page's draft bar and the Editor page: Undo and Redo say what they take back or do again ("Undo: postgres: settings.port → 5434"), and **History** lists "The file as saved", every step with its time, the current one marked "now", and the undone ones after it. Picking one goes back or forward to it (`draft.goBack(n)`, n steps through the queue). Checked in the browser: three edits, back to the first, then forward to the last.
- **C3.3**: the draft, its steps and the file's hash it was made on are kept in the tab's `sessionStorage` (`nixlab.draft.<network>`, at most 100 steps each way) after every preview while it has changes, and taken out when it has none, is saved or is discarded. Loading the file carries a kept draft on when its hash is the file's; otherwise the draft is moved to `nixlab.draft.<network>.stale`, so the file's own edits don't write over it, and a notice on the draft bar and the Editor says so, with **Drop it**, until C4.2 can rebase it. **Discard** is now `draft.discard`, which forgets the kept draft too. Checked in the browser: two edits on the network page were in the Editor, with their undo, and still there after a reload; with the file changed on disk, the reload kept the draft aside and offered to drop it.
- **C4.1**: `POST /api/networks/{name}/rebase` (`ui/server/rebase.py`, for viewers too, as it writes nothing) with `{base_text, base_apps, steps}`, each step its commands and the draft before it, as the undo stack keeps them. Settled while building: a change conflicts when the value at its path in the text it's replayed on isn't what it was in the draft before its step, unless the change leaves it the same, so a conflict is found by value at any path rather than by matching the two sides' paths; a change whose path names nothing any more conflicts (reason `gone`), except a delete; an append conflicts only when its list is gone. A conflicting change is left out, so the disk's value stays. Typed steps merge with `git merge-file`; an application settings file typed as a whole, or moved, conflicts when it changed on disk. The answer has the text and application settings files, how many steps replayed cleanly, each conflict with its step, kind, path, both values and the change itself (for Keep mine), theirs as a structural diff, and the disk's hashes.
- **C4.2**: `ui/web/src/Rebase.tsx`: **Replay your changes on it…** on a save refused because the file changed on disk (the save's 409 now says `reason: changed_on_disk`, so a refusal for a busy network doesn't offer it), and **Replay it on the file…** on a kept draft's notice, which moved here from draft.tsx. The dialog shows what changed on disk, how many steps replayed cleanly, and each conflict with both values and **Keep theirs** (the default) or **Keep mine**; one that can't be made any more (its host is gone, or typed YAML that doesn't merge) says it's left out. **Use this draft** makes the result the draft on the file as it is now (`draft.adopt`): the disk's texts become its base, the undo stack one step back to them, and each Keep mine a new edit. The draft keeps the files it was made on (`baseText`, `baseApps`, in the kept draft too) to send with the replay. Settled while building: the dialog stops its close event, which React otherwise passes on to the review drawer it opens from. Checked in the browser: with postgres's port and VM ID edited and the port and DHCP lease changed on disk, the save was refused, the replay kept the VM ID, Keep mine the port, and the save wrote all three; and a kept draft from before another change on disk was replayed from its notice after a reload and became the draft.
- **C4.3**: `ui/README.md` (Topology: History, the draft's problems and marks, the add dialog's required hosts, **Unsaved changes here**, one draft per network in a tab; Review: **What changes**, the commit body, replaying a refused save), the ui-frontend skill (changes through the draft, the structure and problem helpers, nested dialogs) and the d3-network-diagram skill (drawing a draft with problems, marks' tooltips, required hosts). networks/README.md and the host-types skill got `x-required` with D0.4.

Done 2027-01-01: every story.

## 1. The report: a spark worker that can't be seen or fixed

Dropping a `spark_worker` on the LAN of `spark-home` and clicking **Add to the draft** showed:

> Unsaved changes to /var/lib/nixlab/networks/spark-home.yaml · add spark-w1 · 1 problem, fix it to save

The worker didn't appear on the topology or in **Hosts and connections**, so it couldn't be selected to fix, and nothing said what the problem was. Four separate faults combine here:

| # | Fault | Where |
|---|---|---|
| F1 | The add dialog for a VM asks only for name, VM ID, address and data disk, never for settings the checks require. A `spark_worker` needs `settings.cluster` (its `spark_master`), so it's invalid as soon as it's added. The same is true of every cluster member in `CLUSTER_RULES` (`k3s_agent`, and `spark_driver` unless it runs on Kubernetes), and of a `gitea_runner` when the network has more than one gitea. | `DropDialog` in [Palette.tsx](../../ui/web/src/diagram/Palette.tsx), `required` at line 170; `check_clusters` in [network_config.py](../../plugins/filter/network_config.py) |
| F2 | The draft bar counts problems but doesn't list them. The list only appears in **Review and save…**. | `DraftBar` in [App.tsx](../../ui/web/src/App.tsx) |
| F3 | A draft with problems isn't drawn: `useDraftDiagram` skips the preview while `!valid`, the server's `diagram/preview` answers 409, and the map shows the saved file. The note saying so is small, muted and below the bar. | `useDraftDiagram` in App.tsx; `diagram_preview` in [app.py](../../ui/server/app.py) |
| F4 | **Hosts and connections** is built from the same saved diagram, so the new host is missing there too. The only ways out are Undo, Discard, or the Editor page, which has a draft of its own (`useDraft` is called separately in Editor.tsx and App.tsx), so the edit doesn't follow you there. | App.tsx, Editor.tsx |

Until phase 0 lands, the workaround is **Discard**, then add the worker from the Editor page's Form tab and set **cluster** to the network's `spark_master`. If `spark-home` has no `spark_master` yet, add that first.

## 2. What exists

- **Changes** (`Change` in [api.ts](../../ui/web/src/api.ts)): `{op, path, value}`. Paths use list indexes, such as `["hosts", 2, "settings", "port"]`.
- **Preview** (`POST /api/networks/{name}/preview`): applies the changes to the given text and returns the new text, data, `hosts_yaml`, `blocks_yaml`, the disk file's hash, a unified `diff`, the commit `summary`, `changes: {network, hosts: {add, remove, change}, app_settings}`, and the checks (`errors`, `other_errors`, `warnings`, `valid`).
- **Undo** (draft.tsx): `past` and `future` stacks of `Doc`. Edits run one at a time through a promise queue. Typing in the YAML tab makes one step per 450 ms pause. Undo and redo send a whole earlier `Doc` back through the preview.
- **Save** (`POST /api/networks/{name}/save` with `base_hash`): refused when the file on disk no longer has that hash, when the draft has errors, or while a run uses the network.
- **Problems on entries**: the host settings lists (proxy, expose, reach) already match the checks' messages to their entries, so some path-to-problem mapping already exists in the front end.

## 3. Design

### 3.1 Problems you can see and reach (phase 0)

- **The draft bar lists the problems.** Each problem gets a line, with up to five shown and then "and N more", opened in Review. A problem that names a host (`host <name> (network <net>)`, the checks' own form) links to that host: a click selects it and opens **Host settings**.
- **An invalid draft is still drawn.** The server builds the diagram model of a draft even when the checks fail, as far as it can (decision 3), and returns it with `problems: {host_id: [messages]}`. Each card with a problem gets a red **problem** badge, and its panel lists the problems above the form. The server falls back to the saved diagram only when no model can be built at all (the YAML doesn't parse, or `network:` is broken). The note then says so as a warning notice, not in muted text.
- **Hosts and connections** uses the draft's diagram when there is one, as the topology does.
- **The add dialog asks for required settings.** For a VM type, the dialog shows every setting the type needs before it can pass the checks. Schemas mark these with `"x-required": true`, or with a list of conditions where it depends on the network (decision 4). A host reference (`x-host-ref`) is a select of the network's hosts of that type. When there's exactly one, it's picked for you. When there are none, the palette item is dimmed with the reason ("Add a spark_master first"), as targets that can't take an item already are. `targetsFor` and `changesFor` in [drop.ts](../../ui/web/src/diagram/drop.ts) gain the cases, with Vitest tests.
- **The new host is selected** once it's added, so its panel (and any problem) is in view.

### 3.2 The structural diff (phases 1 and 2)

`editor.structure_diff(old_text, new_text)` in ui/server/editor.py returns a list of entries:

```json
{ "path": ["hosts", {"name": "postgres"}, "settings", "port"],
  "kind": "change",            // add | remove | change | move
  "old": 5432, "new": 5433,
  "label": "postgres: settings.port 5432 → 5433" }
```

- **Matching by identity.** `hosts` items are matched by `name`. Lists of mappings with a known key are matched by it: `proxy` by `name`, `expose` by `name` or then (`port`, `proto`), `reach` by (`host`, `port`, `proto`), `uses` by `host`, `data_disks` by `name` or `mount`, the VPN's `peers` by `name`, `tools` by (`kind`, `name`). Other lists are compared by index, with a longest-common-subsequence pass so one insertion doesn't show as every later item changed. The keys live in one table (`LIST_KEYS`) that a test keeps in step with the schemas.
- **Granularity.** A scalar change is one entry. An added or removed mapping is one entry holding the whole value, not one entry per key. An item whose identity key is the same but whose position changed is a `move`.
- **Paths with selectors.** A path element may be `{"name": "postgres"}` (or `{"host": …, "port": …}`) instead of an index. The same form is used by the command log (3.3), so a diff entry and a command point at things the same way.
- **Application settings files** get the same diff, under `["app_settings", <host>, …]`.
- **Served** in the preview response as `changes.structure`. `hosts_changed` stays as it is and is now derived from it (a test checks they agree).

Where it's shown:

- **Review and save…**: under each added, removed or changed host, its entries as a short list ("settings.port 5432 → 5433", "+ proxy grafana (port 3000)"). The unified diff stays below, folded.
- **The host panel**: a **Draft changes** line listing that host's entries, each with a revert button that applies the inverse of that one entry (set the old value, or delete what was added). Reverting one entry is a new undo step, not an undo.
- **Commit messages**: the first line stays `change_summary`'s. The body lists the entries, grouped by host, up to 30 lines.
- **Cards**: the "changed" mark's tooltip says how many entries changed.

### 3.3 The command log (phase 3)

Each undo step keeps how it was made as well as the snapshot:

```ts
interface Step {
  doc: Doc;                 // the draft before it, as today: what undo restores
  commands: Command[];      // what made it
  label: string;            // "Add spark-w1", "postgres: settings.port → 5433", "Edit YAML"
  at: number;               // time, for the history list
}
type Command =
  | { kind: "changes"; changes: Change[] }                     // from forms, the palette, the panels
  | { kind: "app"; host: string; changes: Change[] }           // application settings
  | { kind: "text"; from: string; to: string }                 // YAML typed, or a raw app settings file
  | { kind: "app_text"; host: string; text: string | null }
  | { kind: "move_app"; from: string; to: string };
```

- **Labels** come from the commands (`describeCommand` in a new pure module `ui/web/src/commands.ts`, with tests), or from the structural diff between the step's `doc` and the next one when the commands can't say (raw text).
- **The draft bar's Undo and Redo** get tooltips with the label ("Undo: add spark-w1"), and a **History** menu lists the steps. Picking one undoes or redoes back to it.
- **Stable paths.** Commands from forms and the palette use selector paths (`["hosts", {"name": "spark-w1"}, …]`) rather than indexes, so they mean the same thing after other edits. `editor._walk` resolves selectors. An index path still works, for the YAML tab's `yaml` change and for old clients.
- **Drafts across pages.** The log is kept with the draft in `sessionStorage`, keyed by network and base hash, so the network page and the Editor share one draft and a reload doesn't lose it (decision 6). A stored draft whose base hash isn't the file on disk is offered as a rebase (3.4), never applied silently.

### 3.4 Rebasing a refused save (phase 4)

When a save is refused because the file on disk changed (someone else saved, or a sync pulled commits), the UI replays the draft on the new file instead of making you start again:

- `POST /api/networks/{name}/rebase` with `{base_text, commands}`. The server reads the file on disk and computes `structure_diff(base_text, disk)`, which is *theirs*. It then applies each command to the disk text in order.
- A command **conflicts** when its path resolves to nothing on disk (the host was removed there), or when it touches a path *theirs* also changed to a different value. A `text` command can't be replayed: it's applied as a three-way merge of `from`, `to` and the disk text (`git merge-file` semantics, line-based), and conflicts if that doesn't merge cleanly.
- The answer holds the rebased text, the commands that applied, and the conflicts, each with both sides' values. It doesn't write anything.
- The review then shows "The file changed on disk since you started: N of your changes were replayed on it", with *theirs* as a structural diff and each conflict with **Keep mine** / **Keep theirs**. Saving goes through the usual save, with the new base hash.
- A draft with no conflicts still has to be reviewed, never saved automatically, since the checks may fail on the combination.

## 4. Stories

One commit per story, pushed, in this order. Each story's checks are the Python suite (`scripts/run-tests.sh`), Vitest and `npm run build` for ui/web. Nothing here deploys, so no story needs a live test.

### Phase 0: problems you can see and reach

- **D0.1 The draft bar lists its problems.** A pure `problemHost(message, network)` (in `ui/web/src/problems.ts`, with tests) finds the host a check's message names. `DraftBar` lists up to five problems, then "and N more" (which opens Review). A problem that names a host is a button that selects it.
  *Done when* a draft with a problem shows what it is in the bar, and clicking it opens that host's panel.
- **D0.2 An invalid draft is drawn.** The server's diagram of a draft no longer needs the draft to pass the checks. It builds the model when the file parses and its `network:` block can be read, and answers with `problems: {host_id: [messages]}`. It answers 409 only when no model can be built. The front end draws it, marks cards that have problems with a **problem** badge, and lists the problems in the host panel. The fallback note becomes a warning notice.
  *Done when* the new host of an invalid draft is on the map with a badge, its panel lists its problem, and server tests cover a draft with one bad host.
- **D0.3 Hosts and connections shows the draft.** The host table and the traffic list use the draft's diagram when there is one.
  *Done when* the new host is in the table, and its row opens its panel.
- **D0.4 The add dialog asks for required settings.** The schemas response includes, per type, the host references it must set: cluster members from `CLUSTER_RULES` (`members`, `members_unless`), and `x-required` ones in the schemas (`gitea_runner.gitea`, required when there is more than one gitea). The dialog shows each as a select of the network's hosts of that type, picked when there's only one. With none, the item's targets are dimmed with "Add a <type> first". `changesFor` puts the value in `settings`.
  *Done when* a `spark_worker` dropped on a network with one `spark_master` is added valid, and tests cover the server's list and `targetsFor`/`changesFor`.
- **D0.5 A new host is selected.** After **Add to the draft**, the host is selected and its panel open.
  *Done when* adding a VM opens its panel.

### Phase 1: the structural diff on the server

- **S1.1 `structure_diff` and selector paths.** `editor.structure_diff(old, new)` with `LIST_KEYS`, and selector path elements (`{"name": …}`) in `_walk` and `apply`.
  *Done when* tests cover reordered hosts (moves, no changes), an inserted proxy route, a removed data disk, a comment-only edit (no entries), and `set`/`delete` by selector.
- **S1.2 The preview serves it.** `changes.structure` in the preview response, with the application settings files' entries under `["app_settings", host, …]`. `hosts_changed` is derived from it.
  *Done when* the existing preview and summary tests pass unchanged, and a new test checks `changes.structure`.
- **S1.3 Commit message bodies.** The save's commit message has the entries as its body, grouped by host, at most 30 lines.
  *Done when* a test of a save's commit message shows them.

### Phase 2: the structural diff in the UI

- **S2.1 The review lists each host's changes.** Under each host in Review and save…, its entries. The unified diff is folded below.
  *Done when* the review of a changed port shows "settings.port 5432 → 5433".
- **S2.2 Draft changes in the host panel.** The host panel lists its entries, each with a revert that applies `inverseOf(entry)` (pure, tested) as a new step.
  *Done when* reverting one entry leaves the others, and Vitest covers `inverseOf`.
- **S2.3 The changed mark's tooltip.** A changed card's mark says how many entries changed.

### Phase 3: the command log

- **C3.1 Steps keep their commands.** `ui/web/src/commands.ts` (`Command`, `describeCommand`, tested), and `Step` in draft.tsx. The palette's and the host lists' changes use selector paths for hosts.
  *Done when* each undo step has a label and its commands, and the existing draft behaviour is unchanged.
- **C3.2 Undo labels and history.** Undo and Redo say what they undo, and a **History** menu lists the steps, going back or forward to one.
- **C3.3 One draft across pages.** The draft, its steps and its base hash are kept in `sessionStorage` per network, so the network page and the Editor share it and a reload keeps it. A stored draft whose base hash isn't the disk's is offered for rebasing (C4.2) and not applied, until then as "Discard it, or rebase it (coming)".
  *Done when* an edit on the network page is there in the Editor, and after a reload.

### Phase 4: rebasing

- **C4.1 The rebase endpoint.** `POST /api/networks/{name}/rebase` with `{base_text, commands}`: replays on the disk's text and answers with the text, what applied and the conflicts. Nothing is written.
  *Done when* tests cover a replay with no overlap, a conflict on one key, a host removed on disk, and a typed step that merges and one that doesn't.
- **C4.2 Rebasing in the review.** A save refused because the file changed, or a stored draft on a stale base, opens the rebase view: theirs as a structural diff, and each conflict with **Keep mine** / **Keep theirs**. The result is a draft on the new base, saved the usual way.
- **C4.3 Docs.** `ui/README.md` (problems on the map, draft changes, undo history, one draft across pages, rebasing) and the ui-frontend and d3-network-diagram skills.

## 5. Decisions

| # | Question | Recommendation | Alternative |
|---|---|---|---|
| 1 | Undo by inverse commands or by snapshots | keep snapshots: an inverse of `delete` or of a `yaml` replacement would have to bring back comments and layout, which ruamel doesn't give cleanly, and typed YAML has no inverse. Files are a few KB, so the extra memory is small | inverse commands: smaller steps, but fragile with round-trip YAML |
| 2 | Where the structural diff runs | the server, beside `apply`, with the checks and ruamel's data | the browser, on the preview's `data`: no round-trip, but a second implementation of list matching to keep in step |
| 3 | Drawing an invalid draft | build the model as far as it can, with errors per host, and fall back to the saved diagram only when nothing can be built | draw the saved diagram plus "ghost" cards for added hosts in the browser: simpler, but changed settings wouldn't show |
| 4 | How schemas say a setting is required | `x-required: true`, or a list of conditions (`{"hosts_of": "gitea", "more_than": 1}`) for the ones that depend on the network, with a test against the checks | JSON Schema's `required`: but the schemas are also used to validate files where the checks, not the schema, decide |
| 5 | Selector paths | `{"name": …}` (or the list's identity keys) as a path element, accepted by `apply` and `_walk`; index paths kept | name-only string paths (`hosts[postgres]`): shorter, but needs parsing and escaping |
| 6 | Keeping drafts across pages and reloads | `sessionStorage`, per tab, keyed by network and base hash; stale ones offered as a rebase | on the server, per account: survives browsers and machines, but a draft then needs its own lifecycle and cleanup |
| 7 | Rebasing typed YAML | three-way line merge of the step's `from`, `to` and the disk text | refuse to rebase a draft with any typed step: simpler, but typing is common |
