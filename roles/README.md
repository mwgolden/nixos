# Roles

Two kinds of role live here:

- **Host type roles**, one per value of `type:` in a network file: `webserver`, `postgres`, `gitea`, `garage`, `router`, `proxy`, `ldap`, `nats`, `openbao`, `monitoring`, `workstation`, `gitea_runner`, `transit_gateway`, `k3s_server`, `k3s_agent`, `jupyter`, `spark_master`, `spark_worker`, `spark_driver`, `rabbitmq` and `kafka`. Each holds the NixOS configuration for that kind of VM and the steps that set up its service. Each has its own README describing its settings.
- **Family roles**, `<family>_common` (such as `k3s_common` and `spark_common`), with Nix that the host types of one family share. A family's types are named `<family>_<kind>`. Each renders the shared templates itself, and `scripts/check-eval.sh` renders them with the type's own. They have no type; the types' own task files may include their tasks.
- **Shared roles**, used by every deploy:

| Role | What it does |
|---|---|
| `network_config` | Reads and checks the network files, and adds hosts to the inventory |
| `host_deploy` | Deploys one host: runs the steps below, calling into its host type role |
| `proxmox_vm` | Clones the template, or updates an existing VM, and adds its data disk and network cards, and sets its CPU type, cores, memory and `discard=on` on each disk (restarting it only with `-e proxmox_vm_restart=true`). A new clone's net0 goes on its own bridge and its cloud-init address is set before its first start |
| `proxmox_vm_remove` | Deletes a VM and its disks |
| `nixos_base` | Finds the VM, checks it's the right one, installs `common.nix`, `network.nix`, `data-disk.nix` and `swap.nix`, formats and mounts the data disks, and switches to the new configuration, turning swap off before and making it after when it changes |
| `isolated_bridge` | Creates and removes the Proxmox bridges of isolated networks |
| `network_verify` | Checks the whole network after a deploy. See its [README](network_verify/README.md) |
| `host_secrets` | Reads a host's secrets: `secrets/<network>/<host>.env`, or the network's OpenBao host when it has one, importing the file there first. See [secrets/README.md](../secrets/README.md#networks-with-an-openbao-host) |
| `dotenv` | Reads a `secrets/<network>/<host>.env` file; the file reader `host_secrets` uses |

## Adding a host

A new VM of an existing type needs no new code. Add an entry under `hosts:` in its network file, with a `name`, `type`, `vm_id` and `ip` (and a `data_disk` for the types that need one), then check and deploy it. Its deploy makes the secrets the type needs (from `roles/<type>/secrets.yaml`); write them yourself first only to choose the values ([secrets/README.md](../secrets/README.md)):

```bash
source proxmox/.env
ansible-playbook playbooks/validate-network.yaml
ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=<name>
```

[networks/README.md](../networks/README.md#hosts) lists every setting, and the type's README lists its `settings:` and its secrets.

## Adding a host type

A host type is a role named after the type. `host_deploy` includes it by that name, so the role's name, the `type:` in the network files, and the name in the validator must all match.

The [webserver](webserver/) role is the smallest complete example. [nats](nats/) is a fuller one, with settings, a secrets file and a data disk; the commit that added it (`d058e6f`) touched every file listed below.

### Files in the role

```text
roles/<type>/
  README.md                 what it runs, its settings, its secrets, how to reach it
  defaults/main.yml         settings and their defaults
  env.example               the secrets file, if it needs one
  secrets.yaml              how a deploy makes each of those secrets (required with env.example)
  files/configuration.nix   the VM's NixOS configuration
  templates/<type>.nix.j2   parts of the configuration made from settings, if any
  app-settings.yml          how it takes application settings, if it does (see below)
  app-settings-keys.<release>.json  its application's known keys on each NixOS release, made by scripts/app-settings-keys, if there's a reference
  tasks/prepare.yml         required
  tasks/configure.yml       required
  tasks/verify.yml          required
  tasks/ports.yml           required
  tasks/safe-to-restart.yml for a cluster's nodes, if a restart can hurt the cluster (see below)
  tasks/before-destroy.yml  steps before the VM is deleted, such as leaving its cluster (see below)
  offers.yml                the services it offers other hosts, if any (see below)
```

### The four task files

`host_deploy` runs these in this order. `deploy-network` runs them for several VMs at once (`deploy_parallel`), each task on all of them before the next, so a task that writes a shared file on localhost, such as `~/.ssh/known_hosts`, needs `throttle: 1`:

| File | Runs on | Its job |
|---|---|---|
| `tasks/prepare.yml` | localhost, before anything changes | Read the secrets file and check secrets and settings. Fail here, with a message that says which file and setting to fix, rather than halfway through a deploy. Facts set here are available to the later steps. Can be just `[]`. |
| `tasks/configure.yml` | the VM, as root | Install the configuration and switch to it (see below), then set up anything the service needs after it starts. |
| `tasks/verify.yml` | localhost | Check the service answers on its final address, and print how to reach it. |
| `tasks/ports.yml` | localhost, from `network_verify` | Set `verify_expected_ports` to the TCP ports the VM may listen on, other than SSH. Anything else listening is reported as a problem. Ports bound only to loopback don't count. |

Between `prepare` and `configure`, the shared roles create or update the VM and find it, so `configure` always starts on a running VM that's been checked to be the right one.

### Services other hosts use

What a type offers hosts outside its own cluster goes in `offers.yml`: each service's port (the name of its setting; the schema has the default), TLS, the login a client may use, and extras such as LDAP's base DN ([docs/plans/NEW-ROLES-DEVELOPMENT.md](../docs/plans/NEW-ROLES-DEVELOPMENT.md), F8, and [postgres's](postgres/offers.yml)). A role that uses another host's service finds it with the `service_endpoint` filter, never by reading that host's settings, defaults or secret keys, and its type adds what it uses to `SERVICE_USES` in [network_config.py](../plugins/filter/network_config.py): validation then checks the named host offers the service, whatever its type, and the relation edges follow. `tests/test_role_coupling.py` checks no type's role names another type's.

### Clusters

A type whose hosts form clusters adds its rule to `CLUSTER_RULES` in [network_config.py](../plugins/filter/network_config.py) ([networks/README.md](../networks/README.md#clusters)); its roles find their cluster with the `host_cluster` filter. With `rolling` in the rule, `deploy-network` deploys the cluster's nodes one at a time, each after the one before it. When restarting a node can still hurt the cluster, such as losing etcd's quorum while another node is down, add `tasks/safe-to-restart.yml`: `nixos_base`'s switch runs it, on the VM, before every switch, and it waits until the node may go down, or fails, saying why. It must pass quickly when there's nothing to wait for, such as a node not running yet or a cluster of one. `-e force=true` skips it ([docs/plans/NEW-ROLES-DEVELOPMENT.md](../docs/plans/NEW-ROLES-DEVELOPMENT.md), F4).

`destroy-host` refuses a cluster's first node while other nodes join or attach to it, unless `-e force=true`. When a node must leave its cluster before its VM goes, such as being drained and deleted from Kubernetes, add `tasks/before-destroy.yml`. `destroy-host` runs it on localhost, with the VM and its cluster's first node in the inventory under their host IDs for the role to delegate to, and `vm` and `nixlab` set. If it fails, nothing is deleted, unless `-e force=true`. `destroy-network` skips it, since the whole cluster goes (F5).

### For template moves

A template move (`playbooks/move-template.yaml`, [docs/plans/completed/NIXOS-TEMPLATES.md](../docs/plans/completed/NIXOS-TEMPLATES.md), 4.3) runs the four files as a deploy does, around a snapshot and a reboot. Two things are optional:

- `<type>_move_quiesce` in `defaults/main.yml`: the systemd services stopped while the snapshot is taken, so it holds their data as they left it on disk, such as `postgres_move_quiesce: [postgresql]`. Only where stopping is safe; without it the snapshot is crash-consistent.
- `tasks/after-reboot.yml`: runs on the VM, as root, after the move's reboot and after a rollback's, for what a reboot undoes or a new release needs. OpenBao unseals; postgres reindexes databases made with another glibc's collation.

### configure.yml

Every `configure.yml` follows the same outline:

```yaml
- name: Install the shared NixOS configuration
  ansible.builtin.include_role:
    name: nixos_base
  vars:
    nixos_base_hostname: "{{ vm.name }}"

# Secrets and generated .nix files go here, before the switch.

- name: Install <type> NixOS configuration
  ansible.builtin.copy:
    src: configuration.nix
    dest: /etc/nixos/configuration.nix
    mode: "0644"

- name: Switch to the configuration and move to the <type> address
  ansible.builtin.include_role:
    name: nixos_base
    tasks_from: switch
  vars:
    # Only for a type with application settings: rolls back a deploy whose
    # settings stop the service answering. http(s)://… must answer 200;
    # tcp://<host>:<port> must accept connections.
    nixos_base_app_settings_health: "http://127.0.0.1:{{ <type>_port }}/health"
```

The switch can move the VM to a new address and bridge. Tasks after it run on the VM's final address.

### Application settings

A type whose service has a free-form NixOS `settings` option can take [application settings](../networks/README.md#application-settings): any key of the application's own configuration, per host, in `app-settings/<network>/<host>.yaml`, with no change here. `app-settings.yml` turns it on ([docs/plans/completed/APP-SETTINGS.md](../docs/plans/completed/APP-SETTINGS.md); [gitea's](gitea/app-settings.yml) is a full example):

- `option`: the NixOS option the values are merged into, each value above the role's own definitions, such as `services.gitea.settings`.
- `depth`: `2` for an ini file (a section, then a key), `1` for flat settings, `any` for TOML or JSON.
- `docs`: the application's reference, which the web UI links to.
- `reserved`: every key the role or the NixOS module sets, as `{path: [section, key], use: settings.<name>}`; a path of one name reserves a whole section, and no `use` means it can't be changed. For flat keys that share a shape, such as Spark's `spark.*.port`, add `match:`, a regular expression the dotted key must match; `path` is then only the label the web UI shows. Read the module in the pinned nixpkgs for what it fills itself.
- `not_secret`: keys whose last word looks secret (`KEY`, `TOKEN`, …) but whose value isn't.
- `refuse_values`: a pattern for values that would read a secret into a setting, such as gitea's `#name#`.

Give the switch a health check, as above. Where the application lists its keys (an example config file, or a command such as `postgres --describe-config`), add the type to `scripts/app-settings-keys` for its catalogues: one per NixOS release, made from a template's pin (`--template <name>`). A host's settings are checked against its template's release's catalogue, or the newest one, with a note, until its release has one; `scripts/check-eval.sh` warns when a catalogue's version differs from its release's template. A type that writes its own configuration file, as nats does, declares its own option and adds the values to that file.

### configuration.nix

It imports the files the deploy puts next to it, plus any it generates:

```nix
imports = [
  ./hardware-configuration.nix
  ./common.nix      # users, SSH and other basics shared by every VM
  ./network.nix     # host name and static address, made from the network file
  ./<type>.nix      # from templates/<type>.nix.j2, if the role has one
];
```

Keep it in this repository's style:

- Open the service's ports in `networking.firewall.allowedTCPPorts`. The firewall is on, and SSH is already open.
- For a port only some hosts may use, such as a cluster's own ports, list it in `nixos_base_source_firewall` instead, with the addresses allowed in (often from the `cluster_addresses` filter), include `nixos_base`'s `tasks_from: source-firewall` before the switch, and import `./source-firewall.nix`. Anything else that reaches the port is dropped. The rules are described in [plugins/filter/source_firewall.py](../plugins/filter/source_firewall.py). A port goes in one place or the other, never both.
- Keep secrets out of the Nix store, which every user on the VM can read. Write them to a root-only file in `configure.yml` and point the service at it, as `nats` does with `EnvironmentFile`.
- Put anything that changes with settings in a template, and keep `configuration.nix` a plain file.

### Settings

A host's `settings:` block is `vm.settings`. Merge it over the role's defaults in `defaults/main.yml`, then give each setting a short name for the tasks and templates:

```yaml
<type>_settings_defaults:
  port: 4222

<type>_settings: "{{ <type>_settings_defaults | combine(vm.settings, recursive=true) }}"
<type>_port: "{{ <type>_settings.port }}"
```

Check them in `prepare.yml`. Unknown keys aren't rejected by the validator.

### Secrets

Read the host's secrets in `prepare.yml` with the `host_secrets` role, which reads `secrets/<network>/<host>.env`, or the network's OpenBao host when it has one, and fails with your hint if they are nowhere:

```yaml
- name: Read the secrets
  ansible.builtin.include_role:
    name: host_secrets
  vars:
    host_secrets_name: "{{ vm.name }}"
    host_secrets_missing_hint: "Copy roles/<type>/env.example there and fill it in."
```

The values are in `dotenv_values`, and `host_secrets_where` says where they came from, for messages. Add `no_log: true` to any task that handles the values. Ship an `env.example` with placeholder values, and have `prepare.yml` refuse the placeholders. `host_secrets_required: false` makes them optional (see workstation).

Also ship `secrets.yaml`, with the same keys as `env.example`. `host_secrets` uses it to make whatever a host is missing before reading, so a new host's deploy doesn't stop for want of a file. Each key is either a `default:` value (`{host}` and `{network}` are filled in) or `generate: password` or `hex` with a `length:`. See [gitea's](gitea/secrets.yaml). `tests/test_host_secrets_made.py` requires one for every type with an `env.example`, and checks that its values pass the type's own checks. Leave it out only where the values must be your own choice, as the workstation does.

A host may read another host's secrets on its own network, when its network file ties the two together: a `gitea_runner` its gitea's (`settings.gitea`), a cluster's nodes their first node's (`settings.join`, `settings.cluster`). Pass that host's name as `host_secrets_name`; nothing is made for the reader, so the other host must be deployed first, which its `host_relations` edge makes sure of. Never read another network's secrets ([docs/plans/completed/HOST-SECRETS-SHARING.md](../docs/plans/completed/HOST-SECRETS-SHARING.md)). `tests/test_host_secrets_sharing.py` lists every name a role reads, and why. For one password per entry a host declares (users, say), read a second set, `host_secrets_name: "{{ vm.name }}-users"`, and pass `host_secrets_spec: "{{ names | host_secrets_entries_spec('<PREFIX>') }}"`: each entry gets `<PREFIX>_<NAME>_PASSWORD`, made random when missing and kept after, and two names that would share a key are refused. A removed entry's key stays in the store; nothing reads it. For a credential from another network, a spec key `{hand: "<where its value is>"}` is never made: the deploy stops, naming it, until someone puts it in the host's own secrets. When the host whose secrets are read writes them to its VM and they changed, include `host_secrets`' `tasks_from: readers` with `host_secrets_readers_changed: true`: it names the hosts to redeploy, as `k3s_server` does.

### Data disk

A type that keeps data on its own disk gets one when its host has `data_disk:`. Give the type its path in `DATA_DISK_MOUNTS` in `plugins/filter/network_config.py`, such as `/var/lib/<type>`, and add it to `DATA_DISK_TYPES` if it can't run without the disk. `nixos_base` formats the disk and mounts it there with `nofail`, in `/etc/nixos/data-disk.nix`; the role doesn't mount it. The role's service requires the mount unit (`var-lib-<type>.mount`, or `RequiresMountsFor`), so it fails rather than writing to the root disk. `vm.data_disk` is that disk (`slot`, `serial`, `size_gb`, `storage`, `mount`); the VM sees it as `/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_<type>-data` ([docs/plans/completed/DATA-DISK.md](../docs/plans/completed/DATA-DISK.md)).

### Swap

A host's `swap:` needs nothing from its role. `nixos_base` writes `/etc/nixos/swap.nix` from `vm.swap` (`modules/swap.nix.j2`), and `swap-before.yml` and `swap-after.yml` around the switch turn swap off, make, resize and check it ([docs/plans/completed/SWAP.md](../docs/plans/completed/SWAP.md)). A type whose service can't run with swap on, as kubelet can't, goes in `SWAP_REFUSED_TYPES` in `plugins/filter/network_config.py`, with the reason validation gives.

### What the tasks can use

| Variable | Meaning |
|---|---|
| `vm.name`, `vm.type`, `vm.vm_id` | From the network file. `vm.name` is the short host name, which other networks may also use |
| `vm.id` | Its host ID, `<network>.<host>`, unique across networks. Also its Ansible inventory name, so use it with `hostvars` |
| `vm.settings` | The host's `settings:` block, or `{}` |
| `vm.network.name`, `vm.network.domain`, `vm.network.type` | Its network |
| `vm.expose` | Its port forwards, each with `port` and `wan_port` |
| `vm.dns_name` | `<name>.<domain>` on an isolated network, otherwise empty |
| `vm.data_disk.size_gb` | Size of its data disk, if it has one |
| `final.ip` | Its address after the switch |
| `final.via_router` | The host ID of the router to go through to reach it (such as `lab.router`), or empty on a home network |
| `nixlab.networks[vm.network.name].router_wan_ip` | Where its port forwards are, on an isolated network |

On an isolated network only the router can reach the VM, so run checks in `verify.yml` with `delegate_to: "{{ final.via_router or 'localhost' }}"`.

### Outside the role

| File | Change |
|---|---|
| `plugins/filter/network_config.py` | Add the type to `HOST_TYPES`. If it needs a data disk, add it to the list that requires `data_disk`. |
| `tests/test_network_config.py` | A test for any new check, such as the required data disk |
| `networks/README.md` | The type in the `type` row, and in the `data_disk` row if it needs one |
| `secrets/README.md` | A row for its secrets file, if it has one |
| `README.md` | A line in the list of host types, and in **Services** at the top |

A web interface needs nothing extra to be served by the proxy: hosts list it under `proxy:` in the network file. The network diagrams need nothing extra either: a host's ports there come from its `expose:` and `proxy:` entries.

### Trying it out

1. Run the tests: `.venv/bin/python -m unittest discover -s tests`.
2. Add a host of the new type to a throwaway network, such as a copy of [networks/examples/test.yaml](../networks/examples/test.yaml), and run `playbooks/validate-network.yaml`.
3. Deploy it with `playbooks/deploy-host.yaml`, then deploy it again. The second run should change nothing important and still pass.
4. Run `playbooks/verify-network.yaml` to check the VM listens only on the ports in `ports.yml`.
