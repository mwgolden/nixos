# Roadmap: core services on home

The work in [HOME-CORE.md](HOME-CORE.md), split into epics, features and stories, in the order they are built. Each story is one commit, with its tests and docs, and ends with everything working as before or better.

**Ground rule** (HOME-CORE.md): nothing here destroys or modifies the agent-developer network. Tests use fixtures, the test network, home hosts, or IDs and addresses nothing uses.

**Live stories** change something real: Proxmox, `home.openbao`, a VM. They are marked **live**, and each one waits for a go-ahead before its live part runs. Everything else is code and tests only.

## Order

Code-only epics come first, so that most of the work is built and tested before anything real changes; live epics follow, in the order HOME-CORE.md needs them. This moves accounts (E4) ahead of the UI machine (E8), the reverse of HOME-CORE.md's steps 4 and 5: accounts work on a workstation too, and the UI machine then starts with them instead of the token.

| # | Epic | Plan step | Live |
|---|---|---|---|
| E1 | Where the network files are | 1 | no |
| E2 | The network repository | 2 | no |
| E3 | Releases | 3 | no |
| E4 | Accounts | 5 | no |
| E5 | OpenBao in the UI | 6 | read-only |
| E6 | Protecting the core | 9 | read-only |
| E7 | No Docker for the UI | 4 (2.5) | no |
| E8 | The UI machine | 4 | yes |
| E9 | TLS for the UI | 5 (TLS) | yes |
| E10 | A narrower admin token | 8 | yes |
| E11 | Home's secrets in OpenBao | 7 | yes |
| E12 | Migration | 10 | yes |
| E13 | Fresh installs | 11 | yes (spare IDs) |
| E14 | Documentation | 12 | no |

## E1. Where the network files are

### F1.1 One setting

- [x] **S1.1.1 `NIXLAB_NETWORKS_DIR` for the playbooks and scripts.** `network_config_dir` defaults to `$NIXLAB_NETWORKS_DIR` when set, else `networks/`; `scripts/ssh-cert` reads the same. *Tests:* `validate-network.yaml` against a fixture folder through the variable; `ssh-cert --config` through it.
- [x] **S1.1.2 The UI server reads it.** `Networks`, the editor's saves and the runs use the same folder; runs pass it on to `ansible-playbook`; the Networks page says which folder it is. *Tests:* the server reads and saves in the folder named, and runs get it in their environment.

## E2. The network repository

### F2.1 Its state

- [x] **S2.1.1 Reading the repository.** A server module for the network folder's git state: whether it's a repository, branch, head, uncommitted files, remote, ahead and behind. `GET /api/repo`. A folder that isn't a repository works as today. *Tests:* temporary repositories in each state.
- [x] **S2.1.2 Showing it.** The Networks page shows the branch, last commit, ahead/behind and uncommitted files.

### F2.2 Saving commits

- [x] **S2.2.1 Commit on save.** Saving a file commits that file only, with a message from the change; the author is the account once E4 exists, until then the repository's git identity. *Tests:* one commit per save, other files untouched, messages.

### F2.3 The remote

- [x] **S2.3.1 Push and pull.** Push after each commit, reporting unpushed commits when it fails; pull fast-forward only before opening the editor and on "Sync"; diverged histories stop with both sides shown. *Tests:* a bare remote in a temporary folder: push, pull, offline remote, divergence.
- [x] **S2.3.2 Public remote warning.** An `http(s)` remote readable without credentials gets a warning. *Tests:* the check, with a stand-in for `git ls-remote`.

## E3. Releases

### F3.1 Making releases

- [x] **S3.1.1 Names.** Tag names (`2026-12-12.1`, counted per day), code names (typed, checked and unique, or generated Docker-style from word lists until unused). *Tests:* names, counters, collisions, validation.
- [x] **S3.1.2 Making one.** From the branch's head with no uncommitted changes: every file validated as committed (read from git, not the working tree), an annotated tag with the code name, notes, author and code commit, pushed. *Tests:* refused with errors or uncommitted changes; the tag's message; push.

### F3.2 Listing and selecting

- [x] **S3.2.1 Listing.** Fetched tags with their code names; each tag's commit recorded on first sight, and a tag that moved since is refused. *Tests:* listing, moved tags.
- [x] **S3.2.2 Selecting.** Validated against today's code, checked out read-only as a worktree in `releases/<tag>/`, `releases/selected` pointing at it; its diff from the selected one; a warning for an older release. *Tests:* selection, refusal, diff, warning, the worktree's contents.
- [x] **S3.2.3 The Releases page.** List, make (with "Release and select"), select with diff and warnings.

### F3.3 Deploying from releases

- [x] **S3.3.1 Runs use the selected release.** In a repository, runs read `releases/selected` and are refused without one; `run.json` records the release, its commit and the code commit; a warning when the code changed since the release was validated. *Tests:* environment of runs, refusals, `run.json`.
- [x] **S3.3.2 Terminal runs too.** The playbooks' default folder is `releases/selected` when it exists (unless `NIXLAB_NETWORKS_DIR` is set), so a terminal deploy uses the release as well. *Tests:* `validate-network.yaml` with and without a selection.

## E4. Accounts

### F4.1 Accounts and second factors

- [x] **S4.1.1 TOTP.** RFC 6238 codes, secrets, `otpauth://` URIs, a QR code for the terminal. *Tests:* the RFC's test vectors, clock skew of one step.
- [x] **S4.1.2 The accounts file and `nixlab-ui user`.** scrypt hashes, TOTP secrets, roles, in a file only the service reads; `add`, `reset`, `list`, `remove`. *Tests:* hashing, file mode, each command.

### F4.2 Logging in

- [x] **S4.2.1 Login and sessions.** Login page, password and code, server-side sessions with idle and absolute expiry, logout, growing delays on failures, a log of logins; replaces the startup token. `./ui.sh` asks to make the first account when there is none. *Tests:* login, wrong password or code, expiry, logout, delays, every API needing a session.
- [x] **S4.2.2 Names and HTTPS.** The allowed host names (`nixlab.home.arpa`, the address, 127.0.0.1) and Origin checks; serving TLS from a certificate and key when given; `Secure` cookies. *Tests:* Host and Origin rules, cookie flags.

### F4.3 What accounts may do

- [x] **S4.3.1 Roles.** admin, operator, viewer checked on every request; the page hides what a role can't do. *Tests:* each endpoint per role.
- [x] **S4.3.2 Asking again.** The second factor again before a destroy, a template rebuild, unsealing and account changes. *Tests:* refused without, allowed within the window.
- [x] **S4.3.3 Who did what.** The account in `run.json`, commit authors and release taggers. *Tests:* each record.
- [x] **S4.3.4 The Accounts page.** Admins list, add and remove accounts and see and end sessions.

## E5. OpenBao in the UI

- [x] **S5.1 Health in the header.** Each OpenBao's state from `/v1/sys/health`. *Tests:* states with a fake; live read of `home.openbao` (read-only).
- [x] **S5.2 Unseal.** An admin-only Unseal button using the init file's keys, asking again (S4.3.2). *Tests:* with a fake OpenBao only.
- [x] **S5.3 Sealed OpenBao in runs.** A run that stops because OpenBao is sealed or down says so and links to Unseal. *Tests:* from recorded run events.

## E6. Protecting the core

- [x] **S6.1 `core: true`.** Valid only on home networks; `destroy-network` refuses a network with core hosts; `destroy-host` on one asks twice, in the playbooks and the UI. *Tests:* validation, the playbooks' checks, the UI.
- [x] **S6.2 Reserved network name.** `nixlab` can't be a network's name. *Tests:* validation.
- [x] **S6.3 The example.** `networks/examples/home-core.yaml`. *Tests:* it validates on its own.
- [x] **S6.4 Pinned OpenBao identity.** `cluster_id` and the PKI root's and SSH CAs' fingerprints recorded in `secrets/<network>/<host>-identity.json` (changed from the network repository: deploys read a read-only release, so they can't write there; it can move with S11.1's public outputs); deploys of an openbao host, and the certificate and secrets requests to it, stop when they differ. *Tests:* the filters and the comparison, with fixtures.
- [x] **S6.5 `openbao-check.yaml`.** Check-only: the root token works, the identity matches what is recorded (or is recorded when there's nothing yet), the CA files match `secrets/`. *Tests:* with fixtures; live, read-only, against `home.openbao`.
- [x] **S6.6 Guarded restore.** `openbao-restore.yaml`: refuses to restore over an unsealed OpenBao holding data without a typed confirmation, and takes a snapshot first. *Tests:* the checks, with a fake; never run live here.

## E7. No Docker for the UI

- [x] **S7.1 Remove `./ui.sh --docker`.** And the image's `web` and final stages, the UI's Docker docs; the `nix` stage stays for `bootstrap.sh`. `bootstrap.sh` gets `NIXLAB_NATIVE_NIX=1` (what `NIXLAB_IN_CONTAINER=1` does today). *Tests:* `./ui.sh` and `bootstrap.sh --check` still work; the image's `nix` stage builds.

## E8. The UI machine (live)

- [x] **S8.1 Settings and the playbook.** `ui-host/settings.yaml` (VM ID, name `nixlab`, address, admin keys) and `playbooks/ui-host.yaml`: checks the address is in home's `reserved:` and the VM ID and address are free, makes a full clone of the template, untagged. *Tests:* the checks with fixtures; **live**: one VM at a spare ID. *Done:* `-e ui_host_check_only=true` checks without changing anything, and passed against the real files and Proxmox. *Live* (2026-12-13): VM 101 made, untagged, at 192.168.1.2.
- [x] **S8.2 Its NixOS configuration.** The native service (virtualenv from `requirements.txt`, `nix-ld`, the front end built), its own user, the firewall, admin keys, the bootstrap set's place. **Live** on the S8.1 VM. *Done:* `ui-host/configuration.nix.j2`, next to the shared `common.nix` and `network.nix`. The playbook starts the VM, finds it (a new clone at the template's address), checks it with `nixos_base`'s identity tasks (MAC address, its own SSH host keys) and switches with its switch tasks, which move it to its address, all under the template lock. The service, `nixlab-ui`, runs as user `nixlab` from `/var/lib/nixlab` and waits (`ConditionPathExists`) for the checkout and virtualenv of S8.3; `nixlab-ui user ...` manages accounts; HTTPS is allowed from home's LAN only, with nothing on 443 until E9. *Tests:* the filters; the configuration rendered and evaluated with the flake's nixpkgs (`NIXLAB_TEST_NIX=1`). *Live* (2026-12-13): switched and moved to 192.168.1.2; its static hostname is `nixlab` (the running one until a reboot stays `nixos`); the firewall allows 443 from 192.168.1.0/24 only.
- [x] **S8.3 Installing what it runs from.** First time only: the network repository, the bootstrap set; every time: the code checkout and restart. **Live**, with copies of test data, not the real `secrets/`. *Done:* `playbooks/tasks/ui-host-install.yml`. The code goes over as a git bundle of the workstation's HEAD (refused with uncommitted changes to tracked files) and is checked out detached, so runs record its commit; the virtualenv is remade when `requirements.txt` changes; the front end is built with Node there. The network repository comes from a folder (`networks_from`; a git URL is refused until E12) as one first commit; the bootstrap set from a folder (`bootstrap_from`) holding `proxmox/.env` and `secrets/`, with `.env`'s key files copied to `keys/` and the copy naming them there. Both are skipped while unset, and never replaced once there. *Tests:* the tasks run on the workstation into a temporary home from a temporary repository (code, both first-time installs, never replacing, refusing uncommitted code and URLs); the venv, front end and service steps only on the UI machine. *Live* (2026-12-13), with test data (copies of `tests/fixtures/networks/`, a fake `proxmox/.env`, throwaway keys): code at 7929680, the virtualenv, the front end, the network repository's first commit and the bootstrap set installed, and the service answering on 127.0.0.1:8470. The live run found the `nixlab-ui` wrapper failing (it started in a folder admin can't enter) and the start-up message naming `./ui.sh user`; both fixed in 7929680. The test data is removed by hand before E12 puts the real ones in: `/var/lib/nixlab/networks`, `/var/lib/nixlab/keys`, and `secrets/` and `proxmox/.env` in `/var/lib/nixlab/nixos`.

## E9. TLS for the UI (live)

- [x] **S9.1 `pki-nixlab/`.** `home.openbao`'s deploy makes an intermediate limited to `nixlab.home.arpa` and the UI machine's address, with a role only the UI's credential may use. *Tests:* templates and filters; **live**: a deploy of `home.openbao`, with agent-developer's intermediate, SSH roles and certificates read before and after and compared. *Done:* the deploy reads `ui-host/settings.yaml`; when the UI machine's network uses this host for its PKI, `pki.yml` keeps `pki-nixlab/` with the same steps as a network's intermediate, its role `ui` signing the bare name only, and `tokens.yml` makes and renews the token (policy: `pki-nixlab/issue/ui` alone, file `secrets/home/openbao-nixlab-ui-pki-token`). Pruning leaves it alone. *Tests:* against a fake OpenBao issuing real certificates, the requests for a network's own intermediate are the same with and without the UI machine's settings. *Live* (2026-12-13): `home.openbao` deployed. `pki-nixlab/` ("nixlab nixlab intermediate"), its role `ui`, the policy `nixlab-ui-pki` and the token are there; nothing has been issued from it yet. Read afterwards: agent-developer's intermediate matches the copy saved on 2026-11-21 (`secrets/home/openbao-pki-agent-developer.crt`, by SHA-256 fingerprint). Its `hosts` role still allows only `agent-developer.home.arpa` and names under it, its 11 certificates and its SSH roles `agent-developer-admin` and `agent-developer-operator` are there. No snapshot was taken before the deploy, so the roles and certificate list were checked, not compared. Later deploys of `home.openbao` take one before and after with a read-only script.
- [x] **S9.2 The UI's certificate.** On the UI machine: the token comes with the bootstrap set; a timer requests the certificate from `pki-nixlab/issue/ui` and renews it (and the token), and the service listens on 443 with it, answering to `nixlab.home.arpa` and its address. *Tests:* the request and renewal against a fake OpenBao; **live** on the UI machine, after S9.1's deploy. *Code:* `ui/server/tlscert.py`, run by `nixlab-ui-cert` (daily timer, and once by `ui-host.yaml` after installing). It renews the token, then keeps the certificate while it is for `nixlab.home.arpa` and 192.168.1.2, chains to home's root, matches its key and has more than 30 days left; otherwise it asks `pki-nixlab/issue/ui`. It reads the token from the checkout's `secrets/home/openbao-nixlab-ui-pki-token`, so the bootstrap set brings it. The server serves HTTPS on 192.168.1.2:443 (with `CAP_NET_BIND_SERVICE`), starting once the files exist and loading renewed ones without a restart, and plain HTTP on 127.0.0.1:8470 for the tunnel. `Access` checks each request against its own scheme's names. `ui-host.yaml` works out where the certificate comes from (`ui_host_tls`) and installs the root it trusts. *Tests:* the renewal against a fake OpenBao issuing real certificates; HTTPS and the local port on real sockets, waiting for the certificate and picking up a new one; the access rules per scheme; the configuration with and without TLS, evaluated with Nix. *Live* (2026-12-13): the token alone was copied into the UI machine's test-data bootstrap set (`secrets/home/`, owned by `nixlab`, 0600). The first run of `ui-host.yaml` failed partway: the new timer fired during the switch, before the install step brought the code with the renewal. The renewal now waits for `tlscert.py`, and the rerun passed. The first certificate, for `nixlab.home.arpa` and 192.168.1.2, is valid until 2027-12-13 and chains `nixlab nixlab intermediate` → `nixlab root on home.openbao`. From the workstation, trusting home's root only: `https://192.168.1.2/` and `https://nixlab.home.arpa/` (the name forced to the address, before the router has a record) answer 200, another Host header 421. The UI listens on 192.168.1.2:443 and 127.0.0.1:8470, and the tunnel's port answers 200.

## E10. A narrower admin token (live)

- [x] **S10.1 The policy.** Every OpenBao endpoint the deploys use with the root token, read from `roles/openbao`, `nixos_base` and `host_secrets`, in one policy; the token made and renewed by `home.openbao`'s deploy. *Tests:* the policy against the list; **live**: a `home.openbao` deploy (agent-developer compared as in S9.1). *Code:* [plugins/filter/openbao_admin.py](../../plugins/filter/openbao_admin.py) lists every request deploys make with the root token (45 in 12 files) and gives each to the admin token or keeps it for the root token. Kept: making the PKI root, the SSH CA keys and their mounts, enabling userpass, pruning intermediates, restoring a snapshot, and checking the root token itself. `openbao_admin_policy` writes the policy by exact mount, role and policy name, from the deploy's own facts. [admin-token.yml](../../roles/openbao/tasks/admin-token.yml), at the end of `configure.yml`, makes and renews `nixlab-admin` through `tokens.yml`, in `secrets/<network>/<host>-admin-token`. *Tests:* the list must match the root-token requests found in the tasks. Against a real OpenBao (`bao server -dev`, set up as a first deploy leaves it), every request given to the admin token works and every one kept is refused, as are reading secrets, writing its own policy or any other, and touching an intermediate it wasn't given (the test's stand-in named after agent-developer's). Against the fake OpenBao, the deploy writes the policy the filter makes and keeps the token on a second deploy. Making tokens needs `sudo`, so the policy can't keep the token from giving the tokens it makes the policies it writes; [roles/openbao/README.md](../../roles/openbao/README.md) says so. Agent-developer's next deploy will make one there too, recorded in HOME-CORE.md. *Live* (2026-12-13): `home.openbao` deployed from the workstation; `secrets/home/openbao-admin-token` made (orphan, 768h period, file 0600). Snapshots before and after (every PKI mount's CA, issuers, roles and certificate serials; both SSH mounts' CA keys and roles; every policy) differ only by the new `nixlab-admin` policy: agent-developer's intermediate, its `hosts` role, its 11 certificates and its SSH roles are unchanged. The deploy also set VM 120's tags to `net-home;nixlab;type-openbao` (what they were before isn't recorded) and reported "Stop enforcing MFA" as changed, which it does on every deploy with `admin_mfa: false`; no enforcement exists before or since. On the real host the token may manage `pki-agent-developer/` (its roles and signing), since agent-developer gets its certificates from `home.openbao` and its deploys will need that in S10.2; it can't read agent-developer's secrets, which aren't in this OpenBao.
- [x] **S10.2 Using it.** Deploys use the token where they used the root token; the root token only for recovery. *Tests:* each place; **live**: a home host deploy. *Code:* an OpenBao host's deploy chooses its token first ([token.yml](../../roles/openbao/tasks/token.yml)): the admin token when its file exists and OpenBao accepts it, otherwise the root token. It then rewrites the admin token's policy with it, so a new network's intermediate is named before the deploy mounts it, and makes or renews the token. It chooses again, so a first deploy goes on with the new admin token. The policy now lets the admin token write its own policy, which adds nothing to what `sudo` on making tokens already allows and keeps the root token out of later deploys. Every request the list gives to the admin token uses the chosen token. The root token stays for what is kept for it, and for replacing the admin token itself (`-e openbao_rotate_tokens=true`). `-e openbao_use_root=true` uses it throughout. Other hosts' deploys sign TLS and SSH host certificates with the OpenBao host's admin token when its file exists, and backups use it. `host_secrets` is unchanged: the network's deploy token, or the root token before there is one. *Tests:* every request in the tasks, with the token it sends, against the list. Against the fake OpenBao, as configure.yml runs them: on a first deploy only making the root uses the root token once the admin token exists; a second deploy sends the root token nowhere; a refused admin token goes back to the root token and a new one is made. Against a real OpenBao with raft storage, the admin token saves a snapshot and is refused a restore. *Live* (2026-12-13):
- **First `home.openbao` deploy: refused, nothing changed.** The live admin token still had S10.1's policy, which can't rewrite itself. A snapshot taken afterwards matched the one taken before. The deploy now asks OpenBao (`sys/capabilities-self`) and has the root token write the policy when the admin token can't. That case is tested against the fake OpenBao.
- **Second deploy: passed.** In OpenBao's audit log the deploy used the root token three times, all for that update: write the admin token's policy, then look the token up and renew it. Its other 34 requests were made by `token-nixlab-admin`.
- **Snapshots before and after** differ only by the admin token's new right to write its own policy. Agent-developer's intermediate, roles, certificates and SSH roles are unchanged.
- **`home.nats` with `-e pki_renew=true`:** a new certificate (serial `47243CFE…`, for `nats.home.home.arpa` and 192.168.1.18, until 2027-12-13) from `nixlab home intermediate`, which chains to home's root. The audit log shows `pki-home/sign/hosts` made by `token-nixlab-admin` and no request with the root token. nats is active, and the switch made no new NixOS generation.
- **Seen in passing:** `proxmox_vm` reports "Set tags" as changed on every deploy of VM 120 and VM 118, though the tags stay the same. This was already happening before this work; it's probably the order Proxmox keeps tags in.

## E11. Home's secrets in OpenBao (live)

- [x] **S11.1 Public outputs in the repository.** Deploys write CA certificates and public keys to `public/<network>/` in the network repository and commit them to the branch. *Tests:* with a temporary repository. *Done:* [scripts/publish-public](../../scripts/publish-public), run at the end of every OpenBao host's deploy ([publish.yml](../../roles/openbao/tasks/publish.yml)), copies the host's public outputs into `public/<network>/` under the names they have in `secrets/`: `<host>-tls.crt`, `<host>-pki-*.crt`, the SSH CAs' public keys and `<host>-identity.json`. Tokens and `init.json` are never copied. The identity file keeps its name from `secrets/` rather than the design's `public/home/openbao.json`, so a later move of the readers is only a change of folder. It commits only those files, to the branch the repository has checked out. From a release's worktree that is the release's repository, never the release itself. Nothing is published when the network folder isn't a repository of its own, as on this workstation, or no branch is checked out; a failed commit is reported and the deploy goes on. Deploys still read the files from `secrets/`. *Tests:* with temporary repositories: only the listed files are taken; only they are committed, whatever else is edited or staged; a run with no changes makes no commit, and a changed file is committed alone; from a release's worktree the branch gets the commit and the worktree stays clean; the cases where nothing is done; a locked index; the Ansible task end to end.
- **S11.2 moved to E12 (S12.2)**, decided 2026-12-13: home's secrets go into OpenBao after the UI machine takes over deploying, as the migration guide orders it (HOME-CORE.md 6.3, step 7). The deploy token, read-only tokens and the import are then made on the UI machine, where they will live, not made here and copied over.

## E12. Migration (live)

- [x] **S12.1 The guide and the migration.** `docs/MIGRATING-TO-HOME-CORE.md`, written while migrating the current install (HOME-CORE.md 6.3). *Done* (2026-12-13): the guide's eight steps are written, and steps 1 to 7 done. Step 8 keeps the workstation's `secrets/` as the backup of OpenBao's unseal keys and root token until there's another (decided 2026-12-13: no off-machine backup for now); the workstation no longer deploys. Steps 1 to 4:
  - **Test data removed** from the UI machine; the accounts were kept.
  - **Bootstrap set and network files copied** by `ui-host.yaml`. The bootstrap set is `proxmox/.env`, its four key files and all of `secrets/`, agent-developer's included (decided 2026-12-13), without `secrets/home/backups/`. Every file was checked by checksum: 42 in `secrets/`, the 4 network files and the 4 keys.
  - **`openbao-check.yaml` passed from the UI machine:** the recorded OpenBao, the root token works, and the TLS root and SSH CAs match.
  - **Two bugs found and fixed:** `$HOME/…` key paths in `proxmox/.env` (de23635), and a virtualenv whose scripts named the folder it was made in (e0b8894).
  - **Step 5:** the account `matthew` and the first releases (`2026-12-13.1` wizardly_shannon, `2026-12-13.2` awesome_wilbur) were made in the UI.
  - **Step 6, from the UI machine on release `2026-12-13.2`:**
    - `validate-network.yaml` passes.
    - `verify-network` for home found one problem, gitea's redirect listener on 3080 missing from its expected ports. Fixed here, to install with the next `ui-host.yaml`.
    - For agent-developer it found one: `dev-workstation` listens on 8765, outside 22 and 8787. That's a service on that VM, left alone under the ground rule.
    - lab and workstation-lab have no VMs, so their routers don't answer.
    - Home hosts were deployed from the UI (gitea new, nats, openbao), which covers the deploy check.
- [x] **S12.3 Secrets made by deploys** (added 2026-12-13). A new host's deploy failed from the UI because its secrets file didn't exist, and making it meant SSH to the UI machine. A deploy now makes what a host is missing, from its type's `roles/<type>/secrets.yaml`: a default, or a random password or key. They go to the store the host uses: its `.env` file, created readable only by you, or OpenBao without a file. Existing values are never replaced; a key a type gains later is added alone. The deploy names the keys, never the values. Postgres' users file and the workstation's are never made. *Code:* the specs, `host_secrets_generate` and `host_secrets_appended` ([plugins/filter/host_secrets.py](../../plugins/filter/host_secrets.py)), [roles/host_secrets](../../roles/host_secrets/tasks/main.yml). *Tests:* every type with an `env.example` has a spec with the same keys, except workstation; made values pass each type's own checks; the role with a file (made, completed with comments and quotes kept, left alone the next time) and with a real OpenBao dev server (made there without a file, completed, a file completed then imported, nothing written on a second run). **Live:** `home.gitea`'s deploy from the UI. *Live* (2026-12-13): `home.gitea`'s first deploy from the UI made `secrets/home/gitea.env` on the UI machine (`gitadmin`, a random password, `gitadmin@gitea.home.home.arpa`) and went on; the values were read over SSH, not shown here.
- [ ] **S12.4 Secrets in the UI** (added 2026-12-13). Admins see and change a host's secrets in the UI, after their authenticator code again, so a made password can be read and a value of your own set without SSH; then the host is deployed again. *Code:* [ui/server/secrets.py](../../ui/server/secrets.py), `/api/secrets` (admins only, in `access.ADMIN_PATHS`), and the **Secrets** page.
  - **Where:** secrets are read and written where the host's deploy reads them. That's OpenBao once the network's has been deployed (with its deploy token, or the root token until there is one), and the `.env` file otherwise. When both exist, both are written, so they still agree.
  - **Showing and saving:** the list has key names only. Showing values and saving ask for a fresh code. Files keep their comments and other lines, are written 0600, and get values quoted so `dotenv` reads them back the same.
  - **Log:** each showing and change goes to `ui-state/secrets.log`, with key names only.
  - **Isolated networks:** an OpenBao there is behind its router, so the page refuses with a message.

  *Tests:* `tests/test_ui_secrets.py`:
  - the listing without values, which types are listed, and admin-only access;
  - the step-up, the log, writing a file with its other lines kept, and making one;
  - bad keys and values;
  - OpenBao read and write with the deploy token, a file kept in step with it, and OpenBao refusing.

  The front end typechecks and builds. Not yet seen in a browser.
- [x] **S12.6 A backup to download** (added 2026-12-13). The user keeps a local copy of the networks' secrets, downloaded from the UI.
  - **The button:** **Download backup…** on the Secrets page (admins only, a fresh code, logged), `POST /api/secrets/backup`, [ui/server/backup.py](../../ui/server/backup.py).
  - **The archive,** one `.tar.gz` with every file 0600:
    - all of `secrets/`, init files and snapshots included;
    - `proxmox/.env` and the key files it names;
    - `ui/users.json`;
    - each host's secrets exported from every OpenBao the UI machine reaches (listed and read with the network's deploy token);
    - a `README.txt` saying what was left out.
  - **Not encrypted,** like `secrets/` itself. The migration guide's step 8 now points to it.

  *Tests:* the step-up, admins only, the archive's files and modes, a key file that isn't there named in the README, the OpenBao export, and the log.
- [x] **S12.5 Home hosts as `<name>.home.arpa`** (added 2026-12-13). Every host on a home network is named `<name>.home.arpa`, not `<name>.home.home.arpa`, and `aliases:` adds more, such as `git` for gitea's `git.home.arpa`. OpenBao can't keep other networks' domains out of an intermediate for all of `home.arpa` (`excluded_dns_domains` is accepted but not put in the certificate, tested against `bao server -dev`). So home's intermediate is limited, in its own certificate, to exactly its hosts' names and aliases (decided 2026-12-13), as `pki-nixlab/` is. `pki.yml` signs it again whenever that list changes, so a new or renamed home host means deploying `home.openbao` first, as its SSH host certificate already did. The other intermediates keep their one domain and aren't touched. *Code:* `aliases` (home networks only; letters, digits and `-`, unique), a check that no home name or alias is used twice across home networks, is a network's name (its domain would be `<network>.home.arpa`) or the UI's `nixlab`, `names` in the inventory, used by `tls_cert_names` and `ssh_host_principals`, `pki_networks` giving `domains` and `bare`, and a deploy message naming the records to add on the home router. `dns_name` stays empty for home hosts: it means the router's DNS, which home doesn't manage. *Tests:* the checks, the names, certificates and principals with an alias, home's intermediate and role limited to exact names against the fake OpenBao, and the other intermediates' single domains. **Live:** `home.openbao`'s deploy signs a new home intermediate (snapshots before and after: only `pki-home/` changes); then each home host's next deploy gets certificates for its new names. *Live so far* (2026-12-13, run from the UI): `home.openbao` signed a new `pki-home/` limited to `git`, `gitea`, `nats`, `openbao` and `ws` `.home.arpa`; nats and openbao got certificates for their new names. Gitea's deploy, made before OpenBao's, was refused the new names as the message said. `home.openbao`'s first deploy was refused its own new certificate, since it is asked for before the role is written; it now asks again after `pki.yml`. `home.ws` failed on its SSH key file, `~/.ssh/ws_lab.pub`, which the UI machine doesn't have (to fix separately). *Also:* gitea on a home network with an OpenBao PKI serves HTTPS with its own certificate (`gitea_serves_https`). Gitea runs without capabilities under NixOS, so its firewall forwards 443 to `http_port`, which serves HTTPS, and 80 to a redirect listener. A renewed certificate restarts it; runners use `https://<address>:<port>/`. *Tests:* the rule, `gitea.nix` rendered with the role's defaults (with and without a certificate, `https: false`, no PKI) and evaluated with Nix. *Live* (2026-12-13): after `ui-host.yaml` installed 58360cf, `home.gitea` deployed from the UI. Checked from the workstation, trusting home's root only: `https://git.home.arpa/` answers 200 with a certificate for `gitea.home.arpa`, `git.home.arpa` and 192.168.1.4, and port 80 redirects to HTTPS. Gitea's own address was still its IP (`public_host` wasn't in the release), so the redirect went to `https://192.168.1.4/` until it is set. `ws`'s key file was copied to the UI machine (`/var/lib/nixlab/.ssh/ws_lab.pub`).
- [x] **S12.2 Home's secrets** (was S11.2). `secrets.provider: files` removed from home, the import, the bootstrap set, run from the UI machine as migration step 7. **Live**: home hosts deployed from the UI machine, their secrets read from OpenBao; `home.openbao` checked before and after as in S9.1. *Live* (2026-12-13), from the UI machine on release `2026-12-13.3`, which drops home's `secrets: provider: files`:
  - **`home.openbao`:** made `deploy-home` and read-only tokens for nats, ws and gitea, in `secrets/home/` on the UI machine. Snapshots before and after differ only by those four policies and `nixlab-admin`'s right to write them. Agent-developer's intermediate, roles, certificates and SSH roles are unchanged.
  - **`home.gitea` and `home.nats`:** each imported its `.env` file into OpenBao at `home/gitea` and `home/nats`. Keys and a checksum of the values match the files; the values weren't shown.
  - **Read-only tokens:** each VM has its token. Gitea's reads `home/gitea` and is refused `home/nats`; nats' reads `home/nats`.
  - **`home.ws`:** deployed, with no secrets.
  - **Afterwards:** the only further change is one certificate issued from `pki-home/` by the host deploys.
  - **The files stay** on the UI machine until the migration's last step. The Secrets page keeps them in step with OpenBao.

## E13. Fresh installs

- [ ] **S13.1 `./install-home-core.sh`.** The six stages, their checks, rerunning, refusing an existing install, `--no-gitea`. *Tests:* the checks and the refusal; **live** with VM IDs and addresses nothing uses. Split into four parts (2026-12-13):
  - [x] **S13.1a Settings and stage 1.** [install/home_core.py](../../install/home_core.py), run by `./install-home-core.sh` with `--check`, `--defaults` and `--set KEY=VALUE`.
    - **Settings:** asked once, with defaults worked out from the subnet: the UI machine, OpenBao and gitea at `.40`, `.41` and `.42`, VM IDs 140 to 142. That's clear of the example's (and the first install's) OpenBao at 120 and `.20`. They're kept in `ui-state/install-home-core/settings.json`.
    - **What it writes:** `home.yaml` from `networks/examples/home-core.yaml`, comments kept, and `ui-host/settings.yaml`. Neither is written by `--check`.
    - **Stage 1 refuses:**
      - network files or an OpenBao init file on this machine;
      - project VMs (tagged `nixlab` or `net-*`), or VMs named `openbao` or after the UI;
      - a planned VM ID taken;
      - anything answering at a planned address (ping, ARP, OpenBao's port).

      It then points to the migration guide, and runs `bootstrap.sh --check`.
    - **Resuming:** once stage 2 has started, a rerun accepts the VMs it made itself.

    *Tests:* the defaults, the settings' checks, asking; `home.yaml` passing the network checks with its comments kept, and the UI settings passing `ui-host.yaml`'s; each refusal; stage 1 with fakes, resuming included. *Live:* on this workstation it refuses, listing the network files, both init files and every project VM.
  - [x] **S13.1b Releases without the UI:** `nixlab-ui release list|make|select` on the UI machine, for stage 3's first release. `ui.server.releases.main` uses the UI's own `Releases` and `Selection`, so it has the same checks, tags and worktrees; `--by` records the account. The `nixlab-ui` wrapper runs it as `nixlab` from the checkout, with the network repository. *Tests:* list, make with `--select` (the tag's message names the account, the release is checked out), and refusals (uncommitted changes, an unknown tag); the UI machine's configuration evaluated with Nix.
  - [x] **S13.1c Stages 2 to 6**, each skipped when done: the template (`bootstrap.sh`), the UI machine (`ui-host.yaml` with the network repository and an empty bootstrap set), the first account over SSH, the core deployed on the UI machine (OpenBao twice, then gitea), the hand-over. *Code:* in `install/home_core.py`. Stages 3 to 5 run on the UI machine over SSH (admin, the deployment key) through `nixlab-ui`: `release` for the first release (`first_light`, selected), `user add` on a terminal for the account, and the new `nixlab-ui playbook` to deploy as the UI's runs do. The state file records the stages done; the template counts as done when it exists. The hand-over copies home's root here and lists the UI's address, the DNS records and the backup. `--no-gitea` leaves gitea out of `home.yaml` and the deploys. *Tests:* each stage's commands with a fake runner (skipping what's done, the first release only when there's none, the account on a TTY, OpenBao twice then gitea, none with `--no-gitea`), the hand-over, and `home.yaml` without gitea passing the checks. **Live** waits for S13.1d and a go-ahead.
  - [x] **S13.1d Gitea as the network repository's remote** (a repository and a deploy key in gitea, the push), with `--no-gitea`. *Code:* [ui/server/remote.py](../../ui/server/remote.py), `nixlab-ui remote gitea`, run by the install's stage 5 after gitea's deploy. Each part is made only when missing:
    - a private repository, owned by gitea's admin, whose login is read with the Secrets code (it refuses a public one);
    - `nixlab`'s SSH key as a deploy key with write access;
    - trust through `@cert-authority` for gitea's names, from home's SSH host CA;
    - the remote, `origin`, at gitea's own clone address.

    It then pushes the branch, with its upstream, and the tags. Gitea's API is reached over HTTPS when gitea serves it, trusting home's root. *Tests:* against a fake gitea API, with a bare repository as its clone address: the repository, the key and the push (branch, tags, upstream); a second run that adds nothing; a public repository refused; a wrong login reported without the password; the known_hosts line. **Live:** for the existing install, run `nixlab-ui remote gitea` on the UI machine (waits for a go-ahead).
  - **S13.1d live** (2026-12-13): `nixlab-ui remote gitea` on the UI machine made `gitadmin/networks` in home's gitea, private, added the UI machine's key and pushed `main` and the tags `2026-12-13.1` to `.3`; `main` follows `origin/main`. Gitea gives its clone address by IP (`gitea@192.168.1.4:gitadmin/networks.git`) until `public_host` is set.
  - [x] **S13.1e The remote in the UI** (added 2026-12-13). Admins choose the network repository's remote on a **Remote** page: gitea on home, another SSH or HTTPS address, or none, after a fresh code, logged to `ui-state/remote.log`. *Code:* `Remotes` in [ui/server/remote.py](../../ui/server/remote.py), `GET`/`POST /api/remote` (admin), `Remote.tsx`. Another address is checked (no plain http, no login in it, no local path), fetched, then synced without merging, and the tags pushed. *Tests:* the address checks; admins only and the fresh code; gitea through the API; another address pushed; one whose branch has other commits (nothing pushed, both sides listed); moving and removing, with the log.
  - [ ] **S13.1 live: deferred** (2026-12-13). The home node can't be used: stage 1 refuses any Proxmox host with VMs tagged `nixlab` or `net-*`, which keeps the install away from a real network, and that check stays. Containers can't stand in for Proxmox and VMs. The plan is a nested Proxmox VE in a local QEMU/KVM VM on the workstation (KVM and nested virtualization are available; about 10–12 GB of RAM for the UI machine, OpenBao and gitea), standalone and not in a cluster, on a private libvirt network, run from a fresh clone whose `proxmox/.env` points at it. Until then, the stages are covered by the unit tests only.

- [x] **S13.2 Rebuilding a lost UI machine** (added 2026-12-13, found while writing S14.1). Before this, `ui-host.yaml` couldn't rebuild a lost UI machine:
  - The network files came over only as a first commit, with no history, so the remote then counted as diverged.
  - A backup's `proxmox/.env` named key files the workstation didn't have.
  - Accounts weren't restored.

  *Code:* in [ui-host-install.yml](../../playbooks/tasks/ui-host-install.yml):
  - `networks_from` may be a git repository: a clone's folder, or a URL, cloned on the workstation with its credentials. It's installed from a bundle with its branch, tags and remote, and refused with uncommitted changes. A folder inside another repository is still a plain folder.
  - An unpacked backup works as `bootstrap_from`: `ui_host_env` reads key files named in the old machine's `keys/` from the backup's `keys/`, and `ui/users.json` is installed when the machine has no accounts.
  - The message after installing asks for a first account only when there's none.
  - The install's hand-over lists the core hosts' aliases and says how to give gitea its name (`public_host`).

  *Tests:*
  - a clone with history and a remote, a `file://` URL, a repository without a remote, uncommitted changes, and a folder inside the code repository;
  - a backup as the bootstrap set;
  - the filter;
  - the hand-over with an alias and without gitea.

  **Live:** not run. Rebuilding the UI machine would replace the real one; it belongs with the deferred S13.1 live test.

## E14. Documentation

- [x] **S14.1 Architecture decision and READMEs.** What each story didn't already cover: ARCHITECTURE.md §11, the README's quickstart and deploy sections, secrets/README.md. *Done* (2026-12-13): decision 19 in [ARCHITECTURE.md](../ARCHITECTURE.md#11-architectural-decisions); the README starts with the two ways to run the project, the home core's install, what to do when something breaks, and the terminal on the UI machine; [secrets/README.md](../../secrets/README.md) lists the admin, UI and identity files and has a section on the home core.
