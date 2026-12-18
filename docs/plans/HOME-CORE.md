# Plan: core services on home: OpenBao, the web UI and git

Today the project is deployed from your workstation, which holds everything: the repository, `networks/`, `secrets/`, `proxmox/.env` and the deployment SSH key. Losing it loses the network files (they're no longer committed, see [networks/README.md](../../networks/README.md)), the secrets, and OpenBao's unseal keys.

This plan moves that role onto three services on the home LAN, which together become the default home network:

- **OpenBao** (`home.openbao`, exists) holds the secrets as well as the CAs, and is treated as always-on infrastructure for deploys.
- **The web UI** runs in a VM of its own and is the only place deploys run. It is set up from a workstation, outside the network files, so it can never destroy itself.
- **Git** holds the network files: a local repository on the UI machine, optionally pushed to a hosted private repository or to a gitea on home. Deploys run from a **pinned release** of it, chosen in the UI, never from the branch being edited.

Workstations, and phones, become clients: they open the UI over HTTPS and log in with an account of the UI's own. They may clone the network repository to edit and validate, but hold no secrets.

## Progress

Decisions made (2026-12-12): every recommendation in section 8 is taken. The UI work (this plan) comes before [UPSTREAM-REACH.md](completed/UPSTREAM-REACH.md). Only one person uses the UI for now, and not from a phone. The work is split into stories in [HOME-CORE-ROADMAP.md](HOME-CORE-ROADMAP.md), which tracks progress. Home's secrets move into OpenBao after migration, from the UI machine (6.3, step 7), not before it (decided 2026-12-13).

## Ground rule: agent-developer is left alone

Nothing done for this plan, while building, testing or migrating, destroys or modifies the agent-developer network:

- **Not run on it:** `deploy-network`, `deploy-host`, `destroy-network`, `destroy-host`, pruning, `postgres-users.yaml`, `openbao-backup.yaml` against its own OpenBao, or anything else that changes a host, a disk, a bridge, its router or its OpenBao (`agent-developer.openbao`).
- **Its file isn't edited.** Migration copies `agent-developer.yaml` into the network repository unchanged (checked with `cmp`), and no release made during this plan changes it.
- **Its OpenBao-side state stays as it is.** Deploys of `home.openbao` (for `pki-nixlab/`, the pinned identity, the narrower token) leave agent-developer's intermediate (`pki-agent-developer/`), its SSH signing roles and the certificates already issued unchanged: no `-e openbao_pki_rotate=agent-developer`, no `-e openbao_pki_prune=true`. Each such deploy is checked by reading those, with the root token, before and after, and comparing.
- **Allowed: reading.** `validate-network.yaml`, `verify-network.yaml` (it only checks, over SSH), reading Proxmox, and the UI's read-only pages.
- **Tests and experiments** use the test network ([examples/test.yaml](../../networks/examples/test.yaml)), home hosts, or VM IDs and addresses nothing uses.

Changes to shared code (where the network files are read from, the pinned identity check, the narrower token in [tls-cert.yml](../../roles/nixos_base/tasks/tls-cert.yml) and [host-cert.yml](../../roles/nixos_base/tasks/host-cert.yml)) take effect on agent-developer's next deploy, which this plan doesn't run. That deploy is a separate decision, made after this plan, with what changed for it written down in the plan's Progress.

What changed for that deploy so far:
- **S10.1:** every deploy of an `openbao` host makes and renews `nixlab-admin`, so agent-developer's next deploy of `agent-developer.openbao` writes the `nixlab-admin` policy there and makes `secrets/agent-developer/openbao-admin-token`. It adds a policy and a token and changes nothing else ([roles/openbao/README.md](../../roles/openbao/README.md), The admin token).
- **S10.2:** that deploy, and every later one, uses its admin token instead of the root token, except to make an authority's own keys. The deploys of agent-developer's other hosts sign their TLS certificates (from `home.openbao`'s `pki-agent-developer/`) and SSH host certificates with the admin token of the OpenBao that signs them, once that one has made it. Backups of `agent-developer.openbao` use its admin token too.

[UPSTREAM-REACH.md](completed/UPSTREAM-REACH.md) does modify agent-developer (gitea moves out, `reach:` entries go in). It comes after this plan, and starts by lifting this rule deliberately.

## 1. Target

```
home LAN (flat; other hand-made VMs live here too)
├── openbao      managed: networks/home.yaml     secrets, TLS CA, SSH user and host CAs
├── gitea        managed: networks/home.yaml     the network repository's remote (optional)
├── nixlab       NOT in any network file         the UI, the deploy runs, the bootstrap set
│                set up by its own playbook from a workstation
└── workstations HTTPS to nixlab, with accounts  no secrets, no deploys
```

| Who | Deploys | From |
|---|---|---|
| A workstation | the UI machine (create, configure, update) | `playbooks/ui-host.yaml` and its settings file |
| The UI machine | every network, the template, `home.openbao`, `home.gitea` | the UI, or a terminal on it |

The UI machine is deployed by something other than itself on purpose: no run in the UI can target the machine it runs on.

## 2. The UI machine

### 2.1 Setup

A playbook run from a workstation, `playbooks/ui-host.yaml`, with its settings in a file of its own (`ui-host/settings.yaml`, say: VM ID, name, address, keys), not in `networks/`:

1. **Creates the VM** as a **full** clone of the template (VM 110), so it's NixOS already and a template rebuild can't break it (the template page only knows the project's own clones). It gets no project tag, so `destroy-network` and pruning never touch it. Its VM ID is outside the range the network files use.
2. **Reserves its address:** checks it is in `reserved:` in `networks/home.yaml`, and stops if not, so no home host is ever given it.
3. **Configures it:** a short NixOS configuration with the UI as a native systemd service (2.5), Nix itself (NixOS has it), and a firewall allowing the home LAN (or a listed range) to 443 and SSH. The machine's name is `nixlab`.
4. **First time only:** installs the bootstrap set (4.2) and the network repository (section 3). It never overwrites them afterwards: from then on the UI machine's copies are the real ones.
5. **Every time:** updates the code checkout and restarts the service.

The service runs as its own user, with the deployment key and the key paths named in `proxmox/.env` where that user can read them, and no `SSH_AUTH_SOCK`: on the UI machine the keys are files, not a workstation's agent.

### 2.2 Access: HTTPS and accounts

The UI is reached at `https://nixlab.home.arpa` (and its address) from the home LAN, and has **accounts of its own**. It stands above OpenBao: it unseals, redeploys and restores it, so **logging in never depends on OpenBao**. Accounts are not OpenBao logins, not in OpenBao, and not in git.

- **Accounts** are in a file on the UI machine, such as `/var/lib/nixlab/ui/users.json`, readable only by the service: name, password hash (scrypt, from Python's standard library), second factors, role. Nothing else holds a copy except the bootstrap set's backup (4.4).
- **A second factor is required** for every account: TOTP first (standard library, RFC 6238), passkeys (WebAuthn) as a later addition (decision 13).
- **No sign-up page.** The first account, and resets, are made on the UI machine over SSH: `nixlab-ui user add <name>`, `nixlab-ui user reset <name>`. Admins can add and remove accounts in the UI afterwards.
- **Roles** (decision 12): one admin account for now; the roles are built in from the start so adding someone later needs no change. *admin*, everything, including destroys, the template, unsealing and accounts; *operator*, validate, verify, deploy, edit and release; *viewer*, read only. The server checks the role on every request; the page only hides what a role can't do.
- **Sessions**: a random session ID in a cookie (`Secure`, `HttpOnly`, `SameSite=Strict`), kept on the server, ending after 12 hours idle or 7 days at most, and on logout. Admins see and end sessions. The startup token goes away.
- **Asking again for the second factor** before a destroy, a template rebuild, unsealing, and account changes, on top of the Allow destroy switch and the typed name. A session left open in a browser can't do those alone.
- **Login limits**: a delay that grows with failures, per account and per address, and a log of logins and failures.
- **Who did what**: every run, commit, release and selection records the account, so the history says who as well as what. The SSH certificates page's OpenBao login stays separate: that's OpenBao's own login, for OpenBao's own certificates.
- **The access rules** in WEB-UI.md 2.2 change: the Host header must be one of the UI's names, the Origin check stays for every request that changes something, and every request needs a session except the login page itself.

**TLS.** The UI's certificate comes from `home.openbao`'s PKI, which your devices already trust, issued by the UI machine's setup and renewed by the UI itself (it has the credential, 4.2). It is valid for `nixlab.home.arpa` and the machine's address. Home's DNS is the home router's, so the name needs a record there, made by hand.

Home's intermediate can't sign that name: home has no `domain:`, so its domain is `home.home.arpa`, and its intermediate is limited to it. (Since roadmap S12.5, home's hosts are `<name>.home.arpa` and home's intermediate is limited to exactly their names, which `nixlab` can't be, so this still holds.) Setting home's domain to `home.arpa` itself would let home's intermediate sign names for every network. Instead, `home.openbao`'s deploy makes one more intermediate, `pki-nixlab/`, limited to `nixlab.home.arpa` and the UI machine's address, with one role that only the UI's credential may use. `nixlab` becomes a reserved network name, since a network called `nixlab` would get the domain `nixlab.home.arpa`. This is OpenBao's usual soft dependency: the certificate lasts a year, and a lapse is noticed long before it matters.

**Listening.** The UI listens on port 443 on its address, behind the machine's firewall, which allows the home LAN (or a listed range) to 443 and SSH. It keeps listening on 127.0.0.1 as well.

### 2.3 Getting in when something is broken

The SSH tunnel stays as the **way in that doesn't need TLS or the network name**: `ssh -L 8443:127.0.0.1:8443 nixlab`. It still asks for an account and second factor, since the accounts are local and work whatever else is down. A lost password or second factor is reset over SSH (`nixlab-ui user reset`).

- **SSH keys** in the settings file are for admins only: setup, updates, terminal deploys and resets. Tunnel-only keys aren't needed now that other workstations use HTTPS.
- **Static keys always work.** The machine may also trust `home.openbao`'s SSH user CA (it needs nothing from OpenBao at login), but never only that.

### 2.4 Several browsers

Runs already take locks, and the editor refuses to save over a file changed since it was opened. Each change is recorded under the account that made it.

### 2.5 No Docker for the UI

The UI machine is NixOS, which has Nix, so the UI doesn't need the project's Docker image there.

- **The service** runs `python -m ui.server` from a virtualenv made from `requirements.txt` with the versions pinned there (`programs.nix-ld` lets the libraries' prebuilt wheels run on NixOS), and the front end built by Nix's `nodejs`. Ansible comes from the same virtualenv, so runs use the pinned version, as in the image today.
- **`./ui.sh --docker` goes**, with the image's UI stage (`web` and the final stage in the `Dockerfile`), the UI's mounts in WEB-UI.md 3.2, and the Docker parts of [ui/README.md](../../ui/README.md). `./ui.sh` keeps running the UI from `.venv` on a workstation, for working on the UI.
- **The image's `nix` stage stays:** `bootstrap.sh` builds the installer ISO in it on a workstation without Nix, which is where `install-home-core.sh` starts (6.2). On the UI machine, `bootstrap.sh` builds with the machine's own Nix instead, the same way it does inside the image today (`NIXLAB_IN_CONTAINER=1`), under a clearer name such as `NIXLAB_NATIVE_NIX=1`.

## 3. Network files in git

### 3.1 One setting for where they are

The playbooks already read the files from `network_config_dir` ([roles/network_config/tasks/main.yml](../../roles/network_config/tasks/main.yml)). The UI server hard-codes `<root>/networks` ([ui/server/networks.py](../../ui/server/networks.py)). Both read one setting instead, defaulting to `networks/` so a workstation that deploys works as today. On the UI machine it points at the network repository's clone, such as `/var/lib/nixlab/networks`. `networks/examples/` and `networks/schema/` stay in the code repository.

### 3.2 Remotes

The UI machine always works from its own clone. The option is what its remote is:

| Option | Remote | Gives |
|---|---|---|
| Local only | none | history and undo; no copy elsewhere, so it needs a backup |
| Hosted | a **private** repository (GitHub, GitLab, …) over SSH | an off-site copy on every push |
| Gitea on home | `home.gitea` over SSH | the same, on your own network |

- **Hosted means private.** The files show addresses, port forwards and users. The UI warns when the remote can be read without credentials.
- **Credentials:** an SSH deploy key with write access to that one repository, on the UI machine.
- **Gitea is deployed from these files,** so it can't be the only copy. With gitea down the UI works from its clone and says how many commits aren't pushed, and pushes them once it's back. A rebuilt gitea gets the whole history pushed to it. Gitea's first deploy comes from the local clone.

### 3.3 What the UI does with git

- **Saving a file commits it**, with a message from the change, then pushes.
- **Before editing it pulls**, fast-forward only. If the histories diverged (someone pushed from a workstation and the UI has unpushed commits), it stops and shows both; it never merges.
- **Uncommitted changes** (an edit in a terminal on the UI machine) are shown, and can't be released until committed.
- The network page shows the repository's state: branch, last commit, ahead/behind, and how far the branch is ahead of the selected release.

### 3.4 Pinned releases

Editing and deploying are separate. The branch is where changes are made; a **release** is a tag on it, and deploys use only the **selected** release.

- **A release is an annotated tag** named by date and a counter, such as `2026-12-12.1`, with a **code name** and notes. The UI makes one from the branch's head ("Release…"), only when every file passes validation, and pushes it. Tags pushed from a workstation are fetched and listed too.
- **Code names.** The admin may type one, or the UI makes one the way Docker names containers: an adjective and a name, such as `eager_turing`, picked again until it's unused. Lowercase letters, digits, `_` and `-`, unique across releases. The tag stays the date and counter, so releases sort by time and the name can be anything; the code name is in the tag's message (`Code name: eager_turing`) and shown next to the tag wherever a release appears (`2026-12-12.1 eager_turing`). Releases can be found by either.
- **Tags never move.** The UI never changes or deletes one, and refuses a tag that changed on the remote since it was fetched (the commit it names differs from the one recorded), since that would change what a past run says it deployed.
- **One release covers every network file.** The files are checked together and refer to each other (`upstream`, `security: instance: home.openbao`), so pinning networks to different releases could deploy a combination never checked. One release is selected for all of them.
- **Deploys run from a read-only checkout** of the selected release (a `git worktree` at `releases/<tag>/`, made when it's selected), with `network_config_dir` pointing there for the run. The editor keeps working on the branch.
- **Selecting a release** shows its notes, its diff from the selected one, and its checks against the code as it is now. It is refused if it doesn't validate (after a schema change, say), with the errors.
- **Selecting an older release** is a configuration rollback, not a data rollback: hosts it lacks become orphans, which `deploy-network`'s prune asks about as now, and data on disks stays as it is. The UI says so before selecting.
- **Each run records** the release, its commit, and the code repository's commit in `run.json`, so the history says what was deployed with what. Each release records the code commit it was validated with, and the UI warns when the code has changed since.
- **"Release and select"** in one step keeps a small fix quick: edit, save, release, select, deploy.
- **Destroy uses the selected release** too, so a host removed on the branch but still in the release is destroyed as the release describes it.

### 3.5 Public outputs go in the repository

The CA certificates and public keys in `secrets/` today (`openbao-pki-root.crt`, `*-tls.crt`, `openbao-ssh-user-ca.pub`, `openbao-ssh-host-ca.pub`) aren't secret, and every workstation needs some of them (`known_hosts`, trusting the TLS root). Deploys write them into the network repository, such as `public/<network>/`, and commit them to the branch, not to the release they ran from: a release only ever holds what was in it when it was made. Diagrams (`docs/network-diagrams/`) are derived and stay out.

## 4. Secrets in OpenBao

### 4.1 Where each kind goes

| Kind | Today | After |
|---|---|---|
| Host secrets (`*.env`, `postgres-users.env`, VPN keys) | home: files; agent-developer: its own OpenBao | OpenBao. Home moves to `secrets.provider: openbao`, using the import that [host_secrets](../../roles/host_secrets/tasks/main.yml) already does (source `imported`). agent-developer keeps its own (`centralized-local`). |
| Tokens OpenBao issued (`*-deploy-token`, `*-read-token`) | files | OpenBao, or not kept: deploys can mint them again |
| Public outputs | files | the network repository (3.5) |
| Bootstrap set: unseal keys, the Proxmox token, the deployment SSH key, the UI's OpenBao credential | files and `proxmox/.env` | the UI machine only (4.2) |
| Root token | `openbao-init.json` | offline (4.3) |
| Snapshots | `secrets/<network>/backups/` | off both machines (4.4) |

### 4.2 The bootstrap set

What the UI machine keeps outside OpenBao, so that a sealed, broken or lost OpenBao can be unsealed, redeployed or restored from it:

- `home.openbao`'s unseal keys
- the Proxmox token and the deployment SSH key (in OpenBao they would leave nothing able to deploy OpenBao)
- the UI's own OpenBao credential (4.3)
- the OpenBao host's own deploy needs: its TLS certificate files and init state, so deploying `home.openbao` never needs OpenBao or the git remote

Everything else a deploy needs comes from OpenBao or the network repository.

### 4.3 A narrower admin token

The deploys use the root token today: `roles/openbao` for engines and policies, [tls-cert.yml](../../roles/nixos_base/tasks/tls-cert.yml) and [host-cert.yml](../../roles/nixos_base/tasks/host-cert.yml) to sign certificates, and host_secrets until a network's deploy token exists. This step replaces it with a token for the UI machine, with a policy covering what deploys do and no more, made and renewed by `home.openbao`'s deploy like the existing tokens. The root token then leaves the UI machine: it goes, with a copy of `openbao-init.json`, somewhere offline (a password manager, paper), and is needed only to recover.

### 4.4 Backups

Regular OpenBao snapshots ([openbao-backup.yaml](../../playbooks/openbao-backup.yaml)) and a copy of the bootstrap set and the UI's accounts file (2.2), encrypted, somewhere that is neither the UI machine nor OpenBao. Restoring a snapshot needs the unseal keys, so the two are kept together and away from both.

## 5. OpenBao always on

With host secrets in OpenBao, every home deploy needs `home.openbao` up and unsealed, as agent-developer's deploys need theirs today. What makes that livable:

- **The UI shows OpenBao's state** (`/v1/sys/health`, no token needed) in the header, and has an **Unseal** button using the bootstrap set's keys.
- **Order:** network deploys go router, OpenBao, then the rest, as they already do for a network with its own OpenBao.
- **A deploy that stops because OpenBao is sealed or down** says so and points to the Unseal button, instead of a secrets error.
- **Recovery runbook** in the README:
  - *Sealed* (a reboot or power cut): Unseal.
  - *OpenBao VM lost*: redeploy `home.openbao`, restore the latest snapshot.
  - *UI machine lost*: rerun `ui-host.yaml` from a workstation with the bootstrap set's backup, then clone the network repository from its remote.

Running hosts are unaffected either way: SSH trust and TLS certificates are on the hosts and don't need OpenBao, as now.

## 6. The default home network

### 6.1 The example

`networks/examples/home-core.yaml`: a home network with `openbao` (TLS, PKI, SSH user and host CAs) and `gitea`, both `core: true`, and the UI machine's address in `reserved:`. It is what a fresh install starts from, and what other networks name as their `upstream`.

### 6.2 A fresh install: `./install-home-core.sh`

One script, run once from a workstation, takes an empty Proxmox node to a working core. It doesn't do the stages' work itself; it runs the tools that do, in order:

| Stage | Runs on | Does |
|---|---|---|
| 1. Check | workstation | Proxmox reachable, its token, the home bridge, SSH keys, the UI machine's VM ID and address free (`bootstrap.sh --check`, plus the UI machine's own checks) |
| 2. Template | workstation | `./bootstrap.sh` |
| 3. UI machine | workstation | `playbooks/ui-host.yaml` (2.1), with the network repository made on the UI machine from `home-core.yaml`, the settings you gave, and its first release |
| 4. First account | UI machine, over SSH | `nixlab-ui user add`: asks for a password, shows the TOTP QR code in the terminal (2.2) |
| 5. Core | UI machine, over SSH | deploys `home.openbao` (twice, as today, for its own host certificate), then `home.gitea`, adds gitea as the network repository's remote and pushes |
| 6. Hand-over | workstation | prints the UI's URL, the DNS record to add on the home router, the TLS root to trust on your devices, and what to back up (4.4) |

- **Why not `bootstrap.sh`.** `bootstrap.sh` stays "build the template": the Template page runs it later, on the UI machine, and if it also set up the UI machine, a template rebuild from the UI would be the UI deploying itself.
- **Why stage 5 runs on the UI machine.** Secrets are made where they will live. If the workstation deployed `home.openbao`, the unseal keys and root token would land on the workstation, to be moved and then removed. The workstation only starts the run there, over SSH.
- **Settings** are asked for once, with defaults, and saved in the UI machine's settings file (2.1) and the network repository: the home subnet and gateway, addresses and VM IDs for the UI machine, OpenBao and gitea, the UI's name, the first account's name.
- **It can be run again.** Each stage checks whether it is done (the template exists, the VM exists and answers, an account exists, the core hosts are deployed) and skips it, so a failure halfway is fixed and the script rerun.
- **It refuses an existing install.** If it finds project VMs, an OpenBao, or a `secrets/` with an init file, it stops and points to 6.3.
- **Gitea is optional:** `--no-gitea` leaves the network repository local only (3.2), for adding a remote later.

### 6.3 Migrating an existing install

An install made before this plan, like the current one, has the template, `home.openbao` and `secrets/` on a workstation, and deploys from there. Moving it to the UI machine, written up as `docs/MIGRATING-TO-HOME-CORE.md`:

1. **Stop deploying from the workstation** for the duration, so the copies below stay current.
2. **Set up the UI machine** (`ui-host.yaml`), without stage 3's new network repository.
3. **Copy over, once:** `secrets/`, `proxmox/.env` and the key files it names, and the deployment SSH key. Then `openbao-check.yaml` from the UI machine (6.5): nothing is deployed until it passes.
4. **Make the network repository** from the workstation's `networks/*.yaml`, commit, and make the first release. Every file in it is byte-for-byte the workstation's (`cmp`), agent-developer's above all. `reserved:` in home gets the UI machine's address.
5. **Make the first account** (stage 4).
6. **Check from the UI machine:** validate, then `verify-network` for every network, then a deploy of one **home** host that changes nothing (never an agent-developer host: see the ground rule). Every run should succeed without the workstation.
7. **Home's secrets into OpenBao** (4.1) and the narrower token (4.3), as their own steps, once the UI machine is the one deploying.
8. **Remove the workstation's copies:** `secrets/` (after the backup in 4.4), `proxmox/.env`, and its `networks/*.yaml`. The workstation keeps its SSH keys and a clone of the code repository; from then on a terminal deploy from it stops, since it has no secrets.

Moving gitea from agent-developer to home ([UPSTREAM-REACH.md](completed/UPSTREAM-REACH.md), section 6) is separate, and can come before or after.

### 6.4 Protecting the core

`home.openbao` and `home.gitea` are managed hosts, so `destroy-network home` would delete both. With `core: true` on them, `destroy-network` refuses a network that has core hosts, and `destroy-host` on one asks for a second confirmation (as for OpenBao's backup today). `core:` is valid only on home networks.

Agent-developer's hosts reach `home.gitea` with `reach:`. UPSTREAM-REACH.md refuses `openbao` targets, so they still never reach `home.openbao`.

### 6.5 Never replacing an existing OpenBao

The current `home.openbao` is kept through all of this: migration adopts it, and nothing in this plan makes a second one or starts it over. Replacing it would mean a new TLS root on every device, a new SSH CA on every host, and the loss of every secret in it.

**Already in place.** [roles/openbao, configure.yml](../../roles/openbao/tasks/configure.yml) stops when OpenBao is initialized but there's no `<host>-init.json` (line 167), when it isn't initialized but the file exists (line 86), and when the file's root token is refused (line 223). Its deploy stops when the PKI root or SSH CA key differs from the files in `secrets/`. `host_secrets` writes a file over OpenBao's values only with `-e secrets_push=true`. Destroying an openbao host takes a snapshot first.

**What this plan adds:**

1. **A pinned identity.** OpenBao's `cluster_id` (in `/v1/sys/health`, no token needed, while unsealed) stays the same for as long as its storage does. Its first deploy records it, with the PKI root's and SSH CAs' fingerprints, in the network repository (`public/home/openbao.json`, 3.5). Every deploy of the host and every deploy that uses it compares: an OpenBao at that address with another ID, or another root, is a different OpenBao (a reinstall, a wiped disk, another server on the address), and the deploy stops and says what differs. Accepting a new one means deleting the recorded file deliberately, as moving `init.json` away does today.
2. **The fresh-install script looks before it makes anything** (6.2, stage 1). It stops if any VM is named `openbao` or tagged by the project, if the planned VM IDs are taken, or if anything answers at the planned OpenBao address on 8200 or the planned addresses at all (ping and ARP, since the home LAN has VMs the project doesn't know about). Its defaults never pick `home.openbao`'s current address or VM ID.
3. **Migration adopts, never initializes** (6.3). Before the UI machine deploys anything, a check-only run (`openbao-check.yaml`) confirms, from the UI machine: the copied `init.json` unseals and its root token works, the PKI root and SSH CAs match `secrets/`, and the `cluster_id` is the one the workstation sees. It records the identity (1). Only then does migration go on.
4. **Restoring a snapshot is guarded.** The recovery runbook's restore (section 5) refuses to restore over an OpenBao that is unsealed and holds data unless asked to with a typed confirmation, and takes a snapshot of what's there first.
5. **`core: true`** (6.4): `destroy-network home` is refused, and `destroy-host` on it asks twice.

## 7. Alternatives to OpenBao

Listed for comparison; nothing here implements them. The project chooses providers by name (`secrets.provider`, `pki.provider`, `administrative_identity.provider`), so adding one is a new provider value and its roles, not a change to the network files.

| Tool | Secrets | TLS CA | SSH CA | Notes |
|---|---|---|---|---|
| [HashiCorp Vault](https://www.vaultproject.io/) | yes | yes | yes | OpenBao's upstream; the same API, so close to a drop-in. Business Source License since 2023, which is why OpenBao forked. |
| [Infisical](https://infisical.com/) | yes | yes | yes | Open source core with paid features; a web UI and its own API. Newer, with a different model (projects, environments). |
| [SOPS](https://github.com/getsops/sops) with age | yes | no | no | Secrets encrypted in the git repository; no server to keep up. Pairs with step-ca for certificates. The opposite trade-off to this plan: nothing always-on, but no audit log or short-lived tokens. |
| [Smallstep step-ca](https://smallstep.com/docs/step-ca/) | no | yes | yes | A CA only (ACME too). With SOPS, covers what OpenBao does here without a secrets server. |
| [CyberArk Conjur](https://www.conjur.org/) (open source) | yes | no | no | Secrets only; aimed at larger deployments. |
| [FreeIPA](https://www.freeipa.org/) | no | yes | partly | Identity (LDAP, Kerberos) with a CA and SSH key distribution; heavy, and it overlaps the `ldap` host type. |
| [Teleport](https://goteleport.com/) | no | no | yes | An access proxy issuing SSH certificates, with session recording; replaces `scripts/ssh-cert` and the SSH user CA, not secrets or TLS. |

## 8. Decisions

All decided on 2026-12-12, taking each recommendation.

1. **Where the UI machine's settings live.** **Decided: a file of its own** (`ui-host/settings.yaml`), not `networks/home.yaml`, so no network deploy or destroy can reach it. Its address still goes in home's `reserved:`, checked by the setup.
2. **Remote for the network repository.** **Decided: support all three in section 3.2**, local only as the default, with gitea as the documented setup once the core exists.
3. **Commit granularity.** **Decided: one commit per save**. Squashing can come later; small commits make "what changed before this deploy" easy to read.
4. **Diverged histories.** **Decided: stop and show**, never merge in the UI. Fixing it is a `git` job on the UI machine.
5. **Public outputs in the network repository** (3.5). **Decided: yes**, under `public/<network>/`.
6. **Home's secrets into OpenBao.** **Decided: yes**, with home's `secrets.provider: files` removed, as the step after the UI machine exists.
7. **Root token offline** (4.3). **Decided: yes**, after the narrower token works everywhere the root token is used now.
8. **`core: true`** (6.4). **Decided: yes**, valid only on home networks.
9. **Deploy only from releases?** **Decided: yes, always**, including a terminal on the UI machine, whose playbooks would read the selected release's checkout by default. The alternative, deploying from the branch when no release is selected, is quicker for experiments but brings back "what exactly was deployed?". `network_config_dir` on the command line still points a playbook elsewhere, deliberately.
10. **Release names.** **Decided: date and a counter** (`2026-12-12.1`), made by the UI, **with a code name** the admin types or the UI generates Docker-style (3.4). Semantic versions say little about network files.
11. **Pin the code too?** A release could also name a code-repository tag, and the UI machine check that out for the run. **Decided: not yet**: record the code commit and warn when it changed (3.4). Pinning both is worth it once the code repository has releases of its own.
12. **Roles.** **Decided: admin, operator and viewer** (2.2), with one admin at first. Fewer roles are easy to add to later than to take away.
13. **Second factors.** **Decided: TOTP required from the start, passkeys later.** TOTP needs only the standard library; passkeys need a WebAuthn library and the UI's name to stay fixed, and are worth adding once the name is settled.
14. **Password hashing.** **Decided: scrypt** from Python's standard library, rather than adding argon2. Both are fine for a handful of accounts; one fewer library is one fewer thing to pin.
15. **The fresh-install script's name and scope.** **Decided: `./install-home-core.sh`**, for fresh installs only, refusing an existing one (6.2), with migration as a written guide rather than a script: it is done once per install, and each step wants a person to check it.

## 9. Steps

Each step ends usable.

1. **Network files location.** One setting for the UI and playbooks (3.1). Tests. Nothing else changes.
2. **Network repository.** Git in the UI server: commit on save, push, fast-forward pull, ahead/behind, the warnings (3.3). Works on a workstation as well as the UI machine.
3. **Releases.** Making (with code names), listing and selecting releases, the worktree checkout, runs reading it, the release and commits in `run.json`, rollback warnings (3.4).
4. **UI machine setup.** `playbooks/ui-host.yaml` and its settings, the NixOS configuration, the native service, the firewall and admin keys (2.1, 2.3), and removing the UI's Docker option (2.5). Checked by setting one up on a test VM ID. Until step 5, the UI there is reached through the tunnel with today's token.
5. **Accounts.** The users file, `nixlab-ui user`, login with TOTP, sessions, roles, asking again before destructive actions, login limits, the account in every run, commit and release, the new access rules, HTTPS with a certificate from `home.openbao`'s `pki-nixlab/` intermediate, and `nixlab` as a reserved network name (2.2). Works on a workstation as well, on 127.0.0.1.
6. **OpenBao in the UI.** Health in the header, the Unseal button, clearer messages when a deploy stops on a sealed OpenBao (section 5).
7. **Home's secrets in OpenBao.** The switch and import (4.1), the bootstrap set (4.2), public outputs in the repository (3.5).
8. **Narrower admin token.** The policy and token, used by every deploy that uses the root token now, then the root token offline (4.3).
9. **Core.** `core: true` and the example `home-core.yaml` (6.1, 6.4), the pinned OpenBao identity, `openbao-check.yaml` and the guarded restore (6.5), the recovery runbook (section 5). Moving gitea to home follows UPSTREAM-REACH.md.
10. **Migration.** `docs/MIGRATING-TO-HOME-CORE.md`, written and checked by migrating the current install (6.3).
11. **`./install-home-core.sh`.** The stages, their checks, rerunning, refusing an existing install, `--no-gitea` (6.2). Checked on a spare Proxmox node or with VM IDs and addresses no install uses.
12. **Docs.** README, [ui/README.md](../../ui/README.md), [secrets/README.md](../../secrets/README.md), a decision in [ARCHITECTURE.md §11](../ARCHITECTURE.md#11-architectural-decisions).

## 10. Out of scope

- **Logging in to the UI with OpenBao, or with an outside identity provider (OIDC).** The UI stands above OpenBao (2.2); an outside provider would make the UI depend on something else that can be down.
- **Reaching the UI from outside the house.** Use a VPN to the home LAN; the UI itself stays LAN-only.
- **Implementing another secrets or CA provider** (section 7).
- **OpenBao with more than one node.** Always-on here means "up and unsealed when you deploy", restored from snapshots, not highly available.
- **Deploying from several machines.** Workstations edit and validate; only the UI machine deploys, since it alone holds the bootstrap set.
