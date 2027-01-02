"""The Proxmox state check (docs/plans/SCHEDULED-CHECKS.md, E1): Proxmox's
VM list against the network files, once a minute.

findings() is pure: the playbooks' inventory, the VM list (proxmox.py's
vms), and what the last run saw, in; the items and what this run saw, out.
A host is matched to its VM by ID and name, as the diagram does
(network_diagram_deployed). It finds:

- a VM a file names that is stopped (warn; dismissed when it's meant to be,
  decision 3, and it stays dismissed while it stays stopped);
- a host that was deployed, whose VM is gone (bad): the state keeps the
  hosts seen deployed, so a host never deployed isn't one;
- a VM tagged nixlab that no file names (warn), but for the UI machine's
  and the templates;
- a move saved but not run (warn): a VM still tagged for another network
  (net-), or running another template than its file asks for (tpl-).
"""

import pathlib
import re

import yaml

from .checks import Check

INTERVAL = 60
TAG_SPLIT = re.compile(r"[;, ]+")


def _tags(vm):
    return [t for t in TAG_SPLIT.split(str(vm.get("tags") or "")) if t]


def _link(host):
    return f"#/networks/{host['network']['name']}/host/{host['name']}"


def findings(inventory, vms, previous=None, ui_vm_id=None, default_template=None):
    """(items, state) for the hosts of inventory against vms. previous: the
    last run's state, {"seen": [host IDs seen deployed]}."""
    seen_before = set((previous or {}).get("seen") or [])
    by_key = {(int(v["vmid"]), v.get("name")): v for v in vms}
    items, seen = [], []
    hosts = sorted(inventory["hosts"].values(), key=lambda h: h["id"])
    for host in hosts:
        vm = by_key.get((host["vm_id"], host["name"]))
        network = host["network"]["name"]
        if vm is None:
            if host["id"] in seen_before:
                items.append({"id": f"gone:{host['id']}", "severity": "bad", "subject": host["id"], "link": _link(host),
                              "text": f"{host['id']}'s VM {host['vm_id']} is gone from Proxmox, though it was there "
                                      "before. Deploy the host to make it again, or take its entry out of the file."})
            continue
        seen.append(host["id"])
        tags = _tags(vm)
        if vm.get("status") and vm["status"] != "running":
            items.append({"id": f"stopped:{host['id']}", "severity": "warn", "subject": host["id"], "link": _link(host),
                          "text": f"{host['id']} (VM {host['vm_id']}) is {vm['status']}. Start it in Proxmox, or "
                                  "dismiss this if it's meant to be."})
        tagged = [t[len("net-"):] for t in tags if t.startswith("net-")]
        if tagged and network not in tagged:
            items.append({"id": f"move:{host['id']}", "severity": "warn", "subject": host["id"], "link": _link(host),
                          "text": f"{host['id']}'s VM is still tagged for network {tagged[0]}: its move was saved, "
                                  "not run. Move now, in its panel, runs it."})
        runs = next((t[len("tpl-"):] for t in tags if t.startswith("tpl-")), None)
        wanted = host.get("template") or default_template
        if runs and wanted and runs != wanted:
            items.append({"id": f"template:{host['id']}", "severity": "warn", "subject": host["id"], "link": _link(host),
                          "text": f"{host['id']} runs {runs}, and its file asks for {wanted}: a deploy stops until "
                                  f"it's moved. Move to {wanted}, in its panel, moves it."})
    named = {(h["vm_id"], h["name"]) for h in hosts}
    for vm in vms:
        if vm.get("template") or int(vm["vmid"]) == ui_vm_id or "nixlab" not in _tags(vm):
            continue
        if (int(vm["vmid"]), vm.get("name")) in named:
            continue
        nets = [t[len("net-"):] for t in _tags(vm) if t.startswith("net-")]
        items.append({"id": f"unnamed:{vm['vmid']}", "severity": "warn", "subject": "proxmox",
                      "link": f"#/networks/{nets[0]}" if nets else "#/",
                      "text": f"VM {vm['vmid']} ({vm.get('name') or 'no name'}) is tagged nixlab"
                              f"{' for ' + nets[0] if nets else ''}, and no network file names it. Add its entry "
                              "back, or destroy it in Proxmox if it's left over."})
    # A gone VM's host stays seen, so it's reported until it's deployed again
    # or its entry is taken out; a host no file has any more is forgotten.
    return items, {"seen": sorted(set(seen) | (seen_before & {h["id"] for h in hosts}))}


def ui_vm_id(root):
    """The UI machine's VM ID (ui-host/settings.yaml), or None: it's in no
    network file, and isn't a left-over VM."""
    try:
        value = (yaml.safe_load((pathlib.Path(root) / "ui-host" / "settings.yaml").read_text()) or {}).get("vm_id")
        return int(value) if value is not None else None
    except (OSError, ValueError, TypeError, yaml.YAMLError, AttributeError):
        return None


def check(root, proxmox, files):
    """The Check: proxmox.vms(refresh=True), so every page's copy of the VM
    list is at most a minute old, against files(), the Networks of the
    selected release (what deploys use)."""
    def run(state):
        read = proxmox.vms(refresh=True)
        if not read.get("available"):
            raise RuntimeError(read.get("error") or "Couldn't read Proxmox.")
        networks = files()
        try:
            inventory = networks.inventory()
        except Exception as err:  # InvalidNetworks: the check can't say what's deployed
            errors = getattr(err, "errors", None) or [str(err)]
            raise RuntimeError(f"The selected release's network files have problems: {errors[0]}"
                               + (f" (and {len(errors) - 1} more)" if len(errors) > 1 else "")) from err
        default = (networks.vars.loaded.get("templates") or {}).get("default")
        return findings(inventory, read["vms"], state, ui_vm_id=ui_vm_id(root), default_template=default)

    return Check("proxmox", "Proxmox state", INTERVAL, run,
                 description="Proxmox's VMs against the selected release's network files: stopped or gone, "
                             "none of the files', moves not run.")
