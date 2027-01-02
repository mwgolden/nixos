# Plan: checks the web UI runs by itself

Today the UI learns about a problem only when someone opens the page that shows it, or starts a run that trips over it. Four things run on a schedule:

- OpenBao's health, every 30 seconds, from the browser ([OpenBao.tsx](../../ui/web/src/OpenBao.tsx));
- the Templates badge, every 10 minutes, from the browser ([App.tsx](../../ui/web/src/App.tsx));
- three daily timers on the UI machine ([ui-host/configuration.nix.j2](../../ui-host/configuration.nix.j2)): `nixlab-ui-cert`, `nixlab-pin-check` and `nixlab-openbao-tokens`.

Proxmox is read only when a page asks, and the server reuses its last answer for 15 seconds (`max_age` in [proxmox.py](../../ui/server/proxmox.py)). Nothing looks at the proxy's sites, at whether deployed services still answer, at the network repository's remote, at Proxmox's storage, at OpenBao's backups, at certificate lifetimes, at saved changes nobody has deployed, or at when the UI was last backed up.

This plan adds nine checks, built on one shared runner:

| Epic | Check | How often | Reaches |
|---|---|---|---|
| E0 | The check runner, its record, the API, the header's list and the Admin tab | | |
| E1 | Proxmox state: VMs stopped or gone, VMs no file names, moves not run | 1 min | Proxmox API |
| E2 | The proxy's sites: answering, certificate valid, days left | 10 min | HTTPS to routers' WAN addresses and home proxies |
| E3 | `verify-network`, nightly, for the networks it's turned on for | daily | every host of those networks, over SSH |
| E4 | The network repository: remote ahead or behind, release behind, problems in the branch | 15 min | the repository's remote |
| E5 | Proxmox storage and old move snapshots | 1 h | Proxmox API |
| E6 | OpenBao backups: each one's newest snapshot | 1 h | files in `secrets/` |
| E7 | CA lifetimes: roots, intermediates, the UI's own certificate | daily | files in `secrets/` and `ui-state/` |
| E8 | Saved, not deployed: hosts whose entry or application settings changed since their last deploy | 15 min | the repository and the runs' records |
| E9 | The UI's own backup: days since the last download, and whether `secrets/` changed since | 1 h | files in `ui-state/` and `secrets/` |

**Ground rules.**
- Every check is read-only. None changes a VM, Proxmox, OpenBao or a file the user edits. The only things they write are their own records in `ui-state/`. The single exception is C6.4, a backup, which writes a new file to `secrets/` and changes nothing in OpenBao. It waits for decision 6.
- Nothing here runs against the agent-developer network or VMs 301–310: tests use fixtures and throwaway test networks. `verify-network` (E3) is off for every network until it's turned on for that one.
- **Live** stories reach something real: Proxmox, a running network, the UI machine. They are marked **live**, and each one waits for a go-ahead before its live part runs. Everything else is code and tests.
- Each story is one commit, with its tests and its docs, and ends with everything working as before or better.

## Progress

Started 2027-01-02. Every decision in section 6 was accepted as recommended (2027-01-02). The live stories (C2.5, C3.5, C6.4 and the UI machine) still wait for a go-ahead each.

Done:
- C0.1 (2027-01-02): `ui/server/checks.py`, `Check` and `Store`, with `tests/test_ui_checks.py`. A check's `run(state)` returns `(items, state)`; the state is what its next run is given.
- C0.2 (2027-01-02): `Scheduler` in `checks.py`, started from the app's lifespan with `run_checks` (default `NIXLAB_CHECKS=on`); `create_app(checks=[...])` takes the list. A check that never ran is due within 20 seconds of the server starting, later ones an interval after their last run in the record. Setting `NIXLAB_CHECKS=on` in the UI machine's service is left to wave 8.
- C0.3 (2027-01-02): `GET /api/checks`, `POST /api/checks/{name}/run`, `POST /api/checks/dismiss` and `/restore`, `GET`/`PUT /api/checks/settings`, with role tests. Check now works while the scheduler is off too.
- C0.4 (2027-01-02): `ChecksProvider` and `useChecks` in `Checks.tsx` (one read a minute, shared), `checks.ts` (sorting, grouping, `networkItems`, `hostItems`), and `HeaderChecks` beside the OpenBao status. The header shows nothing while there's nothing to say.
- C1.1 (2027-01-02): `ui/server/check_proxmox.py`, `findings(inventory, vms, previous, ui_vm_id, default_template)`, with `tests/test_ui_check_proxmox.py`. A host whose VM is gone stays in the state's `seen` until it's deployed again or its entry goes.
- C1.2 (2027-01-02): `check_proxmox.check`, registered by `create_app` when no `checks` are given. It reads `proxmox.vms(refresh=True)` and the selected release's files (`selected_dir`, else the network folder); files with problems are its error.
- C1.3 (2027-01-02): the overview's network cards say "Checks: 1 problem, 2 warnings" (the texts in its title), and the host panel lists the host's items under its head (`CheckNotes`), with Dismiss for operators.
- C5.1 (2027-01-02): `Proxmox.storage()` and `ui/server/check_storage.py` (`used_names`, `storage_findings`), with `tests/test_ui_check_storage.py`. A storage the project names that the node lacks, or that isn't active, is `bad`.
- C5.2 (2027-01-02): `check_storage.snapshot_findings` over `Template.snapshots()`, the Snapshots tab's own list, so no new helper was needed. A snapshot the tab marks old is `warn`, on its host when the files name it, else on `proxmox`.
- C5.3 (2027-01-02): `check_storage.check`, hourly, registered by `create_app`. Storage names come from the live settings' values and the selected release's hosts; files with problems still get the site's storages checked.
- C0.6 (2027-01-02): `ui/server/tls.py` (`load_chain`, `names`, `covers`, `days_left`, `chains_to`, `subject`), used by `tlscert.py` now, with `tests/test_ui_tls_read.py`. `tests/tls_fixtures.py` makes throwaway roots, intermediates and server certificates for the later checks' tests.
- C2.1 (2027-01-02): `ui/server/check_sites.py`, `proxy_sites(inventory)`, with `tests/test_ui_check_sites.py`. A home network's routes are asked at the proxy's address, internal or not; an isolated network's external routes at its router's WAN address.
- C2.2 (2027-01-02): `check_sites.probe`: it connects without verifying, reads the chain the proxy sends (`get_unverified_chain`) and checks it with `tls.py`, so each failure says why (untrusted, wrong name, expired), besides refused, timed out and the HTTP status. Tested against a local TLS server.
- C2.3 (2027-01-02): `check_sites.check`, every 10 minutes, registered by `create_app`; up to 8 sites asked at once. A site that fails is `bad` on its proxy; days left `warn` under 25 and `bad` under 7; a 5xx is `warn` (the proxy is up, its backend isn't). A root file not on this machine is `info`, and its sites are asked without the trust check. The state keeps each site's last result for C2.4.
- C2.4 (2027-01-02): `GET /api/checks/sites` (viewers), `useSiteResults` (read again when the sites check has run), and each URL in the Sites list followed by its last result (`siteStatus` in `diagram/sites.ts`): "answers 200, 80 days left", what's wrong, or "not checked from the UI machine", with the detail and when it was checked in its title.
- C7.1 (2027-01-02): `ui/server/check_cas.py`, `ca_files` (each openbao host's `<host>-pki-*.crt` in `secrets/<network>/`) and `ca_findings`, with `tests/test_ui_check_cas.py`. An unreadable file is `warn`.
- C2.5 is live, and waits for wave 8.

**Adding stories while building.** When an issue or error turns up during development, it becomes a new story rather than a detour inside the one being built:

- It goes under the epic it belongs to, numbered after that epic's last story (C2.6, C2.7…), with **Added** and the date, and one line on what was found.
- An issue that fits no epic goes under **EX. Found while building**, as CX.1, CX.2…
- Its dependencies go in the table in section 4, and it takes its place in the order in section 5: a story that blocks the one being built comes next; otherwise it waits for its wave.
- This Progress section records what was found and which story handles it.

## 1. What each check is for

**E1, Proxmox state.** A VM that stops or disappears in Proxmox shows on a network's page only after someone reloads it. Reading the VM list once a minute on the server keeps the 15-second copy fresh for every page, and it finds:
- a VM a file names that is stopped;
- a host that was deployed and whose VM is gone;
- a VM tagged `nixlab` that no file names;
- a move saved but not run (`move_from`, or `runs` ≠ `template`);
- Proxmox itself unreachable.

**E2, the proxy's sites.** With `pki.provider: openbao`, a host's TLS certificate is renewed only by a deploy, within 30 days of its end (`nixos_base_tls_renew_days`). A host nobody redeploys for a year serves an expired certificate, and nothing says so first. The same check answers the question the Sites list raised: does the URL it shows actually work? External routes are reached from the UI machine through their router's WAN address; a home network's proxy is reached at its own address. Internal routes of isolated networks can't be reached from home, and are listed as not checked.

**E3, `verify-network`.** The checks a deploy ends with ([roles/network_verify](../../roles/network_verify)) are the only ones that look inside the VMs: services running, ports answering, SSH host certificates. Run nightly, they find a service that died last week.

**E4, the network repository.** The files are edited in more than one place: the UI machine, a workstation, the remote. The UI's copy can fall behind its remote, hold commits nobody pushed, or have its selected release fall behind the branch. A change made elsewhere that breaks validation shows up only at the next save or deploy.

**E5, Proxmox storage.** A full LVM-thin pool stops every VM on it. Move snapshots (`nixlab-pre-*`) take more of the pool as the VM writes. The Snapshots tab marks them old after 14 days, but only when someone opens it.

**E6, OpenBao backups.** Backups are taken by `openbao-backup.yaml` by hand, and before an openbao host is destroyed. Nothing says how old the newest one is.

**E7, CA lifetimes.** Home's root lasts 10 years (`root_ttl`), each network's intermediate 5 (`intermediate_ttl`), and the UI's own certificate is renewed daily by `nixlab-ui-cert`. An intermediate is re-signed only by its OpenBao's deploy, with `openbao_pki_resign_days` left. Rare, and painful when missed.

**E8, saved, not deployed.** A host's panel says "not applied" for application settings. Nothing says which hosts have saved changes to their entries that no deploy has taken, or rolls it up by network.

**E9, the UI's backup.** The Secrets page's backup holds the unseal keys, tokens and accounts. Nothing records when one was last downloaded.

## 2. Design

### The runner (E0)

- **In the server, not in the browser.** `ui/server/checks.py` holds a registry of checks. Each has a name, a default interval, a function that returns its findings, and whether it may run on this machine. A scheduler started in the app's `lifespan` runs each check in a worker thread when it's due, one at a time per check, with a few seconds of jitter. The checks then run when nobody has the UI open, and opening pages adds no load.
- **One record**, `ui-state/checks.json`, written atomically. For each check it holds `ran_at`, `took`, `ok`, `error` (the check couldn't run: Proxmox unreachable, a timeout) and its `items`. Each item holds:
  - `id`: stable, so a dismissal outlives a restart;
  - `severity`: `bad`, `warn` or `info`;
  - `subject`: a host ID, a network, `proxmox`, `openbao:<host ID>` or `ui`;
  - `text`: what is wrong and what to do;
  - `link`: a route in the UI, such as `#/networks/lab/host/proxy`;
  - `since`: when it was first seen.
- **Stale means not running.** A check whose `ran_at` is older than twice its interval adds an item of its own, as the OpenBao tokens' record does after 2 days.
- **Settings** in `ui-state/checks-settings.json`: each check's interval and whether it's on, the networks `verify-network` runs for, and dismissals. They belong to this UI machine, not to the network files. The Admin page's **Checks** tab edits them (decision 8).
- **Off unless asked.** The scheduler starts only with `NIXLAB_CHECKS=on`, which the UI machine's service sets. A workstation's dev server doesn't read Proxmox every minute unless it's turned on there (decision 2).

### What the user sees (E0)

- **The header's "Needs attention"**, beside the OpenBao tokens' notice. It shows how many items are `bad` or `warn`, and opens a list grouped by subject. Each item shows its text and how long ago it was seen, with a link to its page. An item can be dismissed until it changes (operators, decision 10). The list reads `GET /api/checks` once a minute; that's a file read, not a check.
- **Where the thing is.** A host's panel, a network's card on the overview and the Sites list (E2) show the items about them, read from the same record. Nothing is checked again to draw them.
- **The Admin page's Checks tab**: each check with its last run, how long it took, its error, **Check now**, on/off and interval; the networks `verify-network` runs for; the dismissed items, with **Restore**.
- **No notifications** (email, push) until the list has proved not to be noisy (decision 7).

### Which files the checks read

The checks about what is deployed (E1, E2, E3, E8) read the **selected release's** files (`run_source` in [runs.py](../../ui/server/runs.py)), which are what deploys use. E4 reads the **branch**, which is what the editor saves to. Without a selected release, the first group says so in an item and uses the branch.

## 3. Epics and stories

### E0. The check runner

- **C0.1 The registry and the record.** `ui/server/checks.py`:
  - `Check(name, interval, run, enabled_here)`, and `Record`, which reads, merges and writes `ui-state/checks.json` atomically;
  - an item's `since` is kept while the same `id` stays;
  - the stale item for an overdue check;
  - dismissals applied by `id` and dropped when the item's `text` changes.

  Tests (`tests/test_ui_checks.py`) with a fake clock: a run, a failed run (`error`, previous items kept and marked as from the last good run), a stale check, a dismissal that holds and one that goes when the item changes.
- **C0.2 The scheduler.** Started in `lifespan` when `NIXLAB_CHECKS=on`, and stopped at shutdown, without waiting for a check that is still running. Due checks run with `asyncio.to_thread`, never two of the same at once, with jitter. One check's exception becomes its `error` and stops nothing else. Tests: due and not due, overlap refused, shutdown, a failing check.
- **C0.3 The API.**
  - `GET /api/checks`, for viewers: the record with dismissals applied, and each check's state.
  - `POST /api/checks/{name}/run`, for operators: **Check now**, refused while that check is running.
  - `POST /api/checks/dismiss`, for operators, and `POST /api/checks/restore`, for admins.
  - `GET` and `PUT /api/checks/settings`, for admins.

  Access rules in `access.py`, with tests for each role (`tests/test_ui_checks.py`).
- **C0.4 The header's list.** `api.checks()`, `useChecks()` (one poll a minute, shared by every component that reads it), `src/checks.ts` to group and sort the items (pure, with Vitest tests), and the header's notice with its list, dismiss and links. It shows the four states, and a stale check's line.
- **C0.5 The Admin Checks tab.** `#/admin/checks`: each check's state, **Check now**, on/off and interval; the dismissed items with **Restore**. The `verify-network` networks come in C3.3.
- **C0.6 TLS helpers.** `ui/server/tls.py`: a certificate's names and `not_after`, days left, and whether it chains to a given root. This moves the parts `tlscert.py` already has out of it, so E2, E7 and `tlscert.py` share them. Tests with certificates made in the test (the `cryptography` package is already in the environment).
- **C0.7 Docs.** A "Checks" section in `ui/README.md`: what each check finds, how often, what it reaches, `NIXLAB_CHECKS`, and the record and settings files. The `ui-frontend` skill: the header's list and `useChecks`.

### E1. Proxmox state

- **C1.1 The comparison.** A pure function, `proxmox_findings(networks, vms, previous)`, returns items for:
  - a VM a file names that is stopped;
  - a host seen deployed before whose VM is gone (the `previous` record keeps the VM IDs it saw);
  - a `nixlab`-tagged VM no file names, leaving out the UI machine's VM (`ui-host/settings.yaml`) and templates;
  - a move pending: a network move, or a template move;
  - Proxmox unreachable, as the check's `error`.

  Tests with fixture networks and VM lists.
- **C1.2 The check.** Every minute, `proxmox.vms(refresh=True)`, so the pages' 15-second copy is never older than a minute. Then C1.1 against the selected release's files. A VM an operator means to keep stopped is dismissed from the list, and stays dismissed while it stays stopped (decision 3).
- **C1.3 On the pages.** The overview's network cards and the host panel show the items about them, such as "stopped, seen 14:02". The network page's "Proxmox read N s ago" comes from the fresher copy. Vitest tests for picking a host's items.

### E2. The proxy's sites

- **C2.1 What to check.** A pure function `proxy_sites(networks)`, built from `proxy_routes`. For each route it gives:
  - its name and `fqdn`;
  - where to connect: an isolated network's external route goes to its router's WAN address, port 443; a home network's goes to the proxy's address;
  - the root to check it against: `pki.instance`'s root with `pki.provider: openbao`, else `secrets/<network>/<proxy>-ca.crt`;
  - or, for an internal route of an isolated network, "not checkable from here".

  Tests with fixture networks: isolated with a DMZ, home, OpenBao PKI and the proxy's own CA.
- **C2.2 The probe.** It connects to the address with the route's name as SNI and `Host`, checks the certificate against the root (C0.6), and reads its `not_after` and the HTTP status. It times out after 5 seconds and never follows a redirect off the route's name. Its answers:
  - answers (status);
  - refused, or timed out;
  - certificate not trusted (why), or for another name;
  - expires in N days: `warn` under 25, `bad` under 7 (decision 5).

  Tests against a local TLS server made in the test.
- **C2.3 The check.** Every 10 minutes, the routes of every network in the selected release. Each item links to the proxy's panel.
- **C2.4 In the Sites list.** The proxy's panel and the backend host's panel show each site's last result beside its URL: a dot, the status or the reason, days left, and when it was checked. "Not checkable from here" shows for internal routes. Vitest for matching results to sites.
- **C2.5 Live, read-only.** With a go-ahead: run the check on the UI machine or a workstation against lab's and spark-home's routes. Confirm a site that answers, one whose router is down (a test network's router stopped), and a certificate near its end. Either a test proxy with `cert_ttl` set short, or a fixture clock.

### E3. `verify-network`, nightly

- **C3.1 Scheduled runs.** `runs.start` takes `user="scheduled"`, with a `scheduled: <check>` field in the run's record. Runs shows it as "Scheduled", and the run console doesn't pop up for it. A scheduled run:
  - is skipped while the network's lock is held or a run uses the network, and tried again in 30 minutes, up to 4 times in a night;
  - needs no confirmation or code, so only read-only actions may be scheduled. The list is `verify`, plus `openbao-backup` after C6.4.

  Tests with a fake runner: skipped when busy, retried, refused for an action not on the list.
- **C3.2 Its result.** When a scheduled verify ends, its outcome becomes the check's items: passed, or the hosts and tasks that failed, read from the run's recap and `network_verify`'s summary (`summary.yml`). Each item links to the run and to the host. Tests on saved outputs: one passing, one with a failed host, one unreachable.
- **C3.3 Which networks.** `verify-network` is off for every network until turned on in the Admin Checks tab (decision 4). It runs once a night in a window (02:00–05:00 by default), one network at a time. The tab lists the networks with their last result.
- **C3.4 Certificates' days left.** `network_verify` also reads each host's TLS certificate's `notAfter`, beside the SSH host certificate it already checks, and its summary says how many days each has left. C3.2 turns that into `warn` under 25 days: "deploy <host> to renew it". It covers hosts with no proxy route. Tests in the role's summary; checked on a test network in C3.5.
- **C3.5 Live.** With a go-ahead, on a throwaway test network:
  - turn verify on, **Check now**: it's skipped while a deploy holds the lock, then runs and passes;
  - stop a service on one test host: the next run reports it, with the host and the task;
  - start it again, destroy the network.

### E4. The network repository

- **C4.1 Fetch and compare.** In `repo.py`:
  - `fetch()`: `git fetch` with prompts off and a timeout, as `sync()` already works;
  - `divergence()`: commits ahead and behind the remote, and the selected release's distance from the branch;
  - `files_at(commit, into)`: the network files at a commit in a temporary folder, shared with C8.1.

  Tests with temporary repositories (`tests/test_ui_repo.py`).
- **C4.2 Problems in the branch.** Validate the branch's head and, when the remote is ahead, the remote's head (with C4.1's `files_at`). Items: "The remote has 3 new commits; they have problems: …", "The branch's files have problems: …", "2 commits not pushed", and "The selected release is 5 commits behind the branch". Links to the Releases page and the editor.
- **C4.3 The check.** Every 15 minutes. A folder that isn't a repository, or has no remote, does only what it can, and says so once as `info`.

### E5. Proxmox storage and snapshots

- **C5.1 Storage status.** `proxmox.storage()`: `GET /nodes/{node}/storage` with each storage's `used`, `total` and type. This needs `Datastore.Audit`, which the token's `NixlabStorage` role has ([README.md](../../README.md)). Only the storages the files, the templates and `site/proxmox.yaml` name are checked. Tests with a fake client.
- **C5.2 Old snapshots.** The move snapshots (`nixlab-pre-*`) on the project's VMs, read as the Snapshots tab reads them (a helper shared with [template.py](../../ui/server/template.py)), as items when older than 14 days: "remove it, or roll back to it". They link to the Snapshots tab.
- **C5.3 The check.** Hourly. A storage at 80% is `warn` and at 90% `bad` (decision 5): "An LVM-thin pool that fills stops every VM on it."

### E6. OpenBao backups

- **C6.1 The newest snapshot.** For each openbao host in the files, the newest `secrets/<network>/backups/<host>-*.snap` and its age. A pure function over a folder listing, with tests.
- **C6.2 The check.** Hourly. A core host (`core: true`) is `warn` after 2 days and `bad` after 7, and any other openbao host `warn` after 14 days (decision 5). No snapshot at all is `warn`. Items link to the OpenBao page, and say how to take one (`openbao-backup.yaml`, or C6.4).
- **C6.3 On the OpenBao page.** Each OpenBao's row says how old its newest backup is.
- **C6.4 A nightly backup of the core** (needs decision 6). A scheduled run (C3.1) of `openbao-backup.yaml` for each core openbao host, nightly, after the verify window. A snapshot is read from OpenBao and written to `secrets/`: it changes nothing in OpenBao. Nothing is deleted, so the Checks tab says how much room `secrets/*/backups/` takes. **Live**: with a go-ahead, one run against home.openbao from the UI machine.

### E7. CA lifetimes

- **C7.1 The certificates in `secrets/`.** Every TLS root (`<host>-pki-root.crt`, `openbao-pki-root.crt`) and intermediate (`openbao-pki-<network>.crt`), with days left (C0.6). `warn` under 180 days and `bad` under 30 (decision 5). An intermediate's item says "deploy <openbao host>, which re-signs it", and a root's says what its replacement means (roles/openbao/README.md). Tests with certificates made in the test.
- **C7.2 The UI's own certificate.** The days left on the certificate the server serves (its `--tls-cert` file), checked against home's root as `tlscert.state` does. `warn` under 14 days: `nixlab-ui-cert` renews at `RENEW_DAYS`, so it has been failing (`journalctl -u nixlab-ui-cert`). Nothing when the UI serves plain HTTP.
- **C7.3 The check.** Daily, and after every run of an openbao host's deploy.

### E8. Saved, not deployed

- **C8.1 What a host was last deployed from.** From the runs' records: each host's last successful `deploy-host` or `deploy-network` and its `release.commit`. Then compare, with C4.1's `files_at`, the host's entry and its application settings file at that commit with the same at the selected release's commit. Pure comparison over two file sets, with tests: unchanged, the entry changed, only its application settings changed, never deployed from the UI.
- **C8.2 The check.** Every 15 minutes, and after each save or release. Items by network ("lab: 3 hosts have saved changes not deployed"), each host with what changed (its settings, its application settings), linking to its panel. A host never deployed from this UI is `info`, not `warn`.
- **C8.3 On the pages.** The overview's network cards say how many hosts wait for a deploy. The host panel's existing "not applied" covers its entry too, not only its application settings.

### E9. The UI's own backup

- **C9.1 Record each download.** `POST /api/secrets/backup` appends a line to `ui-state/backups.log`: when, who, and the archive's size and name, never its contents. Tests: the line is written, and it holds no secret.
- **C9.2 The check.** Hourly. `warn` 30 days after the last download (decision 5), and at once when `secrets/` holds something newer than the last backup: a new init file, a new snapshot, a new network's folder. "Download a backup from the Secrets page." Tests over a fixture folder.
- **C9.3 On the Secrets page.** "Last backup downloaded 12 days ago by matthew", and what changed in `secrets/` since.

### EX. Found while building

Stories for issues that fit no epic go here (see Progress).

## 4. Shared dependencies

| Story | Needs | Shared with |
|---|---|---|
| C0.1 record | | every check |
| C0.2 scheduler | C0.1 | every check |
| C0.3 API | C0.1 | C0.4, C0.5, every UI story |
| C0.4 header list and `useChecks` | C0.3 | C1.3, C2.4, C6.3, C8.3, C9.3 |
| C0.5 Admin Checks tab | C0.3 | C3.3 (its networks), C6.4 (its room note) |
| C0.6 TLS helpers | | C2.2, C7.1, C7.2 |
| C1.2 fresh VM list | C1.1, C0.2 | C5.2 (the project's VMs), C1.3 |
| C2.1 sites | | C2.2, C2.4 |
| C3.1 scheduled runs | C0.2 | C3.2, C3.3, C6.4 |
| C3.4 verify reads TLS days | | C3.2's items, E7's coverage of hosts without routes |
| C4.1 `files_at`, `divergence` | | C4.2, C8.1 |
| C5.1 storage status | | C5.3 |
| C6.1 newest snapshot | | C6.2, C6.3, C9.2 (secrets newer than the backup) |
| C8.1 last deployed from | C4.1 | C8.2, C8.3 |

The shared pieces are the runner (C0.1–C0.3), the header's `useChecks` (C0.4), the TLS helpers (C0.6), the repository helpers (C4.1) and scheduled runs (C3.1). Each is built before the first story that needs it, and with that story's tests in mind.

## 5. The order

Each wave's stories can be built in the listed order, one commit each. A later wave needs only what the earlier ones built.

| Wave | Stories | Why here |
|---|---|---|
| 1. The runner | C0.1, C0.2, C0.3, C0.4 | Everything needs it. C0.4 early, so each check is seen as it lands. |
| 2. Proxmox | C1.1, C1.2, C1.3, C5.1, C5.2, C5.3 | The cheapest checks, on an API the server already reads: they prove the runner. C5.2 reuses C1.2's VM list. |
| 3. Certificates and sites | C0.6, C2.1, C2.2, C2.3, C2.4, C7.1, C7.2, C7.3 | The TLS helpers once, then both users of them. E2 is the one the Sites list needs. |
| 4. Files | C4.1, C4.2, C4.3, C8.1, C8.2, C8.3 | C4.1's `files_at` is needed by C8.1. |
| 5. Backups | C6.1, C6.2, C6.3, C9.1, C9.2, C9.3 | File checks only. C9.2 reuses C6.1. |
| 6. Admin and runs | C0.5, C3.1, C3.2, C3.3, C3.4 | Scheduled runs are the one part that starts Ansible: after the rest has settled. C0.5 here, as C3.3 adds to it. |
| 7. Docs | C0.7 | Each story carries its own docs; this is the README's section, written once the set is known. |
| 8. Live | C2.5, C3.5, C6.4 (after decision 6), then the UI machine | Each with a go-ahead. The last is `ui-host.yaml` with `NIXLAB_CHECKS=on`, run by the user from where home is deployed. |

## 6. Decisions

| # | Question | Recommendation | Alternative |
|---|---|---|---|
| 1 | Where the checks run | one scheduler in the UI server, with its record in `ui-state/` | a systemd timer per check, as the daily three are: more units, and each has to load the network files itself |
| 2 | On a workstation's dev server | off unless `NIXLAB_CHECKS=on`; the UI machine's service sets it | always on: every dev server would read Proxmox each minute and probe the sites |
| 3 | A VM kept stopped on purpose | the stopped item is dismissed, and stays dismissed while it stays stopped | an `expect: stopped` setting in the network file: visible to everyone, but it's the file format for a UI concern |
| 4 | Which networks `verify-network` runs for | none until turned on for each, in the Admin Checks tab | every network with deployed hosts: nightly SSH into networks nobody asked to be checked, agent-developer included |
| 5 | Thresholds | certificates `warn` < 25 days, `bad` < 7 (hosts renew at 30); CAs `warn` < 180, `bad` < 30; storage 80 / 90%; core backups 2 / 7 days, others 14; UI backup 30 days; move snapshots 14 days, as the Snapshots tab | set each in the Admin tab: more settings, the same defaults |
| 6 | A nightly backup of the core OpenBao | yes, as a scheduled run of `openbao-backup.yaml` (C6.4), once C6.2 shows the gap | check only, and leave backups to hand: the check would warn every day |
| 7 | Notifications | the header's list only, for now | email or push: later, once the list has shown it isn't noisy |
| 8 | Where the checks' settings live | `ui-state/checks-settings.json`, edited in the Admin Checks tab: they belong to this UI machine | `site/` in the network repository: shared with other UI machines, but released and committed like the files |
| 9 | Who may **Check now** | operators; for verify too, as it's read-only | admins only |
| 10 | Who may dismiss | operators, until the item changes; admins restore | anyone who can see it |
