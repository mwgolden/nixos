---
name: ui-frontend
description: How to design and build pages for the nixlab web UI in ui/web (React 19, TypeScript, Vite, d3 for the topology, one hand-written stylesheet) - its visual language, CSS tokens and component classes, page and data-loading patterns, role gating, guarded destructive actions, and how to check a change. Use when adding or changing a page, component, form, table, dialog, status display or style in ui/web/src, when designing a new admin screen, or when reviewing the UI's look, states or accessibility.
---

# The nixlab web UI

This is an admin console for a few trusted operators. They use it to see their networks and hosts, edit network files, start playbook runs and watch them, and do a few dangerous things on purpose. It should look calm, dense and plain, and every page should say exactly what happened. Choose clarity over decoration. Don't add hero sections, gradients, illustrations, animation beyond small transitions, or marketing copy.

What it does, its roles and its security rules are in [ui/README.md](../../../ui/README.md). Read it before you add a feature.

## Stack

- React 19, TypeScript (`strict`, `noUnusedLocals`), Vite, and the d3 modules `d3-zoom`, `d3-selection` and `d3-shape` for the topology. **There is no component library, CSS framework, router or state library.** Don't add one, or any other npm dependency, without asking the user.
- One stylesheet, [ui/web/src/styles.css](../../../ui/web/src/styles.css), with a `/* Page name */` comment heading each section. Put new styles under the section for their page, or with the shared ones near the top. Don't use CSS modules, inline `style` objects for anything reusable, or CSS-in-JS.
- One file per page in `src/` (`Releases.tsx`, `Template.tsx` and so on). Small shared pieces have their own file (`Role.tsx`, `Destroy.tsx`, `Repo.tsx`).
- Each file starts with a comment saying what it is, and which server module it talks to when that helps.

## Visual language

### Tokens

Use the CSS variables, never raw colours. Each one is defined twice, under `:root[data-theme="light"]` and `:root[data-theme="dark"]`. The UI is dark only for now: `index.html` sets `data-theme="dark"`, with no switch. The light values are kept so light mode can come back, so **a new token still needs both values**, with about the same contrast, and its text or mark pairs belong in `scripts/contrast.mjs`, which `npm run build` runs: the build fails under 4.5:1 for text or 3:1 for marks.

| Token | For |
|---|---|
| `--bg`, `--surface`, `--border` | page, cards, tables and inputs, and their outlines |
| `--text`, `--muted` | body text, and secondary text such as labels, hints and timestamps |
| `--accent` | links, the current selection, focus, and a running state |
| `--ok`/`--ok-bg`, `--warn`/`--warn-bg`, `--bad`/`--bad-bg` | outcomes: passed, changed or needs attention, failed or dangerous |
| `--run`, `--stop`, `--missing` | VM state: running, stopped, not deployed |
| `--code-bg`, `--mono` | code, YAML, IDs and file names |
| `--map-*`, `--zone-*`, `--edge-*` | topology only: the map's own palette, scoped to `.network-graph` (see the `d3-network-diagram` skill) |

**Colour carries meaning.** Green means OK, amber means changed or a warning, and red means failed or destructive. Don't use them for decoration. Always pair a colour with text or a shape, such as a badge label or a dashed outline for a missing VM, so the state reads without colour.

### Type and spacing

- `system-ui` at 15px/1.5. `h1` 1.6rem, `h2` 1.1rem, `h3` 0.95rem. `.small` and `.muted` handle secondary text.
- Names, IPs, VM IDs, paths, tags and hashes go in `<code>` or `--mono`. Numbers that line up in columns get `font-variant-numeric: tabular-nums` (`td.num`, `.facts dd`).
- Radii: 6px for controls, 8px for notices and tables, 10–12px for cards and dialogs, 999px for badges and switches.
- The page width is `.shell` (1600px max, the same on every page). Gaps are in the 4/6/8/10/12/14/16/18/24/28px range already in use. Copy a nearby value rather than inventing a new one.

### Component classes

Reuse these before writing new CSS:

| Need | Use |
|---|---|
| Page title row with buttons | `.page-head`, with `.lede` for the one-line explanation under it |
| A section with tools on the right | `section` > `.section-head` + `.section-tools` |
| Grid of things to open | `.cards` > `a.card` (`.card-head`, `.card-note`) |
| Label/value pairs | `dl.facts` (`.facts.wide` for long labels) |
| A short state | `.badge.ok`, `.badge.warn`, `.badge.bad` or `.badge.run`, or `.dot.state-*` before a name |
| Messages | `.notice.error` / `.notice.warn` / `.notice.ok-notice`; a list of them goes in `.messages`; `.inline-messages` goes inside a form |
| Tables | `.table-wrap` > `table`. `td.num`, `td.wrap`, `td.row-actions`, `tr.selected` |
| Forms | `.field-grid` > `.field` (a `label` in mono with the setting's name, then the input, then a `small` hint) |
| Buttons | plain `button`; `button.danger` for anything destructive; `.small-button` in tables; `a.button-link` for a link that looks like a button; `.actions` for a row of them |
| Tabs | `.tabs` with `button[aria-selected]`, or `a.tab-link[aria-selected]` when each tab has its own route (Admin, Templates) |
| A step page (a change shown in groups before it's written, then a release) | `.step-page` with `.group-card` (`.warn-group` for the group that needs a choice, `.group-head`, `.group-row`, `.choices` > `.choice` radios), `.step-actions` for its buttons, and `ReleaseSteps` from `ReleaseSteps.tsx` after the save (Templates: `MakeDefault.tsx`, `MoveHosts.tsx`) |
| What needs attention, in order | `.attention` (`.attention-head`, `.attention-steps` > `.attention-step` with `.step-number`, `.step-text`, `.step-action`), and `.quiet-card` for a lesser notice with its own buttons |
| Code and output | `pre.yaml`, `pre.snippet`, `pre.output`, `pre.diff` (`.add`, `.del`, `.hunk`) |
| Modal | the native `<dialog className="confirm">` with `showModal()`, or `.overlay` > `.dialog-box` for big content |

## Pages and data

- **Routing is the URL hash.** `useRoute()` in `App.tsx` splits `#/a/b`. To add a page, add a branch in `App`'s `<main>`, a nav link with `aria-current="page"` when active, and update the comment above `useRoute` that lists the routes.
- **All server calls go through [api.ts](../../../ui/web/src/api.ts).** Add a typed function there, with an interface matching the FastAPI response in `ui/server/app.py`. Don't call `fetch` from a page. `request()` sends the cookie, throws `ApiError`, and fires `SIGNED_OUT` on a 401, which takes the user back to the login page.
- **Load with `useLoad`** (in `App.tsx`), which gives `{ data, error, loading, reload }`. **Every page handles four states:**
  - **Loading:** a `muted` "Loading…". Don't clear data that's already on screen when reloading.
  - **Error:** `<Failure error={error} />` or a `.notice.error` with `role="alert"`, saying what failed and what to do.
  - **Empty:** a sentence saying why it's empty and how to fill it, such as "No releases yet. Make one from the branch's head." Never leave the page blank.
  - **Data**
- **Live data:** use `EventSource` for a run's output (`api.streamUrl`), and `setInterval` with cleanup for status. OpenBao health is polled every 30s and the runs list every 3s. Don't poll faster, and stop polling when the component unmounts.
- After a change succeeds, `reload()` and show the result in a notice. Don't update local state optimistically.

## Roles and dangerous actions

- **Hide what the role can't do** with `useCan("operator")` or `useCan("admin")` from `Role.tsx`. This only shapes the page. The server enforces it (`ui/server/access.py`). **A new action needs its server-side check and a test in `tests/test_ui_*.py`**, not just a hidden button.
- **Destroying VMs, rebuilding the template, and other irreversible admin actions** follow the existing flow:
  1. The button is `button.danger`, disabled until the header's **Allow destroy** switch (`DestroyArmed`) is on, with `title={DESTROY_OFF_TITLE}` while it's off.
  2. `ConfirmDialog` from `Runs.tsx`: type the name, plus a fresh TOTP code when the session asks for one. The safe button comes first and says what you keep ("Keep it"). The dangerous one names the action ("Destroy lab").
  3. Turn the switch off again once the action starts.
- **Secrets never reach the browser**, except through the guarded showings: the Secrets tab's **Show…** and a VPN peer's **Client file…** with a key the deploy made, both for admins, with a fresh code, logged in `ui-state/secrets.log` without the values, `Cache-Control: no-store`, and kept only in the dialog's state. Unseal keys, tokens and `init.json` stay on the server. Passwords and TOTP codes go to the server once and are never stored in state longer than the form needs them. Don't log responses to the console.
- Destructive or account-changing admin actions can ask for a fresh TOTP code (`autoComplete="one-time-code"`, `inputMode="numeric"`). By default the login's code counts for the session (`LOGIN_STEPS_UP` in `ui/server/access.py`), and `/api/session` says `asks_code: false`: show a code field only when `useAsksCode()` (`Role.tsx`) is true, and don't require one otherwise.

## Writing on the page

Write in the same voice as the READMEs: short, plain sentences that say what is true and what to do.

- **Buttons** are verbs with their object: "Deploy host", "Make release", "Unseal".
- **Errors** say what happened, why if it's known, and what to do: "nats.yaml changed on disk since you opened it. Reload to see the new version." Show the server's message, not just the status code.
- **Disabled controls** carry a `title` saying how to enable them. Where a control is locked as a rule rather than for a moment (Allow destroy off, a kept ISO), also say why in `.muted.small` text beside it, or put that text in its place.
- **Don't** use exclamation marks, "Oops", "Successfully", or jargon the user didn't write. Name hosts as `<network>.<host>` when it could be ambiguous.

## Accessibility

- Use real elements: `button` for actions, `a` for navigation, `label` around or linked to every input, native `dialog`, and `details`/`summary` for collapsible parts.
- Use ARIA where the codebase already does: `aria-current="page"` in the nav, `role="switch"` with `aria-checked`, `aria-selected` on tabs, and `role="alert"` on errors that appear after an action.
- Keep the keyboard working. Dialogs focus their first input (`autoFocus`), Esc closes them (`onCancel`), and Enter submits.
- Check contrast for new colour pairs in **both** themes (aim for WCAG AA, 4.5:1 for text).
- Wide tables go in `.table-wrap` so they scroll rather than break the layout. Check the page at about 400px wide.

## Topology, panel, drafts and runs

- The topology is SVG drawn by React from `network_diagram_model`, in `src/diagram/` (`NetworkGraph.tsx`, `layout.ts`, `state.ts`); d3 only zooms and pans. The `d3-network-diagram` skill covers it, the host panel (`HostPanel.tsx`), the DMZ's and VPN's panels (`DmzPanel.tsx`, `VpnPanel.tsx`, `PartPanel.tsx`), the palette and drag and drop (`Palette.tsx`, `drop.ts`, `Workbench.tsx`). Its look is the `.g-*` classes under `/* Topology */` in `styles.css`. Layout and grouping come from the server's model: change those in `plugins/filter/network_diagram.py`, with its tests (`tests/test_diagram.py`).
- Form controls come from the schemas in `src/forms.tsx` (`HostFields`, `Field`), with the `x-` hints described in networks/README.md. Edits go through a draft (`useDraft` in `src/draft.tsx`): queued previews, undo and redo, save. Never build YAML in the browser.
  - Every edit is a `Change` (`set`, `delete`, `append`, `yaml`) through `draft.change` or `draft.changeApp`, never a text edit of your own: `draft.change` names hosts by selector (`["hosts", {name}, …]`, `withHostSelectors` in `src/commands.ts`), records the step's commands and label (`describeCommand`) for Undo, Redo and History (`UndoControls`), keeps the draft in the tab's session storage, and lets a refused save be replayed (`src/Rebase.tsx`). Use `draft.discard`, not `draft.load`, for a Discard button: it forgets the kept draft too.
  - What a draft changes, path by path, is the preview's `changes.structure` (`ui/server/structure.py`); group and word it with `src/structure.ts` (`groupEntries`, `hostEntries`, `entryText`), and undo one entry with `inverseOf`. Its problems name their host as `host <name> (network <net>): …`: `parseProblem` in `src/problems.ts` finds it.
  - A dialog opened from inside another `<dialog>` stops its `close` and `cancel` events (`e.stopPropagation()`): React passes them on to the outer one, which would close too.
- Saving goes through the review drawer (`src/Review.tsx`), which also takes a change to a release and a deploy. Runs open in the run console (`src/RunConsole.tsx`, `useStartRun` in `Runs.tsx`).
- Admin screens are tabs of `src/Admin.tsx` (`#/admin/<tab>`).

## Checking your work

1. `cd ui/web && npm run typecheck`, `npm test` (Vitest, the `*.test.ts` files) and `npm run build`, which runs the contrast check (`scripts/contrast.mjs`) first. Without npm, run the same commands in the `node:22` image, as `ui.sh` does.
2. Server and API tests: `.venv/bin/python -m unittest discover -s tests`. The tests whose names start `test_ui_` cover the server side of the UI.
3. See it. Start `./ui.sh` and run `npm run dev` in `ui/web`, then open `http://127.0.0.1:5173/`. The `run` skill can help. Check:
   - light and dark mode
   - about 400px wide
   - the loading, empty and error states, for example by stopping the server
   - each role: log in as a viewer and confirm the operator and admin controls are gone
4. **Don't start runs, deploys, destroys or unseals from the page to test it** unless the user says to. The UI drives real Proxmox VMs and OpenBao.
