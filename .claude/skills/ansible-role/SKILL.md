---
name: ansible-role
description: How to write and change Ansible in this repository - host type roles under roles/, the shared roles (host_deploy, nixos_base, host_secrets, network_config), playbooks/, and the filter and callback plugins in plugins/. Use when adding a host type, adding or editing a role's tasks, defaults, templates or env.example, changing a playbook, writing a filter plugin, or debugging a deploy, validate or verify run.
---

# Ansible roles in this repository

The full conventions are in [roles/README.md](../../../roles/README.md). Read it before adding a host type or changing a role's structure. This skill covers the rules that are easy to miss and how to check your work.

## How it runs

- **Run everything from the repository root.** `ansible.cfg` sets `roles_path = roles`, `filter_plugins = plugins/filter` and `callback_plugins = plugins/callback`. From anywhere else the roles and filters aren't found.
- **There is no inventory file.** Playbooks read the network files (`networks/<network>.yaml`) through `network_config` and add the VMs with `add_host`. A host's inventory name is its host ID, `<network>.<host>` (`vm.id`), so use that with `hostvars`.
- Use the project's Ansible: `.venv/bin/ansible-playbook`, after `source proxmox/.env`.
- `plugins/callback/nixlab_lock.py` takes a run lock, and `nixlab_events.py` sends events to the web UI. Both load without being listed in `callbacks_enabled`. Keep that in mind when a run seems to hang or the UI shows something unexpected.

## A host type role

A host type is a role named after its `type:`. `host_deploy` includes it by name, so these must all match: the role folder, the `type:` in network files, and `HOST_TYPES` in [plugins/filter/network_config.py](../../../plugins/filter/network_config.py).

Four task files are required, and `host_deploy` runs them in this order:

| File | Runs on | Rule |
|---|---|---|
| `tasks/prepare.yml` | localhost | Read secrets and check settings. Fail here, naming the file and setting to fix, never halfway through. Can be `[]`. |
| `tasks/configure.yml` | the VM, as root | `nixos_base`, then secrets and generated `.nix` files, then `configuration.nix`, then `nixos_base` with `tasks_from: switch`, then post-start setup. |
| `tasks/verify.yml` | localhost | Check the service on its final address. On an isolated network use `delegate_to: "{{ final.via_router or 'localhost' }}"`. |
| `tasks/ports.yml` | localhost | Set `verify_expected_ports`. Any other non-loopback listener fails `verify-network`. |

Start from `roles/webserver` (the smallest) or `roles/nats` (settings, secrets and a data disk). Commit `d058e6f` added nats and shows every file a new type touches.

### Settings

Merge `vm.settings` over the defaults in `defaults/main.yml`, then give each setting a short name:

```yaml
<type>_settings_defaults:
  port: 4222
<type>_settings: "{{ <type>_settings_defaults | combine(vm.settings, recursive=true) }}"
<type>_port: "{{ <type>_settings.port }}"
```

Every setting goes in `networks/schema/<type>.json` too (`additionalProperties: false`, a `description` each). The validator checks `settings:` against it, but as **warnings**: all the files are checked together, so an error would stop every network's deploys. Check values the role can't work with in `prepare.yml`, failing with the file and setting to fix.

Keys of the application's own configuration that the project doesn't work anything out from don't belong in `settings:`: they're the host's **application settings** (`roles/<type>/app-settings.yml`; see the `host-types` skill).

### Secrets

- Read them with the `host_secrets` role in `prepare.yml`, with a `host_secrets_missing_hint`. The values arrive in `dotenv_values`, and `host_secrets_where` says where they came from.
- **Put `no_log: true` on every task that handles a secret value**, including `set_fact`, `copy` with `content:` and `uri` calls that carry a token.
- Ship an `env.example` with placeholders, and make `prepare.yml` refuse the placeholders.
- Write secrets on the VM to a root-only file (mode `0600`, folder `0700`) **before** the switch, so the service finds them on its first start. Restart the service yourself when only the secret changed, because the switch won't (see `roles/nats/tasks/configure.yml`).
- `secrets/*` and `networks/*.yaml` are gitignored. Never commit anything from them, and never print their contents in a task message.

### OpenBao requests

Any `ansible.builtin.uri` call that sends `openbao_token`, the root token or an admin token file is checked by `tests/test_openbao_admin.py` against the `CALLS` list in `plugins/filter/openbao_admin.py`. If you add, remove or move such a request, update `CALLS` to match, or the test fails. Use the `openbao-ops` skill for this.

## Style

- Task names are plain sentences that say what happens ("Install the client login", "Wait for NATS and JetStream to be healthy"). The web UI and the run log show them.
- Start each task file with a comment saying what it does, where it runs, and which facts it needs or sets.
- Write comments that explain *why* (for example "Before the switch, so the service finds it on its first start"), not what the YAML already says.
- Use fully qualified module names (`ansible.builtin.copy`, `community.proxmox.proxmox_nic`).
- Give `command` and `shell` tasks a `changed_when`, so a second deploy reports no false changes.
- `fail` messages tell the user which file or setting to change.

## Filter plugins

Logic beyond a few lines of Jinja goes in a Python filter in `plugins/filter/`, with unit tests in `tests/`. Examples include validation, policies, and naming. The validator lives in `network_config.py`: add new checks there, with a test in `tests/test_network_config.py`.

## Outside the role

A new host type also needs registering in the validator, a schema, the lists that name types by hand, application settings where its module has a `settings` option, docs and tests. The `host-types` skill has the checklist, and `tests/test_host_types.py` fails until most of it is done.

## Checking your work

1. Unit tests, always: `.venv/bin/python -m unittest discover -s tests`
2. Syntax: `.venv/bin/ansible-playbook --syntax-check playbooks/deploy-host.yaml`
3. Validate a network: `.venv/bin/ansible-playbook playbooks/validate-network.yaml`
4. **Ask before running anything that touches Proxmox**, such as `deploy-host`, `deploy-network`, `destroy-*` or `openbao-*`. These change real VMs. If the user agrees, use a throwaway copy of `networks/examples/test.yaml`. Deploy twice: the second run should change nothing important and still pass. Then run `verify-network.yaml`.
