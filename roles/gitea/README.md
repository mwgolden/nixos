# Gitea

A NixOS VM running [Gitea](https://about.gitea.com/), a self-hosted Git server with a web interface. Everything Gitea keeps, including its SQLite database, is on a separate data disk.

```yaml
hosts:
  - name: gitea
    type: gitea
    vm_id: 114
    ip: 10.1.0.14
    data_disk:
      size_gb: 40          # mounted at /var/lib/gitea
      storage: local-lvm
    settings:
      # All optional; these are the defaults.
      http_port: 3000
      allow_registration: false   # only the admin can add users
      # Overrides for the address in links and clone URLs; see below.
      public_host: ""
      public_http_port: ""
      public_ssh_port: ""
```

Anything else in `app.ini` goes in the host's [application settings](#application-settings).

The web interface is on `http_port`. Git works over HTTP, or over SSH as `gitea@<host>` on the VM's normal SSH port, 22.

## Application settings

The rest of gitea's `app.ini` is set per host in `app-settings/<network>/<host>.yaml`, beside the network files ([networks/README.md](../../networks/README.md#application-settings)), merged into `services.gitea.settings`: each top-level key is a section, then its keys. They apply on the host's next deploy, and the web UI's host panel edits them.

```yaml
# app-settings/home/gitea.yaml
repository:
  DEFAULT_BRANCH: main
"repository.pull-request":     # a section name with a dot: one name
  DEFAULT_MERGE_STYLE: squash
```

[app-settings.yml](app-settings.yml) lists the keys the role or the NixOS module sets, which are refused: the server's address, ports and HTTPS (use `settings:`), `[database]`, `[storage]`, paths, `[security] INSTALL_LOCK`, and `START_SSH_SERVER`. `APP_NAME`, `RUN_USER`, `RUN_MODE` and `WORK_PATH` sit outside any section, where the module writes them itself, so they can't be set. Secret-looking keys are refused, and so are values with `#name#` in them, which gitea's start-up replaces with a secret. Keys gitea 1.27.3's `app.example.ini` doesn't list are warned about (one catalogue per NixOS release, such as [app-settings-keys.26.05.json](app-settings-keys.26.05.json); `scripts/app-settings-keys --template <name> gitea` after a template's pin changes). After a deploy that changes them, gitea must answer `/api/healthz` within a minute, or the VM is rolled back.

### Importing from other servers

Gitea refuses to import or mirror a repository from a private or loopback address (`192.168.x`, `10.x`, …), with "You cannot import from disallowed hosts". To import from another Gitea on your networks, allow private addresses and name the hosts in its application settings, then redeploy this host:

```yaml
# app-settings/home/gitea.yaml
migrations:
  ALLOW_LOCALNETWORKS: true
  ALLOWED_DOMAINS: git.agent-developer.home.arpa   # or *.home.arpa, or 192.168.1.0/24; comma-separated
```

With `ALLOWED_DOMAINS` set, only those hosts are allowed, public ones such as GitHub too: add them, or leave it out to allow any public host plus every private one. Remove them once the import is done, unless you keep mirrors. Gitea has to reach the address and resolve its name: a host behind an isolated network's router is reached at the router's `wan_ip`, through an `expose:` port or an external proxy route, whose name needs a record on the home router.

The settings `migrations_allow_local_networks` and `migrations_allowed_domains` did this before application settings existed. They're gone: a network file that still has one fails validation, naming the application setting to use.

## Admin login

Copy [env.example](env.example) to `secrets/<network>/<host>.env`, such as `secrets/lab/gitea.env`:

```bash
GITEA_ADMIN_USER=gitadmin
GITEA_ADMIN_PASSWORD=...
GITEA_ADMIN_EMAIL=gitadmin@example.com
```

The user name can't be `admin`, which Gitea reserves, and the password needs at least 8 characters. The deploy creates this user on the first run and sets its password on every run, so to change it, edit the file and redeploy. Changing the email later doesn't change it in Gitea; do that in the web interface.

## Deploying

```bash
source proxmox/.env
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=gitea
```

Besides the steps every host goes through, the deploy adds and formats the data disk (scsi1, serial `gitea-data`) if it has no filesystem yet, checks Gitea is running, creates or updates the admin user, and checks `/api/healthz` answers. It ends by printing Gitea's address and SSH clone URL.

## Using Gitea

Open the web address and log in as the admin. Add users under Site Administration, or set `allow_registration: true` to let people sign up.

To push over SSH, add your public key under Settings → SSH / GPG Keys, then clone with the URL the repository page shows, such as:

```bash
git clone gitea@192.168.1.14:<owner>/<repo>.git
```

Your key only lets you run Git commands as the `gitea` user, not open a shell.

## Its address

Gitea puts its own address in links, redirects and clone URLs, so it has to know the address people use. The deploy works it out from the host's entry:

| Host entry | Web address | SSH clones |
|---|---|---|
| Home network, certificates from OpenBao | `https://192.168.1.14/` (`https://<public_host>/` with it set) | `192.168.1.14`, port 22 |
| Home network, no OpenBao PKI or `https: false` | `http://192.168.1.14:3000/` | `192.168.1.14`, port 22 |
| Isolated, nothing else | `http://10.1.0.14:3000/`, from the network's VMs and VPN | `10.1.0.14`, port 22 |
| `proxy:` route to `http_port` | `https://git.lab.home.arpa/` | `gitea.lab.home.arpa`, port 22 |
| `expose:` entry for `http_port` | `http://192.168.1.13:<wan_port>/` | |
| `expose:` entry for port 22 | | `192.168.1.13`, its `wan_port` |

A route wins over an `expose:` entry for the web address. Behind a route, SSH uses the VM's own name: the route's name points at the proxy, which only serves HTTPS.

**HTTPS on a home network.** When the network's `security.pki` is an OpenBao, Gitea serves HTTPS with the host's own certificate from it, which browsers trust once they trust the root (`secrets/home/openbao-pki-root.crt`). The certificate is for `<name>.home.arpa`, each of the host's `aliases`, and its address. Gitea runs without privileges, so the VM's firewall forwards 443 to `http_port`, where Gitea serves HTTPS, and 80 to a listener that redirects to it. A renewed certificate restarts Gitea. For `https://git.home.arpa/`, give the host `aliases: [git]`, set `public_host: git.home.arpa`, and add the DNS record on the home router. `https: false` keeps plain HTTP on `http_port`. Runners reach it at `https://<address>:<http_port>/`.

Set `public_host`, `public_http_port` or `public_ssh_port` only to override this, such as for a name you gave the router's address on the home router. `public_host` sets the host for both web and SSH; with a route, `public_http_port` is ignored.

### The network files' remote

On the [home core](../../README.md#the-home-core), home's gitea can keep a copy of the network repository. Run `nixlab-ui remote gitea` on the UI machine, or use **Gitea on home** on the UI's **Remote** page. Either way, it creates whatever is missing:
- a private repository, `<admin>/networks`, owned by the admin login from this host's secrets;
- the UI machine's key, added as a deploy key with write access;
- trust in gitea's SSH host key, through the network's SSH host CA.

It then pushes the branch and the release tags, and the UI pushes every commit and release after that ([ui/README.md](../../ui/README.md#remote)). The clone address is the one gitea gives, so set `public_host` (above) first to have it by name. `./install-home-core.sh` does this after deploying gitea.

Gitea is deployed from these network files, so it can't be their only copy. When it's down, the UI keeps working from its own repository and pushes what's waiting once it's back.

### Reaching it from home

From an isolated network, either publish the web interface through the [proxy](../proxy/README.md):

```yaml
    proxy:
      - name: git
        port: 3000
        external: true
```

or forward the ports. TCP 22 on the router is its own SSH, so use another router port for the VM's 22:

```yaml
    expose:
      - name: web
        port: 3000
      - name: ssh
        port: 22
        wan_port: 2222
```

You can combine the two: a route for the web interface, plus the `ssh` forward. Then redeploy the router and Gitea (`deploy-network` does both). With the forwards above, Gitea is at `http://192.168.1.13:3000/` and clones use `ssh://gitea@192.168.1.13:2222/<owner>/<repo>.git`.

Forwarded addresses only work from home. VMs inside the network can't reach the router's WAN address, so they clone from `gitea.lab.home.arpa` instead.

### Behind the proxy

With a route, Gitea also requires HTTPS for its login cookie, and trusts the client addresses the proxy passes on. Direct `http://` access on port 3000 still works inside the network, but logins need HTTPS.

### Tools for workstations

A workstation on the same network, or on an isolated network whose upstream this is, can install tools from Gitea's repositories and releases (`gitea:` tools, and uv and npm tools with `repo:` and `server:`; see [the workstation's README](../workstation/README.md#from-a-gitea)). It finds Gitea through the `git` service in [offers.yml](offers.yml), at the proxy's route or, when Gitea serves HTTPS itself, at `https://<its DNS name>:<http_port>/`. It needs HTTPS either way. Validation checks that, and Gitea is deployed before the workstations that use it.

## Data disk

Repositories, LFS files, attachments, the SQLite database, Gitea's settings and the `gitea` user's SSH keys are all on the data disk.

- **Growing:** raise `data_disk.size_gb` and redeploy. The filesystem grows while Gitea keeps running.
- **Shrinking isn't possible.** The deploy stops if the size is smaller than the current disk.
- **Redeploys never wipe it.** It is only formatted if it has no filesystem yet.
- **Removing it isn't possible** either: it goes only with the host.
- **Somewhere else:** give it a `mount`. It is mounted there and bound onto `/var/lib/gitea`, so nothing else changes. Moving a deployed disk's mount needs a restart ([Moving a mount](../../networks/README.md#moving-a-mount)).
- **More disks** go under `data_disks:`, each mounted where it says ([Data disks](../../networks/README.md#data-disks)).

If the disk is missing at boot, the VM still starts, but Gitea doesn't. That stops it starting over with an empty setup on the system disk.

## Making changes

Edit the host's entry or the files here and redeploy. An existing VM is updated in place.

- **Web port, address or sign-up:** change them under `settings:`, or change `proxy:` and `expose:`. The firewall follows the web port.
- **Other Gitea settings:** add them under `services.gitea.settings` in [files/configuration.nix](files/configuration.nix). Leave the hostname, addresses, ports and sign-up out; they come from the network file.
- **Address or network:** change `ip`, or move the entry to another network file, and redeploy. The data disk moves with the VM, and the deploy updates the address in links. See [Moving a VM between networks](../../README.md#moving-a-vm-between-networks).

## Files

| File | Purpose |
|---|---|
| `files/configuration.nix` | NixOS configuration: Gitea and the data disk mount |
| `templates/gitea.nix.j2` | Generated settings: addresses, ports, sign-up, proxy, firewall |
| `defaults/main.yml` | Settings and how the address is worked out |
| `env.example` | Template for the admin secrets file |
| `app-settings.yml` | How [application settings](#application-settings) are merged, and the keys the role sets. `app-settings-keys.<release>.json` is the catalogue of known keys, one per NixOS release, |
| `tasks/` | `prepare.yml` (secrets), `configure.yml` (disk, switch, admin), `verify.yml`, `ports.yml` |

## Removing it

```bash
ansible-playbook playbooks/destroy-host.yaml -e network=lab -e host=gitea
```

This permanently deletes the VM, its data disk and every repository on it. It asks you to type the host name. Remove the entry from the network file too, or the next deploy creates it again.
