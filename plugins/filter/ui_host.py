"""Checks for the UI machine's settings (ui-host/settings.yaml), used by
playbooks/ui-host.yaml. See docs/plans/HOME-CORE.md, 2.1.

The UI machine isn't in any network file, so nothing else checks that its
VM ID and address stay clear of the networks' hosts.
"""

import ipaddress
import re

KEYS = {"vm_id", "name", "ip", "network", "cores", "memory_mb", "storage", "data_disk", "admin_key_files",
        "networks_from", "bootstrap_from", "template"}
DATA_DISK_KEYS = {"size_gb", "storage"}
# The data disk that holds /var/lib/nixlab (docs/plans/completed/NIXOS-TEMPLATES.md, 3.12).
DATA_DISK_SIZE_GB = 60
DATA_DISK_SERIAL = "nixlab-data"
REQUIRED = ("vm_id", "name", "ip", "network", "admin_key_files")
NAME = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
PUBLIC_KEY = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com"
                        r"|sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/=]+( .*)?$")


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _addr(value):
    try:
        return ipaddress.IPv4Address(str(value))
    except ValueError:
        return None


def ui_host_errors(settings, network_files, template_vm_id, template_ip, keys=None, templates=None):
    """Every problem with the settings, given every network file.

    template_vm_id: a template's VM ID, or every template's (a list).
    template_ip: the template build's address. templates: site/templates.yaml's
    data, to check template: against (None skips that check).

    settings: the parsed settings file. network_files: network_config's
    network_config_files ([{file, config}]), already checked on their own.
    keys: path -> the file's contents, for admin_key_files (None skips).
    """
    where = "ui-host/settings.yaml"
    if not isinstance(settings, dict):
        return [f"{where} must be a mapping of settings."]
    errors = []
    for key in sorted(set(settings) - KEYS):
        errors.append(f"{where}: unknown setting '{key}'. Known: {', '.join(sorted(KEYS))}.")
    for key in REQUIRED:
        if settings.get(key) in (None, "", []):
            errors.append(f"{where}: {key} is required.")
    if errors:
        return errors

    vm_id = _int(settings["vm_id"])
    if vm_id is None or not 100 <= vm_id <= 999999999:
        errors.append(f"{where}: vm_id must be a whole number from 100 up.")
    elif vm_id in {int(i) for i in (template_vm_id if isinstance(template_vm_id, (list, tuple, set))
                                      else [template_vm_id])}:
        errors.append(f"{where}: vm_id {vm_id} is the template's.")

    if "template" in settings:
        declared = sorted(((templates or {}).get("templates") or {}))
        value = settings["template"]
        if not isinstance(value, str) or not value:
            errors.append(f"{where}: template must be a template's name.")
        elif templates is not None and value not in declared:
            errors.append(f"{where}: template '{value}' isn't a template in site/templates.yaml. "
                          f"Declared: {', '.join(declared) or 'none'}.")

    name = settings["name"]
    if not isinstance(name, str) or not NAME.match(name):
        errors.append(f"{where}: name must be lower case letters, digits and dashes, starting with a letter.")

    for key in ("cores", "memory_mb"):
        if key in settings and (_int(settings[key]) is None or settings[key] < 1):
            errors.append(f"{where}: {key} must be a whole number above 0.")
    if "storage" in settings and not (isinstance(settings["storage"], str) and settings["storage"]):
        errors.append(f"{where}: storage must be the name of a Proxmox storage.")
    errors += _data_disk_errors(settings.get("data_disk"), where)

    files = settings["admin_key_files"]
    if not isinstance(files, list) or not all(isinstance(f, str) and f for f in files):
        errors.append(f"{where}: admin_key_files must be a list of public key files.")
    elif keys is not None:
        for path in files:
            text = keys.get(path)
            if text is None:
                errors.append(f"{where}: admin key file {path} can't be read.")
            elif not text.strip() or not all(PUBLIC_KEY.match(line.strip())
                                             for line in text.strip().splitlines() if line.strip()):
                errors.append(f"{where}: {path} isn't an SSH public key (a .pub file).")

    for key in ("networks_from", "bootstrap_from"):
        if settings.get(key) not in (None, "") and not isinstance(settings[key], str):
            errors.append(f"{where}: {key} must be a folder's path.")

    ip = _addr(settings["ip"])
    if ip is None:
        errors.append(f"{where}: ip '{settings['ip']}' is not an IPv4 address.")
    elif str(ip) == str(template_ip):
        errors.append(f"{where}: ip {ip} is the template build's address (template_build.address in site/proxmox.yaml), which the installer and the new template boot on while it is rebuilt.")

    by_file = {f["file"]: f["config"] for f in network_files}
    home = by_file.get(settings["network"])
    if home is None:
        errors.append(f"{where}: network '{settings['network']}' has no file in the network folder.")
    elif (home.get("network") or {}).get("type") != "home":
        errors.append(f"{where}: network '{settings['network']}' isn't a home network; "
                      "the UI machine sits on the home LAN.")
    elif ip is not None:
        net = home["network"]
        reserved = {str(a) for a in net.get("reserved") or []}
        try:
            cidr = ipaddress.IPv4Network(str(net.get("cidr")), strict=False)
        except ValueError:
            cidr = None
        if cidr is not None and ip not in cidr:
            errors.append(f"{where}: ip {ip} isn't in network {settings['network']}'s {cidr}.")
        if str(ip) == str(net.get("gateway")):
            errors.append(f"{where}: ip {ip} is network {settings['network']}'s gateway.")
        if str(ip) not in reserved:
            errors.append(f"{where}: ip {ip} isn't in reserved: in {settings['network']}.yaml. Add it there, "
                          "so no host of that network is ever given it.")

    for file, config in by_file.items():
        for host in config.get("hosts") or []:
            if vm_id is not None and _int(host.get("vm_id")) == vm_id:
                errors.append(f"{where}: vm_id {vm_id} is host {file}.{host.get('name')}'s.")
            if ip is not None and str(host.get("ip")) == str(ip):
                errors.append(f"{where}: ip {ip} is host {file}.{host.get('name')}'s.")
    return errors


def _data_disk_errors(disk, where):
    if disk is None:
        return []
    if not isinstance(disk, dict):
        return [f"{where}: data_disk must be a mapping with size_gb and storage, both optional."]
    errors = [f"{where}: data_disk: unknown setting '{key}'. Known: {', '.join(sorted(DATA_DISK_KEYS))}."
              for key in sorted(set(disk) - DATA_DISK_KEYS)]
    if "size_gb" in disk and (_int(disk["size_gb"]) is None or disk["size_gb"] < 1):
        errors.append(f"{where}: data_disk.size_gb must be a whole number above 0.")
    if "storage" in disk and not (isinstance(disk["storage"], str) and disk["storage"]):
        errors.append(f"{where}: data_disk.storage must be the name of a Proxmox storage.")
    return errors


def ui_host_data_disk(settings, storage_default):
    """The UI machine's data disk, for proxmox_vm_data_disk: {size_gb,
    storage, serial, setting}. size_gb defaults to 60, storage to the
    machine's own storage, then to storage_default (the template's disk
    storage). Each can be set in data_disk: in the settings."""
    disk = settings.get("data_disk") or {}
    return {
        "size_gb": int(disk.get("size_gb") or DATA_DISK_SIZE_GB),
        "storage": disk.get("storage") or settings.get("storage") or storage_default,
        "serial": DATA_DISK_SERIAL,
        "setting": "data_disk.size_gb in ui-host/settings.yaml",
    }


def ui_host_state_action(found):
    """Where the UI machine's state (/var/lib/nixlab) is, and what to do
    about it (docs/plans/completed/NIXOS-TEMPLATES.md, 3.12): {action, reason, files}.

    found: what the playbook found on the machine:
      device   the data disk's device (the by-id link resolved), '' if
               the disk isn't there
      target   the mount point holding /var/lib/nixlab (findmnt --target)
      source   the device mounted there
      entries  the top-level names on the data disk's file system, except
               lost+found; None if it has no file system yet

    action is one of:
      none     the state is on the data disk: nothing to move
      move     it is on the root disk, and the data disk is new or empty
      stop     anything else, which needs a person: the data disk is
               missing, holds files already (two copies of the state are
               never merged), or something else is mounted there
    """
    home = "/var/lib/nixlab"
    device, target, source = found.get("device") or "", found.get("target") or "", found.get("source") or ""
    entries = found.get("entries")
    if not device:
        return {"action": "stop", "files": [],
                "reason": "The data disk (serial nixlab-data) isn't attached to the UI machine."}
    if target == home:
        if source == device:
            return {"action": "none", "files": [], "reason": f"{home} is on the data disk."}
        return {"action": "stop", "files": [],
                "reason": f"{home} is mounted from {source or 'something'}, not the data disk ({device})."}
    files = sorted(e for e in (entries or []) if e != "lost+found")
    if files:
        return {"action": "stop", "files": files,
                "reason": f"{home} is on the root disk, and the data disk already has files. "
                          "Two copies of the state are never merged: look at both, and empty the "
                          "data disk if it holds nothing needed."}
    return {"action": "move", "files": [],
            "reason": f"{home} is on the root disk, and the data disk is "
                      f"{'new' if entries is None else 'empty'}: the state moves there."}


def ui_host_proxmox_errors(settings, vms):
    """The VM ID must be free, or already the UI machine's; its name must
    not be another VM's. vms: proxmox_vm_info's proxmox_vms."""
    errors = []
    vm_id, name = int(settings["vm_id"]), settings["name"]
    for vm in vms:
        if int(vm["vmid"]) == vm_id and vm.get("name") != name:
            errors.append(f"VM {vm_id} exists and is named '{vm.get('name')}', not '{name}'. "
                          "Pick a free vm_id in ui-host/settings.yaml.")
        elif int(vm["vmid"]) != vm_id and vm.get("name") == name:
            errors.append(f"A VM named '{name}' already exists as VM {vm['vmid']}, not {vm_id}.")
        elif int(vm["vmid"]) == vm_id and "nixlab" in re.split(r"[;, ]", str(vm.get("tags") or "")):
            errors.append(f"VM {vm_id} carries the project's tags, so destroy-network or pruning could "
                          "delete it. The UI machine must be untagged.")
    return errors


def ui_host_places(settings, description, new_clone, template_ip, timeout=240):
    """Where to look for the UI machine over SSH, in order: [{ip, timeout}].

    A new clone boots at its own address (cloud-init, set by
    roles/proxmox_vm). An existing one is at its own, or, if it was made
    from the template before cloud-init addresses and its first setup
    stopped before moving it, still at the template's; an address recorded
    in its notes by an earlier setup comes first.
    """
    if new_clone:
        return [{"ip": str(settings["ip"]), "timeout": timeout}]
    recorded = re.search(r"^nixlab-address: (\S+) on \S+$", description or "", re.M)
    order = [recorded.group(1)] if recorded else []
    order += [str(settings["ip"]), str(template_ip)]
    seen, places = set(), []
    for ip in order:
        if ip not in seen:
            seen.add(ip)
            places.append({"ip": ip, "timeout": 60 if not places else 10})
    return places


def ui_host_vm(settings, network_files, bridge_default):
    """What nixos_base's identity.yml and switch.yml need, as a deploy's
    host would have it: vm (name, vm_id, dns_name) and final (where it ends
    up on the home LAN)."""
    net = next(f["config"]["network"] for f in network_files if f["file"] == settings["network"])
    prefix = ipaddress.IPv4Network(str(net["cidr"]), strict=False).prefixlen
    return {
        "vm": {"name": settings["name"], "vm_id": int(settings["vm_id"]),
               "dns_name": f"{settings['name']}.home.arpa",
               # None: the site's default (docs/plans/completed/NIXOS-TEMPLATES.md, 3.13).
               "template": settings.get("template") or None},
        "final": {"ip": str(settings["ip"]), "bridge": net.get("bridge") or bridge_default,
                  "via_router": "", "network": settings["network"], "prefix_length": prefix,
                  "gateway": str(net["gateway"]), "nameserver": str(net.get("nameserver") or net["gateway"]),
                  "ssh_args": "-o StrictHostKeyChecking=accept-new"},
        "allow": [str(ipaddress.IPv4Network(str(net["cidr"]), strict=False))],
    }


# The variables in proxmox/.env that name key files, which the UI machine
# keeps in its own keys/ folder.
KEY_VARIABLES = ("NIXOS_INSTALLER_KEY", "NIXOS_INSTALLER_PUBLIC_KEY",
                 "NIXOS_DEPLOYMENT_PUBLIC_KEY", "NIXOS_DEPLOYMENT_PRIVATE_KEY")
ENV_LINE = re.compile(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def ui_host_env(text, keys_dir, home="~", base=""):
    """proxmox/.env for the UI machine, from a workstation's: each key file
    variable points into keys_dir instead (a relative path in it is from
    base, the folder holding proxmox/; a path already in keys_dir, as in a
    backup of a UI machine, is base's keys/). Returns {text, files}, files
    being [{variable, src, dest, private}] to copy. Other lines are kept as
    they are. Values are never put in an error message."""
    lines, files, seen = [], [], set()
    for line in (text or "").splitlines():
        match = ENV_LINE.match(line)
        if match and match.group(2) in KEY_VARIABLES:
            prefix, name, value = match.groups()
            src = _unquote(value)
            for home_form in ("~/", "$HOME/", "${HOME}/"):
                if src.startswith(home_form):
                    src = home.rstrip("/") + "/" + src[len(home_form):]
                    break
            else:
                if base and not src.startswith("/"):
                    src = f"{base.rstrip('/')}/{src}"
                elif base and src.startswith(keys_dir.rstrip("/") + "/"):
                    # A UI machine's own .env, from a backup (ui/server/backup.py):
                    # its key files are in the backup's keys/.
                    src = f"{base.rstrip('/')}/keys/{src.rsplit('/', 1)[-1]}"
            filename = src.rsplit("/", 1)[-1]
            dest = f"{keys_dir.rstrip('/')}/{filename}"
            if dest in {f["dest"] for f in files} and src not in {f["src"] for f in files}:
                raise ValueError(f"proxmox/.env: two key files are named {filename}; rename one.")
            files.append({"variable": name, "src": src, "dest": dest, "private": not filename.endswith(".pub")})
            seen.add(name)
            line = f"{prefix}{name}={dest}"
        lines.append(line)
    missing = [v for v in KEY_VARIABLES if v not in seen]
    if missing:
        raise ValueError(f"proxmox/.env doesn't set {', '.join(missing)}.")
    unique = {f["src"]: f for f in files}
    return {"text": "\n".join(lines) + "\n", "files": list(unique.values())}


def ui_host_is_url(value):
    return bool(re.match(r"^([a-z+]+://|[^/\s]+@[^/\s]+:)", str(value or "")))


def ui_host_tls(pki, endpoint):
    """How the UI machine gets its certificate (roadmap S9.2), from
    pki_ui_host's result (a list, [] when home's OpenBao keeps no
    intermediate for it) and openbao_endpoint's for that OpenBao. {} when
    there's none, or when OpenBao has no TLS: the token and the key would
    cross the network in the clear. Otherwise: url, ca_file (the root to
    trust, relative to this repository), issue (the path to ask),
    token_file (relative to the code's checkout on the UI machine, where
    the bootstrap set puts secrets/) and names (the DNS name first)."""
    if not pki or not endpoint or not endpoint.get("ca_file") or not endpoint["url"].startswith("https://"):
        return {}
    entry = pki[0]
    return {
        "url": endpoint["url"],
        "ca_file": endpoint["ca_file"],
        "issue": f"{entry['mount']}/issue/{entry['role']}",
        "token_file": entry["token"]["file"],
        "names": entry["domains"] + [c.split("/")[0] for c in entry["ip_cidrs"]],
    }


class FilterModule:
    def filters(self):
        return {"ui_host_errors": ui_host_errors, "ui_host_proxmox_errors": ui_host_proxmox_errors,
                "ui_host_data_disk": ui_host_data_disk, "ui_host_state_action": ui_host_state_action,
                "ui_host_places": ui_host_places, "ui_host_vm": ui_host_vm, "ui_host_env": ui_host_env,
                "ui_host_is_url": ui_host_is_url, "ui_host_tls": ui_host_tls}
