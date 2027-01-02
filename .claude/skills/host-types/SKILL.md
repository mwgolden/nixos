---
name: host-types
description: How to add hosts and host types to the nixlab project - a new VM of an existing type in a network file (name, VM ID, address, zone, data disk, settings, application settings, proxy/expose/reach, secrets, what to validate and redeploy), and a whole new host type (its role, schema, application settings spec and catalogue, registration in the validator and the lists that name types, docs, tests, a trial deploy). Use when adding, creating or planning a host, a VM, a service or a host type, or when asked what a new type needs.
---

# Adding hosts and host types

This skill is the workflow and the questions to ask. How to write each part is in the other skills: `ansible-role` (tasks, defaults, secrets, filters), `nixos-module` (configuration.nix and templates), `openbao-ops` (anything that talks to OpenBao), `ui-frontend` and `d3-network-diagram` (the web UI). Read those for the part you're writing.

**Never deploy, destroy or touch Proxmox without the user's go-ahead.** Validating is always fine.

## Part 1: a host of an existing type

Most requests are this. The host is an entry in its network's file, `<network>.yaml` in the network folder (`networks/` on a workstation, `$NIXLAB_NETWORKS_DIR`, or the UI machine's repository; the web UI edits it there with a review and a commit). Add it with the web UI's palette, the editor, or by hand.

Ask or work out:

| Field | Rule |
|---|---|
| `name` | lowercase letters, digits and `-`; unique in its network. Its ID is `<network>.<name>`. On a home network it's also `<name>.home.arpa`, so it can't clash with another home host's name or alias. |
| `type` | one of `HOST_TYPES` in `plugins/filter/network_config.py`. Not `router` (one per isolated network, made with the network), and not `transit_gateway`, which is the only host of a `type: transit` network and nowhere else (networks/README.md#transit-networks). |
| `vm_id` | free in Proxmox and in every network file, not a template's (`vm_id` in `site/templates.yaml`, 110 today) or a scratch ID (998, 999). The web UI suggests the next free one (`next_vm_id`). |
| `template` | optional: a name from `site/templates.yaml`. Leave it out to use the network's `template:`, else the site's `default`. A new VM is cloned from it; on an existing host, changing it asks for a move, never a reclone (`networks/README.md#templates`). |
| `ip` | in the zone's subnet, outside DHCP, not the gateway, not in the home file's `reserved`, unique across all networks. |
| `zone` | `lan` (default) or `dmz`, only on an isolated network with a `dmz:` block. Published hosts belong in the DMZ; validation warns otherwise. |
| `data_disk` / `data_disks` | required for the types in `DATA_DISK_TYPES`, optional for any other (`size_gb`, `storage`, optional `mount` and `remove`; up to 8 in `data_disks`, appended only). It can grow, never shrink. A service's disk can't be removed; others are marked `remove: true` and removed with `playbooks/remove-data-disk.yaml` (networks/README.md, Data disks). |
| `swap` | optional: `{size_mb, kind (file or zram), swappiness}`, refused on `SWAP_REFUSED_TYPES` (k3s nodes, the transit gateway). Off unless set (networks/README.md, Swap). |
| `settings:` | only what the type's schema lists, `networks/schema/<type>.json`: ports, HTTPS, URLs, what the project works things out from. |
| application settings | everything else in the application's own config, in `app-settings/<network>/<host>.yaml` beside the file, for the types with `roles/<type>/app-settings.yml` (see `networks/README.md#application-settings`). Never secrets there. |
| `proxy:` / `expose:` / `reach:` | web routes through the network's proxy; router port forwards (isolated networks); DMZ → LAN or `<upstream>.<host>` access. |
| `uses:` / `uses_ignore:` | the hosts it depends on (a bare name, or `<network>.<host>`), and relationships validation suggests that aren't real. `uses:` opens nothing: a use its router would drop needs its `reach:` (or the target's `expose:`), or deploying the host stops. See `networks/README.md#dependencies`. |
| `core: true`, `aliases:` | home networks only: hosts that must never be destroyed with their network; extra `.home.arpa` names. |

**Secrets** (`roles/<type>/secrets.yaml`) are made by the host's first deploy, in its network's OpenBao or `secrets/<network>/<host>.env`. Never write secret values into any file yourself, and never print them.

Then:

1. `.venv/bin/ansible-playbook playbooks/validate-network.yaml` (`-e network_config_check_proxmox=false` without Proxmox access), or the web UI's checks. Fix every error; read the warnings.
2. With the user's go-ahead: `playbooks/deploy-host.yaml -e network=<network> -e host=<name>`.
3. Also redeploy: the **router** after `expose:` or `reach:` changes, or a new host on an isolated network that others reach by name; the **proxy** after `proxy:` changes; the **host itself** after its application settings change (the deploy prints what changed, and rolls back if the service fails its health check).

## Part 2: a new host type

Start from `roles/webserver` (smallest) or `roles/nats` (settings, secrets, a data disk, application settings through its own option). Commit `d058e6f` added nats and shows every file a type touched then.

Ask first:

- Does it keep data? Then it needs a **data disk**: its path in `DATA_DISK_MOUNTS`, and the type in `DATA_DISK_TYPES` if it needs one. `nixos_base` formats and mounts it (`data-disk.nix`); the VM sees it as `/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_<type>-data`.
- Does it need **secrets**? Then `secrets.yaml` and `env.example` with the same keys, read in `prepare.yml` with `host_secrets`, written root-only before the switch, never in the Nix store.
- Does it serve a **web interface**? Then HTTPS from the network's PKI where it has one (see gitea's `gitea_serves_https`), and a `proxy:` route works for it.
- Which **ports** does it listen on? Open them in the firewall, and list them in `tasks/ports.yml` (anything else listening fails `verify-network`).
- **Who should reach them?** The firewall's `allowedTCPPorts` opens a port to everything that can route to the VM: on an isolated network the router limits that, but on a home network it's the whole LAN. If that's too wide, limit it by source as postgres does with `allowed_networks`, and ask the user.
- Does its NixOS module have a free-form **`settings`** option? Then it should take **application settings**.

### The checklist

`tests/test_host_types.py` fails until most of these are done, so run it early.

**The role, `roles/<type>/`:**
- `README.md`: what it runs, its settings, its secrets, how to reach it, its application settings, a Files table.
- `defaults/main.yml`: `<type>_settings_defaults`, merged with `vm.settings`, and short names for each.
- `files/configuration.nix` (imports `common.nix`, `network.nix`, `<type>.nix`), `templates/<type>.nix.j2` for what comes from settings. To make a unit wait for the data disk's mount, use `unitConfig.RequiresMountsFor = [ "<path>" ]`: a mount unit's name escapes `-` as `\x2d` (`var-lib-redis\x2dmain.mount`), so naming it by hand goes wrong for paths with a dash.
- `tasks/prepare.yml`, `configure.yml`, `verify.yml`, `ports.yml` (see `roles/README.md`).
- `secrets.yaml` + `env.example` if it has secrets.

**Registration, where types are named by hand:**
- `HOST_TYPES`, its path in `DATA_DISK_MOUNTS` if it keeps data on a disk, and `DATA_DISK_TYPES` if it needs one, in `plugins/filter/network_config.py`.
- `SECRET_TYPES` there too if its `prepare.yml` reads secrets with `host_secrets` (its hosts then use their network's OpenBao; `tests/test_host_relations.py` checks the list). If its settings name other hosts, consider an edge in `host_relations`, as the runner's gitea has, so deploy order and dependencies know about it.
- `networks/schema/<type>.json`: `additionalProperties: false`, a `description` for every setting (the web UI shows them as help), `default`s matching `defaults/main.yml`, and `x-advanced: true` for rarely changed ones. A setting naming another host that the checks refuse a new host without gets `x-required` ([networks/README.md](../../../networks/README.md#form-hints)), so the web UI's add dialog asks for it; a cluster member's `cluster:` is asked for without it. The web UI's palette and forms come from it; nothing to add in `ui/web`.
- A stub host in `scripts/check-eval/eval.yaml` (with a data disk if it needs one), and in `scripts/check-eval/facts.yml` any fact its templates use that `prepare.yml` or `configure.yml` works out from secrets or files. `tests/test_check_eval.py` requires one stub host per type. Then `scripts/check-eval.sh <type>` evaluates its Nix against each template's nixpkgs without a VM (needs Nix, or Docker and the `nixos-lab:nix` image).
- The types-with-secrets list in `playbooks/destroy-host.yaml` (the warning when an OpenBao is destroyed), and the one in `ui/web/src/Secrets.tsx`'s empty-state text.

**Application settings** (`roles/README.md#application-settings`, `docs/plans/completed/APP-SETTINGS.md`):
- `app-settings.yml`: `option` (the module's settings option, as dotted names of letters, digits, `_` and `-`: a module whose settings are under an attribute that can't be written so, such as redis's default server `""`, needs a named one), `depth` (`2` for ini, `1` for flat, `any` for TOML/JSON), `docs`, `reserved`, `not_secret`, `refuse_values` if the application can read secrets into a setting.
- What to **reserve**: what the role works out (ports, addresses, URLs, TLS; with `use:` naming the setting), what the module needs to run the service (paths, the data directory, users, sockets, daemon mode), anything that carries or reads a secret or another file (passwords, ACL files, `include`), and features the role can't support. **Not** what the module only gives a default (`mkDefault`), which people will want to tune: application settings override those anyway. Read the module in the pinned nixpkgs to tell them apart (its source path: `nix eval` of `inputs.nixpkgs.outPath` in the `nixos-lab:nix` container).
- A catalogue: add the type to `scripts/app-settings-keys` and run it for every template's release (`--template <name>`; it writes `roles/<type>/app-settings-keys.<release>.json`), or say why there's none with `no_catalogue:`.
- The switch in `configure.yml` gets `nixos_base_app_settings_health` (`http(s)://…` answering 200, or `tcp://127.0.0.1:<port>`), so a deploy that breaks it is rolled back.
- If the role writes its own config file instead of the module's option (as nats does), declare an option in `<type>.nix.j2` and add its values to that file; check the file at build time if the application can.
- Not for the router or OpenBao, ever.

**Docs:** `README.md` (the host type list and **Services**), `networks/README.md` (the `type` row, the `data_disk` row and Data disks), `secrets/README.md` (a row if it has secrets), `roles/README.md` (the type list), `docs/ARCHITECTURE.md` (the repository tree).

**Tests:**
- Validation cases in `tests/test_network_config.py` for its special rules.
- A rendered template, as `tests/test_gitea_https.py` does, and a Nix evaluation (`NIXLAB_TEST_NIX=1`) when the configuration is more than a few lines.
- `tests/test_app_settings.py`'s `MoreTypes` for its application settings rules.
- Lists of types that tests check on purpose, to update: `tests/test_app_settings.py` (the types with application settings, twice) and `tests/test_host_secrets_made.py`'s `SPEC_TYPES` (the types with `secrets.yaml`).
- `tests/test_host_types.py` passing.

### Checking it

1. `scripts/run-tests.sh`, which runs `.venv/bin/python -m unittest discover -s tests` from the repository root.
2. `.venv/bin/ansible-playbook --syntax-check playbooks/deploy-host.yaml -e network=x -e host=y`.
3. `playbooks/validate-network.yaml` with a host of the type in a copy of `networks/examples/test.yaml`.
4. Only with the user's go-ahead: deploy that test network twice (the second run should change nothing important), then `playbooks/verify-network.yaml -e network=test`, then change an application setting and deploy again.
