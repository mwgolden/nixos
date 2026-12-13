"""A fresh install of the home core (docs/plans/HOME-CORE.md, 6.2; roadmap
S13.1), run once from a workstation by ./install-home-core.sh. It doesn't
do the stages' work itself: it runs the tools that do, in order.

    1. Check       Proxmox, its token and the template's prerequisites
                   (bootstrap.sh --check); the planned VM IDs and addresses
                   free; no existing install (else: docs/MIGRATING-TO-HOME-CORE.md)
    2. Template    ./bootstrap.sh
    3. UI machine  playbooks/ui-host.yaml, with the network repository made
                   from networks/examples/home-core.yaml and the settings
    4. Account     nixlab-ui user add, on the UI machine
    5. Core        home.openbao and home.gitea, deployed on the UI machine
    6. Hand-over   the UI's address, DNS records, the root to trust, backups

Settings are asked for once, with defaults, and kept in
ui-state/install-home-core/settings.json, so a rerun after a failure asks
nothing and skips the stages that are done. That file also marks the
install as this script's own: the checks then accept the VMs it made.

This module has stage 1 and the settings so far; the other stages follow
(roadmap S13.1).
"""

import argparse
import io
import ipaddress
import json
import pathlib
import re
import socket
import subprocess
import sys

from ruamel.yaml import YAML

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE_DIR = pathlib.Path("ui-state") / "install-home-core"
EXAMPLE = pathlib.Path("networks") / "examples" / "home-core.yaml"
GUIDE = "docs/MIGRATING-TO-HOME-CORE.md"
OPENBAO_PORT = 8200
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")

# Host numbers in the home subnet and VM IDs, by default. They stay clear of
# the example's own (openbao 120 at .20), which an install made by hand
# from it, as the first one was, may already use.
DEFAULT_PLACES = {"ui": (140, 40), "openbao": (141, 41), "gitea": (142, 42)}

# The settings, in the order they're asked for: (key, question).
QUESTIONS = [
    ("cidr", "Home subnet"),
    ("gateway", "Home router (gateway)"),
    ("nameserver", "DNS server"),
    ("bridge", "Proxmox bridge on the home LAN"),
    ("storage", "Proxmox storage for disks"),
    ("ui_name", "The UI's name (<name>.home.arpa)"),
    ("ui_vm_id", "UI machine's VM ID"),
    ("ui_ip", "UI machine's address"),
    ("openbao_vm_id", "OpenBao's VM ID"),
    ("openbao_ip", "OpenBao's address"),
    ("gitea_vm_id", "Gitea's VM ID"),
    ("gitea_ip", "Gitea's address"),
    ("admin_key", "Your SSH public key, for admin logins on the UI machine"),
    ("account", "The first UI account's name"),
]


class Refused(Exception):
    """The install can't go ahead: the reasons, each a sentence."""

    def __init__(self, reasons):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


# ---- Settings ----

def defaults(cidr="192.168.1.0/24", gateway=None, home=pathlib.Path.home()):
    """Every setting's default, the addresses worked out from cidr."""
    net = ipaddress.IPv4Network(cidr, strict=False)
    gateway = gateway or str(net.network_address + 1)
    key = next((str(p) for p in (home / ".ssh" / "id_ed25519.pub", home / ".ssh" / "id_rsa.pub") if p.is_file()), "")
    out = {"cidr": str(net), "gateway": gateway, "nameserver": gateway, "bridge": "vmbr0", "storage": "local-lvm",
           "ui_name": "nixlab", "admin_key": key, "account": "admin"}
    for part, (vm_id, host) in DEFAULT_PLACES.items():
        out[f"{part}_vm_id"] = vm_id
        out[f"{part}_ip"] = str(net.network_address + host)
    return out


def settings_errors(s):
    """What's wrong with a set of settings, as sentences."""
    errors = []
    try:
        net = ipaddress.IPv4Network(str(s["cidr"]), strict=False)
    except ValueError:
        return [f"cidr: '{s['cidr']}' isn't a subnet such as 192.168.1.0/24."]
    addresses = {}
    for key in ("gateway", "nameserver", "ui_ip", "openbao_ip", "gitea_ip"):
        try:
            address = ipaddress.IPv4Address(str(s[key]))
        except ValueError:
            errors.append(f"{key}: '{s[key]}' isn't an address.")
            continue
        if key != "nameserver" and address not in net:
            errors.append(f"{key}: {address} isn't in {net}.")
        if key.endswith("_ip"):
            if address == ipaddress.IPv4Address(str(s["gateway"])):
                errors.append(f"{key}: {address} is the gateway.")
            if str(address) in addresses:
                errors.append(f"{key}: {address} is also {addresses[str(address)]}.")
            addresses[str(address)] = key
    ids = {}
    for key in ("ui_vm_id", "openbao_vm_id", "gitea_vm_id"):
        try:
            vm_id = int(s[key])
        except (TypeError, ValueError):
            errors.append(f"{key}: '{s[key]}' isn't a number.")
            continue
        if not 100 <= vm_id <= 999999999:
            errors.append(f"{key}: {vm_id} isn't a VM ID (100 or more).")
        if vm_id in ids:
            errors.append(f"{key}: {vm_id} is also {ids[vm_id]}.")
        ids[vm_id] = key
    for key in ("ui_name", "account"):
        if not NAME_RE.match(str(s[key])):
            errors.append(f"{key}: '{s[key]}' must be lowercase letters, digits and '-', starting with a letter.")
    if str(s["ui_name"]) in ("openbao", "gitea", "home"):
        errors.append(f"ui_name: '{s['ui_name']}' is a home host's or the network's name.")
    key_file = pathlib.Path(str(s["admin_key"])).expanduser()
    if not s["admin_key"] or not key_file.is_file() or not key_file.name.endswith(".pub"):
        errors.append(f"admin_key: '{s['admin_key']}' must be a public key file (.pub) that exists.")
    return errors


def ask(current, read=input, write=print):
    """Asks for each setting, showing the current value as the default."""
    out = dict(current)
    for key, question in QUESTIONS:
        if key == "cidr":
            answer = read(f"{question} [{out[key]}]: ").strip()
            if answer and answer != out[key]:
                # The addresses follow the subnet, unless asked for one by one.
                out.update({k: v for k, v in defaults(answer).items()
                            if k not in ("admin_key", "account", "ui_name", "bridge", "storage")})
            continue
        answer = read(f"{question} [{out[key]}]: ").strip()
        if answer:
            out[key] = answer
    return out


# ---- What it writes ----

def render_home(example_text, s):
    """home.yaml from networks/examples/home-core.yaml, its comments kept,
    with the settings' subnet, addresses, VM IDs and storage."""
    yaml = YAML()
    yaml.preserve_quotes = True
    data = yaml.load(example_text)
    net = data["network"]
    net["cidr"], net["gateway"], net["nameserver"] = str(s["cidr"]), str(s["gateway"]), str(s["nameserver"])
    net["bridge"] = str(s["bridge"])
    net["reserved"] = [str(s["ui_ip"])]
    for host in data["hosts"]:
        part = host["name"]
        if part in ("openbao", "gitea"):
            host["vm_id"], host["ip"] = int(s[f"{part}_vm_id"]), str(s[f"{part}_ip"])
            if "data_disk" in host:
                host["data_disk"]["storage"] = str(s["storage"])
    out = io.StringIO()
    yaml.dump(data, out)
    return out.getvalue()


def render_ui_settings(s):
    """ui-host/settings.yaml for the UI machine (docs/plans/HOME-CORE.md, 2.1)."""
    return (
        "# The UI machine (docs/plans/HOME-CORE.md, section 2), written by\n"
        "# ./install-home-core.sh. See playbooks/ui-host.yaml.\n"
        f"vm_id: {int(s['ui_vm_id'])}\n"
        f"name: {s['ui_name']}\n"
        f"ip: {s['ui_ip']}\n"
        "network: home\n"
        "cores: 2\n"
        "memory_mb: 4096\n"
        f"storage: {s['storage']}\n"
        "\n"
        "admin_key_files:\n"
        f"  - {s['admin_key']}\n"
        "\n"
        'networks_from: ""\n'
        'bootstrap_from: ""\n'
    )


# ---- Stage 1: what would stop it ----

def local_marks(root):
    """Signs on this machine of an install made already: network files,
    an OpenBao's init file."""
    root = pathlib.Path(root)
    reasons = []
    files = sorted(p.name for p in (root / "networks").glob("*.yaml"))
    if files:
        reasons.append(f"networks/ already has network files ({', '.join(files)}).")
    inits = sorted(str(p.relative_to(root)) for p in (root / "secrets").glob("*/*-init.json"))
    if inits:
        reasons.append(f"secrets/ has an OpenBao's init file ({', '.join(inits)}).")
    return reasons


def proxmox_marks(vms, s, own=False):
    """Problems in Proxmox's VM list ({vmid, name, tags}). own: this
    script's own install is being resumed, so the VMs it planned may exist,
    as long as they are those (same ID and name); anything else of the
    project's still stops it."""
    reasons = []
    planned = {int(s["ui_vm_id"]): s["ui_name"], int(s["openbao_vm_id"]): "openbao", int(s["gitea_vm_id"]): "gitea"}
    for vm in vms:
        vmid, name = int(vm["vmid"]), vm.get("name") or ""
        tags = set(filter(None, re.split(r"[;,\s]+", vm.get("tags") or "")))
        mine = own and planned.get(vmid) == name
        if mine:
            continue
        if vmid in planned:
            reasons.append(f"VM {vmid} ({name}) exists, but the install would use that ID for {planned[vmid]}.")
        elif "nixlab" in tags or any(t.startswith("net-") for t in tags):
            reasons.append(f"VM {vmid} ({name}) belongs to an install already (tags {', '.join(sorted(tags))}).")
        elif name in ("openbao", s["ui_name"]):
            reasons.append(f"VM {vmid} is named {name}, as the install's would be.")
    return reasons


def address_marks(s, answers, own_ids=()):
    """Addresses the install would use that something answers at. answers:
    a function (address, port or None) -> bool: ping or ARP when port is
    None, a TCP connection otherwise. own_ids: the parts already made by
    this install, whose addresses may answer."""
    reasons = []
    for part in ("ui", "openbao", "gitea"):
        if part in own_ids:
            continue
        address = str(s[f"{part}_ip"])
        if answers(address, None):
            reasons.append(f"{address}, planned for {part}, answers on the LAN.")
    if "openbao" not in own_ids and answers(str(s["openbao_ip"]), OPENBAO_PORT):
        reasons.append(f"Something answers at {s['openbao_ip']}:{OPENBAO_PORT}, where OpenBao would be.")
    return reasons


def lan_answers(address, port=None, timeout=1.0):
    """Whether anything answers at address: ping, or an ARP entry from
    trying (the LAN has devices the project doesn't know), or a TCP port."""
    if port is not None:
        try:
            with socket.create_connection((address, port), timeout=timeout):
                return True
        except OSError:
            return False
    if subprocess.run(["ping", "-c", "1", "-W", "1", address], capture_output=True).returncode == 0:
        return True
    neigh = subprocess.run(["ip", "neigh", "show", address], capture_output=True, text=True)
    return bool(re.search(r"lladdr\s", neigh.stdout or ""))


# ---- Running it ----

class Install:
    def __init__(self, root=ROOT, out=print, answers=lan_answers, proxmox=None, run=subprocess.run):
        self.root = pathlib.Path(root)
        self.out = out
        self.answers = answers
        self.proxmox = proxmox
        self.run = run
        self.state_dir = self.root / STATE_DIR

    def load(self):
        try:
            return json.loads((self.state_dir / "settings.json").read_text())
        except (OSError, ValueError):
            return None

    def save(self, s):
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.state_dir / "settings.json").write_text(json.dumps(s, indent=2) + "\n")

    def vms(self):
        if self.proxmox is None:
            import yaml
            from ui.server.proxmox import Proxmox
            settings = yaml.safe_load((self.root / "proxmox" / "vars.yaml").read_text()) or {}
            self.proxmox = Proxmox(self.root, settings)
        listing = self.proxmox.vms(refresh=True)
        if not listing["available"]:
            raise Refused([listing["error"]])
        return listing["vms"]

    def stage_check(self, s, own):
        """Stage 1. Raises Refused with every reason found."""
        reasons = [] if own else local_marks(self.root)
        reasons += settings_errors(s)
        vms = self.vms()
        reasons += proxmox_marks(vms, s, own=own)
        made = set()
        if own:
            ids = {int(v["vmid"]) for v in vms}
            made = {part for part in ("ui", "openbao", "gitea") if int(s[f"{part}_vm_id"]) in ids}
        reasons += address_marks(s, self.answers, own_ids=made)
        if reasons:
            if not own and local_marks(self.root):
                reasons.append(f"To move an existing install to a UI machine, follow {GUIDE} instead.")
            raise Refused(reasons)
        check = self.run([str(self.root / "bootstrap.sh"), "--check"], cwd=self.root)
        if check.returncode != 0:
            raise Refused(["bootstrap.sh --check found missing prerequisites (listed above)."])

    def write_files(self, s):
        """home.yaml for the network repository, and the UI machine's settings."""
        networks = self.state_dir / "networks"
        networks.mkdir(parents=True, exist_ok=True, mode=0o700)
        (networks / "home.yaml").write_text(render_home((self.root / EXAMPLE).read_text(), s))
        (self.root / "ui-host" / "settings.yaml").write_text(render_ui_settings(s))
        return networks


def main(argv=None, read=input):
    parser = argparse.ArgumentParser(prog="./install-home-core.sh",
                                     description="A fresh install of the home core (docs/plans/HOME-CORE.md, 6.2).")
    parser.add_argument("--check", action="store_true", help="only stage 1: check, then stop")
    parser.add_argument("--defaults", action="store_true", help="take every default without asking")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="a setting, such as ui_ip=192.168.1.40 (repeatable)")
    args = parser.parse_args(argv)

    install = Install()
    saved = install.load()
    # Its own install, being resumed, once stage 2 has started; settings
    # saved by --check alone don't count.
    own = bool(saved and saved.get("started"))
    s = {k: v for k, v in (saved or defaults()).items() if k != "started"}
    for item in args.set:
        key, _, value = item.partition("=")
        if key not in s:
            parser.error(f"--set: unknown setting {key}; settings: {', '.join(k for k, _ in QUESTIONS)}")
        s[key] = value
    if not own and not args.defaults and saved is None:
        s = ask(s, read=read)
    errors = settings_errors(s)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2

    print("== 1. Check", flush=True)
    try:
        install.stage_check(s, own)
    except Refused as refused:
        print("The install can't go ahead:", file=sys.stderr)
        for reason in refused.reasons:
            print(f"  - {reason}", file=sys.stderr)
        return 1
    install.save({**s, "started": own})
    print(f"ok: nothing in the way. Settings saved in {STATE_DIR}/settings.json.")
    if args.check:
        return 0
    networks = install.write_files(s)
    print(f"Wrote home.yaml in {networks} and the UI machine's settings in ui-host/settings.yaml.")
    print("Stages 2 to 6 aren't written yet (roadmap S13.1).", file=sys.stderr)
    return 3


if __name__ == "__main__":
    sys.exit(main())
