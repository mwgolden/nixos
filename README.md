# NixOS on Proxmox

Builds whole lab networks on Proxmox from a single NixOS base image.

You describe a network in one YAML file: its subnet, its VMs and the services they run. Ansible builds it. Every VM is a clone of the same NixOS template, and what it becomes (router, database, Git server, reverse proxy) is decided entirely by the NixOS configuration the deploy installs on it. That's the point of using NixOS here:

- **The whole system is configuration.** Packages, services, users, firewall rules and network addresses are all in `.nix` files, kept in this repository. Nothing is set up by hand on a VM, so there's nothing to forget when you rebuild one.
- **Changes are atomic.** `nixos-rebuild switch` moves a VM to its new configuration in one step, or not at all, and the previous version is kept for rollback.
- **One base image fits every role.** The template only carries the common basics. A deploy turns a clone into any host type, and turns an existing VM into a new version of itself the same way.
- **Redeploying is safe.** Running a deploy again converges each VM on what its file says, so the same command creates, updates and repairs.

On top of that, the project manages the parts that make a network:

- **Isolated networks:** a Proxmox bridge with no physical port, behind a NixOS router VM that does NAT, the firewall, DHCP and DNS. The lab reaches the internet but not your home LAN.
- **A DMZ:** an optional second bridge behind the same router for published hosts, such as the reverse proxy. If one of them is taken over, it still can't reach the rest of the lab, apart from the specific ports the configuration allows.
- **Ways in from home**, from narrowest to widest: port forwards, published HTTPS routes through a Caddy reverse proxy, and a WireGuard VPN.
- **Services:** PostgreSQL, Gitea with an Actions runner, Garage (S3), LDAP, NATS with JetStream, OpenBao for secrets, Prometheus and Grafana, nginx, and a workstation with a non-root user, each a host type with its own role.
- **Checks:** files are validated before anything changes, and every deploy ends by testing the network: addresses, DNS, internet access, isolation and DMZ rules.

The design and its decisions are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Two ways to run it

- **The home core** (the usual way): one VM on your home LAN, the **UI machine**, holds the secrets and the network files and runs every deploy. You use it from a browser. `home.openbao` keeps secrets and issues certificates, and an optional `home.gitea` keeps a copy of the network files. `./install-home-core.sh` sets all of this up from an empty Proxmox node. See [The home core](#the-home-core).
- **From a workstation**: this checkout holds `networks/`, `secrets/` and `proxmox/.env`, and you run the playbooks in a terminal. It's quicker for trying the project with a throwaway network, and every playbook below works this way. See the [Quickstart](#quickstart).

Both need the same [prerequisites](#prerequisites) on the workstation.

## The home core

You need a Proxmox host, and Docker and [uv](https://docs.astral.sh/uv/) on your workstation.

1. **Install Ansible and make the SSH keys**, as in step 1 of the [Quickstart](#quickstart). Then **point it at Proxmox**, as in its step 2.
2. **Install the core:**

   ```bash
   ./install-home-core.sh --check   # only checks: Proxmox, the keys, and that the addresses and VM IDs are free
   ./install-home-core.sh
   ```

   It asks for each setting, with defaults you can take: the home subnet and gateway, and an address and VM ID for each of the UI machine, OpenBao and gitea. Then it:
   - builds the template;
   - sets up the UI machine;
   - makes your account, which asks for a password and shows a QR code for your authenticator app;
   - deploys `home.openbao` and `home.gitea` from the UI machine;
   - makes gitea the network files' remote.

   Each stage is skipped when it's already done, so after a failure, fix the cause and run it again. `--no-gitea` leaves gitea out. The script refuses a Proxmox host that already has the project's VMs; to move an install made from a workstation, follow [docs/MIGRATING-TO-HOME-CORE.md](docs/MIGRATING-TO-HOME-CORE.md) instead.
3. **Do what it lists at the end:**
   - add the DNS records on your home router (`nixlab.home.arpa`, `openbao.home.arpa`, `gitea.home.arpa`);
   - trust home's TLS root on your devices (copied to `ui-state/install-home-core/home-root.crt`);
   - download a backup from the UI's **Secrets** page and keep it off the UI machine.
4. **Open the UI** at `https://nixlab.home.arpa/` and log in. From there you edit network files, make and select a **release**, and deploy it. Deploys always run from the selected release, never from unreleased edits. Details are in [ui/README.md](ui/README.md).

On the UI machine, `nixlab-ui` does the same from a terminal (as `admin`, over SSH):
- `nixlab-ui user …` manages accounts;
- `nixlab-ui release list|make|select` manages releases;
- `nixlab-ui remote gitea` makes gitea the remote;
- `nixlab-ui playbook playbooks/<file>.yaml …` runs a playbook the way the UI's runs do.

To update the UI machine to newer code, commit it and run `ansible-playbook playbooks/ui-host.yaml` from the workstation. That's the only playbook a workstation still runs; the UI machine is never deployed by itself. The design is decision 19 in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#11-architectural-decisions).

### When something breaks

- **OpenBao is sealed** (after a reboot or a power cut): deploys stop. Use the **Unseal** button in the UI's header.
- **The OpenBao VM is lost:** deploy `home.openbao` again from the UI, then restore its latest snapshot ([roles/openbao](roles/openbao/README.md#backups)).
- **The UI machine is lost:** on a workstation, unpack the latest backup, then run:

  ```bash
  ansible-playbook playbooks/ui-host.yaml -e ui_host_bootstrap_from=<the backup's folder> \
    -e ui_host_networks_from=<the remote's URL, or a clone of it>
  ```

  That gives the new machine the backup's secrets, Proxmox token, keys and accounts, plus the network repository with its history, tags and remote. A URL is cloned on the workstation, with its credentials. The new machine has a new SSH key, so on the UI's **Remote** page use **Gitea on home** (or add the key to your remote yourself), then select a release.

Running hosts keep working through all of these: their SSH trust and TLS certificates are on the hosts.

## Quickstart

This deploys a throwaway network from a workstation. Each step links to the section with the details.

1. **Install Ansible and make the SSH keys** ([Prerequisites](#prerequisites)):

   ```bash
   uv venv .venv
   uv pip install --python .venv/bin/python ansible proxmoxer requests requests_toolbelt netaddr
   .venv/bin/ansible-galaxy collection install community.proxmox community.general ansible.posix ansible.utils
   ssh-keygen -t ed25519 -f ~/.ssh/nixos-installer
   ssh-keygen -t ed25519 -f ~/.ssh/nixos-deployment
   ```

2. **Point it at Proxmox.** Create a user and API token for the playbooks ([Creating the Proxmox user and API token](#creating-the-proxmox-user-and-api-token)), put its secret and the key paths in `proxmox/.env` ([Configuration](#configuration)), and write this site's Proxmox host, node and template build address in `site/proxmox.yaml` beside the network files, with its templates in `site/templates.yaml` ([Site settings](#site-settings)).

3. **Build the template**, VM 110 ([Building the template](#building-the-template)):

   ```bash
   ./bootstrap.sh
   ```

4. **Describe a network.** The example is an isolated network with a router, a web server on its LAN, and a reverse proxy in its DMZ. Copy it, and set the router's `wan_ip` to a free address on your home LAN:

   ```bash
   cp networks/examples/test.yaml networks/test.yaml
   ```

5. **Check it and deploy it** ([Deploying VMs](#deploying-vms-from-the-template)):

   ```bash
   source proxmox/.env
   ansible-playbook playbooks/validate-network.yaml
   ansible-playbook playbooks/deploy-network.yaml -e network=test
   ```

   This creates the bridges, the router, then each VM, and ends with the network checks.

6. **Open the site.** Point the name at the router's `wan_ip` in `/etc/hosts`, then browse to `https://web.test.home.arpa/`. To avoid the browser's certificate warning, trust `secrets/test/test-proxy-ca.crt`. (Once you have a home OpenBao with a TLS root, one file covers every network instead; see [roles/openbao](roles/openbao/README.md#tls-certificates).)

   ```text
   192.168.1.90  web.test.home.arpa
   ```

7. **Remove it** when you're done, including its bridges:

   ```bash
   ansible-playbook playbooks/destroy-network.yaml -e network=test -e remove_bridge=true
   rm networks/test.yaml
   ```

To build your own network, start from [networks/README.md](networks/README.md), which describes every setting.

## Web UI

The web UI shows each network's topology and which hosts are running. You configure a host by selecting it there, add VMs and services by dragging them on, and review each change before it's saved and committed; the editor has forms and the raw YAML. Runs stream in a console at the bottom of the page. It makes and selects releases, and runs validate, verify, deploy and destroy, which you can watch live. It also builds the template, unseals OpenBao, and manages hosts' secrets, accounts and the network files' remote.

On the home core it runs on the UI machine. On a workstation, run it from this checkout:

```bash
./ui.sh            # from .venv, after: uv pip install --python .venv/bin/python -r requirements.txt
```

`./ui.sh` prints the URL, for `127.0.0.1` only. You log in with an account of the UI's own (`./ui.sh user add <name>`, which `ui.sh` offers when there's none). The network files stay the source of truth. Runs are the same `ansible-playbook` commands, and they share [the locks](#one-run-at-a-time) with runs from a terminal. Details are in [ui/README.md](ui/README.md).

## Repository layout

| Path                         | Purpose                                                       |
| ---------------------------- | ------------------------------------------------------------- |
| `bootstrap.sh`, `scripts/build-iso` | Builds the ISO and creates the template, end to end     |
| `flake.nix`                  | Nix definitions, including the installer ISO                  |
| `installer/configuration.nix`| The installer ISO's NixOS configuration                       |
| `modules/common.nix`         | Base configuration shared by the template and every VM        |
| `proxmox/defaults.yaml`      | Defaults for every site: VM size, CPU type, storage, bridges  |
| `<networks>/site/`           | This site's Proxmox (`proxmox.yaml`) and templates (`templates.yaml`) |
| `proxmox/bootstrap.yaml`     | Runs the three template playbooks below in order              |
| `proxmox/scripts/`           | `upload-iso.yaml`, `create-template.yaml`, `install-nix.yaml`, and `isolated-bridge.yaml` for the isolated network |
| `ansible.cfg`                | Ansible settings. Run playbooks from the repository root so it is used |
| `networks/`                  | One file per network and the VMs on it. See [networks/README.md](networks/README.md) |
| `playbooks/validate-network.yaml` | Checks the network files, and checks them against Proxmox |
| `plugins/filter/`, `tests/`  | Network file checks and their tests: `.venv/bin/python -m unittest discover -s tests` |
| `roles/`                     | One role per host type (its NixOS configuration and service setup), plus shared roles: creating and removing VMs, reading the network files, finding a VM and switching it to its network. See [roles/README.md](roles/README.md) |
| `playbooks/`                 | `deploy-network.yaml`, `deploy-host.yaml`, `destroy-network.yaml`, `destroy-host.yaml`, `remove-data-disk.yaml`, `validate-network.yaml`, `verify-network.yaml`, `diagram-network.yaml`, `postgres-users.yaml`, `k3s-kubeconfig.yaml`, `ui-host.yaml`, and `openbao-backup.yaml`, `openbao-check.yaml` and `openbao-restore.yaml` |
| `secrets/`                   | Host passwords and keys, gitignored. See [secrets/README.md](secrets/README.md) |
| `scripts/move-host`          | Moves a host to another network file, rewriting the entries that name it. See [docs/MOVING-HOSTS.md](docs/MOVING-HOSTS.md) |
| `scripts/ssh-cert`           | Gets SSH certificates from an OpenBao SSH user CA. See [roles/openbao/README.md](roles/openbao/README.md#ssh-certificates) |
| `docs/`                      | [ARCHITECTURE.md](docs/ARCHITECTURE.md), the design and its decisions; [MIGRATING-TO-HOME-CORE.md](docs/MIGRATING-TO-HOME-CORE.md) and [MOVING-HOSTS.md](docs/MOVING-HOSTS.md); and [plans/](docs/plans/) for changes to it |
| `docs/network-diagrams/`     | One diagram per network, written by deploys and ignored by git. See [Network diagrams](#network-diagrams) |
| `Dockerfile`, `start_container.sh` | The project's image: Nix, for building the ISO on a workstation without it |
| `ui.sh`, `ui/`                | The web UI. See [ui/README.md](ui/README.md) |
| `ui-host/`, `playbooks/ui-host.yaml` | The UI machine: its settings, its NixOS configuration, and the playbook that makes and updates it from a workstation |
| `install-home-core.sh`, `install/` | A fresh install of the home core. See [The home core](#the-home-core) |
| `scripts/publish-public`      | Commits OpenBao's public outputs (CA certificates, SSH CA keys, identity) to `public/<network>/` in the network repository |
| `plugins/callback/`           | Run locks (`nixlab_lock.py`, see [One run at a time](#one-run-at-a-time)) and the web UI's run events (`nixlab_events.py`) |

## Prerequisites

On the workstation:

- **Docker**, to build the ISO. Nix is not needed on the workstation.
- **Ansible** with the Proxmox modules. The bootstrap uses `.venv/` if it exists, and the other playbooks should be run with it too:

  ```bash
  uv venv .venv
  uv pip install --python .venv/bin/python ansible proxmoxer requests requests_toolbelt netaddr
  .venv/bin/ansible-galaxy collection install community.proxmox community.general ansible.posix ansible.utils
  ```

- **Two SSH key pairs**, kept on the workstation:

  ```bash
  ssh-keygen -t ed25519 -f ~/.ssh/nixos-installer    # logs in as root on the installer ISO
  ssh-keygen -t ed25519 -f ~/.ssh/nixos-deployment   # logs in as admin on installed systems
  ```

  Only the public keys go into the ISO and the installed systems. Never put a private key in the repository, the ISO or the Docker image.

- **Optionally, for the web UI** ([ui/README.md](ui/README.md)), its libraries in the same `.venv`. `requirements.txt` pins everything above and these, as the Docker image installs them:

  ```bash
  uv pip install --python .venv/bin/python -r requirements.txt
  ```


On Proxmox:

- **A user and API token for automation**, as below.

### Creating the Proxmox user and API token

The playbooks don't log in to Proxmox as you. They use an API token that belongs to a separate user, `ansible@pve`, and has only the permissions the project needs. This keeps your own login out of `proxmox/.env`. You can see the user's changes in the Proxmox task log, and you can revoke the token without touching your own account.

You'll make four things:

| Thing | Value | Why |
|---|---|---|
| A user | `ansible@pve` | Owns the token. The `pve` realm keeps the user inside Proxmox, with no Linux account on the host and no password to manage. |
| An API token | ID `automation` | What the playbooks log in with. The full token ID is `ansible@pve!automation`. |
| Two custom roles | `NixlabStorage`, `NixlabNode` | Proxmox's built-in roles don't cover ISO uploads and bridge changes without granting much more. |
| Permissions | below | Proxmox grants nothing by default. A user or token with no permissions can log in but can't see anything. |

The names `ansible@pve` and `automation` are the defaults in `proxmox/defaults.yaml` (`api_user`, `api_token_id`). If you choose others, set them in `site/proxmox.yaml`.

**What each permission is for:**

| Path | Role | Lets the playbooks |
|---|---|---|
| `/vms` | `PVEVMAdmin` (built in) | Create, clone, configure, start, stop and delete VMs, and set their CPU, memory, tags, notes and cloud-init address (`VM.Config.Cloudinit`, `VM.Config.Network`) |
| `/storage` | `NixlabStorage`: `Datastore.Audit`, `Datastore.AllocateSpace`, `Datastore.AllocateTemplate` | Upload the installer ISO to `local`, and create VM disks, data disks and cloud-init drives on `local-lvm` |
| `/nodes/<node>` | `NixlabNode`: `Sys.Audit`, `Sys.Modify` | Read the node's state and networks, and create or remove isolated bridges (`vmbr1` and up) |
| `/sdn/zones/localnetwork` | `PVESDNUser` (built in) | Attach a VM's network card to a bridge. Proxmox VE 8 and later check this; on 7, skip it. |

#### On the command line

Open a shell on the Proxmox host as root: SSH in, or use **Datacenter → your node → Shell** in the web interface. Set `NODE` to your node's name, the one shown under **Datacenter** and in `node` in `site/proxmox.yaml`:

```bash
NODE=com

# 1. The user
pveum user add ansible@pve --comment "nixlab automation"

# 2. The roles Proxmox doesn't have built in
pveum role add NixlabStorage --privs "Datastore.Audit,Datastore.AllocateSpace,Datastore.AllocateTemplate"
pveum role add NixlabNode --privs "Sys.Audit,Sys.Modify"

# 3. The user's permissions
pveum acl modify /vms --users ansible@pve --roles PVEVMAdmin
pveum acl modify /storage --users ansible@pve --roles NixlabStorage
pveum acl modify /nodes/$NODE --users ansible@pve --roles NixlabNode
pveum acl modify /sdn/zones/localnetwork --users ansible@pve --roles PVESDNUser   # Proxmox VE 8+

# 4. The token, with the user's permissions (see "Privilege separation" below)
pveum user token add ansible@pve automation --privsep 0 --comment "nixlab playbooks"
```

The last command prints a table with a `value` row. **That value is the token secret, and Proxmox shows it only once.** Copy it into `proxmox/.env` now ([Configuration](#configuration)):

```bash
export PROXMOX_TOKEN_SECRET='<the value>'
```

If you lose it, delete the token and make a new one: `pveum user token remove ansible@pve automation`, then run step 4 again.

#### In the web interface

The same steps, all under **Datacenter → Permissions**:

1. **Users → Add.** User name `ansible`, realm **Proxmox VE authentication server** (`pve`). Leave the password empty.
2. **Roles → Create**, twice. `NixlabStorage` with `Datastore.Audit`, `Datastore.AllocateSpace` and `Datastore.AllocateTemplate`. `NixlabNode` with `Sys.Audit` and `Sys.Modify`.
3. **Permissions → Add → User Permission**, once for each row of the table above. Path, user `ansible@pve`, role. Leave **Propagate** checked.
4. **API Tokens → Add.** User `ansible@pve`, token ID `automation`, and **uncheck Privilege Separation**. Copy the secret from the dialog before you close it.

#### Privilege separation

A Proxmox token can have its own permissions (privilege separation on) or share its user's (off). With it on, which is the default in the web interface, the token starts with no permissions even when the user has them, and every playbook fails with `403 Permission check failed`. The steps above turn it off, so the permissions you gave the user are the token's.

If you'd rather keep it on, give each permission in step 3 to the token as well: `--tokens 'ansible@pve!automation'` in place of `--users ansible@pve`, or **Add → API Token Permission** in the web interface.

#### Checking it

On the Proxmox host, list what the token can do:

```bash
pveum user token permissions ansible@pve automation
```

The list should include `/vms`, `/storage` and `/nodes/<node>` with the privileges above. If it's empty, privilege separation is on.

From the workstation, check that the token works over the network. Use `api_host` from `site/proxmox.yaml`:

```bash
source proxmox/.env
curl -sk -H "Authorization: PVEAPIToken=ansible@pve!automation=$PROXMOX_TOKEN_SECRET" \
  https://proxmox.home.lan:8006/api2/json/nodes
```

A JSON list with your node means it works. `401` means the token ID or secret is wrong. An empty `data` list means the token has no `Sys.Audit` on the node, usually because privilege separation is on. `-k` skips the certificate check, since Proxmox's own certificate is self-signed; the playbooks do the same (`proxmox_validate_certs: false`).

## Configuration

`bootstrap.sh` reads these variables from the environment, or from `proxmox/.env` if it exists (`.env` is gitignored):

```bash
export PROXMOX_TOKEN_SECRET='<api token secret>'
export NIXOS_INSTALLER_KEY="$HOME/.ssh/nixos-installer"
export NIXOS_INSTALLER_PUBLIC_KEY="$HOME/.ssh/nixos-installer.pub"
export NIXOS_DEPLOYMENT_PUBLIC_KEY="$HOME/.ssh/nixos-deployment.pub"
export NIXOS_DEPLOYMENT_PRIVATE_KEY="$HOME/.ssh/nixos-deployment"
```

The key variables are file paths. The Proxmox host, node and template build address are in `site/proxmox.yaml`, and the templates (VM IDs, NixOS releases, nixpkgs pins) in `site/templates.yaml`, both beside the network files. Values every site shares (VM size, CPU type, storage names) have defaults in `proxmox/defaults.yaml`, which the site file can override.

#### Site settings

`site/proxmox.yaml` and `site/templates.yaml` sit beside the network files and are committed and released with them (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1). Each value overrides `proxmox/defaults.yaml`; the API host, node and template build address have no default. `install-home-core.sh` writes both. `scripts/template-pin <branch>` prints a template's `nixpkgs:` block. `validate-network.yaml` checks them with the network files.

## Building the template

```bash
./bootstrap.sh
```

The script stops at the first failure. In order, it:

1. Checks that Docker, Ansible, the Ansible collections, the variables above and the key files are all present, and lists every one that's missing.
2. Builds the `nix` stage of the project's Docker image.
3. Builds the installer ISO in the container (`scripts/build-iso`) and copies it to `build/nixos-installer-<hash>.iso`. The hash comes from the Nix build, so a changed configuration or key gives a new name. The Nix store is kept in a Docker volume named after the `nix` stage's image, so later builds reuse it.
4. Uploads the ISO to Proxmox. The upload is skipped if an ISO with that name is already there.
5. Creates VM 110 with the ISO attached and boots it into the installer.
6. Waits for the installer's SSH, then over SSH:
   - partitions `/dev/sda` with a BIOS boot partition and an ext4 root partition
   - generates `hardware-configuration.nix`
   - installs `modules/common.nix` and a `configuration.nix` holding the static IP
   - runs `nixos-install`
7. Stops the VM, detaches the ISO and boots the installed system.
8. Logs in as `admin` with the deployment key. Only the installed system has that user, so this proves the VM booted from its disk and not the ISO.
9. Shuts the VM down and converts it into a template.

### Options

```bash
./bootstrap.sh --force     # destroy VM 110 first if it already exists
./bootstrap.sh --check     # only check the prerequisites
./bootstrap.sh --iso-only  # only build the ISO; prints its path last
./bootstrap.sh -- -vv      # pass extra arguments to ansible-playbook
```

With `NIXLAB_NATIVE_NIX=1`, as on the UI machine (NixOS), the script builds the ISO with that machine's own Nix (`scripts/build-iso`) instead of in a container; `--check` then checks for `nix` instead of Docker.

While the template is being built, no network run can start, and the build won't start while one is going (see [One run at a time](#one-run-at-a-time)).

Without `--force`, the script refuses to touch an existing VM 110. Proxmox will not delete a template that still has linked clones, such as the webserver, so remove those clones before using `--force`.

### Running a single stage

Each playbook in `proxmox/scripts/` can run on its own once an ISO is built. Pass the ISO path:

```bash
ansible-playbook proxmox/scripts/install-nix.yaml -e installer_iso="$PWD/build/nixos-installer-<hash>.iso"
```

## Deploying VMs from the template

Each network is described by a file in [networks/](networks/README.md): its bridge, subnet and gateway, and the VMs on it. Those files are your own, so this repository has none and git ignores them here. On the home core they're in a git repository of their own on the UI machine, `/var/lib/nixlab/networks` (`NIXLAB_NETWORKS_DIR`, or `-e network_config_dir=` for a playbook), and deploys read the selected release's copy of them.

The commands in this section are for a terminal: on a workstation from the checkout's root, or on the UI machine as `nixlab-ui playbook playbooks/<file>.yaml -e …`, which runs them the way the UI's runs do. In the UI, each one is a button.

The examples in this README use two networks:

- `home`: a webserver (and garage, commented out), directly on the home LAN.
- `lab`: an isolated network. The router, postgres, gitea and a second webserver are on its LAN, and the reverse proxy is in its DMZ.

[tests/fixtures/networks/](tests/fixtures/networks/) has small versions of both. [networks/examples/test.yaml](networks/examples/test.yaml) is a small throwaway network, used in the [Quickstart](#quickstart).

Check the files, then deploy a whole network, or one host:

```bash
source proxmox/.env
ansible-playbook playbooks/validate-network.yaml
ansible-playbook playbooks/deploy-network.yaml -e network=lab
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=postgres
```

`deploy-network.yaml` deploys the network's hosts in steps. On an isolated network the router goes first, then the openbao host if there is one, then the rest, each after the hosts it depends on ([networks/README.md](networks/README.md#dependencies)). Hosts that don't depend on each other are deployed together, three at a time by default: `-e deploy_parallel=<1 to 8>` changes that, and `1` deploys them one at a time in file order. When a host fails, the others being deployed with it finish, and the run stops before starting any more. The router's deploy creates the network's bridges (the LAN's and the DMZ's) if they don't exist yet.

A change that Proxmox applies only when a VM is stopped and started, such as more cores or `discard=on` on the disks of a VM deployed before it ([networks/README.md](networks/README.md#freed-space-goes-back-to-the-pool)), is listed at the end of the run. `-e proxmox_vm_restart=true` restarts each such VM once, cleanly, to apply it.

Once every host is deployed, it [checks the whole network](roles/network_verify/README.md): addresses, gateways, DNS, internet access, that isolated hosts can't reach the home LAN, that DMZ hosts reach the LAN only where allowed, that nothing unexpected is listening or forwarded, and that proxy routes answer. It reports every problem at once. To run only the checks:

```bash
ansible-playbook playbooks/verify-network.yaml -e network=lab
```

### One run at a time

A run on a network locks it until the run ends: a second deploy, destroy or verify of the same network, from a terminal or the [web UI](ui/README.md), stops straight away and says what holds the network. Runs on different networks go ahead side by side. Building the template locks out every network run, and waits for none: it stops if any is going, because deploys clone VM 110.

The locks are files in `.locks/`, held by `plugins/callback/nixlab_lock.py` inside `ansible-playbook`, so they go when the run ends, however it ends. Run playbooks from the repository root so `ansible.cfg` loads the plugin; without it, the playbooks refuse to start. If you're sure nothing else is running, `-e nixlab_lock=false` skips the locks.

### Which VMs are the project's

Every deploy tags its VM in Proxmox with `nixlab`, `net-<network>` and `type-<type>`. Other tags you add are kept. The playbooks only ever delete VMs carrying `nixlab` and the right `net-` tag, so VMs this project didn't make are safe even if their ID or name is in a file by mistake.

Before deploying, `deploy-network.yaml` (and `validate-network.yaml`) report:

- **Removed from the file:** VMs tagged for the network that no network file lists any more. They're left running unless you prune:

  ```bash
  ansible-playbook playbooks/deploy-network.yaml -e network=lab -e prune=true
  ```

  This asks you to type the network name (or takes `-e confirm_prune=lab`), deletes them, routers last, and then deploys. If a removed VM still holds an address that the file gives another host, the deploy stops until you prune or change the address.
- **Moved:** VMs tagged for this network but now listed in another network's file. They move when you deploy that network, and are never pruned.
- **Not yet tagged:** VMs deployed before tagging existed. Their next deploy tags them. Until then, nothing deletes them.

To delete a whole network, routers last, and optionally its bridge once no VM uses it:

```bash
ansible-playbook playbooks/destroy-network.yaml -e network=lab -e remove_bridge=true
```

It asks you to type the network name. The network file stays, so deploying it again recreates everything. A network with `core: true` hosts (the home network's OpenBao and git server) is refused: those are deleted one at a time with `destroy-host`, which asks twice for them.

The deploy:

1. Checks every network file and compares them with Proxmox.
2. Clones the template if the VM doesn't exist, and adds its data disk and network cards. A new clone's first card goes on its own bridge, and its address, gateway and nameserver go in its Proxmox cloud-init settings, before it first starts.
3. Finds the VM. A new clone boots on its own address: the template reads it from the VM's cloud-init drive ([proxmox/template/first-address.py](proxmox/template/first-address.py)). An existing VM is found at the address its last deploy recorded in its Proxmox notes.
4. Checks that the VM's MAC address matches Proxmox's before changing anything. If another machine already has the address, this stops the deploy.
5. Installs its NixOS configuration, with the same static address, and runs `nixos-rebuild switch`. A VM whose entry moved to another address or network moves there now.
   Swap that goes or changes size ([networks/README.md](networks/README.md#swap)) is turned off just before the switch, when it fits in memory, and made, resized or deleted after it.
   The switch also sets the VM's running host name to its own: NixOS writes the new name to `/etc/hostname` but leaves the running one, the template's `nixos`, until a reboot.
6. Records the new address in its Proxmox notes, as `nixlab-address: <ip> on <bridge>`, then checks that its service answers. On an isolated network it also records the VM's DNS name, as `nixlab-dns: postgres.lab.home.arpa`. That name only works from VMs on that network. Other lines in the notes are kept.

Running it again on an existing VM updates it in place. VMs on an isolated network are reached over SSH through that network's router, so deploy the router first.

Each host type is a role in [roles/](roles/), with a README that explains its settings:

- [webserver](roles/webserver/README.md): nginx serving static files
- [postgres](roles/postgres/README.md): PostgreSQL on a separate data disk, with optional AdventureWorks sample data. [Database users](roles/postgres/USERS.md) are set up on deploy; `playbooks/postgres-users.yaml` applies changes to them alone.
- [gitea](roles/gitea/README.md): Gitea Git server on a separate data disk
- [gitea_runner](roles/gitea_runner/README.md): a Gitea Actions runner (act_runner) with Docker, registered with the network's gitea host
- [garage](roles/garage/README.md): Garage S3-compatible object storage on a separate data disk
- [router](roles/router/README.md): connects an isolated bridge (and its DMZ) to the internet with DHCP, NAT and a firewall that blocks the home LAN
- [proxy](roles/proxy/README.md): Caddy reverse proxy that serves other hosts' web services under HTTPS names, built from their `proxy:` entries
- [ldap](roles/ldap/README.md): lldap, a small LDAP server for user accounts and groups, with a web interface
- [nats](roles/nats/README.md): NATS messaging server with JetStream persistence on a separate data disk
- [k3s_server](roles/k3s_server/README.md) and [k3s_agent](roles/k3s_agent/README.md): a k3s Kubernetes cluster. A server runs the control plane and pods, agents run pods for it; `playbooks/k3s-kubeconfig.yaml` fetches its admin kubeconfig. Joining servers, ingress and the gitea registry come with [docs/plans/completed/K3S.md](docs/plans/completed/K3S.md); Spark drivers can run their executors on it
- [jupyter](roles/jupyter/README.md): JupyterHub with JupyterLab for several users, each with a home on a separate data disk, and kernels declared in the network file and built from the pin. Reached through the network's proxy. LDAP logins and connections to other hosts come with [docs/plans/completed/JUPYTER.md](docs/plans/completed/JUPYTER.md)
- [spark_master](roles/spark_master/README.md), [spark_worker](roles/spark_worker/README.md) and [spark_driver](roles/spark_driver/README.md): a Spark standalone cluster for PySpark jobs. The master sets the cluster's Spark version, workers run executors with their work folder on a data disk, and driver hosts (or the master's `driver:` block) run `pyspark` and `spark-submit`. Authenticated and encrypted with a secret the master's first deploy makes; the cluster's ports are open to its own hosts only. Driver hosts can also run a Spark Connect server for thin clients (a token over TLS where the network has an OpenBao PKI), and the cluster can use S3 storage, a garage or any endpoint, through Hadoop's S3A. A driver with `manager: kubernetes` runs its executors as pods on a k3s cluster instead of a master's workers, from an image the cluster's nodes build from their own nixpkgs (docs/plans/SPARK.md)
- [rabbitmq](roles/rabbitmq/README.md): a RabbitMQ 4 message broker on a separate data disk, with AMQPS and the management UI on HTTPS where the network has a PKI, Prometheus metrics, users the role owns from its secrets and the network file, clusters of peers, plugins (MQTT, STOMP, streams and more), LDAP logins, and an `amqp` service for other hosts
- [kafka](roles/kafka/README.md): an Apache Kafka 4 node in KRaft mode on a separate data disk, with SASL/SCRAM logins, TLS where the network has a PKI, and an `EXTERNAL` listener that advertises the router's address for clients through a port forward (clusters and declared users being built, docs/plans/completed/KAFKA.md)
- [openbao](roles/openbao/README.md): OpenBao secrets manager (an open-source Vault) on a separate data disk, initialized and unsealed by the deploy. It can also be the SSH certificate authority for administrators and hosts, and the TLS root for every network
- [monitoring](roles/monitoring/README.md): Prometheus and Grafana, with Prometheus as Grafana's data source, on a separate data disk
- [workstation](roles/workstation/README.md): a headless machine to SSH into, with a non-root user account
- [transit_gateway](roles/transit_gateway/README.md): routes between isolated networks attached to a transit network, as their route tables say (the only host of a `type: transit` network)

A host's passwords and keys are made by its first deploy. They go in `secrets/<network>/<host>.env`, or in the network's OpenBao when it has one, as home does on the core. On the core, admins see and change them on the UI's **Secrets** page. See [secrets/README.md](secrets/README.md).

### Adding hosts and host types

- **A new host of an existing type** is just an entry under `hosts:` in a network file. Its deploy makes the secrets it needs. Validate, then deploy it with `deploy-host.yaml`, or on the core, release and deploy it from the UI.
- **A new host type** is a new role named after the type, with `tasks/prepare.yml`, `configure.yml`, `verify.yml` and `ports.yml`, a `configuration.nix`, and a README. The type also has to be added to `HOST_TYPES` in `plugins/filter/network_config.py`, and to the type lists in the docs.

[roles/README.md](roles/README.md) walks through both, with what each task file must do and every file to change. The [webserver](roles/webserver/) role is the smallest example to copy.

To delete a host's VM and all its disks (it asks you to type the name):

```bash
ansible-playbook playbooks/destroy-host.yaml -e network=lab -e host=postgres
```

Remove its entry from the network file too, or the next deploy creates it again. A router can't be deleted while VMs of its network still exist, and only VMs tagged as the project's are deleted.

To remove one data disk instead, mark its entry `remove: true` in the network file, then run (it lists the disks and asks you to type the name):

```bash
ansible-playbook playbooks/remove-data-disk.yaml -e network=lab -e host=ws
```

It deletes the disk's volume unless you add `-e keep_volume=true`. The OS disk and the disk a service such as postgres keeps its data on are never removed; they go only with the host ([networks/README.md](networks/README.md)).

## Network addressing

Static addresses must stay outside the home router's DHCP pool. Validation checks that no two hosts share an address, and that no host uses the template build's address or a network's gateway.

| IP             | System                                                    |
| -------------- | --------------------------------------------------------- |
| `192.168.1.1`  | gateway and DNS                                           |
| `192.168.1.10` | Installer ISO and the template, on VM 110, during a template build (never at the same time). Deploys don't use it. |
| `192.168.1.11` | webserver (VM 150)                                        |
| `192.168.1.13` | router (VM 113), WAN side: port forwards, and the proxy's external routes |
| `192.168.1.15` | garage (VM 115), commented out in `home`'s network file   |

On the home core, `./install-home-core.sh` asks for three more addresses and VM IDs: the UI machine (`.40`, VM 140 by default), OpenBao (`.41`, VM 141) and gitea (`.42`, VM 142). The UI machine isn't in a network file, so its address goes in home's `reserved:`, which the install does.

Each new clone starts on its own address, set through its cloud-init drive, so clones never share one. That's what lets `deploy-network` deploy several at once ([docs/plans/completed/PARALLEL-DEPLOY.md](docs/plans/completed/PARALLEL-DEPLOY.md)).

### Isolated network

`vmbr1` is a bridge with no physical port and no IP on the Proxmox host. Deploying the router creates it if it's missing, and `proxmox/scripts/isolated-bridge.yaml -e bridge=<name>` can create one on its own. The [router](roles/router/README.md) is its only way out:

| IP                          | System                                     |
| --------------------------- | ------------------------------------------ |
| `10.1.0.1`                  | router (VM 113), LAN side: gateway and DNS |
| `10.1.0.11`                 | webserver-lab (VM 111)                     |
| `10.1.0.12`                 | postgres (VM 112)                          |
| `10.1.0.14`                 | gitea (VM 114)                             |
| `10.1.0.100` – `10.1.0.199` | DHCP pool                                  |

VMs on `vmbr1` reach the internet but not `192.168.1.0/24` or other private networks. From home, they're reachable only through port forwards on the router, made from each host's `expose:` entries in `lab`'s network file. The router's DNS server answers for the network's hosts, as `postgres` or `postgres.lab.home.arpa`.

### DMZ

`lab` also has a DMZ: `vmbr4`, a second isolated bridge on the router's third card. Published hosts go there, so that one that is taken over can't reach the rest of the lab. A host joins it with `zone: dmz` in the network file. See [networks/README.md](networks/README.md#dmz) for the settings.

| IP          | System                                       |
| ----------- | -------------------------------------------- |
| `10.1.1.1`  | router (VM 113), DMZ side: gateway and DNS   |
| `10.1.1.10` | proxy (VM 116): `git` (external), `www`      |

The DMZ has no DHCP, so a VM attached to `vmbr4` by hand gets no address.

| From → to | LAN | DMZ | Home / private networks | Internet |
|---|---|---|---|---|
| LAN | yes | yes | no | yes |
| DMZ | only DMZ rules | yes | no | yes |
| VPN | yes | yes | no | no |
| Home | port forwards | port forwards and external routes | | |

**DMZ rules** are the router's only openings from the DMZ into the LAN. Each lets one DMZ host reach one LAN host on one port. They're worked out from the files: when the proxy is in the DMZ, it may reach each route's backend on the route's port. In `lab` that's gitea on 3000 and webserver-lab on 80, and nothing else. Anything more is listed under the DMZ host's `reach:`.

Validation warns, without stopping, about published hosts left on the LAN of a network with a DMZ. In `lab`, that's postgres, whose port 5432 is forwarded from home.

### Transit gateway

Isolated networks don't reach each other. To let some of them, add a network of `type: transit`: one gateway VM, the networks attached to it, and route tables that say where each one's traffic may go, as in AWS Transit Gateway. Each attached router gets a fourth card on the transit network's VLAN-aware bridge. A route only makes a path possible: a host still needs a `reach:` entry naming `<network>.<host>` and a port, which opens that port for that host on both routers. See [networks/README.md](networks/README.md#transit-networks) and [roles/transit_gateway](roles/transit_gateway/README.md).

### Reaching lab services from home

There are three ways in, from narrowest to widest:

| Way | What it reaches | Set up with |
|---|---|---|
| Port forward | One port on one host, at `192.168.1.13:<wan_port>`, such as postgres on 5432 | `expose:` on the host |
| External proxy route | One web service by name, such as `https://git.lab.home.arpa/`, through the router's 443 and 80 to the proxy in the DMZ | `external: true` on the host's `proxy:` entry |
| [VPN](roles/router/README.md#vpn) | Every host on the LAN and the DMZ, and every proxy route, with the lab's DNS | `vpn:` in the router's settings |

Proxy routes are picked by name, so `https://192.168.1.13/` doesn't work. Home machines ask the home router for names, not the lab router, so point each external route's name at `192.168.1.13`. Either set this on your home router for every machine, or in `/etc/hosts` for just your machine. One line can hold several names:

```text
192.168.1.13  git.lab.home.arpa  other.lab.home.arpa
```

Only names of external routes work this way. Internal routes, like `www`, refuse connections from home addresses, and from DMZ hosts; use the VPN for those. VPN clients use the lab router's DNS, so they need no overrides. Either way, to avoid browser warnings, trust `secrets/home/openbao-pki-root.crt`, the home OpenBao's TLS root. `lab` gets its certificates from it (`security.pki`), as every network in this repository does, so that one file covers them all (see [roles/openbao](roles/openbao/README.md#tls-certificates)). A network without `security.pki` has its proxy's own certificate instead, `secrets/<network>/<proxy>-ca.crt` (see [roles/proxy](roles/proxy/README.md#https)).

### Network diagrams

Every deploy writes a diagram of its network to `docs/network-diagrams/`, such as `lab.md`, and a `README.md` there listing them. Git ignores that folder, as it does the network files. Each one shows the bridges, the router's addresses, the hosts by zone, and the port forwards, proxy routes, DMZ rules and VPN, with tables of the same data. Where the network gets its TLS certificates from an OpenBao root, the diagram shows that root and a TLS certificates table names the file to trust. A Software table lists each host's declared `packages` and `tools`. They are made from the network files, so don't edit them; `destroy-host.yaml` and `destroy-network.yaml` update them too. To redraw them without deploying:

```bash
ansible-playbook playbooks/diagram-network.yaml               # every network
ansible-playbook playbooks/diagram-network.yaml -e network=lab
```


In the diagrams, solid lines are the physical and virtual links. Dashed lines are what the router's firewall allows or blocks, all of it enforced on the router. Thick arrows are dependencies, the hosts' `uses:` entries ([networks/README.md](networks/README.md#dependencies)), which open nothing. The router's own SSH is reachable only from the home side and the VPN. The LAN and the DMZ can only use DHCP, DNS and ping on the router.

## Moving a VM between networks

`scripts/move-host <network>.<host> <network>` (or **Move to network…** in the web UI) moves the host's entry to the other file and rewrites what names it, then `playbooks/move-host.yaml` moves the VM and copies its secrets ([docs/MOVING-HOSTS.md](docs/MOVING-HOSTS.md)):

```bash
scripts/move-host home.gitea lab --ip 10.1.0.14
ansible-playbook playbooks/move-host.yaml -e from=home -e network=lab -e host=gitea -e nixlab_lock_also=home
```

Moving the entry by hand and deploying it also works:

```bash
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=gitea
```

The deploy finds the VM at the address it recorded last time, changes its address and moves its network card (net0) to the new bridge. Proxmox does that while the VM runs, and the VM keeps its MAC address and disks. The router must be deployed before anything moves onto an isolated network.

If a move is interrupted, run it again. The deploy also looks for the VM at its new address and on the other bridge, moving the card if needed, and finishes the move from wherever the VM is.

To SSH to an isolated VM by hand, add this to `~/.ssh/config`:

```
Host 192.168.1.13 10.1.0.* 10.1.1.*
  User admin
  IdentityFile ~/.ssh/nixos-deployment

Host 10.1.0.* 10.1.1.*
  ProxyJump 192.168.1.13
```

Then `ssh 10.1.0.12`, or `ssh 10.1.1.10` for the proxy in the DMZ, goes through the router.

A host moves between the LAN and the DMZ the same way: change its `zone` and `ip`, and deploy the network. The router goes first and gets the new DMZ rules, then the host's card moves to the other bridge.

## Notes

### SSH host keys

During a template build, the installer ISO and the installed template both answer on `192.168.1.10` but have different SSH host keys. `bootstrap.sh` removes the `.10` entry from `~/.ssh/known_hosts` before each switch, then accepts the new key on first connect. Clones start on their own address with the template's host keys, and each VM's first deploy gives it keys of its own. With an SSH host CA, `scripts/ssh-cert --trust-hosts` saves accepting each one (see [roles/openbao](roles/openbao/README.md#ssh-host-certificates)).

If a manual SSH connection reports `REMOTE HOST IDENTIFICATION HAS CHANGED` after a rebuild, remove the old entry:

```bash
ssh-keygen -f ~/.ssh/known_hosts -R 192.168.1.10
```

### The installer key is read at build time

`installer/configuration.nix` reads the installer's public key from the `NIXOS_INSTALLER_AUTHORIZED_KEY` environment variable. `bootstrap.sh` fills it from the file in `NIXOS_INSTALLER_PUBLIC_KEY`. Reading the environment from a flake requires `--impure`, so a plain `nix build` or `nix flake check` of the installer fails with an assertion asking for the key.

### `HOME=/root` for `nixos-install`

The `nixos-install` task sets `HOME=/root`. Without it, the command fails under Ansible with misleading hostname-resolution errors, even though it works when run interactively and the installer can reach `cache.nixos.org`.

### Build container

To work in the Nix container by hand:

```bash
./start_container.sh
nix build --impure .#nixosConfigurations.installer.config.system.build.isoImage
```

`bootstrap.sh` keeps the container's Nix store in a Docker volume named `nixos-lab-nix-<image id>`, so later builds reuse downloads. A new volume is created whenever the image changes. Clear out old ones with `docker volume prune`.
