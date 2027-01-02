# Network files

Each `<name>.yaml` describes one network and the VMs on it. The file's name must match `network.name`. Beside them, `app-settings/<network>/<host>.yaml` holds a host's [application settings](#application-settings). The files show your addresses, port forwards and users, so they're never in this repository: git ignores them here.

On the [home core](../README.md#the-home-core) they're a git repository of their own on the UI machine, `/var/lib/nixlab/networks`. The web UI commits each save, deploys run only from a selected release (a tag), and the repository's remote, such as home's gitea, gets every commit and release ([ui/README.md](../ui/README.md#remote)). On a workstation they're in this folder, or wherever `NIXLAB_NETWORKS_DIR` says. [tests/fixtures/networks/](../tests/fixtures/networks/) has small examples of a network on the home LAN (`home.yaml`) and an isolated one behind the router VM (`lab.yaml`).

To keep them somewhere else, such as a repository of their own, set `NIXLAB_NETWORKS_DIR` to that folder. The playbooks, the [web UI](../ui/README.md) and `scripts/ssh-cert` all read the files from there instead of from here; a relative path is relative to the repository's root.

When that folder is a git repository and the web UI has selected a [release](../ui/README.md#releases) of it, the playbooks and `scripts/ssh-cert` read the release instead (`releases/selected`), from a terminal as well, so deploys never use unreleased edits. `-e network_config_dir=<folder>` still points a playbook somewhere else on purpose. Each playbook says which folder it read at its start ("Network files: …").

- [examples/](examples/): files that validation and deploys don't read, such as [examples/test.yaml](examples/test.yaml), a throwaway isolated network for trying out changes, and [examples/home-core.yaml](examples/home-core.yaml), the default home network: OpenBao and gitea as `core: true` hosts, and the web UI machine's address reserved. Copy one into this folder to use it (`home-core.yaml` as `home.yaml`, with your own addresses and VM IDs).

Deploy a whole network with `ansible-playbook playbooks/deploy-network.yaml -e network=<name>`, or one host with `playbooks/deploy-host.yaml -e network=<name> -e host=<host>`. Either one then rewrites the network's diagram in `docs/network-diagrams/`, which git also ignores.

A network deploys in this order: its router (which creates the bridge), then its `openbao` host if it has one, then the other hosts, each after the hosts on its network it depends on: a `gitea_runner` after its gitea and the proxy its jobs clone through, and any host after the hosts its `uses:` names ([docs/plans/completed/HOST-DEPENDENCIES.md](../docs/plans/completed/HOST-DEPENDENCIES.md)). Hosts that don't depend on each other are deployed together, up to `-e deploy_parallel` at a time (3 by default), so the order the file lists them in doesn't order them. To make one host wait for another, give it a `uses:` entry. With `-e deploy_parallel=1` they go one at a time, in file order ([docs/plans/completed/PARALLEL-DEPLOY.md](../docs/plans/completed/PARALLEL-DEPLOY.md)). An `openbao` host also changes where the other hosts' secrets come from: their `secrets/<network>/<host>.env` files are imported into it, and from then on the deploys read them there. See [secrets/README.md](../secrets/README.md#networks-with-an-openbao-host).

Check every file before deploying:

```bash
source proxmox/.env
ansible-playbook playbooks/validate-network.yaml

# Without Proxmox access, check only the files:
ansible-playbook playbooks/validate-network.yaml -e network_config_check_proxmox=false
```

## `network:`

| Setting | Required | Meaning |
|---|---|---|
| `name` | yes | Same as the file name. Lowercase letters, digits and `-`. Not `nixlab`, whose domain, `nixlab.home.arpa`, is the web UI's machine; no network may use that domain either. |
| `type` | yes | `home`: VMs on an existing LAN whose router is outside this project. `isolated`: a bridge with no physical port, whose only way out is this network's router host. `transit`: a transit gateway between isolated networks, with only its `transit_gateway` host; see [Transit networks](#transit-networks) for its settings. |
| `bridge` | yes | Proxmox bridge, such as `vmbr1`. Each network has its own. A home bridge must already exist. An isolated bridge is created when its router is deployed, and must have no ports and no address if it already exists. |
| `cidr` | yes | Subnet, such as `10.1.0.0/24`. Subnets of different networks may not overlap. |
| `gateway` | yes | Default gateway for hosts. On an isolated network, the router's LAN address. |
| `nameserver` | yes | DNS server for hosts. |
| `upstream` | isolated and transit | The home network that the router's WAN side is on (a transit network's: its gateway's management card). |
| `dhcp` | isolated: yes. home: optional | `start`, `end` and `lease_time` (such as `12h`). On an isolated network the router serves this range. On a home network it records the home router's pool, so that no host is given an address from it. |
| `reserved` | no | Addresses no host may use. The gateway and the template build's address (`template_build.address` in `site/proxmox.yaml`, used by the installer and a template being rebuilt) are always reserved. |
| `dmz` | no, isolated only | A second bridge behind the router, for hosts that are published. See [DMZ](#dmz). |
| `security` | no | Which authorities the network uses for administrators' SSH certificates, its hosts' secrets and its TLS certificates. Leave it out to keep today's behaviour. See [Security](#security). |
| `template` | no | The [NixOS template](#templates) this network's hosts use unless they name their own. Defaults to `default` in `site/templates.yaml`. |
| `domain` | no | DNS domain, unique across networks. Defaults to `<name>.home.arpa`. `home.arpa` is reserved for home networks by [RFC 8375](https://www.rfc-editor.org/rfc/rfc8375), so it never clashes with a public domain. On an isolated network, the router's DNS server answers for each host as `<host>` and `<host>.<domain>`. A home network's DNS is the home router's, so there it is only recorded. |

## `hosts:`

| Setting | Required | Meaning |
|---|---|---|
| `name` | yes | VM name in Proxmox, and the host name. Unique within this network; other networks may use the same name. Across networks a host is identified as `<network>.<host>`, such as `lab.router`, which is also its name in the Ansible inventory. |
| `type` | yes | Which kind of VM: `webserver`, `postgres`, `gitea`, `garage`, `router`, `proxy`, `ldap`, `nats`, `openbao`, `monitoring`, `workstation`, `gitea_runner`, `k3s_server`, `k3s_agent`, `jupyter`, `spark_master`, `spark_worker`, `spark_driver`, `rabbitmq`, `kafka` or `transit_gateway` (only on a `transit` network, and its only host). |
| `vm_id` | yes | Proxmox VM ID. Unique across all networks, and not a template's or a scratch ID (`template_build_vm_id` and `template_check_vm_id` in the settings, 998 and 999). An existing VM with this ID must have this name. |
| `template` | no | The [NixOS template](#templates) a new VM is cloned from, and the release it should run. Defaults to its network's `template`, else `default` in `site/templates.yaml`. |
| `skip_release_check` | no | `true` lets a move to another template skip a NixOS release (26.05 to 27.05). See [Templates](#templates). Defaults to `false`. |
| `ip` | yes | Fixed address inside `cidr` (or `dmz.cidr` for a DMZ host), outside the DHCP range, and unique across all networks. A router's `ip` is its LAN address and must equal `gateway`. |
| `zone` | no | `lan` (the default) or `dmz`, which puts the host on the network's [DMZ](#dmz) bridge. Not for routers. |
| `reach` | no | Hosts this host may connect to through its router. Each entry has `host`, `port`, and optionally `proto` (`tcp` or `udp`, defaults to `tcp`). `host` is either a bare name, a LAN host on the same network, from a DMZ host only (see [DMZ](#dmz)); or a host ID, `<upstream>.<host>`, a host on the network's upstream, from any host of an isolated network but its router (see [Reaching upstream hosts](#reaching-upstream-hosts)). |
| `uses` | no | Hosts this host depends on. Each entry has `host`, and optionally `port`, `proto` (`tcp` or `udp`, defaults to `tcp`) and `why`. `host` is a bare name for a host on this network, or a host ID, `<network>.<host>`, for one on another. It opens nothing: see [Dependencies](#dependencies). Not on routers. |
| `uses_ignore` | no | Relationships that validation detects but that aren't real: entries with `host`, and optionally `why`, or `all`. See [Dependencies](#dependencies). |
| `wan_ip` | routers only | The router's address on the upstream network |
| `full_clone` | no | `true` for a full copy of the template instead of a linked clone. Defaults to `false`. |
| `core` | no | `true` for a host of the home core, such as `openbao` or the git server ([docs/plans/HOME-CORE.md](../docs/plans/HOME-CORE.md), 6.4): `destroy-network` refuses its network, and `destroy-host` asks twice (`-e confirm_core=<host>`, or typing `core <host>` in the web UI). Only on home networks. Defaults to `false`. |
| `cpu` | no | The VM's [CPU type](#cpu-type-cores-and-memory): `x86-64-v2-AES`, `x86-64-v2` or `host`. Defaults to its template's `cpu_type`, else the settings' (`site/proxmox.yaml`, else `proxmox/defaults.yaml`). |
| `aliases` | no | More names for a host on a home network, each `<alias>.home.arpa`, such as `[git]` for a gitea host. A home host is `<name>.home.arpa` in any case. Each name goes in its TLS and SSH host certificates; add a DNS record for each on your home router, which the deploy lists. Names and aliases are unique across home networks, and can't be a network's name (whose domain is `<network>.home.arpa`) or `nixlab` (the web UI's). A new or changed name needs the network's OpenBao deployed first, which signs home's intermediate for exactly these names. Only on home networks. |
| `cores` | no | CPU cores, 1 to 64 and no more than the Proxmox node has. Not set: the VM keeps what it has; a new VM gets its template's (`cores` in `site/templates.yaml`, else the settings', 2). |
| `memory_mb` | no | Memory in MB, 512 to 262144. Not set: the VM keeps what it has; a new VM gets its template's (`memory_mb` in `site/templates.yaml`, else the settings', 4096). |
| `swap` | no; not on k3s_server, k3s_agent or transit_gateway | [Swap](#swap): `size_mb` (256 to 65536), and optionally `kind` (`file`, the default, or `zram`) and `swappiness` (0 to 200). Not set: no swap. |
| `data_disk` | postgres, gitea, garage, nats, openbao, monitoring, k3s_server, k3s_agent, jupyter, spark_worker, rabbitmq, kafka; optional for every other type | One [data disk](#data-disks): `size_gb`, `storage`, and optionally `mount` and `remove`. It can grow but never shrink. |
| `data_disks` | no | Up to 8 [data disks](#data-disks), instead of `data_disk`: a list of the same mappings. The first is the one `data_disk` would be; every later one needs a `mount`. Entries only go at the end. |
| `expose` | no, isolated networks only | Ports forwarded to this host from its router's WAN address. Each entry has `port` (on the host), and optionally `wan_port` (on the router, defaults to `port`), `proto` (`tcp` or `udp`, defaults to `tcp`), `name` (needed when a host has more than one) and `from`, the only sources that may use it: host IDs on the upstream (`home.ws`), addresses and subnets. Without `from`, anyone that reaches the router's WAN address may. Redeploy the router after changing these. See [Limiting a port forward](#limiting-a-port-forward). |
| `proxy` | no | Web services on this host for the network's `proxy` host to serve over HTTPS. Each entry has `name`, one DNS label, served as `<name>.<domain>`, and `port`, the port on this host. `external: true` also publishes it through the router's TCP 443 and 80 (isolated networks only; off by default). Needs a host of type `proxy` on the same network. See [roles/proxy](../roles/proxy/README.md). |
| `settings` | no | Settings for this host type. The defaults are in the host type's role, and [schema/](schema/) lists each type's settings with their types. The application's own configuration, such as gitea's `app.ini`, goes in its [application settings](#application-settings) instead. |

## CPU type, cores and memory

```yaml
  - name: postgres
    type: postgres
    vm_id: 112
    ip: 10.1.0.12
    cpu: host        # optional
    cores: 4         # optional
    memory_mb: 8192  # optional
```

`cores` and `memory_mb` are left as the VM has them unless set, so changes made by hand in Proxmox stay. Asking for more cores than the node has stops the deploy before anything changes. When all hosts together ask for more memory than the node has, the deploy warns but goes ahead: Proxmox allows it, but under load the node may swap or stop VMs. Keep services at 2048 MB or more unless you've checked they fit in less.

Each VM gets the CPU type in its host's `cpu:`, else its template's `cpu_type` in `site/templates.yaml`, else `cpu_type` in the settings: `site/proxmox.yaml` beside the network files, else [proxmox/defaults.yaml](../proxmox/defaults.yaml) (`x86-64-v2-AES`). Proxmox's own default, `kvm64`, lacks SSE4.2, which software such as Claude Code needs.

| Type | What the VM gets | When to use it |
|---|---|---|
| `x86-64-v2-AES` | SSE4.2, POPCNT, AES-NI | The default. |
| `x86-64-v2` | The same, without AES-NI | A Proxmox node without AES-NI. |
| `host` | Everything the physical CPU has | Full speed, but the VM can only move to a node with the same CPU. On `com` it adds little. |

`x86-64-v3` and `x86-64-v4` aren't allowed: they need AVX2, which the Proxmox node `com` doesn't have, so the VM wouldn't start. Software that requires AVX2 can't run on this node in any VM.

A new VM gets its type, cores and memory before its first start. An existing VM gets a change to any of them, or `discard=on` on a disk ([freed space](#freed-space-goes-back-to-the-pool)), on its next deploy, but Proxmox applies it only when the VM is stopped and started; a reboot inside the guest isn't enough. The deploy reports the waiting change and leaves the VM running. To restart it during the deploy:

```bash
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=ws -e proxmox_vm_restart=true
```

The VM is shut down cleanly (ACPI) and started again, once for all of its changes, so it's down for its boot time. If it doesn't shut down within 120 seconds, the deploy fails rather than forcing it off. `deploy-network.yaml` lists every VM still waiting at the end of its run.

## Data disks

Any host can have data disks besides its system disk: one under `data_disk:`, or up to 8 under `data_disks:`. They are attached as `scsi1` to `scsi8`, in list order, and each one is formatted (ext4) the first time it is deployed, never again.

```yaml
  - name: db
    type: postgres
    data_disk: {size_gb: 100, storage: local-lvm}             # at /var/lib/postgresql

  - name: db2
    type: postgres
    data_disks:
      - {size_gb: 100, storage: local-lvm, mount: /srv/pg}    # bound onto /var/lib/postgresql
      - {size_gb: 500, storage: bulk, mount: /srv/backups}

  - name: ws
    type: workstation
    data_disks:
      - {size_gb: 200, storage: local-lvm}                    # at /data
      - {size_gb: 1000, storage: bulk, mount: /archive}
```

- **Where each disk goes.** A type that keeps its data on a disk (postgres, gitea, garage, nats, openbao, monitoring, k3s_server, k3s_agent, jupyter, spark_worker, rabbitmq, kafka, gitea_runner) puts its first disk at its own path, such as `/var/lib/postgresql`. Any other type puts its first disk at `/data`. Every later disk names its `mount`.
- **A different mount for a service's disk.** The disk is mounted at `mount` and bound onto the type's path, so the service is unchanged and finds its data where it always does. If the disk is missing at boot, the service doesn't start, rather than write to the system disk.
- **Who owns it.** root, except on a workstation, whose user owns the mount point of each disk.
- **What a mount can't be.** `/`, anywhere in `/nix`, `/boot`, `/etc`, `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/proc`, `/sys`, `/dev`, `/run` or `/tmp`, or exactly `/var`, `/var/lib`, `/root`, `/home` or a user's home folder, whose files a fresh disk would hide. Two disks can't share a mount or be mounted inside one another, and a service's disk can't be mounted inside its own path.
- **Growing.** Raise `size_gb` and redeploy; the disk and its filesystem grow. A disk never shrinks.
- **Order.** A disk's place in the list is its identity, so new entries only go at the end. A deploy refuses a list whose disks moved: it checks each disk's mount against the one recorded in the VM's Proxmox notes before it changes any disk.

### Moving a mount

Changing a deployed disk's `mount` needs a restart, since a disk can't be reliably unmounted under a running service. The deploy stops and says so, unless it is run with the flag; in the web UI, tick **Move data disk mounts**:

```bash
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=db2 -e nixos_base_data_disk_move=true
```

The new system is set for the next boot, and the VM restarts onto it. No data moves: the disk is the same, mounted elsewhere.

### Removing a disk

Mark the disk's entry `remove: true`, then run the removal playbook (in the web UI: **Remove data disks…**, an admin action with **Allow destroy** on):

```yaml
    data_disks:
      - {size_gb: 200, storage: local-lvm}
      - {size_gb: 300, storage: bulk, mount: /scratch, remove: true}
      - {size_gb: 1000, storage: bulk, mount: /archive}
```

```bash
ansible-playbook playbooks/remove-data-disk.yaml -e network=lab -e host=ws
```

It lists the disks, asks you to type the host name, sets the system without them for the next boot, shuts the VM down cleanly, detaches the disks and deletes their volumes (`-e keep_volume=true` keeps them in Proxmox as unused disks), and starts the VM again. Until it has run, deploys of the host stop.

- **The entry stays** as a placeholder, so the disks after it keep their slots. A placeholder at the end of the list can be deleted; a later disk can take a placeholder's place.
- **Never removed:** the VM's system disk (`scsi0`, which a linked clone shares with its template), its cloud-init drive, or the disk a service keeps its data on. That last can grow, but only goes with the host (`destroy-host.yaml`).
- **Deleting an entry** whose disk is still attached, instead of marking it, stops the next deploy, which names the disk. Put the entry back with `remove: true`.

### Freed space goes back to the pool

Every disk, the system disk and each data disk, has `discard=on` in Proxmox, and every VM runs NixOS's weekly `fstrim`. So the space of a deleted file, an old Nix store path or a removed swap file is given back to the thin pool (`local-lvm`) within a week, rather than staying allocated until the VM is destroyed ([docs/plans/completed/DISCARD.md](../docs/plans/completed/DISCARD.md)). To do it now, on the VM: `sudo systemctl start fstrim.service`.

- **Nothing that exists is touched.** TRIM only covers blocks the filesystem already holds as free: files, disk sizes, kept volumes and snapshots stay as they are.
- **A deleted file can't be undeleted** once the weekly run has passed. Backups are the way back.
- **A VM deployed before this** gets `discard=on` at its next deploy, but Proxmox applies it only at the VM's next stop and start, like a change of cores ([CPU type, cores and memory](#cpu-type-cores-and-memory)). Until then the deploy reports `scsi0 discard ignore -> on`. `-e proxmox_vm_restart=true` applies it.

## Swap

No host has swap unless its entry asks for it ([docs/plans/completed/SWAP.md](../docs/plans/completed/SWAP.md)):

```yaml
  - name: spark1
    type: spark_worker
    memory_mb: 8192
    swap: {size_mb: 4096}                 # a 4 GB file, /swapfile, on the root disk

  - name: dev
    type: workstation
    swap: {kind: zram, size_mb: 2048}     # up to 2 GB of compressed swap in memory

  - name: db
    type: postgres
    swap: {size_mb: 2048, swappiness: 10} # swap only under pressure
```

- **A file** (`kind: file`, the default) is `/swapfile` on the VM's root disk, never on a data disk. Before a new or larger file, the deploy checks it fits with 2 GB left over for the Nix store, and stops before the switch, with the host as it was, if it doesn't: use a smaller `size_mb`, `kind: zram`, or a larger OS disk (the template's `disk_size_gb`).
- **zram** is compressed swap in the VM's own memory, so it needs no disk. `size_mb` is the most memory it may take; more than `memory_mb` is warned about, and the VM's memory caps it.
- **`swappiness`** sets `vm.swappiness`: lower swaps later. Taking it out leaves the running value until the VM restarts.
- **Changing or removing swap:** the deploy turns the old swap off first, and only when what it holds fits back in memory. If it doesn't, the deploy stops before the switch, with the host as it was: deploy again when the host is quieter. A file that is no longer wanted is deleted, and its space goes back to the pool at the next weekly TRIM ([freed space](#freed-space-goes-back-to-the-pool)).
- **Not on k3s nodes:** kubelet won't start with swap on. **Nor on the transit gateway.**
- Swap is no substitute for enough `memory_mb`: a host that swaps all the time is slow. It helps a host through a peak, such as a build or a Spark job, without the OOM killer stopping a process.

## Templates

A template is a Proxmox VM image of one NixOS release with its nixpkgs pinned. They're declared in `site/templates.yaml` beside the network files, with the one hosts use by `default` ([docs/plans/completed/NIXOS-TEMPLATES.md](../docs/plans/completed/NIXOS-TEMPLATES.md), 3.1):

```yaml
# networks/lab.yaml
network:
  name: lab
  template: nixos-2611     # optional: lab's hosts, unless they name their own

hosts:
  - name: postgres
    type: postgres
    vm_id: 112
    ip: 10.1.0.12
    template: nixos-2605   # optional: this host's
```

A host uses its own `template:`, else its network's, else the site's `default`. The name must be declared in `site/templates.yaml`.

- **A new VM** is cloned from its template's VM, which must exist, be a Proxmox template and have a cloud-init drive. It gets the template's CPU type unless it sets `cpu:`, and starts with the cores and memory the template was built with unless it sets its own.
- **An existing VM is never recloned.** For it, `template:` is the release it should run. Changing it, or changing the site's `default` for hosts that don't set their own, asks for a move to the other template (section 4 of the plan). The web UI's checks list every host a change moves before you save, and its review lists them again with their old and new templates. In the editor's form, `template` is a list of the declared templates on the network and, under "Show advanced settings", on each host; empty means the network's, else the default.

Checked against what each VM runs (the `nixpkgs:` line a deploy writes in its Proxmox notes):

- Releases only go forward: a host can't ask for an older release than its VM runs. NixOS doesn't support going back once services have moved their data.
- A move may skip at most one release (26.05 to 26.11, not 26.05 to 27.05), because NixOS keeps renamed options for about one release and services such as gitea only promise migrations from the previous version. `skip_release_check: true` on the host allows a bigger step.

A template no host uses is reported as a warning. It can be retired once no VM runs it.

## DMZ

An isolated network can have a DMZ: a second bridge behind the same router, for hosts reached from outside, such as the proxy. If one is taken over, it still can't reach the rest of the network.

```yaml
network:
  name: lab
  # ...
  dmz:
    bridge: vmbr2            # created by the router's deploy if missing
    cidr: 10.1.1.0/24
    gateway: 10.1.1.1        # the router's DMZ address, also the DMZ's DNS server
    # dhcp:                  # off when unset: DMZ hosts all have fixed addresses
    #   start: 10.1.1.100
    #   end: 10.1.1.199
    #   lease_time: 12h
    # reserved: []

hosts:
  - name: proxy
    type: proxy
    zone: dmz
    vm_id: 116
    ip: 10.1.1.10
    # reach:                 # more LAN access, beyond the proxy's backends
    #   - host: ldap
    #     port: 3890
```

In the web UI, drop the palette's **DMZ** (its Network section) on the router, or use its **Add…**: it suggests a bridge and a subnet no network uses, the /24 after the LAN's where that's free. Then save and deploy the router, which makes the bridge and hotplugs its card. Selecting the DMZ group on the topology opens its panel: its settings, its hosts and what they may reach on the LAN, its block as YAML, **Deploy router**, and **Remove DMZ**, refused while hosts are in it. The editor's Form tab has the same settings, and the new-network form a **With a DMZ** box. Changing the DMZ's `bridge` moves the router's card on its next deploy, and each DMZ host's on its own (its deploy looks for it on the old bridge first, then moves it); the old bridge stays on Proxmox. Removing the DMZ takes the router's card off on its next deploy; the bridge stays, as `destroy-network` leaves bridges unless `remove_bridge=true`. Move its hosts out first, in their own save and deploy: a host's deploy finds it at its old address through the router's DMZ card, so the router must still have it. The router's deploy refuses to drop the DMZ while a VM still has a card on its bridge, and names them.

| From → to | LAN | DMZ | Home / private networks | Internet |
|---|---|---|---|---|
| LAN | yes | yes | only upstream rules | yes |
| DMZ | only DMZ rules | yes | only upstream rules | yes |
| VPN | yes | yes | no | no |
| Home (WAN) | `expose:` only | `expose:` only | | |

**DMZ rules** are the only way from the DMZ into the LAN, one host and port at a time. They come from two places:

- **Proxy routes.** When the proxy is in the DMZ, it may reach each route's backend on the LAN, on the route's port.
- **`reach:`** on a DMZ host, for anything else.

The router's DNS server answers for every host on both bridges. DMZ hosts can look up LAN names but can't connect to them. The proxy's internal routes don't accept connections from the DMZ either, so a DMZ host can't use the proxy to get around the rules.

## Reaching upstream hosts

An isolated network's router drops every connection to private networks (`blocked_networks`), the home LAN included. A `reach:` entry naming a host ID, `<upstream>.<host>`, opens one port on one host of the network's upstream, for one host here (docs/plans/completed/UPSTREAM-REACH.md):

```yaml
# networks/agent-developer.yaml (upstream: home)
hosts:
  - name: gitea-runner
    type: gitea_runner
    ip: 10.3.1.9
    reach:
      - host: home.gitea     # a host in networks/home.yaml
        port: 443
```

- The router accepts exactly that: from the host's address, to the upstream host's address and port, out of its WAN card. Everything else to private networks is still dropped. These **upstream rules** come before the drops.
- The router masquerades the connection, so the upstream host sees it from the router's `wan_ip`, not the host's address. Postgres on a reached host lets that address in.
- The router's DNS server also answers for each reached host's full names (`gitea.home.arpa`, and `git.home.arpa` for an alias), and no other upstream names. When the reached host is the upstream's proxy, it also answers for that proxy's route names, so its services can be used by name.
- The router holds the upstream host's address. When it changes, redeploy the routers that reach it: deploying the reached host lists them.

Validation refuses a host on another network (isolated networks don't reach each other, except across a [transit gateway](#transit-networks)), an unknown host, a router, an `openbao` host (an isolated network gets what it needs from OpenBao at deploy time), `reach:` on a router, and a host ID on a home network, whose hosts reach each other already. It warns when the port isn't one the host is known to listen on (SSH, its type's port settings, its `proxy:` and `expose:` entries, and 443 and 80 for a gitea serving HTTPS), and when the router's `blocked_networks` doesn't cover the address, so the entry changes nothing.

Moving a host to another network is a move of its entry, with the same `vm_id`: see [docs/MOVING-HOSTS.md](../docs/MOVING-HOSTS.md) (`scripts/move-host`, or **Move to network…** in the web UI). Moving a host to the DMZ is a change of `zone` and `ip`. Redeploy the network: the router goes first and gets its DMZ card and rules, then the host moves to the DMZ bridge.

Validation warns, without stopping, about a host that is published but still on the LAN of a network with a DMZ: one with `expose:` entries, or a proxy with external routes.

`expose:` replaces the router's old `settings.port_forwards`. Each router port can be forwarded to only one host, and TCP 22 on the router can't be used: it is the router's own SSH.

### Limiting a port forward

Without `from:`, a port forward can be used by anything that reaches the router's WAN address: every device on the home LAN, and the internet too if the home router forwards the port. `from:` limits it to the sources it lists ([docs/plans/completed/EXPOSE-FROM.md](../docs/plans/completed/EXPOSE-FROM.md)):

```yaml
  - name: postgres
    type: postgres
    ip: 10.1.0.12
    expose:
      - port: 5432
        from:
          - home.ws              # a host on the upstream network, by host ID
          - 192.168.1.50         # an address: a laptop this project doesn't manage
          - 192.168.1.64/28      # or a subnet
      - port: 9187               # no from: anyone on home
```

The router drops a new connection to a limited forward from any other source, before it is forwarded, so it times out and never reaches the host. A host ID follows the host's address: redeploy the router when it changes. `from:` limits addresses, as a LAN firewall does; it doesn't authenticate anyone.

Validation refuses a `from` that isn't a non-empty list or lists a source twice; a host ID that isn't a host on this network's upstream, or is a router; an address or subnet that doesn't parse, or a subnet with host bits set; and a source that covers the router's own `wan_ip`. It warns about a source outside the upstream's subnet (it works only if something routes it to the router, and is usually a typo), and, when `ui-host/settings.yaml` gives the UI machine's address, about a limited forward that leaves it out, since the deploy's checks run from there and can then only see it time out.

External proxy routes' forwards (443 and 80 to the proxy) are always open: an external route is meant to be public.

Postgres's `settings.allowed_networks` takes network names as well as subnets. Left unset, it is the host's own network, plus the upstream network when the host has `expose:` entries, or only their `from:` sources when every entry has them.

## Transit networks

A transit network connects isolated networks, as AWS Transit Gateway does ([docs/plans/completed/TRANSIT-GATEWAY.md](../docs/plans/completed/TRANSIT-GATEWAY.md)). It has one host, a [`transit_gateway`](../roles/transit_gateway/README.md), and says which networks attach to it and how their traffic is routed:

```yaml
# networks/transit.yaml
network:
  name: transit
  type: transit
  bridge: vmbr20            # VLAN-aware, made by the gateway's deploy
  cidr: 10.255.0.0/24       # the attachments' links come from here
  upstream: home            # where the gateway's management card is

  attachments:
    - network: lab
      vlan: 101             # 2 to 4094, one per attachment
      link: 10.255.0.0/30   # the gateway is .1, lab's router .2
      route_table: spokes   # the table lab's traffic looks up
      propagate: [lan]      # lab's subnets offered to tables: lan (the default), dmz
    - network: shared
      vlan: 103
      link: 10.255.0.8/30
      route_table: services

  route_tables:
    - name: spokes
      propagations: [shared]           # shared's subnets, routed to shared
    - name: services
      propagations: [lab]
      routes:
        - {cidr: 10.1.0.128/25, blackhole: true}      # never
        # - {cidr: 10.1.0.0/25, attachment: lab}      # a static route

hosts:
  - name: tgw
    type: transit_gateway
    vm_id: 120
    ip: 192.168.1.20         # on upstream, for the deploy's SSH only
```

| Setting | Meaning |
|---|---|
| `attachments[].network` | An isolated network. It attaches to one transit gateway at most. |
| `attachments[].vlan` | Its VLAN on the transit bridge. The router's `net3` is tagged with it. |
| `attachments[].link` | A `/30` inside `cidr`: the gateway's address is the first, the router's the second. |
| `attachments[].route_table` | The table its traffic looks up: the **association**. |
| `attachments[].propagate` | Which of its subnets it offers to tables: `lan`, `dmz`, or both. Defaults to `[lan]`. |
| `route_tables[].propagations` | The attached networks whose subnets the table routes to them. |
| `route_tables[].routes` | Static routes: `cidr` and `attachment`, or `cidr` and `blackhole: true`. A `cidr` must be inside an attached network's subnets (inside the `attachment`'s, for one with an attachment): default routes, and anything outside the attached networks, aren't supported. |

A table holds its propagated routes and its static routes. A static route replaces a propagated one with the same prefix, and the longest prefix wins. Anything a table doesn't hold is unreachable: a miss never falls through to another table or to the gateway's own route to home. A transit network has no `gateway`, `nameserver`, `dhcp`, `dmz` or `reserved`, since only its gateway is on it. Shared services go on an ordinary isolated network that is attached like any other.

**A route doesn't open anything.** Each attached router still drops everything across the gateway except `reach:` entries naming a host on another attached network:

```yaml
# networks/lab.yaml
  - name: web
    reach:
      - {host: shared.postgres, port: 5432}
    uses:
      - {host: shared.postgres, port: 5432}
```

- Validation accepts it only when the tables route both ways: lab's table to `shared.postgres`, and shared's table back to `web`. Otherwise the error names the table and what it's missing, or the blackhole in the way.
- Both routers get a rule for it: out of `ens21` on lab's, in from `ens21` on shared's. Nothing is NATed, so `shared.postgres` sees `web`'s own address, and its `allowed_networks` lets that `/32` in by default.
- lab's router answers DNS for `postgres.shared.home.arpa`. When the reached host is shared's proxy, it also answers for the proxy's external route names: internal routes take only their own network, so they're left out ([docs/plans/NEW-ROLES-DEVELOPMENT.md](../docs/plans/NEW-ROLES-DEVELOPMENT.md), F7).
- Change one, and redeploy both routers: a deploy names them.
- Routers, `openbao` hosts and the gateway can't be targets.

Every other attached network's subnets are routed to the gateway, whatever the tables say, so a route table change needs only the gateway redeployed. Adding or removing an attachment also needs its router redeployed, which adds or removes its `net3`: `deploy-network -e network=transit -e transit_routers=true -e nixlab_lock_also=lab,shared` does both in one run (the UI's **Also redeploy the attached routers**). Deploy the gateway first: an attached router's deploy stops until the transit bridge exists. `destroy-network` and `destroy-host` refuse a gateway that still has attachments, unless `-e force=true`.

## Dependencies

`uses:` says which hosts a host depends on ([docs/plans/completed/HOST-DEPENDENCIES.md](../docs/plans/completed/HOST-DEPENDENCIES.md)). `reach:` and `expose:` open the firewall, and `uses:` only records the dependency. A use that a router would drop needs both:

```yaml
# networks/agent-developer.yaml (upstream: home)
  - name: web
    uses:
      - {host: postgres, port: 5432, why: app database}   # same LAN: nothing to open
      - {host: home.gitea, port: 443, why: clones its site}
    reach:
      - {host: home.gitea, port: 443}                     # opens the router for the use above
```

| From → to | Opened by |
|---|---|
| Hosts on the same network, LAN → DMZ, or between home networks | Nothing needed |
| DMZ → LAN on the same network | A bare-name `reach:` entry, or a proxy route when the source is the DMZ proxy |
| An isolated network's host → a host on its upstream | A `<upstream>.<host>` `reach:` entry |
| An isolated network's host → a host on a network attached to the same transit gateway | A `<network>.<host>` `reach:` entry, with the gateway's tables routing both ways |
| A home host → a host on an isolated network | An `expose:` entry on the target for the port |
| An isolated network → any other network | Can't be opened: validation refuses it, unless both are attached to one transit gateway |

A use without a `port` is opened by any rule between the two hosts.

A use that no rule opens yet is **unopened**. Validation warns about it, so the file can still be saved, for example with the `reach:` still to come. Deploying the host stops before changing anything, and so does `deploy-network` on its network. Deploys of other hosts and networks aren't affected.

Validation also looks for relationships nothing declares, and warns about each one, naming where it found it:

- another host's address, full name (`<name>.<domain>`, `<name>.home.arpa`, aliases) or proxy name in a host's `settings:` or application settings. Its bare name counts only as `name:port` or `scheme://name`, for a host on the same network;
- a client listed by address in a postgres's `allowed_networks` or an openbao's `admin_sources`;
- a `reach:` entry with no `uses:` for the same host.

Declare each one with `uses:`, or add it to `uses_ignore` when it isn't real:

```yaml
    uses_ignore:
      - {host: monitoring, why: only a link in the page footer}
```

`uses_ignore: all` ignores everything detected for the host, for one whose settings are mostly addresses that don't matter. An entry for a pair with nothing left to find is reported, so it can be removed. A host can't both use and ignore the same host.

Other settings already say what some hosts use, so these need no `uses:` entries. Every host uses its router, and the network's OpenBao for secrets and certificates. A `gitea_runner` uses its gitea and the proxy its jobs clone through. A host that joins a cluster (`settings.join`) or attaches to one (`settings.cluster`) uses the cluster's first node, which is deployed before it. A cluster is always on one network ([docs/plans/NEW-ROLES-DEVELOPMENT.md](../docs/plans/NEW-ROLES-DEVELOPMENT.md), F1). A proxy uses each route's host, and monitoring uses its scrape targets. Together with `uses:`, these are the network's relationships (`host_relations`). Deploys follow them: within a network, a host waits for the hosts it depends on. The diagrams draw `uses:` edges and list them under Dependencies. `destroy-host` lists the hosts that use the one it deletes.

## Clusters

Some types run as a cluster of hosts ([docs/plans/NEW-ROLES-DEVELOPMENT.md](../docs/plans/NEW-ROLES-DEVELOPMENT.md), F1). A cluster is named by its **first node**. Hosts of the same type join it with `settings.join`, and hosts of a member type attach to it with `settings.cluster`, both naming the first node by its bare name:

```yaml
# networks/lab.yaml
  - name: k3s-1                 # the first node: a k3s cluster
    type: k3s_server
    vm_id: 130
    ip: 10.1.0.30
    data_disk: {size_gb: 100, storage: local-lvm}
  - name: k3s-a1                # attaches to it
    type: k3s_agent
    vm_id: 131
    ip: 10.1.0.31
    data_disk: {size_gb: 200, storage: local-lvm}
    settings:
      cluster: k3s-1
```

| Type | First node | Joins (`join:`) | Attaches (`cluster:`) |
|---|---|---|---|
| k3s | `k3s_server` | `k3s_server` | `k3s_agent` |
| Spark | `spark_master` | | `spark_worker`, `spark_driver` |

A Spark cluster's first node is its master; workers and driver hosts attach to it:

```yaml
# networks/lab.yaml
  - name: spark                 # the master: sets the cluster's version and ports
    type: spark_master
    vm_id: 140
    ip: 10.1.0.40
    settings:
      version: "4.0"
    proxy:
      - {name: spark, port: 8080}   # the master's UI; worker and application UIs through it
  - name: spark-w1              # runs executors
    type: spark_worker
    vm_id: 141
    ip: 10.1.0.41
    data_disk: {size_gb: 200, storage: local-lvm}
    settings: {cluster: spark, cores: 8, memory: 28g}
  - name: batch                 # runs pyspark and spark-submit, 8 applications at once
    type: spark_driver
    vm_id: 142
    ip: 10.1.0.42
    settings: {cluster: spark, max_apps: 8}
```

With more than one driver (a `driver:` block on the master counts), give each a share of the cores, or the first application takes them all: `spark.deploy.defaultCores` in the master's [application settings](#application-settings), or `spark.cores.max` in each driver's. A driver with `connect:` must have one of the two, or validation refuses it: its Connect server never ends, and would hold every core. See [roles/spark_master](../roles/spark_master/README.md).

A driver can run its executors on a k3s cluster instead, with no master or workers. It isn't one of the k3s cluster's nodes: it names the first server, and uses its `kubernetes-api`. The cluster builds the image and makes the driver's account ([roles/spark_driver](../roles/spark_driver/README.md#executors-on-kubernetes)):

```yaml
  - name: batch
    type: spark_driver
    vm_id: 142
    ip: 10.1.0.42
    settings:
      manager: kubernetes
      cluster: k3s-1            # a k3s cluster's first server on this network
      version: "4.0"            # its own: there's no master to follow
      s3: {host: garage, bucket: spark}   # optional, its own too; the key in its secrets by hand
```

Every cluster's nodes:

- are on one network: `join:` and `cluster:` name a host there, never `<network>.<host>`. Hosts on other networks use a cluster's services through `reach:` like any other host;
- name the first node itself, not a host that joins it;
- share the first node's zone and template release (a Spark driver with Spark Connect may sit in the DMZ instead);
- take cluster-wide settings from the first node alone (for k3s, `cluster_cidr` and `service_cidr`; for Spark, `manager` and `version`);
- are deployed after the first node (each has an edge to it), and, where their type says so, one at a time (k3s servers), and read its secrets where their type needs them ([secrets/README.md](../secrets/README.md#secrets-another-host-reads)).

A cluster whose members vote in a quorum warns about an even number of voters; for k3s, two servers are refused, since either failing stops both.

## Application settings

`settings:` holds what the project works things out from: ports, HTTPS, routes, firewall rules, addresses. Everything else in an application's own configuration, such as gitea's `app.ini` or `postgresql.conf`, goes in the host's **application settings**: `app-settings/<network>/<host>.yaml`, beside the network files ([docs/plans/completed/APP-SETTINGS.md](../docs/plans/completed/APP-SETTINGS.md)). Any key the application takes can be set there without a change to this project.

```yaml
# app-settings/home/gitea.yaml: merged into services.gitea.settings, so each top-level key is an app.ini section
migrations:
  ALLOW_LOCALNETWORKS: true
  ALLOWED_DOMAINS: git.agent-developer.home.arpa
repository:
  DEFAULT_BRANCH: main
```

- **One file per host,** for hosts whose type takes them: `gitea`, `monitoring` (Grafana's `grafana.ini`), `postgres` (`postgresql.conf`), `ldap` (lldap's `lldap_config.toml`), `garage` (`garage.toml`) and `nats`. Each type's `roles/<type>/app-settings.yml` says which NixOS option they're merged into, how deep the file goes (a section then a key for ini files, one level for `postgresql.conf`, as deep as needed for TOML), and which keys the role sets itself. The router and `openbao` take none.
- **Values** are text, numbers or true/false, as the application's file writes them. A comma-separated value is one string. A list, an empty value or a line break is refused; to unset a key, delete it, and the default applies again.
- **Keys the role sets**, such as gitea's `[server] HTTP_PORT`, are refused, naming the `settings:` entry to use instead. So are keys whose last word looks like a secret (`PASSWD`, `PASSWORD`, `SECRET`, `TOKEN`, `KEY`): the files are in git and every UI user can read them, so secrets stay in `roles/<type>/secrets.yaml` and the host's secret store. Values that would read a secret into a setting, gitea's `#name#` and Grafana's `$__file{…}`, are refused too.
- **Unknown keys** are warned about, with the closest known one, for gitea, Grafana and PostgreSQL, whose catalogues of keys (`roles/<type>/app-settings-keys.<release>.json`, made by `scripts/app-settings-keys <type>`) come from the version each template's pin has. A host is checked against its template's release's catalogue; until its release has one, against the newest, with a note. The others have no reference to check against. PostgreSQL and nats also check their configuration file when it's built, so a bad value stops the deploy before anything changes on the VM.
- **They apply when the host is deployed.** Each deploy writes them to the VM (`/etc/nixos/app-settings.json`), says what changed, and switches. If the service then fails its health check, the deploy rolls the VM back to its previous NixOS generation and settings, and fails, naming the keys. Everything else that deploy changed on the VM goes back too.
- **In the web UI,** the host's panel and the editor show and change them; a save commits them with the network file ([ui/README.md](../ui/README.md#topology)).

A file whose host is gone, or whose network is, is an error: move it with the host, or delete it.

## Security

An optional `security:` block in `network:` says which authorities the network uses. Without it, the network behaves as it always has: static SSH keys, its own `openbao` host for secrets if it has one (otherwise the `.env` files), and the proxy's internal CA. The design is in [docs/ARCHITECTURE.md §12](../docs/ARCHITECTURE.md#12-identity-secrets-and-certificate-authorities); the plans are [docs/plans/completed/NETWORK-SECURITY.md](../docs/plans/completed/NETWORK-SECURITY.md) and, for TLS certificates, [docs/plans/completed/INTERNAL-CA.md](../docs/plans/completed/INTERNAL-CA.md).

**What deploys use:** `secrets.provider`; `administrative_identity`: hosts trust the named SSH user CA, and with `ssh_host_ca` get host certificates from it (see [roles/openbao](../roles/openbao/README.md#ssh-certificates)); and `pki`: with `provider: openbao`, every host gets a TLS certificate from the named OpenBao's intermediate for this network, trusts its root, and the proxy serves the certificate for its routes (see [roles/openbao](../roles/openbao/README.md#tls-certificates)). Your machines then trust one file, the root, for every network that uses it.

```yaml
network:
  name: agent-developer
  ...
  security:
    strategy: centralized-local
    administrative_identity:
      instance: home.openbao      # a host as <network>.<host>
    secrets:
      instance: agent-developer.openbao
    pki:
      provider: openbao
      instance: home.openbao      # its root signs this network's certificates
```

| Setting | Values | Meaning |
|---|---|---|
| `strategy` | `current` (default), `centralized`, `centralized-local`, `independent` | A preset for the settings below. Each of them can be set to override it. |
| `administrative_identity.provider` | `keys`, `openbao` | `keys`: static `authorized_keys` only. `openbao`: hosts also trust the SSH user CA of `instance`. |
| `administrative_identity.instance` | `<network>.<host>` | An `openbao` host with `ssh_user_ca: true`, on this network or a `home` network. |
| `administrative_identity.ssh_host_ca` | `true`, `false` (default) | The network's hosts get SSH host certificates from `instance`, which needs `ssh_host_ca: true`. |
| `administrative_identity.principals` | `admin:` and `operator:` lists | Which certificate principals the `admin` user and a workstation's user accept. Defaults: `admin` accepts `homelab-admin` and `<network>-admin`; the workstation user accepts `<network>-operator`. |
| `secrets.provider` | `files`, `openbao` | Where the deploys keep the network's hosts' secrets. `files` keeps them in `secrets/<network>/` even when the network has an `openbao` host. |
| `secrets.instance` | `<network>.<host>` | Must be on this network. Defaults to its `openbao` host. |
| `pki.provider` | `proxy-internal` (default), `openbao` | Who issues the network's TLS certificates. `proxy-internal`: the proxy's own CA, one per proxy to trust. `openbao`: the root of `instance`, through an intermediate for this network. No strategy turns it on. |
| `pki.instance` | `<network>.<host>` | An `openbao` host with `pki` set, on this network or a `home` network. The network's `domain` must be under its `permitted_domains`. Defaults to the network's own `openbao` host. |

What each strategy fills in:

| `strategy` | `administrative_identity` | `secrets` | `pki` |
|---|---|---|---|
| `current` | `keys` | the network's `openbao` host if it has one, else `files` | `proxy-internal` |
| `centralized` | `openbao`; `instance` is required | as `current` | `proxy-internal` |
| `centralized-local` | `openbao`; `instance` is required | the network's `openbao` host, which it must have | `proxy-internal` |
| `independent` | `openbao`, the network's own `openbao` host | the network's `openbao` host, which it must have | `proxy-internal` |

What an `openbao` host provides goes in its `settings:`:

| Setting | Values | Meaning |
|---|---|---|
| `tls` | `none` (default), `self-signed`, `pki` | HTTPS on its listener. Required when it signs anything. `pki`: its own certificate from its network's `pki` instance, which the network must have. |
| `admin_sources` | list of addresses or subnets | Who may reach its port. `[]` (default) is anyone. |
| `ssh_user_ca` | `true`, `false` (default) | It signs administrators' SSH certificates. |
| `ssh_cert_max_ttl` | duration, default `24h` | Longest certificate it signs. |
| `admins` | list of `{name, roles, mfa}` | Who may ask for certificates, and for which roles (principals). |
| `admin_mfa` | `true`, `false` (default) | Every admin also enters a TOTP code; an admin's `mfa:` overrides it. |
| `ssh_host_ca` | `true`, `false` (default) | It signs hosts' SSH certificates. Needs `tls`. |
| `ssh_host_cert_ttl` | duration, default `8760h` | How long host certificates last; deploys renew them with 30 days left. |
| `pki` | `true`, `false` (default), or a mapping | It is a TLS root, with an intermediate for every network whose `pki.instance` it is. Needs `tls`. A mapping sets `permitted_domains` (default `[home.arpa]`: the only names the root can vouch for), `root_ttl` (`87600h`), `intermediate_ttl` (`43800h`) and `cert_ttl` (`8760h`, hosts' certificates). |

Validation rejects, among other things: an `instance` that isn't an `openbao` host; secrets kept on another network's OpenBao; an isolated network trusting another isolated network's CA, or getting certificates from it; a network whose domain is outside its PKI root's `permitted_domains`; `tls: pki` on a network without `pki.provider: openbao`; `centralized-local` or `independent` without an `openbao` host; a signing `openbao` host without `tls`; and overrides that contradict their strategy, such as `current` with `administrative_identity.provider: openbao` (use `centralized`).

## What is derived from the files

| What | From |
|---|---|
| The router's port forwards, and the drops that limit them to their sources | `expose:` on the network's hosts, and their `from:` |
| The router's DNS records | Every host on the network, under `domain`, plus each proxy route at the proxy's address |
| The proxy's sites | `proxy:` on the network's hosts |
| Postgres password logins | `settings.allowed_networks`, or the networks that can reach the host, including DMZ hosts with a DMZ rule to it, the routers of isolated networks whose upstream rules name it, hosts whose transit rules name it, and home hosts on other networks whose `uses:` name it |
| The router's DMZ rules | Proxy routes from a DMZ proxy to LAN hosts, and `reach:` entries naming a LAN host |
| The router's upstream rules, and DNS records for the upstream hosts they name | `reach:` entries naming `<upstream>.<host>` |
| A router's transit card (`net3`, tagged), its routes to the other attached networks, and its transit rules out and in, with DNS records for the hosts it reaches | The transit network's `attachments:`, and `reach:` entries naming hosts on other attached networks, in every file |
| A transit gateway's VLAN interfaces, kernel routing tables and anti-spoofing rules | Its network's `attachments:` and `route_tables:`, with each attached network's subnets |
| Each host's `/etc/nixos/app-settings.json` and `app-settings.nix` | Its [application settings](#application-settings), `app-settings/<network>/<host>.yaml` |
| The deploy order within a network | The router, then the `openbao` host, then each host after those it depends on ([Dependencies](#dependencies)); hosts that don't depend on each other go together, up to `deploy_parallel` at a time |
| The diagrams in `docs/network-diagrams/` | Everything above, plus which hosts exist in Proxmox. Written by deploys and destroys, or by `playbooks/diagram-network.yaml` |

## What validation checks

Checked in the files, by [plugins/filter/network_config.py](../plugins/filter/network_config.py):

- Every setting above, including `expose:` (and its `from:`, as in [Limiting a port forward](#limiting-a-port-forward)), `proxy:`, `domain`, `dmz`, `zone`, `reach:` and `uses:` (its target exists and isn't the host itself, and a rule could open the way to it).
- A DMZ's bridge and subnet are unique like a network's, and each host's `ip` is in its zone's subnet.
- A network with `proxy:` routes has exactly one `proxy` host, and no route has a host's name.
- A network's `security:` block, as in [Security](#security).
- A network has at most one `openbao` host. With one, the network's name is also its secrets mount in OpenBao, so it can't be `sys`, `auth`, `identity` or `cubbyhole`, or appear in that host's `kv_mounts`.
- Host names are unique within each network.
- VM IDs, addresses (including routers' `wan_ip`) and bridges are unique across all networks. No host has a template's VM ID or VM name, or a scratch ID.
- `template:` on a network or a host names a template in `site/templates.yaml`. Templates don't share a VM ID or name, or sit on a scratch ID (checked with the settings).
- Subnets don't overlap.
- [Clusters](#clusters): `join:` and `cluster:` name a first node of the right type on the same network; every node shares its zone and release; cluster-wide settings are only on the first node; k3s's pod and service ranges overlap no network's subnets, nor each other, and something in the cluster runs pods; a Spark Connect driver has a core cap, below the workers' cores where known.
- [Application settings](#application-settings): each file's network and host exist and its type takes them; the file's shape; no key the role sets, no secret-looking key, no value that reads a secret.
- No `settings:` that moved to application settings (gitea's `migrations_*`).
- [Data disks](#data-disks): `data_disk` or `data_disks`, not both; 1 to 8 disks, each with `size_gb` and `storage`; a `mount` on every disk after the first; mounts that are absolute paths outside the system's folders, unique, and not inside one another or the service's path; `remove: true` never on a service's disk.
- [Swap](#swap): only `size_mb`, `kind` and `swappiness`, each in range; never on k3s nodes or the transit gateway.
- A [transit network](#transit-networks): exactly one host, a `transit_gateway` (and that type nowhere else); its attachments are isolated networks, each attached once, to one gateway at most, with a unique VLAN from 2 to 4094 and a `/30` link inside `cidr` that overlaps no other; each names an existing table, and propagates only a DMZ it has; propagations name attachments; static routes stay inside an attached network's subnets and give either `attachment` or `blackhole: true`; no table has two routes to one prefix. A `reach:` or `uses:` across it is accepted only when the tables route both ways, and never to a router, an `openbao` host or the gateway.

Reported as warnings, which stop only deploys of the host they name:

- A use that no rule opens yet ([Dependencies](#dependencies)).

Reported as warnings, which don't stop a deploy:

- A `uses:` port the target isn't known to listen on.
- A relationship detected but not declared, and a `uses_ignore` entry with nothing left to ignore ([Dependencies](#dependencies)).
- Application settings keys their application's catalogue doesn't know, or of the wrong kind.
- A template in `site/templates.yaml` that no host uses.
- A data disk on a type that doesn't use one, mounted at `/data` because it names no `mount`.
- A cluster with an even number of voting nodes; a k3s API forwarded without `from:`; a k3s node with less than 2048 MB of memory.
- A transit network's route table that no attachment is associated with.
- [Swap](#swap) in zram larger than the host's `memory_mb`.
- In the web UI's checks, before a save: each host whose template the change moves.

- A host's `settings:` against its type's schema in [schema/](schema/) (`<type>.json`, JSON Schema): a setting the role doesn't know, which it would ignore (often a typo), or a value of the wrong type or outside its range. They're warnings because all the files are checked together, so an error in one would stop deploys of every network. Settings the checks above already validate, such as an `openbao` host's `tls` and `pki`, are reported there, as errors.

Checked against Proxmox:

- Each template a host not created yet will be cloned from exists, is a Proxmox template and has a cloud-init drive. A template only existing hosts use may be missing.
- No host asks for an older release than its VM runs, or skips a release without `skip_release_check: true` ([Templates](#templates)).
- No declared VM ID belongs to a VM with another name.
- No declared name already exists under another ID, on a VM tagged for the same network or not tagged at all. Otherwise deploying would clone a second copy. A VM with the same name tagged for another network is that network's host.
- Home bridges exist, and an existing isolated bridge (including a DMZ bridge) really is isolated. An existing transit bridge is isolated and VLAN-aware.

It also reports, per network, VMs tagged for it that no file lists any more, VMs moved to another file, and VMs not yet tagged. It fails if a removed VM still holds an address a file gives another host. See "Which VMs are the project's" in the main README.

Validation never changes anything.

## For the web UI

### Diagram layout

`<network>.layout.json`, when there is one, says where hosts were dragged to on the web UI's diagram. It changes nothing in a deploy, and deleting it puts every host back in the default layout.

### Form hints

The web UI builds its forms from the schemas in [schema/](schema/). A few keys that aren't JSON Schema tell it how to show a setting; the checks ignore them, and `tests/test_schema.py` checks that they point at real settings and host types:

| Key | Meaning |
|---|---|
| `x-advanced: true` | Shown only after "Show advanced settings", unless it's set in the file. |
| `x-visible-if: {other: value}` | Shown only when the other settings have those values (or defaults). |
| `x-format: duration` with `x-units` | A number and a unit, such as `30d`, from the units listed. |
| `x-host-ref: <type>` | A host of that type on the same network, picked from a list. A list of types takes any of them. |
| `x-required: true` or `several` | With `x-host-ref`: the add dialog asks for it, always, or only when the network has more than one host of that type (`gitea_runner`'s `gitea`). It's for settings the checks refuse a new host without. A cluster member's `cluster:` needs no key: it comes from the cluster's rules, and `tests/test_required_refs.py` checks both against the checks. |
| `x-upstream: true` | With `x-host-ref`: on an isolated network, the list also has the upstream network's hosts of that type, as `<upstream>.<host>`. |
| `x-kinds` | On a list's `items`: each kind of entry, with a `label` and its own `properties`, the key that names the kind first. The form adds an entry by kind and shows each with that kind's fields (`settings.tools`: npm, uv, curl, GitHub, Gitea). `x-visible-if` inside a kind reads the entry's own keys. |
| `x-suggest-from: <setting>` | On a list of names: suggests, as you type, the names already in that other list setting beside it (`jupyter`'s `admins` from its `local_users`). Other names can still be typed. |
| `x-suggest: postgres-packages` or `postgres-sql` | A list of names, with suggestions as you type: the extension packages nixpkgs has for the host's release and PostgreSQL version, or the SQL names of contrib and of the packages it lists (from [the catalogue](../roles/postgres/README.md#the-catalogue)). Other names can still be typed. |

A list of mappings gets one sub-form per item when its `items` lists `properties`. A list of numbers is edited as chips, and a list whose `items` has an `enum` as ticks, one per choice. A mapping without `properties` is edited as names and values, a value that was a number or true/false staying one (a Kafka topic's `config`). A setting that is `true`, `false` or a mapping with `properties` (an `openbao` host's `pki`) is a switch, with **Change its settings** to write the mapping. Anything else is named under the settings as only in the editor's YAML tab, set or not.
