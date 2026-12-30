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

Stages 3 to 5 work on the UI machine over SSH, as admin with the
deployment key, through its nixlab-ui command (release, user, playbook).
The stages done are recorded in that file too. --no-gitea leaves gitea
out: the network repository stays on the UI machine only (HOME-CORE.md
3.2), for a remote added later.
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
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
sys.path.insert(0, str(ROOT / "scripts"))
import nixlab_settings  # noqa: E402
import nixos_templates  # noqa: E402
import site_settings_init  # noqa: E402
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
    ("proxmox_host", "Proxmox API host"),
    ("proxmox_node", "Proxmox node"),
    ("template_ip", "A free home address for template builds"),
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

def code_settings():
    """The settings this checkout's network folder gives, if it has site
    files, for the questions' defaults: {proxmox_api_host, proxmox_node,
    template_ip, template_vm_id, template_vm_name}, each missing when there
    is none (a fresh checkout has no site/)."""
    loaded = nixlab_settings.load(str(ROOT), nixlab_settings.site_dir(str(ROOT)))
    out = {k: loaded["names"][k] for k in ("proxmox_api_host", "proxmox_node") if k in loaded["names"]}
    build = ((loaded.get("values") or {}).get("template_build") or {}).get("address")
    if build:
        out["template_ip"] = build
    try:
        template = nixos_templates.nixlab_template(loaded)
        out.update(template_vm_id=template["vm_id"], template_vm_name=template["vm_name"])
    except nixos_templates.TemplateError:
        pass
    return out


def defaults(cidr="192.168.1.0/24", gateway=None, home=pathlib.Path.home()):
    """Every setting's default, the addresses worked out from cidr."""
    net = ipaddress.IPv4Network(cidr, strict=False)
    gateway = gateway or str(net.network_address + 1)
    key = next((str(p) for p in (home / ".ssh" / "id_ed25519.pub", home / ".ssh" / "id_rsa.pub") if p.is_file()), "")
    code = code_settings()
    build = code.get("template_ip")
    if not build or ipaddress.IPv4Address(build) not in net:
        build = str(net.network_address + 10)
    out = {"cidr": str(net), "gateway": gateway, "nameserver": gateway, "bridge": "vmbr0", "storage": "local-lvm",
           "proxmox_host": code.get("proxmox_api_host", ""), "proxmox_node": code.get("proxmox_node", ""),
           "template_ip": build, "ui_name": "nixlab", "admin_key": key, "account": "admin", "gitea": True}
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
    for key, what in (("proxmox_host", "the Proxmox API's host name or address"), ("proxmox_node", "a Proxmox node's name")):
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9.:-]*$", str(s.get(key) or "")):
            errors.append(f"{key}: '{s.get(key) or ''}' must be {what}.")
    addresses = {}
    for key in ("gateway", "nameserver", "template_ip", "ui_ip", "openbao_ip", "gitea_ip"):
        try:
            address = ipaddress.IPv4Address(str(s[key]))
        except ValueError:
            errors.append(f"{key}: '{s[key]}' isn't an address.")
            continue
        if key != "nameserver" and address not in net:
            errors.append(f"{key}: {address} isn't in {net}.")
        if key.endswith("_ip") or key == "template_ip":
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
                            if k not in ("admin_key", "account", "ui_name", "bridge", "storage",
                                         "proxmox_host", "proxmox_node")})
            continue
        answer = read(f"{question} [{out[key]}]: ").strip()
        if answer:
            out[key] = answer
    return out


# ---- What it writes ----

def render_home(example_text, s):
    """home.yaml from networks/examples/home-core.yaml, its comments kept,
    with the settings' subnet, addresses, VM IDs and storage, and without
    gitea when the settings leave it out (--no-gitea)."""
    yaml = YAML()
    yaml.preserve_quotes = True
    data = yaml.load(example_text)
    if not s.get("gitea", True):
        for i, host in enumerate(list(data["hosts"])):
            if host["name"] == "gitea":
                del data["hosts"][i]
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
            for disk in host.get("data_disks") or []:
                disk["storage"] = str(s["storage"])
    out = io.StringIO()
    yaml.dump(data, out)
    return out.getvalue()


def site_texts(s):
    """site/proxmox.yaml and site/templates.yaml for the network repository
    (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1), as scripts/site-settings-init
    writes them: the Proxmox and the template build address from the
    settings, the default template pinned to flake.lock's nixpkgs."""
    import yaml
    code = code_settings()
    net = ipaddress.IPv4Network(str(s["cidr"]), strict=False)
    old = {"proxmox_api_host": s["proxmox_host"], "proxmox_node": s["proxmox_node"],
           "network_bridge": s["bridge"], "template_disk_storage": s["storage"],
           "template_cloudinit_storage": s["storage"], "template_ip": s["template_ip"],
           "network_prefix_length": net.prefixlen, "network_gateway": s["gateway"],
           "network_nameserver": s["nameserver"],
           "template_vm_id": code.get("template_vm_id", 9000), "template_vm_name": code.get("template_vm_name")}
    defaults_data = yaml.safe_load((ROOT / "proxmox" / "defaults.yaml").read_text())
    lock = json.loads((ROOT / "flake.lock").read_text())
    return {"proxmox.yaml": site_settings_init.render(site_settings_init.PROXMOX_HEADER,
                                                      site_settings_init.site_proxmox(old, defaults_data)),
            "templates.yaml": site_settings_init.render(site_settings_init.TEMPLATES_HEADER,
                                                        site_settings_init.site_templates(old, lock))}


def site_settings(s):
    """The settings the install's site files give: nixlab_settings' result."""
    return nixlab_settings.load_texts(str(ROOT), site_texts(s))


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
    def __init__(self, root=ROOT, out=print, answers=lan_answers, proxmox=None, run=None):
        self.root = pathlib.Path(root)
        self.out = out
        self.answers = answers
        self.proxmox = proxmox
        self.run = run or self._run
        self.state_dir = self.root / STATE_DIR

    @staticmethod
    def _run(argv, cwd=None, capture=False):
        return subprocess.run(argv, cwd=cwd, text=True, capture_output=capture)

    def load(self):
        try:
            return json.loads((self.state_dir / "settings.json").read_text())
        except (OSError, ValueError):
            return None

    def save(self, s):
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.state_dir / "settings.json").write_text(json.dumps(s, indent=2) + "\n")

    def vms(self, s):
        if self.proxmox is None:
            from ui.server.proxmox import Proxmox
            self.proxmox = Proxmox(self.root, site_settings(s)["names"])
        listing = self.proxmox.vms(refresh=True)
        if not listing["available"]:
            raise Refused([listing["error"]])
        return listing["vms"]

    def stage_check(self, s, own):
        """Stage 1. Raises Refused with every reason found."""
        reasons = [] if own else local_marks(self.root)
        reasons += settings_errors(s)
        vms = self.vms(s)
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
        self.vms_seen = vms
        if check.returncode != 0:
            raise Refused(["bootstrap.sh --check found missing prerequisites (listed above)."])

    # ---- Stages 2 to 6 ----

    def ssh(self, s, command, tty=False, capture=False):
        """A command on the UI machine as admin, with the deployment key."""
        import os
        key = os.environ.get("NIXOS_DEPLOYMENT_PRIVATE_KEY", "")
        argv = ["ssh", "-i", key, "-o", "StrictHostKeyChecking=accept-new"] + (["-t"] if tty else ["-o", "BatchMode=yes"])
        return self.run(argv + [f"admin@{s['ui_ip']}", command], cwd=self.root, capture=capture)

    def stage_template(self, s, vms):
        """Stage 2: ./bootstrap.sh, unless the template exists."""
        template = int(nixos_templates.nixlab_template(site_settings(s))["vm_id"])
        if any(int(v["vmid"]) == template and v.get("template") for v in vms):
            self.out(f"ok: the template, VM {template}, exists.")
            return
        if self.run([str(self.root / "bootstrap.sh")], cwd=self.root).returncode != 0:
            raise Refused(["./bootstrap.sh failed (above). Fix that, then run this again."])

    def stage_ui(self, s):
        """Stage 3: the UI machine, with the network repository from
        home.yaml, an empty bootstrap set (proxmox/.env and no secrets yet),
        and its first release, selected."""
        networks = self.write_files(s)
        bootstrap = self.state_dir / "bootstrap"
        (bootstrap / "proxmox").mkdir(parents=True, exist_ok=True, mode=0o700)
        (bootstrap / "secrets").mkdir(exist_ok=True, mode=0o700)
        env = self.root / "proxmox" / ".env"
        (bootstrap / "proxmox" / ".env").write_text(env.read_text() if env.is_file() else "")
        (bootstrap / "proxmox" / ".env").chmod(0o600)
        playbook = [str(self.root / ".venv" / "bin" / "ansible-playbook"), "playbooks/ui-host.yaml",
                    "-e", f"network_config_dir={networks}", "-e", f"ui_host_networks_from={networks}",
                    "-e", f"ui_host_bootstrap_from={bootstrap}"]
        if self.run(playbook, cwd=self.root).returncode != 0:
            raise Refused(["playbooks/ui-host.yaml failed (above). Fix that, then run this again."])
        listed = self.ssh(s, "nixlab-ui release list", capture=True)
        if "No releases yet" in (listed.stdout or ""):
            made = self.ssh(s, f"nixlab-ui release make --code-name first_light --select --by {s['account']}")
            if made.returncode != 0:
                raise Refused(["Making the first release on the UI machine failed (above)."])

    def stage_account(self, s):
        """Stage 4: the first account, made on the UI machine. It asks for a
        password there and shows the authenticator app's QR code."""
        listed = self.ssh(s, "nixlab-ui user list", capture=True)
        if re.search(rf"(?m)^\s*{re.escape(s['account'])}\b", listed.stdout or ""):
            self.out(f"ok: the account {s['account']} exists.")
            return
        if self.ssh(s, f"nixlab-ui user add {s['account']} --role admin", tty=True).returncode != 0:
            raise Refused([f"Making the account {s['account']} failed (above)."])

    def stage_core(self, s):
        """Stage 5: home.openbao, twice (its own certificate comes from the
        root its first deploy makes), then home.gitea, all deployed on the
        UI machine, where their secrets are made and kept."""
        hosts = ["openbao", "openbao"] + (["gitea"] if s.get("gitea", True) else [])
        for host in hosts:
            self.out(f"-- deploying home.{host} on the UI machine")
            result = self.ssh(s, f"nixlab-ui playbook playbooks/deploy-host.yaml -e network=home -e host={host}")
            if result.returncode != 0:
                raise Refused([f"Deploying home.{host} failed (above). Fix that, then run this again."])
        if s.get("gitea", True):
            self.out("-- gitea as the network repository's remote")
            if self.ssh(s, "nixlab-ui remote gitea").returncode != 0:
                raise Refused(["Making gitea the network repository's remote failed (above)."])

    def stage_handover(self, s):
        """Stage 6: what to do next, and the TLS root to trust, copied here."""
        root_crt = self.state_dir / "home-root.crt"
        got = self.ssh(s, "sudo -u nixlab cat /var/lib/nixlab/nixos/secrets/home/openbao-pki-root.crt", capture=True)
        if got.returncode == 0 and "BEGIN CERTIFICATE" in (got.stdout or ""):
            self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            root_crt.write_text(got.stdout)
        names = [(f"{s['ui_name']}.home.arpa", s["ui_ip"])] + self.core_names(s)
        lines = [
            "The home core is installed.",
            f"  The UI:  https://{s['ui_name']}.home.arpa/  (or https://{s['ui_ip']}/), as {s['account']}",
            "  On the home router, add these DNS records:",
            *[f"    {name} -> {address}" for name, address in names],
            f"  Trust home's TLS root on your devices: {root_crt if root_crt.is_file() else 'secrets/home/openbao-pki-root.crt on the UI machine'}",
            "  Back up: the UI's Secrets page, Download backup..., kept off the UI machine and OpenBao.",
        ]
        if not s.get("gitea", True):
            lines.append("  The network repository has no remote yet (--no-gitea): choose one on the UI's Remote page.")
        else:
            lines += [
                "  Gitea gives clone addresses by its IP until it knows its name: once the record exists, set",
                "    public_host: gitea.home.arpa in its settings, release, deploy home.gitea, then use",
                "    Gitea on home on the UI's Remote page.",
            ]
        for line in lines:
            self.out(line)

    def core_names(self, s):
        """(name, address) for OpenBao and gitea as home.yaml has them: each
        host's <name>.home.arpa and its aliases."""
        import yaml
        hosts = {"openbao": s["openbao_ip"]}
        if s.get("gitea", True):
            hosts["gitea"] = s["gitea_ip"]
        aliases = {}
        path = self.state_dir / "networks" / "home.yaml"
        if path.is_file():
            data = yaml.safe_load(path.read_text()) or {}
            aliases = {h.get("name"): h.get("aliases") or [] for h in data.get("hosts") or []}
        return [(f"{n}.home.arpa", address) for host, address in hosts.items()
                for n in [host, *aliases.get(host, [])]]

    def write_files(self, s):
        """home.yaml and the site files for the network repository, and the
        UI machine's settings."""
        networks = self.state_dir / "networks"
        networks.mkdir(parents=True, exist_ok=True, mode=0o700)
        (networks / "home.yaml").write_text(render_home((self.root / EXAMPLE).read_text(), s))
        (networks / "site").mkdir(exist_ok=True)
        for name, text in site_texts(s).items():
            (networks / "site" / name).write_text(text)
        (self.root / "ui-host" / "settings.yaml").write_text(render_ui_settings(s))
        return networks


def main(argv=None, read=input):
    parser = argparse.ArgumentParser(prog="./install-home-core.sh",
                                     description="A fresh install of the home core (docs/plans/HOME-CORE.md, 6.2).")
    parser.add_argument("--check", action="store_true", help="only stage 1: check, then stop")
    parser.add_argument("--defaults", action="store_true", help="take every default without asking")
    parser.add_argument("--no-gitea", action="store_true",
                        help="leave gitea out: the network repository stays on the UI machine only")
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
    if args.no_gitea:
        s["gitea"] = False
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
    done = list((saved or {}).get("done", [])) if own else []
    install.save({**s, "started": own, "done": done})
    print(f"ok: nothing in the way. Settings saved in {STATE_DIR}/settings.json.")
    if args.check:
        return 0

    stages = [("template", "2. Template", lambda: install.stage_template(s, install.vms_seen)),
              ("ui", "3. UI machine", lambda: install.stage_ui(s)),
              ("account", "4. First account", lambda: install.stage_account(s)),
              ("core", "5. Core", lambda: install.stage_core(s)),
              ("handover", "6. Hand-over", lambda: install.stage_handover(s))]
    for key, title, stage in stages:
        print(f"== {title}", flush=True)
        if key in done and key != "handover":
            print("ok: done on an earlier run.")
            continue
        install.save({**s, "started": True, "done": done})
        try:
            stage()
        except Refused as refused:
            for reason in refused.reasons:
                print(reason, file=sys.stderr)
            return 1
        done.append(key)
        install.save({**s, "started": True, "done": done})
    return 0


if __name__ == "__main__":
    sys.exit(main())
