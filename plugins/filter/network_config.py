"""Checks the network files in networks/ before anything is deployed.

Used from roles/network_config:

    {{ network_files | network_config_errors(templates, template_ip) }}

network_files is a list of {"file": <name without .yaml>, "config": <parsed
YAML>}. The result is a list of error messages, empty when every file is
valid. All files are checked together, because VM IDs, addresses, bridges
and subnets must be unique across networks. Host names only need to be
unique within their network: a host is identified as <network>.<host>.
"""

import ipaddress
import json
import pathlib
import re

NETWORK_TYPES = ("home", "isolated", "transit")
# The one host of a transit network (docs/plans/completed/TRANSIT-GATEWAY.md).
TRANSIT_GATEWAY = "transit_gateway"
HOST_TYPES = ("webserver", "postgres", "gitea", "garage", "router", "proxy", "ldap", "nats", "openbao", "monitoring", "workstation", "gitea_runner", "transit_gateway",
              "k3s_server", "k3s_agent", "jupyter", "spark_master", "spark_worker", "spark_driver", "rabbitmq", "kafka")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
# Hosts on a home network are named under this, directly: <name>.home.arpa
# (and <alias>.home.arpa), so the home router's DNS needs only one record
# per name. Isolated networks keep <name>.<network>.home.arpa.
HOME_SUFFIX = "home.arpa"
PORT_FORWARD_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
# Used when a network sets no domain. home.arpa is reserved for local
# networks (RFC 8375), so these names never clash with real ones.
DEFAULT_DOMAIN_SUFFIX = "home.arpa"


def host_id(network, name):
    """A host's identity across all networks, such as lab.router. Network
    and host names can't contain '.', so it is never ambiguous."""
    return f"{network}.{name}"

NETWORK_KEYS = {"name", "type", "bridge", "cidr", "gateway", "nameserver",
                "upstream", "dhcp", "reserved", "domain", "dmz", "security", "template",
                "attachments", "route_tables"}
# A transit network's block: no gateway, DHCP or DMZ of its own, since only
# its gateway VM is on it. upstream is where that VM's management card is.
TRANSIT_NETWORK_KEYS = {"name", "type", "bridge", "cidr", "upstream", "domain", "security", "template",
                        "attachments", "route_tables"}
TRANSIT_ATTACHMENT_KEYS = {"network", "vlan", "link", "route_table", "propagate"}
TRANSIT_TABLE_KEYS = {"name", "propagations", "routes"}
TRANSIT_ROUTE_KEYS = {"cidr", "attachment", "blackhole"}
DMZ_KEYS = {"bridge", "cidr", "gateway", "dhcp", "reserved"}
# Proxmox CPU types a VM may have (cpu: on a host, cpu_type in the settings:
# site/proxmox.yaml or proxmox/defaults.yaml). The node com has SSE4.2 and AES but no AVX2, so
# x86-64-v3 and v4 would stop a VM from starting. kvm64, Proxmox's default,
# lacks SSE4.2, which much current software needs. See
# docs/plans/completed/CPU-TYPE.md.
CPU_TYPES = ("x86-64-v2-AES", "x86-64-v2", "host")
CPU_TYPES_NEED_AVX2 = ("x86-64-v3", "x86-64-v4")


def cpu_type_error(value):
    """Why value can't be a VM's CPU type, or None if it can."""
    if value in CPU_TYPES:
        return None
    allowed = ", ".join(CPU_TYPES)
    if value in CPU_TYPES_NEED_AVX2:
        return (f"{value} needs AVX2, which the Proxmox node doesn't have, so the VM "
                f"wouldn't start. Use one of {allowed}.")
    return f"'{value}' isn't an allowed CPU type. Use one of {allowed}."


def network_config_cpu_type_errors(value, where="cpu_type in site/proxmox.yaml"):
    """The project default CPU type checked like a host's cpu:, as a list
    of messages."""
    problem = cpu_type_error(value)
    return [f"{where}: {problem}"] if problem else []


# Optional cores and memory per host. Not set leaves the VM as it is (a new
# clone keeps the template's). The upper limits catch typos; the node's own
# core count is checked against Proxmox.
CORES_RANGE = (1, 64)
MEMORY_MB_RANGE = (512, 262144)

HOST_KEYS = {"name", "type", "vm_id", "ip", "wan_ip", "full_clone", "cpu", "cores", "memory_mb", "swap",
             "data_disk", "data_disks", "settings", "expose", "proxy", "zone", "reach", "core", "aliases", "uses",
             "uses_ignore", "template", "skip_release_check"}
ZONES = ("lan", "dmz")
# A template's name, as site/templates.yaml allows (nixos_templates.NAME_RE).
TEMPLATE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
REACH_KEYS = {"host", "port", "proto"}
# uses: entries (docs/plans/completed/HOST-DEPENDENCIES.md). port is optional.
USES_KEYS = {"host", "port", "proto", "why"}
USES_IGNORE_KEYS = {"host", "why"}
# Settings that list who may connect to a host, not whom it connects to.
# host_relations_suggested reads them the other way round.
CLIENT_SETTINGS = {"postgres": "allowed_networks", "openbao": "admin_sources"}
EXPOSE_KEYS = {"name", "proto", "port", "wan_port", "from"}
PROXY_KEYS = {"name", "port", "external"}
# Router ports forwarded to the proxy when a route on its network is external.
EXTERNAL_PROXY_PORTS = (("https", 443), ("http", 80))
VPN_KEYS = {"cidr", "port", "endpoint", "peers"}
VPN_PEER_KEYS = {"name", "ip", "public_key"}
WG_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw480]=$")
DEFAULT_VPN_PORT = 51820
# A network with an openbao host keeps its hosts' secrets in a KV mount
# named after the network (see network_secrets_store and
# docs/plans/completed/OPENBAO-SECRETS.md). These mount paths are OpenBao's own, so a
# network can't have one of them as its name. The port and kv_mounts
# defaults mirror roles/openbao/defaults/main.yml.
OPENBAO_RESERVED_MOUNTS = ("sys", "auth", "identity", "cubbyhole")
DEFAULT_OPENBAO_PORT = 8200
DEFAULT_OPENBAO_KV_MOUNTS = ("secret",)

# A network's security: block says which authorities it uses; an openbao
# host's settings say what it provides. See network_security and
# docs/plans/completed/NETWORK-SECURITY.md, section 2.
SECURITY_KEYS = {"strategy", "administrative_identity", "secrets", "pki"}
SECURITY_STRATEGIES = ("current", "centralized", "centralized-local", "independent")
ADMIN_IDENTITY_KEYS = {"provider", "instance", "ssh_host_ca", "principals"}
ADMIN_IDENTITY_PROVIDERS = ("keys", "openbao")
SECRETS_KEYS = {"provider", "instance"}
SECRETS_PROVIDERS = ("files", "openbao")
PKI_KEYS = {"provider", "instance"}
PKI_PROVIDERS = ("proxy-internal", "openbao")
# Local users a network's principals can be set for: admin, on every VM,
# and operator, the user of a workstation host.
PRINCIPAL_USERS = ("admin", "operator")
PRINCIPAL_RE = re.compile(r"^[a-z][a-z0-9-]{0,127}$")
INSTANCE_RE = re.compile(r"^([a-z][a-z0-9-]{0,62})\.([a-z][a-z0-9-]{0,62})$")
# What an openbao host can provide, under its settings:.
OPENBAO_TLS = ("none", "self-signed", "pki")
OPENBAO_AUTHORITY_BOOLS = ("ssh_user_ca", "ssh_host_ca")
# An openbao host's settings.pki: a root CA and one intermediate per
# network that uses it (docs/plans/completed/INTERNAL-CA.md). true means all of
# these defaults; they mirror roles/openbao/defaults/main.yml.
PKI_SETTINGS_DEFAULTS = {
    # The root's DNS name constraint; every network using the root must
    # have its domain under one of these. Only read when the root is made.
    "permitted_domains": ["home.arpa"],
    "root_ttl": "87600h",
    "intermediate_ttl": "43800h",
    "cert_ttl": "8760h",
}
OPENBAO_ADMIN_KEYS = {"name", "roles", "mfa"}
ADMIN_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
# The web UI's machine is nixlab.home.arpa (docs/plans/HOME-CORE.md, 2.2):
# no network may be named nixlab, whose domain that would be, or use it.
RESERVED_NETWORK_NAMES = {"nixlab"}
# Folders beside the network files (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1;
# docs/plans/completed/APP-SETTINGS.md). Only top-level *.yaml files are
# network files, so neither is ever read as one; a network of the same
# name would only be confusing.
FOLDER_NAMES = {"site": "site/ beside the network files holds the site's settings and templates",
                "app-settings": "app-settings/ beside the network files holds the hosts' application settings"}
RESERVED_DOMAINS = {"nixlab.home.arpa"}
TTL_RE = re.compile(r"^[1-9][0-9]*[smh]$")


# Each host type's settings:, as JSON Schema: networks/schema/<type>.json.
# The web UI's forms read the same files. A setting the schema doesn't
# know, or of the wrong type, is a warning, not an error: every network
# file is checked together, so an error would stop every deploy.
SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[2] / "networks" / "schema"
# Settings the checks below already validate, as errors; the schema only
# says they exist.
# A package in postgresql_<version>.pkgs (docs/plans/completed/PG-EXTENSIONS.md).
PG_PACKAGE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")
# A SQL extension name (uuid-ossp has a hyphen), a database and a schema.
PG_EXTENSION_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
PG_DATABASE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
PG_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
SETTINGS_CHECKED_ELSEWHERE = {
    "openbao": {"tls", "ssh_user_ca", "ssh_host_ca", "pki", "kv_mounts"},
    "postgres": {"allowed_networks", "extensions", "create_extensions"},
    "router": {"vpn"},
    # workstation.py's own checks, as warnings (check_workstation_tools).
    "workstation": {"tools"},
}
_SCHEMAS = {}


# Host types whose data lives on a second disk, which they must have.
DATA_DISK_TYPES = ("postgres", "gitea", "garage", "nats", "openbao", "monitoring", "k3s_server", "k3s_agent",
                   "jupyter", "spark_worker", "rabbitmq", "kafka")

# Where each type that keeps its data on a disk has its first disk
# (docs/plans/completed/DATA-DISK.md, 3.1): the default mount, and the path the
# service uses, which a different mount is bind-mounted onto. The types of
# DATA_DISK_TYPES, and gitea_runner, whose disk is optional.
DATA_DISK_MOUNTS = {
    "postgres": "/var/lib/postgresql", "gitea": "/var/lib/gitea", "garage": "/var/lib/garage",
    "nats": "/var/lib/nats", "openbao": "/var/lib/openbao", "monitoring": "/var/lib/monitoring",
    "k3s_server": "/var/lib/rancher", "k3s_agent": "/var/lib/rancher", "jupyter": "/var/lib/private",
    "spark_worker": "/var/lib/spark", "rabbitmq": "/var/lib/rabbitmq", "kafka": "/var/lib/kafka",
    "gitea_runner": "/var/lib/docker",
}
assert set(DATA_DISK_TYPES) <= set(DATA_DISK_MOUNTS)
# The first disk's mount on any other type.
GENERIC_DATA_DISK_MOUNT = "/data"
# scsi1 to scsi8; serials <type>-data, <type>-data2 … <type>-data8, inside
# Proxmox's 20-byte serial limit.
DATA_DISKS_MAX = 8
DATA_DISK_KEYS = {"size_gb", "storage", "mount", "remove"}
_MOUNT_RE = re.compile(r"^(/[A-Za-z0-9._-]+)+$")
# A data disk is never mounted in or under these.
_MOUNT_SYSTEM_TREES = ("/nix", "/boot", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/proc", "/sys",
                       "/dev", "/run", "/tmp")
# Nor exactly on these, whose files a fresh disk would hide (and /home/<user>).
_MOUNT_HIDING = ("/var", "/var/lib", "/root", "/home")


# Swap (docs/plans/completed/SWAP.md): a file on the root disk, or zram.
SWAP_KEYS = {"size_mb", "kind", "swappiness"}
SWAP_KINDS = ("file", "zram")
SWAP_SIZE_MB_RANGE = (256, 65536)
SWAPPINESS_RANGE = (0, 200)
# The file's path. On the root disk, never under a data disk's mount.
SWAP_FILE = "/swapfile"
# Kubelet won't start with swap on (failSwapOn), so these refuse it.
SWAP_REFUSED_TYPES = {"k3s_server": "kubelet won't start with swap on (its failSwapOn is true)",
                      "k3s_agent": "kubelet won't start with swap on (its failSwapOn is true)",
                      TRANSIT_GATEWAY: "it is a transit network's only host, with nothing to swap"}


def resolve_swap(host):
    """vm.swap: {kind, size_mb, swappiness (None when not set), path ("" for
    zram)}, or {} when the host has no swap:. Of a host that passed the checks."""
    swap = host.get("swap")
    if not isinstance(swap, dict):
        return {}
    kind = swap.get("kind", "file")
    return {"kind": kind, "size_mb": int(swap["size_mb"]),
            "swappiness": int(swap["swappiness"]) if swap.get("swappiness") is not None else None,
            "path": SWAP_FILE if kind == "file" else ""}


def _path_within(path, top):
    """path is top or under it."""
    return path == top or path.startswith(top + "/")


def data_disk_mount_problem(path, users=("admin",)):
    """Why path can't be a data disk's mount, or "" (3.7). users are the
    host's login users, whose /home/<user> a disk would hide."""
    if not isinstance(path, str):
        return "must be a path, like /data."
    if path == "/":
        return "can't be /."
    if not _MOUNT_RE.match(path) or any(part in (".", "..") for part in path.split("/")):
        return (f"'{path}' must be an absolute path made of letters, digits, '.', '_' and '-', like /data/projects: "
                "no trailing /, no // and no . or .. parts.")
    for tree in _MOUNT_SYSTEM_TREES:
        if _path_within(path, tree):
            return f"{path} is in {tree}, which belongs to the system."
    if path in _MOUNT_HIDING + tuple(f"/home/{user}" for user in users):
        return f"a disk mounted at {path} would hide the files already there; give it a folder of its own, like /data."
    return ""


def host_data_disk_entries(host):
    """A host entry's data disks as a list: data_disks:, or data_disk: as a
    list of one, or []."""
    if "data_disks" in host:
        return list(host.get("data_disks") or [])
    return [host["data_disk"]] if host.get("data_disk") else []


def data_disk_device(disk):
    """Where the VM sees a data disk: by its serial."""
    return f"/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_{disk['serial']}"


def data_disk_mounts(disks, owner=""):
    """The mounts data-disk.nix sets for vm.data_disks, in order, and that
    the deploy checks after its switch (docs/plans/completed/DATA-DISK.md, 3.4, 3.5):
    each {slot, mount, device, fs_type, options, source, owner,
    description}. source is what findmnt shows as the mount's source.
    Disks marked remove are left out.

    Each disk is mounted at its mount with nofail. A service's disk mounted
    elsewhere is also bind-mounted onto the service's path (3.4), with
    x-systemd.requires-mounts-for so the bind fails when the disk is
    missing, instead of covering an empty folder on the root disk. The disk
    root is bound, so findmnt shows the disk as the bind's source too.

    owner (a workstation's user) is given the mount point of every disk no
    service uses (3.5); "" leaves it to root."""
    mounts = []
    for disk in disks or []:
        if disk.get("remove"):
            continue
        device = data_disk_device(disk)
        what = f"{disk['slot']} ({disk['serial']})"
        service = disk["service_path"]
        mounts.append({"slot": disk["slot"], "mount": disk["mount"], "device": device, "fs_type": "ext4",
                       "options": ["nofail"], "source": device, "owner": "" if service else owner,
                       "description": f"{what} at {disk['mount']}"})
        if service and disk["mount"] != service:
            mounts.append({"slot": disk["slot"], "mount": service, "device": disk["mount"], "fs_type": "none",
                           "options": ["bind", "nofail", f"x-systemd.requires-mounts-for={disk['mount']}"],
                           "source": device, "owner": "",
                           "description": f"{what} bound from {disk['mount']} onto {service}"})
    return mounts


def resolve_data_disks(host):
    """vm.data_disks (3.2): each disk with its slot, serial, size, storage,
    mount, service_path (the type's path, on the first disk of a type in
    DATA_DISK_MOUNTS, else "") and remove. Of a host that passed the checks."""
    kind = host["type"]
    service = DATA_DISK_MOUNTS.get(kind, "")
    result = []
    for i, disk in enumerate(host_data_disk_entries(host)):
        n = i + 1
        mount = disk.get("mount") or ((service or GENERIC_DATA_DISK_MOUNT) if i == 0 else "")
        result.append({"slot": f"scsi{n}", "serial": f"{kind}-data" if n == 1 else f"{kind}-data{n}",
                       "size_gb": int(disk["size_gb"]), "storage": disk["storage"], "mount": mount,
                       "service_path": service if i == 0 else "", "remove": disk.get("remove") is True})
    return result


def settings_schema(kind):
    """The schema of a host type's settings:, or None if there's none."""
    if kind not in _SCHEMAS:
        path = SCHEMA_DIR / f"{kind}.json"
        try:
            _SCHEMAS[kind] = json.loads(path.read_text()) if path.is_file() else None
        except (OSError, ValueError):
            _SCHEMAS[kind] = None
    return _SCHEMAS[kind]


NETWORK_SCHEMA_DIR = SCHEMA_DIR / "network"


def network_block_schema(block):
    """The schema of a block of a network file's network: mapping, such as
    dmz (networks/schema/network/<block>.json), for the web UI's forms; None
    if there's none. Validation doesn't read it: check_dmz is the rule."""
    path = NETWORK_SCHEMA_DIR / f"{block}.json"
    try:
        return json.loads(path.read_text()) if path.is_file() else None
    except (OSError, ValueError):
        return None


_JSON_TYPES = {
    "string": (lambda v: isinstance(v, str), "text"),
    "integer": (lambda v: isinstance(v, int) and not isinstance(v, bool), "a whole number"),
    "number": (lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), "a number"),
    "boolean": (lambda v: isinstance(v, bool), "true or false"),
    "array": (lambda v: isinstance(v, list), "a list"),
    "object": (lambda v: isinstance(v, dict), "a mapping"),
    "null": (lambda v: v is None, "empty"),
}


def schema_problems(schema, value, where, skip=()):
    """What doesn't match schema in value, for the subset of JSON Schema
    networks/schema/ uses: type, enum, minimum, maximum, properties,
    additionalProperties: false and items."""
    problems = []
    kinds = schema.get("type")
    kinds = [kinds] if isinstance(kinds, str) else kinds or []
    if kinds and not any(_JSON_TYPES[k][0](value) for k in kinds):
        wanted = " or ".join(_JSON_TYPES[k][1] for k in kinds)
        return [f"{where} should be {wanted}, not {value!r}."]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where} should be one of {', '.join(map(str, schema['enum']))}, not {value!r}.")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{where} should be at least {schema['minimum']}, not {value}.")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{where} should be at most {schema['maximum']}, not {value}.")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in sorted(set(value) - set(props)):
                known = ", ".join(sorted(props)) or "none"
                problems.append(f"{where}.{key} isn't a known setting, so it's ignored. Known: {known}.")
        for key, sub in props.items():
            if key in value and key not in skip:
                problems += schema_problems(sub, value[key], f"{where}.{key}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            problems += schema_problems(schema["items"], item, f"{where}[{i}]")
    return problems


# Application settings (docs/plans/completed/APP-SETTINGS.md): per-host values for an
# application's own configuration, in app-settings/<network>/<host>.yaml
# beside the network files. A host type that supports them says how in
# roles/<type>/app-settings.yml, and may have catalogues of its
# application's keys, one per NixOS release,
# roles/<type>/app-settings-keys.<release>.json, made by
# scripts/app-settings-keys.
ROLES_DIR = pathlib.Path(__file__).resolve().parents[2] / "roles"
APP_SETTINGS_DIR = "app-settings"
# The last word of a key that holds a secret: SECRET_KEY, INTERNAL_TOKEN,
# PASSWD, admin_password. Only the last word, so MIN_PASSWORD_LENGTH,
# KEYWORDS and KEY_FILE aren't caught.
APP_SETTINGS_SECRET_WORDS = {"PASSWD", "PASSWORD", "PASS", "SECRET", "TOKEN", "KEY", "APIKEY"}
APP_SETTINGS_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]*$")
_APP_SPECS = {}
_APP_CATALOGUES = {}
APP_CATALOGUE_RE = re.compile(r"^app-settings-keys\.([0-9]{2}\.(?:05|11))\.json$")


def app_settings_catalogues(kind):
    """A host type's catalogues of known keys, {release: catalogue}, from
    roles/<kind>/app-settings-keys.<release>.json; {} when it has none."""
    if kind not in _APP_CATALOGUES:
        found = {}
        if isinstance(kind, str) and re.match(r"^[a-z][a-z0-9_]*$", kind) and (ROLES_DIR / kind).is_dir():
            for path in (ROLES_DIR / kind).iterdir():
                match = APP_CATALOGUE_RE.match(path.name)
                if match:
                    found[match.group(1)] = json.loads(path.read_text())
        _APP_CATALOGUES[kind] = found
    return _APP_CATALOGUES[kind]


_PG_CATALOGUES = []
PG_CATALOGUE_RE = re.compile(r"^extensions\.([0-9]{2}\.(?:05|11))\.json$")


def pg_extensions_catalogue(release=None):
    """(catalogue, release it is for, exact) of PostgreSQL extension
    packages, from roles/postgres/extensions.<release>.json
    (docs/plans/completed/PG-EXTENSIONS.md, 3.6): the host's release's, else the
    newest, which exact=False says. (None, None, True) when there's none."""
    if not _PG_CATALOGUES:
        found = {}
        for path in (ROLES_DIR / "postgres").glob("extensions.*.json"):
            match = PG_CATALOGUE_RE.match(path.name)
            if match:
                found[match.group(1)] = json.loads(path.read_text())
        _PG_CATALOGUES.append(found)
    catalogues = _PG_CATALOGUES[0]
    if not catalogues:
        return None, None, True
    if release in catalogues:
        return catalogues[release], release, True
    newest = max(catalogues, key=lambda r: _release_key(r) or -1)
    return catalogues[newest], newest, release is None


def pg_extensions_suggestions():
    """The catalogues, cut down for the web UI's name suggestions
    (docs/plans/completed/PG-EXTENSIONS.md, 3.7): {release: {version: {packages:
    [available names], contrib: [...], sql: {package: [SQL names]}}}}."""
    pg_extensions_catalogue()
    out = {}
    for release, catalogue in sorted(_PG_CATALOGUES[0].items()):
        out[release] = {}
        for version, entry in sorted(catalogue.get("versions", {}).items()):
            packages = {n: p for n, p in entry.get("packages", {}).items() if p.get("available", True)}
            out[release][version] = {"packages": sorted(packages), "contrib": entry.get("contrib", []),
                                     "sql": {n: p["sql"] for n, p in sorted(packages.items()) if p.get("sql")}}
    return out


# The x-suggest form hints the web UI fills from the catalogues.
FORM_SUGGESTIONS = ("postgres-packages", "postgres-sql")


def app_settings_catalogue(kind, release=None):
    """(catalogue, release it is for, exact): the catalogue for a host on
    release, else the newest one, which exact=False says
    (docs/plans/completed/NIXOS-TEMPLATES.md, 3.9). (None, None, True) when the type
    has none."""
    catalogues = app_settings_catalogues(kind)
    if not catalogues:
        return None, None, True
    if release in catalogues:
        return catalogues[release], release, True
    newest = max(catalogues, key=lambda r: _release_key(r) or -1)
    return catalogues[newest], newest, release is None


def app_settings_spec(kind):
    """How a host type takes application settings, from
    roles/<kind>/app-settings.yml, with its newest catalogue of known keys
    under "catalogue" (and its release under "catalogue_release") when it
    has one; None when the type takes none. A host is checked against its
    own release's catalogue (app_settings_catalogue)."""
    if kind not in _APP_SPECS:
        spec = None
        if isinstance(kind, str) and re.match(r"^[a-z][a-z0-9_]*$", kind):
            path = ROLES_DIR / kind / "app-settings.yml"
            if path.is_file():
                import yaml
                spec = yaml.safe_load(path.read_text()) or {}
                spec["reserved"] = [dict(r, path=list(r["path"])) for r in spec.get("reserved") or []]
                spec["not_secret"] = [list(p) for p in spec.get("not_secret") or []]
                spec["catalogue"], spec["catalogue_release"], _ = app_settings_catalogue(kind)
        _APP_SPECS[kind] = spec
    return _APP_SPECS[kind]


def app_settings_parse(texts):
    """texts: {path under app-settings/: YAML text}, such as
    {"home/gitea.yaml": "..."}. Returns {"files": {network: {host:
    values}}, "errors": [...]}: a file that doesn't parse, or isn't at
    <network>/<host>.yaml, is an error and left out."""
    import yaml
    files, errors = {}, []
    for rel, text in sorted(texts.items()):
        where = f"{APP_SETTINGS_DIR}/{rel}"
        parts = rel.split("/")
        if len(parts) != 2 or not parts[1].endswith(".yaml"):
            errors.append(f"{where}: application settings files go at {APP_SETTINGS_DIR}/<network>/<host>.yaml.")
            continue
        network, host = parts[0], parts[1][:-5]
        if not NAME_RE.match(network) or not NAME_RE.match(host):
            errors.append(f"{where}: {APP_SETTINGS_DIR}/<network>/<host>.yaml must use a network's and a host's names.")
            continue
        try:
            values = yaml.safe_load(text)
        except yaml.YAMLError as err:
            errors.append(f"{where} is not valid YAML: {err}")
            continue
        if values is None:
            values = {}
        if not isinstance(values, dict):
            errors.append(f"{where} must be a mapping of the application's settings, not {type(values).__name__}.")
            continue
        files.setdefault(network, {})[host] = values
    return {"files": files, "errors": errors}


def app_settings_load(directory):
    """Reads <directory>/app-settings/, the folder beside the network files,
    with app_settings_parse. A missing folder is no settings."""
    base = pathlib.Path(directory) / APP_SETTINGS_DIR
    texts = {}
    if base.is_dir():
        for path in sorted(base.rglob("*")):
            if path.is_file() and not path.name.startswith("."):
                texts[path.relative_to(base).as_posix()] = path.read_text()
    return app_settings_parse(texts)


def network_config_with_app_settings(network_configs, app_settings):
    """network_configs ({name: parsed file}) with each file's application
    settings under "app_settings" ({host: values}), for
    network_config_inventory. Only valid files reach here."""
    files = (app_settings or {}).get("files", {})
    return {name: dict(config, app_settings=files.get(name, {})) for name, config in network_configs.items()}


def _app_path(path, depth):
    """How a key's path is shown: [section] KEY for ini-like settings."""
    if depth == 2 and len(path) == 2:
        return f"[{path[0]}] {path[1]}"
    return ".".join(str(p) for p in path)


def _app_leaves(values, depth, path=()):
    """(path, value) of every value, and (path, problem) of every shape
    error, for a mapping that must be depth levels deep ("any": nested
    mappings and lists of values allowed)."""
    leaves, problems = [], []
    for key, value in values.items():
        here = path + (key,)
        if not isinstance(key, str) or not APP_SETTINGS_NAME_RE.match(key):
            problems.append((here, f"{key!r} isn't a name the application's file can hold: use letters, digits, "
                                   "'_', '.', ':' and '-'."))
            continue
        level = len(here)
        if isinstance(value, dict) and (depth == "any" or level < depth):
            if not value:
                problems.append((here, "is empty; delete it instead."))
            sub_leaves, sub_problems = _app_leaves(value, depth, here)
            leaves += sub_leaves
            problems += sub_problems
        elif depth != "any" and level < depth:
            problems.append((here, f"needs {depth - level} more level(s) of names here, "
                                   f"such as section: {{KEY: value}}, not a value."))
        elif isinstance(value, dict):
            problems.append((here, "is one level too deep: a value goes here, not a mapping."))
        elif isinstance(value, list) and depth == "any":
            for i, item in enumerate(value):
                leaves.append((here + (i,), item))
        else:
            leaves.append((here, value))
    return leaves, problems


def _app_flat(values, depth, path=()):
    """{path: value} of every value, for comparing two files' values."""
    out = {}
    for key, value in (values or {}).items():
        here = path + (key,)
        if isinstance(value, dict) and (depth == "any" or len(here) < depth):
            out.update(_app_flat(value, depth, here))
        else:
            out[here] = value
    return out


def app_settings_diff(old, new, depth=2):
    """What a deploy changes in a host's application settings, old being
    what the VM has (/etc/nixos/app-settings.json) and new what it gets:
    {"changed": bool, "lines": ["+ [s] K = v", "~ [s] K: a -> b", "- [s] K
    (was v)"], "changes": [{"op", "path", "old", "new"}]}, in path order."""
    before, after = _app_flat(old, depth), _app_flat(new, depth)
    changes, lines = [], []

    def show(value):
        return json.dumps(value) if isinstance(value, (bool, list, dict)) or value is None else str(value)

    for path in sorted(set(before) | set(after), key=lambda p: [str(x) for x in p]):
        shown = _app_path(path, depth)
        if path not in before:
            changes.append({"op": "+", "path": list(path), "old": None, "new": after[path]})
            lines.append(f"+ {shown} = {show(after[path])}")
        elif path not in after:
            changes.append({"op": "-", "path": list(path), "old": before[path], "new": None})
            lines.append(f"- {shown} (was {show(before[path])})")
        elif before[path] != after[path] or _app_type_of(before[path]) != _app_type_of(after[path]):
            changes.append({"op": "~", "path": list(path), "old": before[path], "new": after[path]})
            lines.append(f"~ {shown}: {show(before[path])} -> {show(after[path])}")
    return {"changed": bool(changes), "lines": lines, "changes": changes}


def _app_value_problem(value):
    if isinstance(value, bool) or isinstance(value, int):
        return None
    if isinstance(value, float):
        return None if value == value and value not in (float("inf"), float("-inf")) else "isn't a usable number."
    if isinstance(value, str):
        return "can't contain a line break." if "\n" in value or "\r" in value else None
    if value is None:
        return "is empty. To unset it, delete it: the default applies again."
    if isinstance(value, list):
        return "is a list, which this application's settings can't take. Write it as one string, such as a,b."
    return f"is a {type(value).__name__}, not text, a number or true/false. Quote it to make it text."


def _app_type_of(value):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "int"
    return "string"


def _app_reserved_matches(reserved, path):
    """Whether a reserved entry covers a setting's path: the same keys at
    the start, or, with match:, a regular expression the dotted path
    matches (for flat keys such as Spark's spark.*.port; path is then only
    the label the web UI shows)."""
    if reserved.get("match"):
        return re.search(reserved["match"], ".".join(str(p) for p in path)) is not None
    return list(path[:len(reserved["path"])]) == reserved["path"]


def app_settings_problems(spec, values, where, kind, catalogue=None):
    """(errors, warnings) in one host's application settings, against its
    type's spec, and catalogue (default: the spec's, the newest)."""
    errors, warnings = [], []
    depth = spec.get("depth", 2)
    leaves, shape = _app_leaves(values, depth)
    for path, problem in shape:
        errors.append(f"{where}: {_app_path(path, depth)} {problem}")
    refuse = spec.get("refuse_values") or {}
    refuse_re = re.compile(refuse["pattern"]) if refuse.get("pattern") else None
    reported = set()
    for path, value in leaves:
        shown = _app_path(path, depth)
        reserved = next((r for r in spec["reserved"] if _app_reserved_matches(r, path)), None)
        if reserved is not None and reserved.get("match"):
            # A pattern (spark.*.port): each key it matches is its own.
            use = reserved.get("use")
            errors.append(f"{where}: {shown} is set by the {kind} role" +
                          (f"; use {use} in the host's entry in its network file instead." if use
                           else ", and can't be changed here."))
            continue
        if reserved is not None:
            key = tuple(reserved["path"])
            if key in reported and len(reserved["path"]) < len(path):
                continue
            reported.add(key)
            # A whole reserved section: [database] in ini-like settings.
            whole = reserved["path"]
            what = shown if len(whole) >= len(path) else \
                (f"[{whole[0]}]" if depth == 2 and len(whole) == 1 else _app_path(whole, depth))
            use = reserved.get("use")
            errors.append(f"{where}: {what} is set by the {kind} role" +
                          (f"; use {use} in the host's entry in its network file instead." if use
                           else ", and can't be changed here."))
            continue
        last = str(path[-1] if not isinstance(path[-1], int) else path[-2])
        word = re.split(r"[_.:-]", last)[-1].upper()
        if word in APP_SETTINGS_SECRET_WORDS and list(path) not in spec["not_secret"]:
            errors.append(f"{where}: {shown} looks like a secret. Application settings are in git and every UI "
                          f"user can read them; secrets go in roles/{kind}/secrets.yaml and the host's secret store.")
            continue
        problem = _app_value_problem(value)
        if problem:
            errors.append(f"{where}: {shown} {problem}")
            continue
        if refuse_re and isinstance(value, str) and refuse_re.search(value):
            errors.append(f"{where}: {shown} can't contain {refuse_re.search(value).group(0)}: {refuse.get('why', '')}".rstrip(": "))
    catalogue = catalogue or spec.get("catalogue")
    if catalogue and depth == 2 and not errors:
        warnings += _app_catalogue_warnings(catalogue, leaves, where, kind)
    elif catalogue and depth == 1 and not errors:
        warnings += _app_flat_catalogue_warnings(catalogue, leaves, where, kind)
    return errors, warnings


def _app_flat_catalogue_warnings(catalogue, leaves, where, kind):
    """Warnings for one-level settings (postgresql.conf) against their
    catalogue: unknown names, and true/false where it isn't one or the
    other. Numbers aren't checked: postgres's take units, such as 64MB."""
    import difflib
    keys = catalogue.get("keys", {})
    app = catalogue.get("application", kind)
    # Keys with a $name segment (RabbitMQ's listeners.tcp.$name) stand for
    # any one segment there.
    patterns = [(re.compile("^" + r"\.".join("[^.]+" if part.startswith("$") else re.escape(part)
                                             for part in k.split(".")) + "$"), k) for k in keys if "$" in k]
    out = []
    for path, value in leaves:
        key = path[0]
        if key not in keys:
            pattern = next((k for r, k in patterns if r.match(key)), None)
            if pattern is not None:
                key = pattern
        if key not in keys:
            near = difflib.get_close_matches(key, list(keys), n=1, cutoff=0.7)
            out.append(f"{where}: {key} isn't a setting {app} {catalogue.get('version', '')} knows, so it may "
                       f"stop it starting.{f' Did you mean {near[0]}?' if near else ''}".replace("  ", " "))
            continue
        wanted = keys[key]
        if wanted == "bool" and not (isinstance(value, bool) or str(value).lower() in
                                     ("on", "off", "true", "false", "yes", "no", "1", "0")):
            out.append(f"{where}: {key} is on or off in {app}, not {value!r}.")
        elif wanted == "num" and isinstance(value, bool):
            out.append(f"{where}: {key} is a number in {app}, not {value!r}.")
    return out


def _app_catalogue_warnings(catalogue, leaves, where, kind):
    import difflib
    keys = catalogue.get("keys", {})
    app = catalogue.get("application", kind)
    out = []
    for path, value in leaves:
        section, key = path[0], path[1]
        shown = _app_path(path, 2)
        if section not in keys:
            elsewhere = sorted(s for s, ks in keys.items() if key in ks)
            near = difflib.get_close_matches(section, list(keys), n=1, cutoff=0.6)
            hint = (f" {key} is in [{elsewhere[0]}]." if len(elsewhere) == 1 else
                    f" Did you mean [{near[0]}]?" if near else "")
            out.append(f"{where}: [{section}] isn't a section {app} {catalogue.get('version', '')} knows, "
                       f"so {shown} may have no effect.{hint}".replace("  ", " "))
            continue
        known = keys[section]
        if key not in known:
            near = difflib.get_close_matches(key, list(known), n=1, cutoff=0.6)
            elsewhere = sorted(s for s, ks in keys.items() if key in ks)
            hint = (f" Did you mean {_app_path((section, near[0]), 2)}?" if near else
                    f" It's in [{elsewhere[0]}]." if len(elsewhere) == 1 else "")
            out.append(f"{where}: {shown} isn't a setting {app} {catalogue.get('version', '')} knows, "
                       f"so it may have no effect.{hint}".replace("  ", " "))
            continue
        wanted, got = known[key], _app_type_of(value)
        if wanted == "bool" and got != "bool":
            out.append(f"{where}: {shown} is true or false in {app}, not {value!r}.")
        elif wanted == "int" and (got == "bool" or (got == "string" and not re.match(r"^-?\d+$", value.strip()))):
            out.append(f"{where}: {shown} is a whole number in {app}, not {value!r}.")
    return out


def pki_settings(settings):
    """An openbao host's settings.pki with the defaults filled in, or {}
    when it isn't a PKI authority. Tolerates invalid values, which the
    checker reports."""
    pki = (settings or {}).get("pki", False)
    if pki is True:
        return dict(PKI_SETTINGS_DEFAULTS)
    if isinstance(pki, dict):
        return {**PKI_SETTINGS_DEFAULTS, **pki}
    return {}


def domain_under(domain, parent):
    """Whether a DNS name is parent or one of its subdomains."""
    return domain == parent or domain.endswith("." + parent)


def network_domain(net):
    """A network's DNS domain: its domain setting, or <name>.home.arpa."""
    return net.get("domain") or f"{net['name']}.{DEFAULT_DOMAIN_SUFFIX}"


def _expose_from(sources, upstream_hosts=()):
    """An expose: entry's from: as subnets: host IDs (<upstream>.<host>)
    resolved to <ip>/32, addresses to /32, sorted by address, without
    duplicates. [] means anyone (docs/plans/completed/EXPOSE-FROM.md)."""
    by_name = {h.get("name"): h for h in upstream_hosts or []}
    nets = set()
    for source in sources or []:
        text = str(source)
        if "/" not in text and _addr(text) is None:
            host = by_name.get(text.partition(".")[2])
            if host is None:
                continue
            text = str(host.get("ip"))
        net = _net(text if "/" in text else f"{text}/32")
        if net is not None:
            nets.add(net)
    return [str(n) for n in sorted(nets, key=lambda n: (n.network_address, n.prefixlen))]


def _expose_entries(host, upstream_hosts=()):
    """A host's expose: entries with the defaults filled in. upstream_hosts:
    the upstream network's hosts, to resolve from: host IDs."""
    entries = []
    for e in host.get("expose") or []:
        port = _int(e.get("port"))
        entries.append({
            # The forward's name, as the router reports it.
            "name": f"{host['name']}-{e['name']}" if e.get("name") else host["name"],
            "proto": e.get("proto", "tcp"),
            "port": port,
            "wan_port": _int(e.get("wan_port", port)),
            # Who may use it, as subnets; [] for anyone.
            "from": _expose_from(e.get("from"), upstream_hosts),
            # from: as written, for labels.
            "from_names": [str(x) for x in e.get("from") or []],
        })
    return entries


def _addr(value):
    try:
        return ipaddress.IPv4Address(str(value))
    except ValueError:
        return None


def _net(value):
    try:
        return ipaddress.IPv4Network(str(value), strict=True)
    except ValueError:
        return None


def _int(value):
    if isinstance(value, bool):
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


def _known_ports(host, hosts):
    """TCP ports a host is known to listen on, from its network file: SSH,
    its type's *_port settings (or their defaults; public_* ports are what
    links show, not what it listens on), its proxy: and expose: entries,
    443 and 80 for a gitea on a home network that serves HTTPS itself, and
    443 and 80 for a proxy, and 80 for a webserver.
    Only for warnings: a role may listen where nothing records it."""
    ports = {22}
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    props = (settings_schema(host.get("type")) or {}).get("properties", {})
    for key, spec in props.items():
        if (key == "port" or key.endswith("_port")) and not key.startswith("public_"):
            value = _int(settings.get(key, spec.get("default")))
            if value is not None:
                ports.add(value)
        # A list of ports, as k3s's node_ports.
        if key.endswith("_ports") and isinstance(settings.get(key), list):
            ports |= {p for p in map(_int, settings[key]) if p is not None}
        # One level down, as k3s's ingress.http_node_port.
        if isinstance(spec.get("properties"), dict):
            given = settings.get(key) if isinstance(settings.get(key), dict) else {}
            for sub, sub_spec in spec["properties"].items():
                if sub == "port" or sub.endswith("_port"):
                    value = _int(given.get(sub, sub_spec.get("default")))
                    if value is not None:
                        ports.add(value)
    for key in ("proxy", "expose"):
        for entry in host.get(key) or []:
            if isinstance(entry, dict) and _int(entry.get("port")) is not None:
                ports.add(_int(entry.get("port")))
    if host.get("type") == "gitea" and settings.get("https") is not False:
        ports |= {443, 80}
    # A proxy serves its routes on 443, and redirects 80 to it.
    if host.get("type") == "proxy":
        ports |= {443, 80}
    # A webserver's nginx is on 80, with no setting for it.
    if host.get("type") == "webserver":
        ports.add(80)
    # A Spark host's ranges, a worker's from its master's settings.
    if host.get("type") in SPARK_DEFAULTS:
        master = next((h for h in hosts if isinstance(h, dict) and h.get("name") == settings.get("cluster")), None)
        for _, first, last in spark_port_ranges(host, master):
            if first is not None and last is not None:
                ports |= set(range(first, last + 1))
    return ports


class _Checker:
    def __init__(self, templates, template_ip, scratch_vm_ids=None):
        # templates: site/templates.yaml's data ({default, templates}), as
        # nixlab_settings loads it, so template: names can be checked; or,
        # where only IDs matter, one template's VM ID or a list of them.
        # No host may have a template's ID or VM name, or a scratch ID:
        # scratch_vm_ids, {setting name: VM ID} (docs/plans/completed/NIXOS-TEMPLATES.md,
        # 3.7 and 3.11).
        self.errors = []
        self.scratch_vm_ids = {v: k for k, v in sorted((scratch_vm_ids or {}).items(), reverse=True)
                               if _int(v) is not None}
        if isinstance(templates, dict) and isinstance(templates.get("templates"), dict):
            self.declared_templates = {name: entry for name, entry in templates["templates"].items()
                                       if isinstance(entry, dict)}
            self.default_template = templates.get("default")
            ids = [entry.get("vm_id") for entry in self.declared_templates.values()]
        else:
            # Names aren't known: template: is checked for its form only.
            self.declared_templates = None
            self.default_template = None
            ids = templates if isinstance(templates, (list, tuple, set)) else [templates]
        self.template_vm_ids = {i for i in map(_int, ids) if i is not None}
        self.template_vm_names = {(entry.get("vm_name") or name): name
                                  for name, entry in (self.declared_templates or {}).items()}
        self.template_ip = _addr(template_ip)
        # Per network: host name -> "where it was first seen".
        self.names = {}
        # Values that must be unique across every network:
        # value -> "where it was first seen".
        self.vm_ids = {}
        self.addresses = {}
        self.bridges = {}
        self.domains = {}
        # Per network: forward name -> host, (proto, wan_port) -> host.
        self.forward_names = {}
        self.forward_ports = {}
        # Per network: route name -> host that asked for it.
        self.routes = {}
        # Per network: names of external routes.
        self.external_routes = {}
        self.cidrs = []  # (network, where)
        # Not errors: things that work but are likely mistakes.
        self.warnings = []
        # Parsed networks by name, for upstream and WAN checks.
        self.networks = {}

    def error(self, where, message):
        self.errors.append(f"{where}: {message}")

    def warn(self, where, message):
        self.warnings.append(f"{where}: {message}")

    def check_data_disks(self, where, host, kind):
        """data_disk: or data_disks: (docs/plans/completed/DATA-DISK.md, 3.7)."""
        if "data_disk" in host and "data_disks" in host:
            self.error(where, "has both data_disk and data_disks; use data_disk for one disk, "
                              "or data_disks for a list.")
            return
        if "data_disks" in host:
            disks = host["data_disks"]
            if not isinstance(disks, list) or not 1 <= len(disks) <= DATA_DISKS_MAX:
                self.error(where, f"data_disks must be a list of 1 to {DATA_DISKS_MAX} disks, "
                                  "each {size_gb, storage, mount}.")
                return
            labels = [f"data_disks[{i}]" for i in range(len(disks))]
        elif host.get("data_disk") is not None:
            disks, labels = [host["data_disk"]], ["data_disk"]
        else:
            disks, labels = [], []
        if not disks:
            if kind in DATA_DISK_TYPES:
                self.error(where, f"a {kind} host needs a data_disk with size_gb and storage.")
            return

        service = DATA_DISK_MOUNTS.get(kind, "")
        users = ["admin"]
        if kind == "workstation":
            settings = host.get("settings")
            user = settings.get("user", "dev") if isinstance(settings, dict) else "dev"
            if isinstance(user, str):
                users.append(user)
        mounted = []  # (what, path) of the disks that stay, and the service's bind
        for i, (disk, label) in enumerate(zip(disks, labels)):
            if not isinstance(disk, dict):
                self.error(where, f"{label} must be a mapping of size_gb, storage and mount.")
                continue
            unknown = sorted(set(disk) - DATA_DISK_KEYS, key=str)
            if unknown:
                self.error(where, f"{label} has keys it doesn't use: {', '.join(map(str, unknown))}. "
                                  f"It takes {', '.join(sorted(DATA_DISK_KEYS))}.")
            size = _int(disk.get("size_gb"))
            if size is None or size < 1:
                self.error(where, f"{label}.size_gb must be a whole number of GB, at least 1.")
            if not isinstance(disk.get("storage"), str):
                self.error(where, f"{label}.storage must name a Proxmox storage, like local-lvm.")
            if "remove" in disk and disk["remove"] is not True:
                self.error(where, f"{label}.remove must be true, or left out.")
            removing = disk.get("remove") is True
            if removing and i == 0 and service:
                self.error(where, f"{label} is where a {kind} host keeps its data ({service}): it can grow but "
                                  "can't be removed. Only destroying the host deletes it.")
            mount = disk.get("mount")
            if mount is None:
                if i > 0 and not removing:
                    self.error(where, f"{label} needs a mount: only the first disk has a default.")
                elif i == 0 and not service and not removing:
                    self.warn(where, f"{label} is mounted at {GENERIC_DATA_DISK_MOUNT}; nothing on a {kind} "
                                     "uses it unless you put it there.")
                mount = (service or GENERIC_DATA_DISK_MOUNT) if i == 0 else None
            else:
                problem = data_disk_mount_problem(mount, users)
                if problem:
                    self.error(where, f"{label}.mount {problem}")
                    mount = None
                elif i == 0 and service and mount != service and (_path_within(mount, service)
                                                                   or _path_within(service, mount)):
                    self.error(where, f"{label}.mount {mount} and {service}, where a {kind} keeps its data, "
                                      "are inside one another, so the disk would be bind-mounted into itself.")
                    mount = None
            if mount and not removing:
                mounted.append((f"{label} ({mount})", mount))
                if i == 0 and service and mount != service:
                    mounted.append((f"the {kind}'s data folder ({service})", service))
        for a in range(len(mounted)):
            for b in range(a + 1, len(mounted)):
                (what_a, path_a), (what_b, path_b) = mounted[a], mounted[b]
                if path_a == path_b:
                    self.error(where, f"{what_a} and {what_b} are mounted at the same path.")
                elif _path_within(path_a, path_b) or _path_within(path_b, path_a):
                    self.error(where, f"{what_a} and {what_b} are inside one another; data disks "
                                      "can't be mounted inside each other.")

    def check_swap(self, where, host, kind):
        """swap: (docs/plans/completed/SWAP.md, 3.1)."""
        swap = host["swap"]
        if kind in SWAP_REFUSED_TYPES:
            self.error(where, f"a {kind} host can't have swap: {SWAP_REFUSED_TYPES[kind]}. Remove swap:.")
            return
        if not isinstance(swap, dict):
            self.error(where, "swap must be a mapping, such as swap: {size_mb: 2048}.")
            return
        unknown = sorted(set(swap) - SWAP_KEYS, key=str)
        if unknown:
            self.error(where, f"swap has keys it doesn't use: {', '.join(map(str, unknown))}. "
                              f"It takes {', '.join(sorted(SWAP_KEYS))}.")
        kind_of = swap.get("kind", "file")
        if kind_of not in SWAP_KINDS:
            self.error(where, f"swap.kind must be {' or '.join(SWAP_KINDS)}, not {kind_of!r}.")
        for key, (low, high), required in (("size_mb", SWAP_SIZE_MB_RANGE, True),
                                           ("swappiness", SWAPPINESS_RANGE, False)):
            if key not in swap:
                if required:
                    self.error(where, f"swap needs size_mb, from {low} to {high}.")
                continue
            value = swap[key]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                self.error(where, f"swap.{key} must be a whole number from {low} to {high}, "
                                  f"without quotes; not {value!r}.")
        size, memory = swap.get("size_mb"), host.get("memory_mb")
        if (kind_of == "zram" and isinstance(size, int) and not isinstance(size, bool)
                and isinstance(memory, int) and not isinstance(memory, bool) and size > memory):
            self.warn(where, f"swap.size_mb ({size}) is more than memory_mb ({memory}): zram keeps its "
                             "compressed pages in the VM's own memory, so it can't usefully be larger.")

    def check_template_name(self, where, key, value):
        """template: on a network or a host names a declared template."""
        if not isinstance(value, str) or not TEMPLATE_NAME_RE.match(value):
            self.error(where, f"{key} must be a template's name (lower case letters, digits and '-'), not '{value}'.")
        elif self.declared_templates is not None and value not in self.declared_templates:
            self.error(where, f"{key} '{value}' isn't a template in site/templates.yaml. "
                              f"Declared: {', '.join(sorted(self.declared_templates)) or 'none'}.")

    def host_release(self, network, host):
        """The NixOS release of the template a host resolves to (its own
        template:, its network's, the default), or None when it isn't known."""
        if not self.declared_templates:
            return None
        name = host.get("template") or (self.networks.get(network) or {}).get("template") or self.default_template
        entry = self.declared_templates.get(name) if isinstance(name, str) else None
        release = (entry or {}).get("release")
        return str(release) if release is not None else None

    def check_unused_templates(self, parsed):
        """Warns about a declared template that no host resolves to."""
        if not self.declared_templates:
            return
        used = set()
        for net, config in parsed:
            for host in self.hosts_by_network.get(net["name"], []):
                name = host.get("template") or (config.get("network") or {}).get("template") or self.default_template
                if isinstance(name, str):
                    used.add(name)
        for name in sorted(set(self.declared_templates) - used):
            self.warn("site/templates.yaml", f"template {name} has no hosts. Nothing asks for it; "
                                             "it can be retired once no VM runs it (docs/plans/completed/NIXOS-TEMPLATES.md, 6).")

    def unique(self, seen, value, where, what):
        if value in seen:
            self.error(where, f"{what} {value} is already used by {seen[value]}.")
        else:
            seen[value] = where

    # Network block

    def check_network(self, file, config):
        where = f"networks/{file}.yaml"
        if not isinstance(config, dict) or not isinstance(config.get("network"), dict):
            self.error(where, "needs a 'network:' block.")
            return None
        net = config["network"]
        if net.get("type") == "transit":
            for key in sorted(set(net) - TRANSIT_NETWORK_KEYS):
                why = ("only its gateway VM is on it" if key in NETWORK_KEYS - {"attachments", "route_tables"}
                       else "")
                self.error(where, f"unknown setting network.{key}"
                                  + (f": a transit network has none, {why}." if why else "."))
        else:
            for key in sorted(set(net) - NETWORK_KEYS):
                self.error(where, f"unknown setting network.{key}.")
            for key in ("attachments", "route_tables"):
                if key in net:
                    self.error(where, f"network.{key} is only for a network of type transit.")
        if "template" in net:
            self.check_template_name(where, "network.template", net["template"])
        if "app_settings" in config:
            self.error(where, f"app_settings: doesn't go in a network file. Each host's application settings "
                              f"go in {APP_SETTINGS_DIR}/{file}/<host>.yaml.")

        name = net.get("name")
        if name != file:
            self.error(where, f"network.name must be '{file}', the file's name, not '{name}'.")
        if not isinstance(name, str) or not NAME_RE.match(name):
            self.error(where, "network.name must be lowercase letters, digits and '-', starting with a letter.")
            return None
        where = f"network {name}"
        if name in RESERVED_NETWORK_NAMES:
            self.error(where, f"'{name}' can't be a network's name: {name}.home.arpa is the web UI's machine.")
        if name in FOLDER_NAMES:
            self.error(where, f"'{name}' can't be a network's name: {FOLDER_NAMES[name]}.")

        kind = net.get("type")
        if kind not in NETWORK_TYPES:
            self.error(where, f"type must be one of {', '.join(NETWORK_TYPES)}, not '{kind}'.")

        bridge = net.get("bridge")
        if not isinstance(bridge, str) or not re.match(r"^vmbr[0-9]+$", bridge):
            self.error(where, f"bridge must be a Proxmox bridge name like vmbr1, not '{bridge}'.")
        else:
            self.unique(self.bridges, bridge, where, "bridge")

        cidr = _net(net.get("cidr"))
        if cidr is None:
            self.error(where, f"cidr must be an IPv4 network like 10.1.0.0/24 (host bits zero), not '{net.get('cidr')}'.")
        else:
            for other, other_where in self.cidrs:
                if cidr.overlaps(other):
                    self.error(where, f"cidr {cidr} overlaps {other} of {other_where}.")
            self.cidrs.append((cidr, where))

        domain = net.get("domain")
        if domain is not None and (not isinstance(domain, str) or not DOMAIN_RE.match(domain)):
            self.error(where, f"domain must be a DNS name like lab.home.arpa (lowercase), not '{domain}'.")
        else:
            self.unique(self.domains, network_domain(net), where, "domain")
            if domain in RESERVED_DOMAINS:
                self.error(where, f"domain {domain} is the web UI's machine's name, so no network can use it.")

        parsed = {"name": name, "type": kind, "bridge": bridge, "cidr": cidr,
                  "domain": network_domain(net),
                  "where": where, "reserved": set(), "dhcp": None,
                  "upstream": net.get("upstream"),
                  # Checked in run(), once every network's hosts are known.
                  "security": net.get("security"),
                  # {"gateway": <transit network>} once check_transit finds
                  # this network attached to one.
                  "transit": None}

        for key in (("gateway", "nameserver") if kind != "transit" else ()):
            addr = _addr(net.get(key))
            if addr is None:
                self.error(where, f"{key} must be an IPv4 address, not '{net.get(key)}'.")
            elif key == "gateway":
                parsed["gateway"] = addr
                if cidr is not None and not self.usable(cidr, addr):
                    self.error(where, f"gateway {addr} is not a usable address in {cidr}.")

        reserved = net.get("reserved", []) if kind != "transit" else []
        if not isinstance(reserved, list):
            self.error(where, "reserved must be a list of addresses.")
            reserved = []
        for item in reserved:
            addr = _addr(item)
            if addr is None:
                self.error(where, f"reserved address '{item}' is not an IPv4 address.")
            else:
                parsed["reserved"].add(addr)

        dhcp = net.get("dhcp")
        if dhcp is not None and kind != "transit":
            parsed["dhcp"] = self.check_dhcp(where, dhcp, cidr)
        elif kind == "isolated":
            self.error(where, "an isolated network needs a dhcp block: its router serves DHCP.")

        if kind == "isolated":
            if not isinstance(parsed["upstream"], str):
                self.error(where, "an isolated network needs upstream: the name of the network its router's WAN side is on.")
        elif kind == "transit":
            if not isinstance(parsed["upstream"], str):
                self.error(where, "a transit network needs upstream: the name of the home network its gateway's "
                                  "management card is on.")
        elif parsed["upstream"] is not None:
            self.error(where, "upstream is only used by isolated and transit networks.")

        parsed["dmz"] = None
        if net.get("dmz") is not None and kind != "transit":
            if kind != "isolated":
                self.error(where, "dmz is only used on isolated networks; it is a second bridge behind their router.")
            else:
                parsed["dmz"] = self.check_dmz(where, name, net["dmz"])

        self.networks[name] = parsed
        return parsed

    def check_dmz(self, where, name, dmz):
        """A network's dmz: block, parsed like a network so check_address
        works on it. None when it is unusable."""
        if not isinstance(dmz, dict):
            self.error(where, "dmz must be a mapping with bridge, cidr and gateway.")
            return None
        for key in sorted(set(dmz) - DMZ_KEYS):
            self.error(where, f"unknown setting dmz.{key}.")
        bridge = dmz.get("bridge")
        if not isinstance(bridge, str) or not re.match(r"^vmbr[0-9]+$", bridge):
            self.error(where, f"dmz.bridge must be a Proxmox bridge name like vmbr2, not '{bridge}'.")
        else:
            self.unique(self.bridges, bridge, f"{where}'s DMZ", "bridge")
        cidr = _net(dmz.get("cidr"))
        if cidr is None:
            self.error(where, f"dmz.cidr must be an IPv4 network like 10.1.1.0/24 (host bits zero), not '{dmz.get('cidr')}'.")
        else:
            for other, other_where in self.cidrs:
                if cidr.overlaps(other):
                    self.error(where, f"dmz.cidr {cidr} overlaps {other} of {other_where}.")
            self.cidrs.append((cidr, f"{where}'s DMZ"))
        gateway = _addr(dmz.get("gateway"))
        if gateway is None:
            self.error(where, f"dmz.gateway must be an IPv4 address, not '{dmz.get('gateway')}'.")
        elif cidr is not None and not self.usable(cidr, gateway):
            self.error(where, f"dmz.gateway {gateway} is not a usable address in {cidr}.")
        parsed = {"name": f"{name} DMZ", "bridge": bridge, "cidr": cidr, "gateway": gateway,
                  "reserved": set(), "dhcp": None}
        reserved = dmz.get("reserved", [])
        if not isinstance(reserved, list):
            self.error(where, "dmz.reserved must be a list of addresses.")
            reserved = []
        for item in reserved:
            addr = _addr(item)
            if addr is None:
                self.error(where, f"dmz.reserved address '{item}' is not an IPv4 address.")
            else:
                parsed["reserved"].add(addr)
        if dmz.get("dhcp") is not None:
            parsed["dhcp"] = self.check_dhcp(f"{where}'s DMZ", dmz["dhcp"], cidr)
        if gateway is not None:
            self.unique(self.addresses, gateway, f"{where}'s DMZ gateway", "address")
        return parsed

    def check_dhcp(self, where, dhcp, cidr):
        if not isinstance(dhcp, dict):
            self.error(where, "dhcp must have start, end and lease_time.")
            return None
        start, end = _addr(dhcp.get("start")), _addr(dhcp.get("end"))
        if start is None or end is None:
            self.error(where, "dhcp.start and dhcp.end must be IPv4 addresses.")
            return None
        if start > end:
            self.error(where, f"dhcp.start {start} comes after dhcp.end {end}.")
        if cidr is not None and not (self.usable(cidr, start) and self.usable(cidr, end)):
            self.error(where, f"the DHCP range {start}-{end} must be inside {cidr}.")
        lease = dhcp.get("lease_time", "12h")
        if not re.match(r"^[0-9]+[smhd]?$|^infinite$", str(lease)):
            self.error(where, f"dhcp.lease_time '{lease}' must be like 12h, 30m or infinite.")
        return (start, end)

    @staticmethod
    def usable(cidr, addr):
        return addr in cidr and addr not in (cidr.network_address, cidr.broadcast_address)

    # Hosts

    def check_hosts(self, net, config):
        hosts = config.get("hosts", [])
        if not isinstance(hosts, list):
            self.error(net["where"], "hosts must be a list.")
            return []
        routers = [h for h in hosts if isinstance(h, dict) and h.get("type") == "router"]
        if net["type"] == "transit":
            kinds = [h.get("type") if isinstance(h, dict) else None for h in hosts]
            if kinds != [TRANSIT_GATEWAY]:
                self.error(net["where"], f"a transit network has exactly one host, of type {TRANSIT_GATEWAY}, and "
                                         f"nothing else. Shared services go on an isolated network attached to it.")
        elif any(isinstance(h, dict) and h.get("type") == TRANSIT_GATEWAY for h in hosts):
            self.error(net["where"], f"a {TRANSIT_GATEWAY} host only goes in a network of type transit.")
        if net["type"] == "isolated" and len(routers) != 1:
            self.error(net["where"], f"an isolated network needs exactly one host of type router, not {len(routers)}.")
        if net["type"] == "home" and routers:
            self.error(net["where"], "a home network can't have a router host; the home router is outside this project.")
        for host in hosts:
            self.check_host(net, host)
        return hosts

    def check_host(self, net, host):
        if not isinstance(host, dict):
            self.error(net["where"], f"host entry {host!r} must be a mapping.")
            return
        name = host.get("name")
        where = f"host {name} (network {net['name']})"
        if not isinstance(name, str) or not NAME_RE.match(name):
            self.error(net["where"], f"host name '{name}' must be lowercase letters, digits and '-', starting with a letter.")
            return
        self.unique(self.names.setdefault(net["name"], {}), name, where, "host name")
        if name in self.template_vm_names:
            self.error(where, f"'{name}' is template {self.template_vm_names[name]}'s VM name in Proxmox; "
                              "a host can't share it.")
        for key in sorted(set(host) - HOST_KEYS):
            self.error(where, f"unknown setting {key}. Type-specific settings go under settings:.")
        if "template" in host:
            self.check_template_name(where, "template", host["template"])

        kind = host.get("type")
        if kind not in HOST_TYPES:
            self.error(where, f"type must be one of {', '.join(HOST_TYPES)}, not '{kind}'.")

        vm_id = _int(host.get("vm_id"))
        if vm_id is None or not 100 <= vm_id <= 999999999:
            self.error(where, f"vm_id must be a number from 100 to 999999999, not '{host.get('vm_id')}'.")
        elif vm_id in self.template_vm_ids:
            self.error(where, f"vm_id {vm_id} is the template's ID: a template's VM can't be a host.")
        elif vm_id in self.scratch_vm_ids:
            self.error(where, f"vm_id {vm_id} is {self.scratch_vm_ids[vm_id]} in the site's settings: "
                              "template builds and checks reuse that VM ID.")
        else:
            self.unique(self.vm_ids, vm_id, where, "vm_id")

        zone = host.get("zone", "lan")
        zone_net = net
        if kind == TRANSIT_GATEWAY:
            # Its ip is its management address on the upstream network.
            zone_net = self.networks.get(net.get("upstream"))
            for key in ("zone", "reach", "uses", "expose", "proxy", "data_disk", "data_disks", "aliases", "core"):
                if key in host:
                    self.error(where, f"{key} isn't used on a {TRANSIT_GATEWAY}.")
            if "zone" in host:
                zone = "lan"
        if zone not in ZONES:
            self.error(where, f"zone must be lan or dmz, not '{zone}'.")
        elif zone == "dmz":
            if kind == "router":
                self.error(where, "a router can't have a zone; it is on every bridge of its network.")
            elif net.get("dmz") is None:
                self.error(where, f"zone dmz needs a dmz: block in network {net['name']}.")
                zone_net = None
            else:
                zone_net = net["dmz"]

        ip = _addr(host.get("ip"))
        if ip is None:
            self.error(where, f"ip must be an IPv4 address, not '{host.get('ip')}'.")
        elif zone_net is not None:
            self.check_address(zone_net, where, "ip", ip, is_router=(kind == "router"))

        if "reach" in host and kind != TRANSIT_GATEWAY:
            self.check_reach(net, where, host, zone)

        if "uses" in host and kind != TRANSIT_GATEWAY:
            self.check_uses(net, where, host, kind)

        if "uses_ignore" in host:
            self.check_uses_ignore(net, where, host)

        if kind == "router":
            wan_ip = _addr(host.get("wan_ip"))
            if wan_ip is None:
                self.error(where, f"a router needs wan_ip, its address on the upstream network, not '{host.get('wan_ip')}'.")
            else:
                upstream = self.networks.get(net["upstream"])
                if upstream is None:
                    # Reported once the upstream is known to be missing.
                    self.pending_wan.append((net, where, wan_ip))
                else:
                    self.check_address(upstream, where, "wan_ip", wan_ip)
            settings = host.get("settings")
            if isinstance(settings, dict) and "port_forwards" in settings:
                self.error(where, "settings.port_forwards has been replaced by expose: on the hosts the ports go to. "
                                  "See networks/README.md.")
            if isinstance(settings, dict) and settings.get("vpn") is not None:
                self.check_vpn(net, where, settings["vpn"], name)
        elif "wan_ip" in host:
            self.error(where, "wan_ip is only used by routers.")

        if "full_clone" in host and not isinstance(host["full_clone"], bool):
            self.error(where, "full_clone must be true or false.")
        if "skip_release_check" in host and not isinstance(host["skip_release_check"], bool):
            self.error(where, "skip_release_check must be true or false.")

        # The home core (docs/plans/HOME-CORE.md, 6.4): hosts destroy-network
        # refuses to delete, and destroy-host asks twice for.
        if "core" in host:
            if not isinstance(host["core"], bool):
                self.error(where, "core must be true or false.")
            elif host["core"] and net.get("type") != "home":
                self.error(where, "core is only for hosts on a home network (OpenBao, the git server).")

        # More names for a home host, each <alias>.home.arpa (HOME_SUFFIX).
        if "aliases" in host:
            aliases = host["aliases"]
            if net.get("type") != "home":
                self.error(where, "aliases are only for hosts on a home network, whose names are <name>.home.arpa.")
            elif not isinstance(aliases, list) or not all(isinstance(a, str) and NAME_RE.match(a) for a in aliases):
                self.error(where, "aliases must be a list of names: lowercase letters, digits and '-', "
                                  "starting with a letter.")
            elif len(set(aliases)) != len(aliases) or name in aliases:
                self.error(where, "aliases must differ from each other and from the host's name.")

        if "cpu" in host:
            problem = cpu_type_error(host["cpu"])
            if problem:
                self.error(where, f"cpu: {problem}")

        for key, (low, high), example in (("cores", CORES_RANGE, "4"),
                                          ("memory_mb", MEMORY_MB_RANGE, "8192")):
            if key in host:
                value = host[key]
                if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                    self.error(where, f"{key} must be a whole number from {low} to {high}, "
                                      f"without quotes, such as {key}: {example}; not {value!r}.")

        if kind != TRANSIT_GATEWAY:
            self.check_data_disks(where, host, kind)

        if "swap" in host:
            self.check_swap(where, host, kind)

        if not isinstance(host.get("settings", {}), dict):
            self.error(where, "settings must be a mapping.")
        else:
            settings = host.get("settings") or {}
            # Moved settings get their own error (check_moved_settings).
            moved = {setting for k, setting, _ in self.MOVED_SETTINGS if k == kind}
            settings = {k: v for k, v in settings.items() if k not in moved}
            schema = settings_schema(kind)
            if schema is not None:
                for problem in schema_problems(schema, settings, "settings", SETTINGS_CHECKED_ELSEWHERE.get(kind, ())):
                    self.warn(where, problem)
            if kind == "workstation":
                self.check_workstation_tools(where, settings)
            if kind == "postgres":
                self.check_allowed_networks(where, settings)
                self.check_postgres_extensions(where, settings)
                self.check_postgres_catalogue(where, net["name"], host, settings)
                self.check_postgres_create_extensions(where, settings)
            elif kind == "openbao":
                self.check_openbao_authority(where, settings)

        if "expose" in host:
            self.check_expose(net, where, host, kind)
        if "proxy" in host:
            self.check_proxy_routes(net, where, host, kind)

    def check_address(self, net, where, key, ip, is_router=False):
        cidr = net["cidr"]
        if cidr is not None and not self.usable(cidr, ip):
            self.error(where, f"{key} {ip} is not a usable address in {net['name']}'s {cidr}.")
        if is_router:
            if ip != net.get("gateway"):
                self.error(where, f"a router's ip must be its network's gateway ({net.get('gateway')}), not {ip}.")
        elif ip == net.get("gateway"):
            self.error(where, f"{key} {ip} is {net['name']}'s gateway.")
        if ip == self.template_ip:
            self.error(where, f"{key} {ip} is the template build's address (template_build.address in site/proxmox.yaml), which the installer and the new template boot on while it is rebuilt.")
        if ip in net["reserved"]:
            self.error(where, f"{key} {ip} is reserved in network {net['name']}.")
        if net["dhcp"] and net["dhcp"][0] <= ip <= net["dhcp"][1]:
            self.error(where, f"{key} {ip} is inside {net['name']}'s DHCP range {net['dhcp'][0]}-{net['dhcp'][1]}.")
        self.unique(self.addresses, ip, where, "address")

    def check_expose(self, net, where, host, kind):
        expose = host.get("expose")
        if not isinstance(expose, list):
            self.error(where, "expose must be a list.")
            return
        if net["type"] != "isolated":
            self.error(where, "expose is only used on isolated networks; hosts on a home network are reached directly.")
            return
        if kind == "router":
            self.error(where, "a router can't expose ports; expose: goes on the hosts the ports are forwarded to.")
            return
        names = self.forward_names.setdefault(net["name"], {})
        ports = self.forward_ports.setdefault(net["name"], {})
        for entry in expose:
            if not isinstance(entry, dict):
                self.error(where, f"expose entry {entry!r} must be a mapping.")
                continue
            label = f"expose entry {entry.get('name') or entry.get('port')}"
            for key in sorted(set(entry) - EXPOSE_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            if "name" in entry and not PORT_FORWARD_NAME_RE.match(str(entry["name"])):
                self.error(where, f"{label}: name must be letters, digits, '-' and '_'.")
            proto = entry.get("proto", "tcp")
            if proto not in ("tcp", "udp"):
                self.error(where, f"{label}: proto must be tcp or udp.")
            port = _int(entry.get("port"))
            wan_port = _int(entry.get("wan_port", entry.get("port")))
            for key, value in (("port", port), ("wan_port", wan_port)):
                if value is None or not 1 <= value <= 65535:
                    self.error(where, f"{label}: {key} must be from 1 to 65535.")
            if proto == "tcp" and wan_port == 22:
                self.error(where, f"{label}: TCP 22 on the router can't be forwarded; it is the router's own SSH. Set wan_port.")
            forward = f"{host['name']}-{entry['name']}" if entry.get("name") else host["name"]
            if forward in names:
                self.error(where, f"{label}: forward name '{forward}' is already used. Give each entry its own name.")
            names[forward] = host["name"]
            if (proto, wan_port) in ports:
                self.error(where, f"{label}: the router's {proto}/{wan_port} is already forwarded to {ports[(proto, wan_port)]}.")
            ports[(proto, wan_port)] = host["name"]
            if "from" in entry:
                self.check_expose_from(net, where, label, entry["from"])
                self.limited_forwards.append((net, where, label, entry["from"]))

    def check_expose_from(self, net, where, label, sources):
        """from: on an expose: entry: a non-empty list of host IDs on the
        upstream, addresses and subnets (docs/plans/completed/EXPOSE-FROM.md). Host
        IDs, and what needs the router's wan_ip and the upstream's cidr,
        are checked in run()."""
        if not isinstance(sources, list) or not sources:
            self.error(where, f"{label}: from must be a non-empty list of host IDs, addresses or subnets. "
                              "Leave it out to let anyone on the upstream use the forward.")
            return
        seen = set()
        for source in sources:
            if not isinstance(source, str):
                self.error(where, f"{label}: from entry {source!r} must be a host ID, an address or a subnet.")
                continue
            if source in seen:
                self.error(where, f"{label}: from lists {source} twice.")
                continue
            seen.add(source)
            if "/" in source:
                if _net(source) is None:
                    loose = None
                    try:
                        loose = ipaddress.IPv4Network(source, strict=False)
                    except ValueError:
                        pass
                    if loose is not None:
                        self.error(where, f"{label}: from subnet {source} has host bits set; did you mean {loose}?")
                    else:
                        self.error(where, f"{label}: from entry {source} isn't a subnet like 192.168.1.64/28.")
                    continue
                self.pending_expose_from.append((net, where, label, source, _net(source)))
            elif _addr(source) is not None:
                self.pending_expose_from.append((net, where, label, source, _net(f"{source}/32")))
            elif re.match(r"^[A-Za-z][^.\s/]*\.[^.\s/]+$", source):
                self.pending_expose_from.append((net, where, label, source, None))
            else:
                self.error(where, f"{label}: from entry {source} isn't a host ID (<network>.<host>), "
                                  "an address or a subnet.")

    def check_expose_from_source(self, net, where, label, source, subnet):
        """One from: source, once every network's hosts are known."""
        upstream = net.get("upstream")
        if subnet is None:
            network, _, name = source.partition(".")
            if network != upstream:
                self.error(where, f"{label}: from host {source} must be on this network's upstream, {upstream}; "
                                  "only hosts there reach the router's WAN address.")
                return
            other = {h.get("name"): h for h in self.hosts_by_network.get(network, [])}.get(name)
            if other is None:
                self.error(where, f"{label}: from host {name} isn't a host of network {network}.")
                return
            if other.get("type") == "router":
                self.error(where, f"{label}: from host {source} is a router.")
                return
            subnet = _net(f"{other.get('ip')}/32")
            if subnet is None:
                return
        router = next((h for h in self.hosts_by_network.get(net["name"], []) if h.get("type") == "router"), None)
        wan_ip = _addr((router or {}).get("wan_ip"))
        if wan_ip is not None and wan_ip in subnet:
            self.error(where, f"{label}: from {source} covers the router's own WAN address {wan_ip}; "
                              "the router never forwards to itself.")
            return
        upstream_net = (self.networks.get(upstream) or {}).get("cidr")
        if isinstance(upstream_net, ipaddress.IPv4Network) and not subnet.subnet_of(upstream_net):
            self.warn(where, f"{label}: from {source} is outside {upstream}'s subnet {upstream_net}. "
                             "That works only if something routes it to the router's WAN address; check for a typo.")

    def check_reach(self, net, where, host, zone):
        """reach: entries. A bare host name is a LAN host of the same
        network, from a DMZ host. A host ID, <upstream>.<host>, is a host on
        the network's upstream, from any host but the router
        (docs/plans/completed/UPSTREAM-REACH.md). Targets are checked in run(), once
        every network's hosts are known."""
        reach = host.get("reach")
        if not isinstance(reach, list):
            self.error(where, "reach must be a list.")
            return
        if host.get("type") == "router":
            self.error(where, "reach isn't used on a router; set it on the host that opens the connection.")
            return
        for entry in reach:
            if not isinstance(entry, dict):
                self.error(where, f"reach entry {entry!r} must be a mapping with host and port.")
                continue
            target = entry.get("host")
            label = f"reach entry {target}:{entry.get('port')}"
            for key in sorted(set(entry) - REACH_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            port = _int(entry.get("port"))
            if port is None or not 1 <= port <= 65535:
                self.error(where, f"{label}: port must be from 1 to 65535.")
            proto = entry.get("proto", "tcp")
            if proto not in ("tcp", "udp"):
                self.error(where, f"{label}: proto must be tcp or udp.")
            if isinstance(target, str) and "." in target:
                if net["type"] != "isolated":
                    self.error(where, f"{label}: hosts on a home network reach each other already; "
                                      "reach with a host ID is for isolated networks.")
                else:
                    self.pending_upstream_reach.append((net, where, label, target, port, proto, host))
            elif zone != "dmz":
                self.error(where, f"{label}: a LAN host can only reach a host on another network, "
                                  f"named <network>.<host>: on the upstream ({net.get('upstream') or '<upstream>'}) "
                                  "or on a network attached to the same transit gateway. "
                                  "Bare names are for DMZ hosts reaching the LAN; LAN hosts already reach the DMZ.")
            else:
                self.pending_reach.append((net, where, label, target))

    def check_uses(self, net, where, host, kind):
        """uses: entries, the hosts this one depends on
        (docs/plans/completed/HOST-DEPENDENCIES.md). A bare name is a host on this
        network, <network>.<host> one on another. Targets are checked in
        run(), once every network's hosts are known."""
        uses = host.get("uses")
        if not isinstance(uses, list):
            self.error(where, "uses must be a list.")
            return
        if kind == "router":
            self.error(where, "uses isn't used on a router; set it on the host that depends on the other.")
            return
        seen = set()
        for entry in uses:
            if not isinstance(entry, dict):
                self.error(where, f"uses entry {entry!r} must be a mapping with host, and optionally port, proto and why.")
                continue
            target = entry.get("host")
            label = f"uses entry {target}" + (f":{entry['port']}" if "port" in entry else "")
            for key in sorted(set(entry) - USES_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            if not isinstance(target, str) or not target:
                self.error(where, f"{label}: host must be a host's name, or <network>.<host> for a host "
                                  "on another network.")
                continue
            port = None
            if "port" in entry:
                port = _int(entry["port"])
                if port is None or not 1 <= port <= 65535:
                    self.error(where, f"{label}: port must be from 1 to 65535.")
                    continue
            proto = entry.get("proto", "tcp")
            if proto not in ("tcp", "udp"):
                self.error(where, f"{label}: proto must be tcp or udp.")
                continue
            if "why" in entry and not isinstance(entry["why"], str):
                self.error(where, f"{label}: why must be text.")
            key = (target, port, proto)
            if key in seen:
                self.error(where, f"{label}: listed twice.")
                continue
            seen.add(key)
            self.pending_uses.append((net, where, host, label, target, port, proto))

    def check_uses_ignore(self, net, where, host):
        """uses_ignore: detected relationships that aren't real
        (host_relations_suggested): "all", or entries with host and an
        optional why. Targets are checked in run()."""
        ignore = host.get("uses_ignore")
        if ignore == "all":
            return
        if not isinstance(ignore, list):
            self.error(where, "uses_ignore must be a list, or all.")
            return
        seen = set()
        for entry in ignore:
            if not isinstance(entry, dict):
                self.error(where, f"uses_ignore entry {entry!r} must be a mapping with host, and optionally why.")
                continue
            target = entry.get("host")
            label = f"uses_ignore entry {target}"
            for key in sorted(set(entry) - USES_IGNORE_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            if not isinstance(target, str) or not target:
                self.error(where, f"{label}: host must be a host's name, or <network>.<host> for a host "
                                  "on another network.")
                continue
            if "why" in entry and not isinstance(entry["why"], str):
                self.error(where, f"{label}: why must be text.")
            if target in seen:
                self.error(where, f"{label}: listed twice.")
                continue
            seen.add(target)
            self.pending_ignores.append((net, where, host, label, target))

    def check_ignore_target(self, net, where, host, label, target):
        """A uses_ignore entry names an existing host, and not one the host
        declares it uses."""
        network, name = target.partition(".")[::2] if "." in target else (net["name"], target)
        if not any(h.get("name") == name for h in self.hosts_by_network.get(network, [])):
            self.error(where, f"{label}: {name} isn't a host of network {network}.")
            return
        for use in host.get("uses") or []:
            other = use.get("host") if isinstance(use, dict) else None
            if isinstance(other, str) and (other.partition(".")[::2] if "." in other
                                           else (net["name"], other)) == (network, name):
                self.error(where, f"{label}: {target} is in uses too. A host either uses another or not; "
                                  "remove one of the two.")
                return

    def check_use_target(self, net, where, host, label, target, port, proto):
        """A uses: entry's target: an existing host other than this one, on a
        network a rule could open the way to. Warns when the port isn't one
        the target is known to listen on. Whether the rule exists is checked
        on the inventory, as a problem that blocks deploying the host
        (host_relations, unopened uses)."""
        network, name = target.partition(".")[::2] if "." in target else (net["name"], target)
        other_net = self.networks.get(network)
        if other_net is None:
            self.error(where, f"{label}: there is no network {network}.")
            return
        other = next((h for h in self.hosts_by_network.get(network, []) if h.get("name") == name), None)
        if other is None:
            self.error(where, f"{label}: {name} isn't a host of network {network}.")
            return
        if network == net["name"] and name == host.get("name"):
            self.error(where, f"{label}: a host can't use itself.")
            return
        path = _use_path(net, host.get("zone", "lan"), other_net, other.get("zone", "lan"), other.get("type") == "router")
        if path is None:
            self.error(where, f"{label}: hosts on {net['name']} can't reach network {network}. An isolated "
                              f"network's router lets its hosts reach only its upstream "
                              f"({net.get('upstream')}), with reach:, and the hosts of networks attached to the "
                              "same transit gateway. Isolated networks don't reach each other otherwise.")
            return
        if path == "transit" and other.get("type") == "openbao":
            self.error(where, f"{label}: {target} is an OpenBao. Isolated networks have no business with "
                              "another network's OpenBao (docs/plans/completed/NETWORK-SECURITY.md, 4.4).")
            return
        if path == "transit":
            problem = self.transit_problem(net, host, network, other)
            if problem:
                self.error(where, f"{label}: {problem}")
                return
        if port is not None and proto == "tcp" and port not in _known_ports(other, self.hosts_by_network.get(network, [])):
            self.warn(where, f"{label}: {target} isn't known to listen on tcp {port}. "
                             "Check the port, or ignore this if its role listens there without a setting.")

    def check_relations(self, parsed, app_settings):
        """What only the inventory of valid files shows, as warnings: uses a
        router would drop (deploying the host stops on them, see
        deploy_blocked, but the files can be saved on the way to a fix),
        relationships detected but not declared, and uses_ignore entries
        with nothing left to ignore (host_relations_suggested)."""
        configs = {net["name"]: config for net, config in parsed}
        try:
            inventory = network_config_inventory(network_config_with_app_settings(configs, app_settings)
                                                 if app_settings else configs)
        except Exception:  # pylint: disable=broad-except
            return  # Only valid files make an inventory; their errors are reported already.
        for h in inventory["hosts"].values():
            self.warnings.extend(h["deploy_blocked"])
        findings = host_relations_suggested(inventory)
        for f in findings:
            if not f["ignored"]:
                self.warnings.append(_finding_message(inventory, f))
        evidence = {(f["from"], f["to"]) for f in findings}
        for h in inventory["hosts"].values():
            for entry in h["uses_ignore"]:
                if (h["id"], entry["host"]) not in evidence:
                    self.warnings.append(
                        f"host {h['name']} (network {h['network']['name']}): uses_ignore entry "
                        f"{_short(entry['host'], h)}: nothing suggests {h['name']} uses it any more. "
                        "Remove the entry.")

    def shares_transit(self, net, network):
        """Whether net and the network named are attached to the same
        transit gateway."""
        other = self.networks.get(network)
        mine = (net.get("transit") or {}).get("gateway")
        return bool(mine) and other is not None and (other.get("transit") or {}).get("gateway") == mine

    def check_upstream_reach(self, net, where, label, target, port, proto, host=None):
        """A reach: entry naming <network>.<host>: a host on this network's
        upstream, not a router or an openbao host. Warns when the port isn't
        one the host is known to listen on, or the router doesn't block the
        address anyway. A host on a network attached to the same transit
        gateway goes to check_transit_reach."""
        network, _, name = target.partition(".")
        upstream = net.get("upstream")
        if network != upstream and self.shares_transit(net, network):
            self.check_transit_reach(net, where, label, target, port, proto, host)
            return
        if network != upstream:
            self.error(where, f"{label}: a host ID in reach must name a host on this network's upstream, "
                              f"{upstream}, or on a network attached to the same transit gateway, not on "
                              f"{network}. Isolated networks don't reach each other otherwise "
                              "(docs/plans/completed/TRANSIT-GATEWAY.md).")
            return
        hosts = {h.get("name"): h for h in self.hosts_by_network.get(network, [])}
        other = hosts.get(name)
        if other is None:
            self.error(where, f"{label}: {name} isn't a host of network {network}.")
            return
        if other.get("type") == "router":
            self.error(where, f"{label}: {target} is a router; reach names the host that serves the port.")
            return
        if other.get("type") == "openbao":
            self.error(where, f"{label}: {target} is an OpenBao. Isolated networks have no business with "
                              "another network's OpenBao (docs/plans/completed/NETWORK-SECURITY.md, 4.4); "
                              "hosts get what they need from it at deploy time.")
            return
        if port is not None and proto == "tcp" and port not in _known_ports(other, self.hosts_by_network.get(network, [])):
            self.warn(where, f"{label}: {target} isn't known to listen on tcp {port}. "
                             "Check the port, or ignore this if its role listens there without a setting.")
        ip = _addr(other.get("ip"))
        router = next((h for h in self.hosts_by_network.get(net["name"], []) if h.get("type") == "router"), None)
        blocked = ((router or {}).get("settings") or {}).get("blocked_networks")
        if blocked is None:
            blocked = (settings_schema("router") or {}).get("properties", {}).get("blocked_networks", {}).get("default", [])
        nets = [n for n in (_net(b) for b in blocked if isinstance(b, str)) if n is not None]
        if ip is not None and nets and not any(ip in n for n in nets):
            self.warn(where, f"{label}: {other.get('ip')} isn't in the router's blocked_networks, "
                             "so it is reached anyway and this entry changes nothing.")

    def check_transit(self, net, config):
        """A transit network's attachments and route tables
        (docs/plans/completed/TRANSIT-GATEWAY.md). Marks each attached network with
        its gateway, and keeps the file for transit reach: checks when it
        is sound enough for the route model."""
        where = net["where"]
        block = config["network"]
        sound = True
        attachments = block.get("attachments", [])
        if not isinstance(attachments, list):
            self.error(where, "attachments must be a list.")
            attachments, sound = [], False
        tables = block.get("route_tables", [])
        if not isinstance(tables, list):
            self.error(where, "route_tables must be a list.")
            tables, sound = [], False
        table_names = [t.get("name") for t in tables if isinstance(t, dict)]

        attached, vlans, links = {}, {}, []
        for entry in attachments:
            if not isinstance(entry, dict):
                self.error(where, f"attachment {entry!r} must be a mapping with network, vlan, link and route_table.")
                sound = False
                continue
            name = entry.get("network")
            label = f"attachment {name}"
            for key in sorted(set(entry) - TRANSIT_ATTACHMENT_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
                sound = False
            other = self.networks.get(name) if isinstance(name, str) else None
            if other is None:
                self.error(where, f"{label}: network must be a network in networks/, not '{name}'.")
                sound = False
                continue
            if other["type"] != "isolated":
                self.error(where, f"{label}: only isolated networks attach to a transit gateway, and {name} "
                                  f"is a {other['type']} network."
                                  + (" Its hosts reach isolated networks' hosts through their routers' "
                                     "expose: ports, and are reached with reach: <network>.<host>."
                                     if other["type"] == "home" else ""))
                sound = False
                continue
            if name in attached:
                self.error(where, f"{label}: {name} is attached twice.")
                sound = False
                continue
            if other.get("transit"):
                self.error(where, f"{label}: {name} is already attached to {other['transit']['gateway']}. "
                                  "A network attaches to one transit gateway at most.")
                sound = False
                continue
            attached[name] = entry
            vlan = entry.get("vlan")
            if isinstance(vlan, bool) or not isinstance(vlan, int) or not 2 <= vlan <= 4094:
                self.error(where, f"{label}: vlan must be a whole number from 2 to 4094, not {vlan!r}.")
                sound = False
            elif vlan in vlans:
                self.error(where, f"{label}: vlan {vlan} is already {vlans[vlan]}'s.")
                sound = False
            else:
                vlans[vlan] = name
            link = _net(entry.get("link"))
            if link is None or link.prefixlen != 30:
                self.error(where, f"{label}: link must be a /30 like 10.255.0.4/30 (host bits zero), for the "
                                  f"gateway's and the router's addresses, not '{entry.get('link')}'.")
                sound = False
            elif net["cidr"] is not None and not link.subnet_of(net["cidr"]):
                self.error(where, f"{label}: link {link} isn't inside {net['cidr']}, the transit network's cidr.")
                sound = False
            else:
                clash = next((n for other_link, n in links if link.overlaps(other_link)), None)
                if clash:
                    self.error(where, f"{label}: link {link} overlaps {clash}'s.")
                    sound = False
                links.append((link, name))
            table = entry.get("route_table")
            if table not in table_names:
                self.error(where, f"{label}: route_table must name one of the route_tables "
                                  f"({', '.join(map(str, table_names)) or 'none'}), not '{table}'.")
                sound = False
            propagate = entry.get("propagate", ["lan"])
            if (not isinstance(propagate, list) or not propagate
                    or not all(p in ("lan", "dmz") for p in propagate) or len(set(propagate)) != len(propagate)):
                self.error(where, f"{label}: propagate must be a list of lan and dmz, not {propagate!r}.")
                sound = False
            elif "dmz" in propagate and other.get("dmz") is None:
                self.error(where, f"{label}: propagate names dmz, but {name} has no dmz: block.")
                sound = False

        def subnets(name, kinds=("lan", "dmz")):
            other = self.networks[name]
            found = [other["cidr"]] if "lan" in kinds and other["cidr"] is not None else []
            if "dmz" in kinds and other.get("dmz") and other["dmz"]["cidr"] is not None:
                found.append(other["dmz"]["cidr"])
            return found

        seen_tables = set()
        for table in tables:
            if not isinstance(table, dict):
                self.error(where, f"route table {table!r} must be a mapping with name, and propagations or routes.")
                sound = False
                continue
            name = table.get("name")
            label = f"route table {name}"
            for key in sorted(set(table) - TRANSIT_TABLE_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
                sound = False
            if not isinstance(name, str) or not NAME_RE.match(name):
                self.error(where, f"{label}: name must be lowercase letters, digits and '-', starting with a letter.")
                sound = False
            elif name in seen_tables:
                self.error(where, f"{label}: two route tables have this name.")
                sound = False
            seen_tables.add(name)
            propagations = table.get("propagations", [])
            if not isinstance(propagations, list):
                self.error(where, f"{label}: propagations must be a list of attached networks.")
                sound = False
                propagations = []
            for p in propagations:
                if p not in attached:
                    self.error(where, f"{label}: propagations names {p}, which isn't attached here.")
                    sound = False
            if len(set(map(str, propagations))) != len(propagations):
                self.error(where, f"{label}: propagations lists a network twice.")
                sound = False
            routes = table.get("routes", [])
            if not isinstance(routes, list):
                self.error(where, f"{label}: routes must be a list.")
                sound = False
                routes = []
            prefixes = set()
            for route in routes:
                if not isinstance(route, dict):
                    self.error(where, f"{label}: route {route!r} must be a mapping with cidr, and attachment or "
                                      "blackhole.")
                    sound = False
                    continue
                cidr = _net(route.get("cidr"))
                rlabel = f"{label}: route to {route.get('cidr')}"
                for key in sorted(set(route) - TRANSIT_ROUTE_KEYS):
                    self.error(where, f"{rlabel}: unknown setting {key}.")
                    sound = False
                if cidr is None:
                    self.error(where, f"{rlabel}: cidr must be an IPv4 network like 10.2.0.0/24 (host bits zero).")
                    sound = False
                    continue
                if cidr in prefixes:
                    self.error(where, f"{rlabel}: the table has two routes to {cidr}.")
                    sound = False
                prefixes.add(cidr)
                blackhole = route.get("blackhole", False)
                target = route.get("attachment")
                if not isinstance(blackhole, bool):
                    self.error(where, f"{rlabel}: blackhole must be true or false.")
                    sound = False
                elif blackhole == ("attachment" in route):
                    self.error(where, f"{rlabel}: give either attachment (the network it goes to) or "
                                      "blackhole: true.")
                    sound = False
                elif blackhole:
                    if not any(cidr.subnet_of(s) for n in attached for s in subnets(n)):
                        self.error(where, f"{rlabel}: a blackhole must be inside an attached network's subnets. "
                                          "Routes outside them, such as a default route, aren't supported.")
                        sound = False
                elif target not in attached:
                    self.error(where, f"{rlabel}: attachment must name an attached network, not '{target}'.")
                    sound = False
                elif not any(cidr.subnet_of(s) for s in subnets(target)):
                    self.error(where, f"{rlabel}: it must be inside {target}'s subnets "
                                      f"({', '.join(map(str, subnets(target)))}), since that's where it goes. "
                                      "Routes outside them, such as a default route, aren't supported.")
                    sound = False

        associated = {e.get("route_table") for e in attached.values()}
        for name in table_names:
            if isinstance(name, str) and name not in associated:
                self.warn(where, f"route table {name}: no attachment is associated with it, so it routes nothing.")

        for name in attached:
            self.networks[name]["transit"] = {"gateway": net["name"]}
        if sound:
            self.transit_configs[net["name"]] = config

    def transit_problem(self, net, src_host, network, dst_host):
        """Why the transit gateway net shares with network won't carry a
        connection from src_host to dst_host and its replies, or "" when it
        will, or when the gateway's file has errors of its own."""
        gateway = (net.get("transit") or {}).get("gateway")
        config = self.transit_configs.get(gateway)
        src_ip, dst_ip = _addr(src_host.get("ip")), _addr(dst_host.get("ip"))
        if config is None or src_ip is None or dst_ip is None:
            return ""
        path = _transit_module().transit_path(config, self.raw_configs, net["name"], src_ip, network, dst_ip)
        return path["problem"]

    def check_transit_reach(self, net, where, label, target, port, proto, host):
        """A reach: entry naming a host on a network attached to the same
        transit gateway: an existing host, not a router, an OpenBao or a
        transit gateway, that the gateway's route tables connect to this
        host both ways."""
        network, _, name = target.partition(".")
        hosts = {h.get("name"): h for h in self.hosts_by_network.get(network, [])}
        other = hosts.get(name)
        if other is None:
            self.error(where, f"{label}: {name} isn't a host of network {network}.")
            return
        if other.get("type") == "router":
            self.error(where, f"{label}: {target} is a router; reach names the host that serves the port. "
                              "Routers take nothing from the transit gateway.")
            return
        if other.get("type") == "openbao":
            self.error(where, f"{label}: {target} is an OpenBao. Isolated networks have no business with "
                              "another network's OpenBao (docs/plans/completed/NETWORK-SECURITY.md, 4.4); "
                              "hosts get what they need from it at deploy time.")
            return
        problem = self.transit_problem(net, host or {}, network, other)
        if problem:
            self.error(where, f"{label}: {problem}")
            return
        if port is not None and proto == "tcp" and port not in _known_ports(other, self.hosts_by_network.get(network, [])):
            self.warn(where, f"{label}: {target} isn't known to listen on tcp {port}. "
                             "Check the port, or ignore this if its role listens there without a setting.")

    def check_proxy_routes(self, net, where, host, kind):
        routes = host.get("proxy")
        if not isinstance(routes, list):
            self.error(where, "proxy must be a list.")
            return
        if kind in ("proxy", "router"):
            self.error(where, f"a {kind} host can't have proxy: routes; they go on the hosts the proxy sends requests to.")
            return
        seen = self.routes.setdefault(net["name"], {})
        for route in routes:
            if not isinstance(route, dict):
                self.error(where, f"proxy entry {route!r} must be a mapping.")
                continue
            name = route.get("name")
            label = f"proxy route '{name}'"
            for key in sorted(set(route) - PROXY_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            if not isinstance(name, str) or not LABEL_RE.match(name):
                self.error(where, f"{label}: name must be one DNS label (lowercase letters, digits and '-'), "
                                  f"such as git; it is served as <name>.{net['domain']}.")
            port = _int(route.get("port"))
            if port is None or not 1 <= port <= 65535:
                self.error(where, f"{label}: port must be from 1 to 65535.")
            if name in seen:
                self.error(where, f"{label}: the name is already a route to {seen[name]}.")
            seen[name] = host["name"]
            external = route.get("external", False)
            if not isinstance(external, bool):
                self.error(where, f"{label}: external must be true or false.")
            elif external and net["type"] != "isolated":
                self.error(where, f"{label}: external is only used on isolated networks; "
                                  "on a home network the whole LAN already reaches the proxy.")
            elif external:
                self.external_routes.setdefault(net["name"], []).append(name)

    def check_vpn(self, net, where, vpn, router_name):
        if not isinstance(vpn, dict):
            self.error(where, "settings.vpn must be a mapping with cidr and peers.")
            return
        for key in sorted(set(vpn) - VPN_KEYS):
            self.error(where, f"settings.vpn: unknown setting {key}.")
        cidr = _net(vpn.get("cidr"))
        if cidr is None:
            self.error(where, f"settings.vpn.cidr must be a subnet like 10.201.0.0/24 (host bits zero), not '{vpn.get('cidr')}'.")
        else:
            for other, other_where in self.cidrs:
                if cidr.overlaps(other):
                    self.error(where, f"settings.vpn.cidr {cidr} overlaps {other} of {other_where}.")
            self.cidrs.append((cidr, f"{where}'s VPN"))
        port = _int(vpn.get("port", DEFAULT_VPN_PORT))
        if port is None or not 1 <= port <= 65535:
            self.error(where, "settings.vpn.port must be from 1 to 65535.")
        else:
            self.pending_vpn_ports.append((net, where, port))
        endpoint = vpn.get("endpoint", "")
        if not isinstance(endpoint, str) or not re.match(r"^[A-Za-z0-9.-]*$", endpoint):
            self.error(where, "settings.vpn.endpoint must be a host name or address, without a port.")
        peers = vpn.get("peers", [])
        if not isinstance(peers, list):
            self.error(where, "settings.vpn.peers must be a list.")
            return
        names, ips = set(), set()
        router_address = next(cidr.hosts()) if cidr is not None else None
        for peer in peers:
            if not isinstance(peer, dict):
                self.error(where, f"VPN peer {peer!r} must be a mapping.")
                continue
            label = f"VPN peer '{peer.get('name')}'"
            for key in sorted(set(peer) - VPN_PEER_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            name = peer.get("name")
            if not isinstance(name, str) or not LABEL_RE.match(name):
                self.error(where, f"{label}: name must be lowercase letters, digits and '-'.")
            elif name in names:
                self.error(where, f"{label}: two peers have this name.")
            elif name == router_name:
                self.error(where, f"{label}: a peer can't have the router's name; their keys would share a file.")
            names.add(name)
            ip = _addr(peer.get("ip"))
            if ip is None or cidr is None or not self.usable(cidr, ip):
                self.error(where, f"{label}: ip must be a usable address in settings.vpn.cidr.")
            elif ip == router_address:
                self.error(where, f"{label}: {ip} is the router's own VPN address.")
            elif ip in ips:
                self.error(where, f"{label}: {ip} is already another peer's.")
            ips.add(ip)
            key = peer.get("public_key")
            if key is not None and not (isinstance(key, str) and WG_KEY_RE.match(key)):
                self.error(where, f"{label}: public_key must be a WireGuard public key (44 characters ending in '=').")

    def check_dmz_exposure(self, net, hosts, external):
        """Warns about LAN hosts reached from the WAN on a network that has a
        DMZ: what is published belongs in the DMZ."""
        for h in hosts:
            if h.get("zone", "lan") != "lan" or h.get("type") == "router":
                continue
            where = f"host {h.get('name')} (network {net['name']})"
            if h.get("expose"):
                self.warn(where, "has expose: entries but is on the LAN. Network "
                                 f"{net['name']} has a DMZ; consider zone: dmz for published hosts.")
            if h.get("type") == "proxy" and external:
                self.warn(where, f"serves external routes ({', '.join(external)}) but is on the LAN. "
                                 f"Network {net['name']} has a DMZ; consider zone: dmz for the proxy.")

    def check_gitea_runners(self, net, hosts):
        """Each gitea_runner host registers with a gitea host on its own
        network: the one its settings.gitea names, or the only one there."""
        giteas = [h.get("name") for h in hosts if h.get("type") == "gitea"]
        for host in hosts:
            if host.get("type") != "gitea_runner":
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
            wanted = settings.get("gitea") or ""
            if wanted:
                if wanted not in giteas:
                    self.error(where, f"settings.gitea is '{wanted}', which is not a gitea host on this "
                                      f"network. Its gitea hosts: {', '.join(giteas) or 'none'}.")
            elif len(giteas) != 1:
                self.error(where, "a gitea_runner host needs a gitea host on its network to register with. "
                                  + (f"There are {len(giteas)} ({', '.join(giteas)}); name one in settings.gitea."
                                     if giteas else "There is none."))

    def check_clusters(self, net, hosts):
        """Clusters (CLUSTER_RULES, docs/plans/NEW-ROLES-DEVELOPMENT.md F1):
        each join: and cluster: names a first node on this network, of a
        type it may join or attach to, and each cluster's nodes follow
        its rules."""
        by_name = {h.get("name"): h for h in hosts}
        firsts = {}  # first node's name -> [nodes that name it]
        for host in hosts:
            kind = host.get("type")
            peer_of, member_of = _cluster_roles(kind, host)
            if not peer_of and not member_of:
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            settings = _cluster_settings(host)
            if member_of:
                target = self.cluster_target(net, where, "cluster", settings.get("cluster"), member_of, by_name,
                                             CLUSTER_TARGET_HINTS.get((kind, (by_name.get(settings.get("cluster")) or {})
                                                                       .get("type"))))
                if settings.get("cluster") is None:
                    self.error(where, f"settings.cluster must name the first node of the cluster it attaches to: "
                                      f"a host of type {' or '.join(member_of)} on this network.")
            elif settings.get("join") is not None:
                target = self.cluster_target(net, where, "join", settings.get("join"), peer_of, by_name)
            else:
                firsts.setdefault(host.get("name"), [])
                continue
            if target is not None:
                firsts.setdefault(target.get("name"), []).append(host)
        for name, nodes in firsts.items():
            first = by_name[name]
            self.check_cluster(net, first, nodes)

    def cluster_target(self, net, where, key, value, kinds, by_name, hint=None):
        """The first node a join: or cluster: names, or None after an error.
        hint is added to the message for a host of the wrong type."""
        if not isinstance(value, str) or not value:
            if value is not None:
                self.error(where, f"settings.{key} must be a host's name, not {value!r}.")
            return None
        if "." in value:
            self.error(where, f"settings.{key} is '{value}': a cluster is on one network, so name a host of "
                              f"network {net['name']} by its bare name. Hosts on other networks are reached as "
                              "services, not joined.")
            return None
        target = by_name.get(value)
        if target is None:
            self.error(where, f"settings.{key} is '{value}', which isn't a host on network {net['name']}.")
            return None
        if target.get("type") not in kinds:
            self.error(where, f"settings.{key} is '{value}', a {target.get('type')} host; it must name a host of "
                              f"type {' or '.join(kinds)}." + (f" {hint}" if hint else ""))
            return None
        if _cluster_settings(target).get("join") is not None:
            self.error(where, f"settings.{key} is '{value}', which itself joins "
                              f"{_cluster_settings(target).get('join')}. Name the cluster's first node instead.")
            return None
        return target

    def check_k3s(self, net, hosts):
        """k3s clusters (docs/plans/completed/K3S.md): pod and service ranges that
        clash with nothing the project routes, a server or agent to run
        pods, and enough memory. Runs once every network's subnets are
        known (self.cidrs)."""
        servers = [h for h in hosts if h.get("type") == "k3s_server" and "join" not in _cluster_settings(h)]
        for first in servers:
            where = f"host {first.get('name')} (network {net['name']})"
            settings = _cluster_settings(first)
            ranges = []
            for key in ("cluster_cidr", "service_cidr"):
                value = settings.get(key, K3S_DEFAULTS[key])
                cidr = _net(value)
                if cidr is None:
                    self.error(where, f"settings.{key} must be a subnet like {K3S_DEFAULTS[key]} (host bits zero), "
                                      f"not '{value}'.")
                    continue
                for other, other_where in self.cidrs:
                    if cidr.overlaps(other):
                        self.error(where, f"settings.{key} {cidr} overlaps {other} of {other_where}. Pods and "
                                          "services use their own addresses, which mustn't clash with anything "
                                          "the cluster's nodes reach.")
                for other_key, other in ranges:
                    if cidr.overlaps(other):
                        self.error(where, f"settings.{key} {cidr} overlaps settings.{other_key} {other}.")
                ranges.append((key, cidr))
            agents = [h for h in hosts if h.get("type") == "k3s_agent"
                      and _cluster_settings(h).get("cluster") == first.get("name")]
            members = [h for h in hosts if h.get("type") == "k3s_server"
                       and _cluster_settings(h).get("join") == first.get("name")]
            if not agents and all(_cluster_settings(s).get("workloads", True) is False for s in [first] + members):
                self.error(where, "every server has workloads: false and the cluster has no agents, so nothing "
                                  "can run its pods. Add a k3s_agent, or let a server run them.")
            ingress = settings.get("ingress") if isinstance(settings.get("ingress"), dict) else {}
            node_ports = [_int(ingress.get(k, d)) for k, d in (("http_node_port", 30080), ("https_node_port", 30443))]
            if ingress.get("enabled") and node_ports[0] == node_ports[1]:
                self.error(where, "settings.ingress.http_node_port and https_node_port must differ.")
            services = settings.get("node_ports") or []
            seen = set(node_ports) if ingress.get("enabled") else set()
            for port in services if isinstance(services, list) else []:
                port = _int(port)
                if port is None or not 30000 <= port <= 32767:
                    self.error(where, f"settings.node_ports: {port} isn't a NodePort (30000 to 32767).")
                elif port in seen:
                    self.error(where, f"settings.node_ports: {port} is listed twice, or is the ingress's.")
                seen.add(port)
            # Pods reach out as the node they run on, which can be any node
            # (docs/plans/completed/K3S.md, decision 8): a reach: on one node only
            # works for the pods that happen to be there.
            def reaches(h):
                return {(str(e.get("host")), _int(e.get("port")), e.get("proto", "tcp"))
                        for e in h.get("reach") or [] if isinstance(e, dict)}
            nodes = [first] + members + agents
            wanted = set().union(*(reaches(h) for h in nodes))
            short = [h.get("name") for h in nodes if reaches(h) != wanted]
            if wanted and short:
                lacking = sorted(f"{host}:{port}" for host, port, _ in wanted)
                self.warn(where, f"its cluster's nodes have different reach: entries ({', '.join(short)} lack some of "
                                 f"{', '.join(lacking)}). Pods reach out as whichever node they run on, so give every "
                                 "node the same reach: entries.")
            api_port = _int(settings.get("api_port", K3S_DEFAULTS["api_port"]))
            for entry in first.get("expose") or []:
                if isinstance(entry, dict) and _int(entry.get("port")) == api_port and not entry.get("from"):
                    self.warn(where, f"port {api_port}, the Kubernetes API, is forwarded without from:, so "
                                     "anything that reaches the router can try it. Limit it to the machines "
                                     "that run kubectl.")
        for host in hosts:
            if host.get("type") in ("k3s_server", "k3s_agent"):
                memory = _int(host.get("memory_mb"))
                if memory is not None and 0 < memory < 2048:
                    self.warn(f"host {host.get('name')} (network {net['name']})",
                              f"memory_mb is {memory}; a k3s node needs at least 2048 to run its own pods "
                              "and some of yours.")

    def check_spark(self, net, hosts):
        """Spark clusters (docs/plans/SPARK.md): ports that don't overlap
        on a host, a worker's memory, a worker for each cluster, and a
        share of the cores for each driver when there are several. The
        cluster model (check_clusters) has checked cluster:, zones and
        releases."""
        values = self.app_settings_files.get(net["name"]) or {}
        by_name = {h.get("name"): h for h in hosts}
        for host in hosts:
            kind = host.get("type")
            if kind not in SPARK_DEFAULTS:
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            master = by_name.get(_cluster_settings(host).get("cluster")) if kind == "spark_worker" else None
            ranges = spark_port_ranges(host, master)

            def label(what):
                # A worker's executors use its master's ports.
                if what == "max_executors":
                    return f"its executors' ports (the master's executor_port, max_executors here)"
                if what == "shuffle_service.port":
                    return "the shuffle service's port (its master's shuffle_service.port)"
                return f"settings.{what}"
            for i, (what, first, last) in enumerate(ranges):
                if first is None or last > 65535:
                    self.error(where, f"{label(what)}: its ports run past 65535.")
                    continue
                for other, o_first, o_last in ranges[:i]:
                    if o_first is not None and first <= o_last and o_first <= last:
                        span = lambda a, b: str(a) if a == b else f"{a}-{b}"
                        self.error(where, f"{label(what)} ({span(first, last)}) overlaps {label(other)} "
                                          f"({span(o_first, o_last)}). Spark tries the ports after each one for "
                                          "more executors or applications, so their ranges mustn't meet.")
            settings = _cluster_settings(host)
            if kind == "spark_driver":
                self.check_spark_kubernetes(net, where, host, by_name)
            if kind == "spark_driver" and isinstance(settings.get("connect"), dict):
                self.check_spark_connect(net, where, host, None if spark_on_kubernetes(host)
                                         else by_name.get(settings.get("cluster")), hosts)
            elif kind == "spark_driver" and host.get("expose"):
                # Executors connect back to a classic driver on many ports:
                # only a Connect server, on one port, is for outside clients.
                self.error(where, "expose: forwards a port of a classic Spark driver, but its applications' executors "
                                  "connect back to it on many ports, which a client outside the network can't take. "
                                  "Give it settings.connect, a Spark Connect server, and expose that port instead.")
            if kind == "spark_worker" and "memory" in settings:
                memory = str(settings["memory"])
                if not SPARK_MEMORY_RE.match(memory):
                    self.error(where, f"settings.memory must be a size like 28g or 512m, not '{memory}'.")
                else:
                    mb = int(memory[:-1]) * (1024 if memory[-1] in "gG" else 1)
                    vm_mb = _int(host.get("memory_mb"))
                    if vm_mb and mb >= vm_mb:
                        self.warn(where, f"settings.memory is {memory}, but the VM has {vm_mb} MB. Leave some "
                                         "for the system and the worker itself, or the executors are killed.")
            if kind != "spark_master" or settings.get("join") is not None:
                continue
            if "s3" in settings:
                self.check_spark_s3(where, settings["s3"])
                self.check_spark_s3_reach(net, host, hosts)
            name = host.get("name")
            members = [h for h in hosts if _cluster_settings(h).get("cluster") == name]
            workers = [h for h in members if h.get("type") == "spark_worker"]
            drivers = [h for h in members if h.get("type") == "spark_driver"]
            if not workers:
                self.warn(where, "its Spark cluster has no worker, so its applications get no executors. Add a "
                                 f"spark_worker with cluster: {name}.")
            # Under standalone the first application takes every core and the
            # others wait, unless the cores are shared out.
            own = values.get(name) or {}
            driving = drivers + ([host] if isinstance(settings.get("driver"), dict) else [])
            capped = [h for h in driving if "spark.cores.max" in (values.get(h.get("name")) or {})]
            # A Spark Connect server is an application that never ends, beside
            # the host's own: two drivers on one host.
            count = len(driving) + sum(1 for h in drivers if isinstance(_cluster_settings(h).get("connect"), dict))
            # Its own spark-submit jobs, the deploy's check among them, wait
            # behind it for ever unless it's capped below the cluster's cores.
            # Those are known only when every worker's are.
            offered = [_int(_cluster_settings(w).get("cores", w.get("cores"))) for w in workers]
            total = sum(offered) if offered and all(offered) else None
            starved = set()
            for driver in drivers:
                if not isinstance(_cluster_settings(driver).get("connect"), dict):
                    continue
                d_where = f"host {driver.get('name')} (network {net['name']})"
                d_own = values.get(driver.get("name")) or {}
                key, cap = next(((k, v[k]) for k, v in (("spark.cores.max", d_own),
                                                        ("spark.deploy.defaultCores", own)) if k in v),
                                (None, None))
                if key is None:
                    starved.add(driver.get("name"))
                    self.error(d_where, "its Spark Connect server is an application that never ends, and without a "
                                        "core cap it takes every core of the cluster, so the host's other "
                                        "applications, the deploy's check job among them, wait for ever. Set "
                                        f"spark.cores.max in {driver.get('name')}'s application settings, below the "
                                        f"cluster's cores (or spark.deploy.defaultCores in {name}'s).")
                elif total is not None and _int(cap) is not None and _int(cap) >= total:
                    starved.add(driver.get("name"))
                    self.error(d_where, f"its Spark Connect server may take {_int(cap)} cores ({key}), but the "
                                        f"cluster's workers offer {total}, so none is left for the host's other "
                                        "applications, the deploy's check job among them. Lower it below "
                                        f"{total}, or add workers.")
            uncapped = [h for h in driving if h not in capped and h.get("name") not in starved]
            if count > 1 and "spark.deploy.defaultCores" not in own and uncapped:
                names = ", ".join(sorted(h.get("name") for h in uncapped))
                self.warn(where, f"its Spark cluster has {count} drivers (a Spark Connect server counts as one, "
                                 "and never ends), and the first application to "
                                 "start takes every core while the others wait. Set spark.deploy.defaultCores in "
                                 f"{name}'s application settings, or spark.cores.max in each driver's ({names}).")

    def check_rabbitmq(self, net, hosts):
        """rabbitmq hosts (docs/plans/completed/RABBITMQ.md, 1.1): an AMQP listener,
        ports that differ, and warnings for plain AMQP or the management UI
        reachable from outside the network."""
        own = self.hosts_by_network.get(net["name"], [])
        pki = _resolve_security(net["name"], net["security"],
                                next((h.get("name") for h in own if h.get("type") == "openbao"), None))["pki"]["provider"]
        for host in hosts:
            if host.get("type") != "rabbitmq":
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            plugins = rabbitmq_plugins(host, lambda name: next((h for h in own if h.get("name") == name), None))
            ports = rabbitmq_ports(host, pki, plugins)
            listeners = [p for what, p in ports if what in ("port", "tls_port")]
            if not listeners:
                self.error(where, "settings.port is 0 and there's no TLS listener (tls_port needs the network's "
                                  "OpenBao PKI, and isn't 0), so the node would take no AMQP clients.")
            seen = {}
            for what, port in ports:
                if port is None or not 1 <= port <= 65535:
                    self.error(where, f"settings.{what} must be a port from 1 to 65535.")
                    continue
                if port in seen:
                    fixed = ("epmd", "distribution")
                    first, second = (seen[port], what) if what in fixed else (what, seen[port])
                    label = lambda w: f"Erlang's {w} port, which the role keeps" if w in fixed else f"settings.{w}"
                    self.error(where, f"{label(first)} is {port}, the same as {label(second)}.")
                seen.setdefault(port, what)
            self.check_rabbitmq_plugins(where, host, plugins)
            plain = dict(ports).get("port")
            management = dict(ports).get("management.port")
            # Every listener that isn't TLS, with what it speaks.
            cleartext = {p: "plain AMQP" if what == "port" else f"{what.split('.')[0]} without TLS"
                         for what, p in ports if what == "port" or (what.endswith(".port") and
                                                                     what.split(".")[0] in RABBITMQ_PLUGINS)}
            for entry in host.get("expose") or []:
                if not isinstance(entry, dict):
                    continue
                port = _int(entry.get("port"))
                if port in cleartext:
                    tls_key = "tls_port" if port == plain else \
                        next(w for w, p in ports if p == port).replace(".port", ".tls_port")
                    self.warn(where, f"port {port}, {cleartext[port]}, is forwarded out of the network: passwords "
                                     f"cross the wire in clear. Forward {tls_key} instead" +
                                     ("." if pki == "openbao" else ", which needs the network's OpenBao PKI."))
                if management and port == management and not entry.get("from"):
                    self.warn(where, f"port {management}, the management UI, is forwarded without from:, so "
                                     "anything that reaches the router can try its logins. Limit it, or use a "
                                     "proxy: route.")
            self.check_rabbitmq_users(where, host.get("settings") if isinstance(host.get("settings"), dict) else {})
            self.check_rabbitmq_ldap(where, host.get("settings") if isinstance(host.get("settings"), dict) else {})
            # From another network, through a transit gateway or upstream.
            hid = host_id(net["name"], host.get("name"))
            for other_net, others in self.hosts_by_network.items():
                for other in others:
                    for entry in other.get("reach") or []:
                        if isinstance(entry, dict) and entry.get("host") == hid and plain \
                                and _int(entry.get("port")) == plain:
                            self.warn(where, f"{other_net}.{other.get('name')} reaches port {plain}, plain AMQP, from "
                                             "another network: its passwords cross in clear. Have it use tls_port.")

    def check_rabbitmq_plugins(self, where, host, plugins):
        """plugins: (docs/plans/completed/RABBITMQ.md, 3.2): names from the allowed
        list, once each; check_cluster keeps them to the first node. A
        plugin's own block, set for a plugin the cluster doesn't run, does
        nothing."""
        settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
        given = settings.get("plugins", [])
        if not isinstance(given, list):
            self.error(where, "settings.plugins must be a list of plugin names.")
            given = []
        seen = set()
        for name in given:
            if name not in RABBITMQ_PLUGINS:
                self.error(where, f"settings.plugins: {name!r} isn't one the role runs: "
                                  f"{', '.join(RABBITMQ_PLUGINS)}.")
            elif name in seen:
                self.error(where, f"settings.plugins lists {name} twice.")
            seen.add(name)
        # RabbitMQ would run these itself, on every interface, with nothing
        # opening or expecting their ports.
        for web, needs in (("web_mqtt", "mqtt"), ("web_stomp", "stomp")):
            if web in seen and needs not in seen:
                self.error(where, f"settings.plugins lists {web} but not {needs}, which it runs on: add {needs}.")
        for name, spec in RABBITMQ_PLUGINS.items():
            block = settings.get(name)
            if block is None:
                continue
            if not isinstance(block, dict) or any(k not in ("port", "tls_port") for k in block) \
                    or "port" not in spec:
                self.error(where, f"settings.{name} takes only port and tls_port." if "port" in spec else
                                  f"settings.{name}: the {name} plugin has no listeners to set.")
                continue
            if name not in plugins:
                self.warn(where, f"settings.{name} is set, but its cluster's plugins don't list {name}, "
                                 "so it does nothing.")
            elif not any(rabbitmq_plugin_ports(host, name).values()):
                self.error(where, f"settings.{name} turns off both its listeners; take {name} out of plugins instead.")

    def check_rabbitmq_ldap(self, where, settings):
        """auth: and ldap: (docs/plans/completed/RABBITMQ.md, 3.3). check_services
        checks ldap.host offers ldap; check_cluster keeps both to the first
        node."""
        auth = settings.get("auth", "internal")
        if auth not in ("internal", "ldap"):
            self.error(where, f"settings.auth must be internal or ldap, not {auth!r}.")
            return
        ldap = settings.get("ldap")
        if ldap is None:
            if auth == "ldap":
                self.error(where, "auth is ldap, so settings.ldap.host must name a host that offers ldap.")
            return
        if not isinstance(ldap, dict):
            self.error(where, "settings.ldap must be a mapping: {host, group, vhost, management_group}.")
            return
        for key in ldap:
            if key not in ("host",) + tuple(RABBITMQ_LDAP_DEFAULTS):
                self.error(where, f"settings.ldap has {key!r}; it takes host, {', '.join(RABBITMQ_LDAP_DEFAULTS)}.")
        if auth != "ldap":
            self.warn(where, "settings.ldap is set, but auth isn't ldap, so it does nothing.")
            return
        if not ldap.get("host"):
            self.error(where, "auth is ldap, so settings.ldap.host must name a host that offers ldap.")
        elif "." in str(ldap.get("host")):
            self.warn(where, f"settings.ldap.host {ldap.get('host')} is on another network: LDAP logins are "
                             "plain, so users' passwords cross the transit gateway or the upstream in clear.")
        for key in ("group", "management_group"):
            value = ldap.get(key, RABBITMQ_LDAP_DEFAULTS[key])
            if (value or key == "group") and not (isinstance(value, str) and RABBITMQ_LDAP_GROUP_RE.match(value)):
                self.error(where, f"settings.ldap.{key} must be a group's name: letters, digits, '.', '_' and '-'.")
        vhosts = settings.get("vhosts") if isinstance(settings.get("vhosts"), list) else []
        vhost = ldap.get("vhost", "/")
        if vhost != "/" and vhost not in vhosts:
            self.error(where, f"settings.ldap.vhost {vhost!r} isn't / or one of settings.vhosts.")

    def check_rabbitmq_users(self, where, settings):
        """vhosts: and users: (docs/plans/completed/RABBITMQ.md, 3.1). Only the first
        node sets them; check_cluster refuses them on the others."""
        vhosts = settings.get("vhosts", [])
        if not isinstance(vhosts, list):
            self.error(where, "settings.vhosts must be a list of vhost names.")
            vhosts = []
        known = {"/"}
        for vhost in vhosts:
            if vhost == "/":
                self.error(where, "settings.vhosts lists /, which every node has already; leave it out.")
            elif not (isinstance(vhost, str) and RABBITMQ_VHOST_RE.match(vhost)):
                self.error(where, f"settings.vhosts: {vhost!r} must be 1 to 64 letters, digits, '_', '.' and '-', "
                                  "starting with a letter or digit.")
            elif vhost in known:
                self.error(where, f"settings.vhosts lists {vhost} twice.")
            known.add(vhost)
        users = settings.get("users", [])
        if not isinstance(users, list):
            self.error(where, "settings.users must be a list of {name, vhost, configure, write, read, tags}.")
            return
        names, keys = set(), {}
        for i, user in enumerate(users):
            at = f"settings.users[{i}]"
            if not isinstance(user, dict):
                self.error(where, f"{at} must be a mapping: {{name, vhost, configure, write, read, tags}}.")
                continue
            for key in user:
                if key not in RABBITMQ_USER_KEYS:
                    self.error(where, f"{at} has {key!r}; a user takes {', '.join(RABBITMQ_USER_KEYS)}.")
            name = user.get("name")
            if not (isinstance(name, str) and RABBITMQ_NAME_RE.match(name)):
                self.error(where, f"{at}.name must be 1 to 64 letters, digits, '_' and '-', not {name!r}.")
                continue
            at = f"settings.users {name}"
            if name == "guest":
                self.error(where, f"{at}: guest is RabbitMQ's own default user, which the role removes; "
                                  "use another name.")
            if name in names:
                self.error(where, f"settings.users lists {name} twice.")
            names.add(name)
            key = _rabbitmq_secret_key(name)
            if key in keys and keys[key] != name:
                self.error(where, f"settings.users {keys[key]} and {name} would share the password "
                                  f"{key}; rename one.")
            keys.setdefault(key, name)
            vhost = user.get("vhost", "/")
            if vhost not in known:
                self.error(where, f"{at}: vhost {vhost!r} isn't / or one of settings.vhosts.")
            for perm in ("configure", "write", "read"):
                value = user.get(perm, ".*")
                if not isinstance(value, str):
                    self.error(where, f"{at}.{perm} must be a regular expression, as text ('' for none).")
                    continue
                try:
                    re.compile(value)
                except re.error as e:
                    self.error(where, f"{at}.{perm} {value!r} isn't a regular expression: {e}.")
            tags = user.get("tags", [])
            if not isinstance(tags, list) or any(t not in RABBITMQ_USER_TAGS for t in tags):
                self.error(where, f"{at}.tags must be a list of {', '.join(RABBITMQ_USER_TAGS)}.")
            elif "administrator" in tags:
                self.warn(where, f"{at} is an administrator: it can change every user, vhost and permission, "
                                 "which the next deploy then puts back. The role's admin login is there already.")

    def check_kafka(self, net, hosts):
        """kafka hosts (docs/plans/completed/KAFKA.md, 1.1): roles, node_id, heap,
        ports that differ, and forwards of only the EXTERNAL listener, which
        is the one that advertises the router's address."""
        own = self.hosts_by_network.get(net["name"], [])
        pki = _resolve_security(net["name"], net["security"],
                                next((h.get("name") for h in own if h.get("type") == "openbao"), None))["pki"]["provider"]
        for host in hosts:
            if host.get("type") != "kafka":
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
            roles = settings.get("roles", KAFKA_DEFAULTS["roles"])
            if not isinstance(roles, list) or not roles or any(r not in KAFKA_ROLES for r in roles) \
                    or len(set(roles)) != len(roles):
                self.error(where, "settings.roles must list broker, controller or both, each once.")
            elif ("controller" not in roles or "broker" not in roles) and not settings.get("join") \
                    and not any(_cluster_settings(o).get("join") == host.get("name") for o in hosts
                                if o.get("type") == "kafka"):
                # A node alone is its own cluster: it needs both.
                missing = "controller" if "controller" not in roles else "broker"
                self.error(where, f"settings.roles has no {missing}, and a node alone must be both: its cluster "
                                  f"would have no {missing}.")
            if settings.get("join") and "node_id" not in settings:
                self.error(where, "settings.node_id is needed on a node that joins a cluster: each node's ID is its "
                                  "own, and Kafka keeps it in the node's logs.")
            node_id = settings.get("node_id", KAFKA_DEFAULTS["node_id"])
            if isinstance(node_id, bool) or not isinstance(node_id, int) or not 0 <= node_id <= KAFKA_MAX_NODE_ID:
                self.error(where, f"settings.node_id must be a whole number from 0 to {KAFKA_MAX_NODE_ID}.")
            heap = settings.get("heap", KAFKA_DEFAULTS["heap"])
            if not isinstance(heap, str) or not KAFKA_HEAP_RE.match(heap):
                self.error(where, f"settings.heap must be a size such as 512m or 1g, not {heap!r}.")
            if not settings.get("join"):
                self.check_kafka_users(where, settings, sum(
                    1 for o in hosts if o.get("type") == "kafka"
                    and (o is host or _cluster_settings(o).get("join") == host.get("name"))
                    and "broker" in (_cluster_settings(o).get("roles") or KAFKA_DEFAULTS["roles"])))
            exposed = kafka_exposed(host)
            ports = kafka_ports(host, exposed)
            seen = {}
            for what, port in ports:
                if port is None or not 1 <= port <= 65535:
                    self.error(where, f"settings.{what} must be a port from 1 to 65535.")
                    continue
                if port in seen:
                    self.error(where, f"settings.{what} is {port}, the same as settings.{seen[port]}.")
                seen.setdefault(port, what)
            named = dict(kafka_ports(host, True))
            for entry in host.get("expose") or []:
                if not isinstance(entry, dict):
                    continue
                port = _int(entry.get("port"))
                other = next((w for w in ("port", "internal_port", "controller_port") if named.get(w) == port), None)
                if other:
                    self.error(where, f"expose entry {entry.get('name') or port} forwards settings.{other} ({port}), "
                                      "but Kafka hands clients the addresses its listeners advertise, and only "
                                      f"external_port ({named['external_port']}) advertises the router's. "
                                      "Forward external_port instead.")
                elif port == named["external_port"] and not entry.get("from"):
                    self.warn(where, f"external_port {port} is forwarded without from:, so anything that reaches the "
                                     "router can try its logins. Limit it to the addresses that need it.")
            if pki != "openbao":
                hid = host_id(net["name"], host.get("name"))
                reached = exposed or any(isinstance(e, dict) and e.get("host") == hid
                                         for others in self.hosts_by_network.values() for o in others
                                         for e in (o.get("reach") or []))
                if reached:
                    self.warn(where, "the network has no OpenBao PKI, so its listeners are SASL_PLAINTEXT, and it's "
                                     "reached from outside the network: SCRAM keeps passwords off the wire, but "
                                     "messages cross it in clear.")
        # Clusters (phase 2): node IDs differ, and there's a broker and a
        # controller. Joins naming the wrong host are check_clusters'.
        clusters = {}
        for host in hosts:
            if host.get("type") == "kafka":
                clusters.setdefault(_cluster_settings(host).get("join") or host.get("name"), []).append(host)
        for first, nodes in clusters.items():
            if len(nodes) < 2:
                continue
            ids = {}
            for node in nodes:
                node_id = _cluster_settings(node).get("node_id", KAFKA_DEFAULTS["node_id"])
                if node_id in ids:
                    self.error(f"host {node.get('name')} (network {net['name']})",
                               f"settings.node_id {node_id} is also {ids[node_id]}'s, in the same cluster.")
                ids.setdefault(node_id, node.get("name"))
            # A client is sent to every broker's advertised address: from
            # outside, all of them or none (2.4).
            brokers = [n for n in nodes if "broker" in (_cluster_settings(n).get("roles") or KAFKA_DEFAULTS["roles"])]
            exposed = [n.get("name") for n in brokers if kafka_exposed(n)]
            if exposed and len(exposed) != len(brokers):
                missing = ", ".join(n.get("name") for n in brokers if n.get("name") not in exposed)
                self.error(f"host {first} (network {net['name']})",
                           f"its Kafka cluster's brokers {', '.join(exposed)} have an expose: of external_port, but "
                           f"{missing} don't. A client outside the network is sent to every broker, and can't reach "
                           "those: expose each broker's external_port on its own wan_port, or none.")
            if pki != "openbao":
                self.warn(f"host {first} (network {net['name']})",
                          "the network has no OpenBao PKI, so its Kafka cluster's nodes log in to each other's "
                          "CONTROLLER listener with the admin's password in clear (PLAIN, as SCRAM can't work "
                          "before the quorum has its metadata). Only the cluster's nodes reach that port.")
            for role in KAFKA_ROLES:
                if not any(role in (_cluster_settings(n).get("roles") or KAFKA_DEFAULTS["roles"]) for n in nodes):
                    self.error(f"host {first} (network {net['name']})",
                               f"its Kafka cluster has no {role}: give one of its nodes roles with {role}.")

    def check_kafka_topics(self, where, settings, brokers):
        """A first node's topics (docs/plans/completed/KAFKA.md, 3.2): names, counts,
        replicas no more than the cluster's brokers, config keys."""
        topics = settings.get("topics")
        if topics is None:
            return
        if not isinstance(topics, list):
            self.error(where, "settings.topics must be a list.")
            return
        seen = set()
        for i, topic in enumerate(topics):
            at = f"settings.topics[{i}]"
            if not isinstance(topic, dict):
                self.error(where, f"{at} must be a mapping with name, partitions, replication_factor and config.")
                continue
            unknown = sorted(set(topic) - KAFKA_TOPIC_KEYS)
            if unknown:
                self.error(where, f"{at} has {', '.join(unknown)}; it takes {', '.join(sorted(KAFKA_TOPIC_KEYS))}.")
            name = topic.get("name")
            if not isinstance(name, str) or not KAFKA_TOPIC_RE.match(name) or name in (".", ".."):
                self.error(where, f"{at}.name must be 1 to 249 letters, digits, '.', '_' and '-'.")
            elif name.startswith("__") or name == "nixlab-verify":
                self.error(where, f"{at}.name {name} is Kafka's own or the deploy's; pick another.")
            elif name in seen:
                self.error(where, f"settings.topics names {name} twice.")
            seen.add(name)
            for key in ("partitions", "replication_factor"):
                value = topic.get(key)
                if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
                    self.error(where, f"{at}.{key} must be a whole number, at least 1.")
            rf = topic.get("replication_factor")
            if isinstance(rf, int) and not isinstance(rf, bool) and brokers and rf > brokers:
                self.error(where, f"{at}.replication_factor is {rf}, more than the cluster's {brokers} broker(s): "
                                  "Kafka can't place the replicas.")
            config = topic.get("config")
            if config is not None and not isinstance(config, dict):
                self.error(where, f"{at}.config must be a mapping of topic configs, such as retention.ms.")
            for key, value in (config or {}).items() if isinstance(config, dict) else ():
                if not KAFKA_TOPIC_CONFIG_RE.match(str(key)):
                    self.error(where, f"{at}.config: {key!r} isn't a topic config's name.")
                elif isinstance(value, (dict, list)) or value is None:
                    self.error(where, f"{at}.config.{key} must be a value, not {type(value).__name__}.")
                elif isinstance(value, str) and re.search(r"\$\{[A-Za-z0-9_]+:", value):
                    self.error(where, f"{at}.config.{key}: Kafka's config providers would read a file into a "
                                      "value written ${provider:...}; write the value.")

    def check_kafka_users(self, where, settings, brokers=0):
        """A first node's users and ACLs (docs/plans/completed/KAFKA.md, 3.1)."""
        users = settings.get("users")
        if users is not None and not isinstance(users, list):
            self.error(where, "settings.users must be a list of user names.")
            users = []
        seen, keys = set(), {}
        for user in users or []:
            if not isinstance(user, str) or not KAFKA_NAME_RE.match(user):
                self.error(where, f"settings.users: {user!r} must be 1 to 64 letters, digits, '_' and '-'.")
                continue
            if user in ("admin", "app"):
                self.error(where, f"settings.users can't name {user}: "
                                  + ("it is the cluster's super user, from its secrets." if user == "admin" else
                                     "in acls it means the app user (KAFKA_USER in the secrets), whatever its name."))
            if user in seen:
                self.error(where, f"settings.users names {user} twice.")
            seen.add(user)
            key = "KAFKA_USER_" + _secret_slug(user) + "_PASSWORD"
            if key in keys and keys[key] != user:
                self.error(where, f"settings.users {keys[key]} and {user} would share the secret {key}; rename one.")
            keys.setdefault(key, user)
        self.check_kafka_topics(where, settings, brokers)
        acls = settings.get("acls")
        if acls is not None and not isinstance(acls, list):
            self.error(where, "settings.acls must be a list.")
            return
        for i, acl in enumerate(acls or []):
            at = f"settings.acls[{i}]"
            if not isinstance(acl, dict):
                self.error(where, f"{at} must be a mapping with user, resource, name and operations.")
                continue
            unknown = sorted(set(acl) - KAFKA_ACL_KEYS)
            if unknown:
                self.error(where, f"{at} has {', '.join(unknown)}; it takes {', '.join(sorted(KAFKA_ACL_KEYS))}.")
            if acl.get("user") not in seen and acl.get("user") != "app":
                self.error(where, f"{at}.user is {acl.get('user')!r}, which isn't one of settings.users "
                                  "(or app, for the app user).")
            resource = acl.get("resource")
            if resource not in KAFKA_ACL_RESOURCES:
                self.error(where, f"{at}.resource must be one of {', '.join(KAFKA_ACL_RESOURCES)}.")
                continue
            if resource == "cluster":
                if acl.get("name") is not None or acl.get("pattern") is not None:
                    self.error(where, f"{at}: the cluster resource has no name or pattern.")
            elif not isinstance(acl.get("name"), str) or not acl.get("name"):
                self.error(where, f"{at}.name must name the {resource.replace('_', ' ')}, or start it with "
                                  "pattern: prefixed ('*' for every one).")
            if acl.get("pattern", "literal") not in ("literal", "prefixed"):
                self.error(where, f"{at}.pattern must be literal or prefixed.")
            ops = acl.get("operations")
            if not isinstance(ops, list) or not ops:
                self.error(where, f"{at}.operations must list one or more of {', '.join(KAFKA_ACL_RESOURCES[resource])}.")
                continue
            bad = [o for o in ops if o not in KAFKA_ACL_RESOURCES[resource]]
            if bad:
                self.error(where, f"{at}.operations: {', '.join(map(str, bad))} can't be used on a {resource} "
                                  f"(it takes {', '.join(KAFKA_ACL_RESOURCES[resource])}).")

    def check_spark_s3(self, where, s3):
        """A master's s3: (docs/plans/SPARK.md, 3.1): a host that offers s3
        (check_services checks that), or an endpoint; and a bucket."""
        if not isinstance(s3, dict):
            self.error(where, "settings.s3 must be a mapping: {host, bucket} or {endpoint, bucket}.")
            return
        if ("host" in s3) == ("endpoint" in s3):
            self.error(where, "settings.s3 needs one of host (a host that offers s3, such as a garage) or endpoint "
                              "(an S3 URL), not both or neither.")
        if "endpoint" in s3 and not (isinstance(s3["endpoint"], str) and SPARK_S3_ENDPOINT_RE.match(s3["endpoint"])):
            self.error(where, f"settings.s3.endpoint must be an http:// or https:// URL with no path, not "
                              f"{s3['endpoint']!r}.")
        bucket = s3.get("bucket")
        if not (isinstance(bucket, str) and SPARK_S3_BUCKET_RE.match(bucket)):
            self.error(where, f"settings.s3.bucket must be a bucket name (3 to 63 lowercase letters, digits, '.' "
                              f"and '-'), not {bucket!r}.")

    def spark_s3_elsewhere(self, net, s3):
        """(ref, port) of an s3.host on another network, whose hosts that
        read and write there each need a reach: entry; else None."""
        ref = s3.get("host") if isinstance(s3, dict) else None
        if not isinstance(ref, str) or "." not in ref:
            return None
        network, _, name = ref.rpartition(".")
        target = next((h for h in self.hosts_by_network.get(network, []) if h.get("name") == name), None)
        offer = type_offers((target or {}).get("type")).get("s3")
        if target is None or offer is None or network == net["name"]:
            return None
        return ref, (_int(_setting(target, offer["port"])) if offer.get("port") else None)

    def warn_spark_s3_reach(self, net, nodes, ref, port, why):
        """Each of nodes without a reach: entry for the S3 host ref."""
        for node in nodes:
            if not any(isinstance(e, dict) and e.get("host") == ref and _int(e.get("port")) == port
                       for e in node.get("reach") or []):
                self.warn(f"host {node.get('name')} (network {net['name']})",
                          f"{why}. Add {{host: {ref}, port: {port}}} to its reach:, as on the host whose "
                          "settings.s3 it is.")

    def check_spark_s3_reach(self, net, master, hosts):
        """Every host of the cluster reads and writes S3, not only the
        master: with s3.host on another network, each needs a reach: entry
        for it (the master's own use is checked like any service's)."""
        elsewhere = self.spark_s3_elsewhere(net, master["settings"]["s3"])
        if elsewhere is None:
            return
        ref, port = elsewhere
        nodes = [n for n in hosts if n is not master and _cluster_settings(n).get("cluster") == master.get("name")]
        self.warn_spark_s3_reach(net, nodes, ref, port,
                                 f"its Spark cluster's storage is {ref} (its master {master.get('name')}'s "
                                 "settings.s3), and its executors read and write there too")

    def check_spark_connect(self, net, where, host, master, hosts):
        """A driver host's Spark Connect server (docs/plans/SPARK.md, 2.1):
        a version that ships it, and TLS for a token. master is None for a
        driver on Kubernetes, whose version is its own."""
        if spark_on_kubernetes(host):
            version = str(_cluster_settings(host).get("version", SPARK_DEFAULTS["spark_master"]["version"]))
            if version not in SPARK_CONNECT_VERSIONS:
                self.error(where, f"settings.connect needs Spark {' or '.join(SPARK_CONNECT_VERSIONS)}, but its "
                                  f"settings.version is {version}: Spark {version}'s package has no Connect server.")
        version = str(_cluster_settings(master or {}).get("version", SPARK_DEFAULTS["spark_master"]["version"]))
        if master is not None and version not in SPARK_CONNECT_VERSIONS:
            self.error(where, f"settings.connect needs Spark {' or '.join(SPARK_CONNECT_VERSIONS)}, but its cluster "
                              f"runs {version} (its master {master.get('name')}'s settings.version): Spark {version}'s "
                              "package has no Connect server.")
        auth = _cluster_settings(host)["connect"].get("auth")
        own = self.hosts_by_network.get(net["name"], [])
        pki = _resolve_security(net["name"], net["security"],
                                next((h.get("name") for h in own if h.get("type") == "openbao"), None))["pki"]
        if auth == "token" and pki["provider"] != "openbao":
            self.error(where, "settings.connect.auth is token, but PySpark only sends a token over TLS, and network "
                              f"{net['name']} has no OpenBao PKI to give this host a certificate. Use auth: none, "
                              "and limit who reaches the port, or give the network a PKI.")
        port = _int(_cluster_settings(host)["connect"].get("port", SPARK_CONNECT_DEFAULT_PORT))
        for entry in host.get("expose") or []:
            if isinstance(entry, dict) and _int(entry.get("port")) == port and not entry.get("from"):
                self.warn(where, f"port {port}, its Spark Connect server, is forwarded without from:, so anything "
                                 "that reaches the router can try it" +
                                 (", and with connect.auth none, run jobs on the cluster" if spark_connect_auth(
                                     host, pki["provider"]) == "none" else "") +
                                 ". Limit it to the machines that use it.")
        # A Connect driver in the DMZ still drives the cluster on the LAN:
        # it reaches the master and each worker's executors through its
        # router, which needs a reach: entry for each port.
        if master is None or host.get("zone", "lan") == master.get("zone", "lan"):
            return
        # The master's port, and its UI's, where the deploy's check asks for
        # alive workers.
        needed = [(master.get("name"), _int(_cluster_settings(master).get(key, SPARK_DEFAULTS["spark_master"][key])))
                  for key in ("port", "ui_port")]
        for worker in hosts:
            if worker.get("type") == "spark_worker" and _cluster_settings(worker).get("cluster") == master.get("name"):
                for what, first, last in spark_port_ranges(worker, master):
                    if what == "max_executors":
                        needed += [(worker.get("name"), p) for p in range(first, last + 1)]
        have = {(e.get("host"), _int(e.get("port"))) for e in host.get("reach") or []
                if isinstance(e, dict) and e.get("proto", "tcp") == "tcp"}
        missing = [(h, p) for h, p in needed if (h, p) not in have]
        if missing:
            listed = ", ".join(f"{{host: {h}, port: {p}}}" for h, p in missing)
            self.warn(where, f"its Spark Connect server is in zone {host.get('zone', 'lan')}, and its cluster's master "
                             f"{master.get('name')} in {master.get('zone', 'lan')}: it reaches the master and each "
                             "worker's executors through the router, so its jobs hang without a reach: entry for "
                             f"each, and its deploy asks the master's UI for workers. Add to its reach: {listed}.")

    def check_spark_kubernetes(self, net, where, host, by_name):
        """A Spark driver's manager (docs/plans/SPARK.md, phase 5): with
        kubernetes, the first server of a k3s cluster on this network, in
        its zone and release; without, none of the settings only
        Kubernetes has. Whether
        cluster: names a host offering kubernetes-api is check_services'."""
        settings = _cluster_settings(host)
        if not spark_on_kubernetes(host):
            if "version" in settings:
                self.error(where, "settings.version is only for manager: kubernetes. A standalone driver runs its "
                                  "master's settings.version: remove it here.")
            return
        name = str(host.get("name") or "")
        if len(name) > 63 - len(SPARK_KUBERNETES_ACCOUNT_PREFIX):
            self.error(where, f"its name is {len(name)} characters, and its service account on the k3s cluster, "
                              f"{SPARK_KUBERNETES_ACCOUNT_PREFIX}{name}, may be 63 at most: give it a name of "
                              f"{63 - len(SPARK_KUBERNETES_ACCOUNT_PREFIX)} or fewer.")
        ref = settings.get("cluster")
        if ref is None:
            self.error(where, "settings.cluster must name the first server of the k3s cluster its executors run "
                              f"on: a k3s_server on network {net['name']}.")
        elif isinstance(ref, str) and "." in ref:
            self.error(where, f"settings.cluster is '{ref}': a driver's k3s cluster is on its own network, as its "
                              "deploy reads its service account's token there and its executors connect back to "
                              f"it on many ports. Name a k3s_server of network {net['name']} by its bare name.")
        target = by_name.get(ref) if isinstance(ref, str) else None
        if target is not None and target.get("type") == "k3s_server":
            first_name = _cluster_settings(target).get("join")
            first = by_name.get(first_name) if first_name else target
            if first_name:
                self.error(where, f"settings.cluster is '{ref}', which joins {first_name}. Name the cluster's "
                                  "first server instead: it ships Spark's namespace and service accounts.")
            if first is not None:
                if host.get("zone", "lan") != first.get("zone", "lan"):
                    self.error(where, f"it is in zone {host.get('zone', 'lan')}, but its k3s cluster's first server "
                                      f"{first.get('name')} is in zone {first.get('zone', 'lan')}. It reaches its executors' "
                                      "pods through that server, which must be on its own subnet, and they connect "
                                      "back to it on many ports.")
                release, theirs = self.host_release(net["name"], host), self.host_release(net["name"], first)
                if release and theirs and release != theirs:
                    self.error(where, f"its template is release {release}, but its k3s cluster's first server "
                                      f"{first.get('name')} is on {theirs}. Its executors' image is built on the "
                                      "cluster's nodes from their release, and must run the driver's Spark and "
                                      "Python: move them to one release.")
        if "s3" in settings:
            # Its own (decision 18): it has no master to follow.
            self.check_spark_s3(where, settings["s3"])
            elsewhere = self.spark_s3_elsewhere(net, settings["s3"])
            first = by_name.get(ref) if isinstance(ref, str) else None
            if elsewhere and first is not None and first.get("type") == "k3s_server":
                # Executors in pods reach S3 from their node's address, as
                # flannel masquerades them.
                cluster = first.get("name")
                nodes = [first] + [h for h in by_name.values() if h is not first and (
                    (h.get("type") == "k3s_agent" and _cluster_settings(h).get("cluster") == cluster)
                    or (h.get("type") == "k3s_server" and _cluster_settings(h).get("join") == cluster))]
                nodes = [h for h in nodes if h.get("type") == "k3s_agent"
                         or _cluster_settings(h).get("workloads", True) is not False]
                self.warn_spark_s3_reach(net, nodes, elsewhere[0], elsewhere[1],
                                         f"Spark driver {host.get('name')}'s storage is {elsewhere[0]} (its "
                                         "settings.s3), and its executors' pods here read and write there, "
                                         "from this node's address")

    def check_jupyter(self, net, hosts):
        """jupyter hosts (docs/plans/completed/JUPYTER.md): kernels with unique names
        and package lists, and the hub reached only through the proxy."""
        for host in hosts:
            if host.get("type") != "jupyter":
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            settings = _cluster_settings(host)
            kernels = settings.get("kernels", JUPYTER_DEFAULT_KERNELS)
            for kernel in kernels if isinstance(kernels, list) else []:
                if isinstance(kernel, dict) and isinstance(kernel.get("spark"), dict) \
                        and "pyspark" in (kernel.get("packages") or []):
                    self.warn(where, f"kernel {kernel.get('name')} lists pyspark, but its spark: gives it PySpark's "
                                     "Connect client at its cluster's version; the pin's pyspark is another version. "
                                     "Remove it from packages.")
            if not isinstance(kernels, list) or not kernels:
                self.error(where, "settings.kernels must be a list of kernels, each with a name and packages.")
                kernels = []
            names = set()
            for i, kernel in enumerate(kernels):
                label = f"settings.kernels[{i}]"
                if not isinstance(kernel, dict):
                    self.error(where, f"{label} must be a mapping with name and packages.")
                    continue
                name = kernel.get("name")
                if not isinstance(name, str) or not JUPYTER_KERNEL_RE.match(name):
                    self.error(where, f"{label}.name must be lowercase letters, digits, '-' and '_', starting with "
                                      f"a letter or digit, not {name!r}.")
                elif name in JUPYTER_RESERVED_KERNELS:
                    self.error(where, f"{label}.name {name} is Jupyter's own name for the Python it runs on, "
                                      "which would be used instead; pick another, such as data.")
                elif name in names:
                    self.error(where, f"{label}.name {name} is used by another kernel.")
                else:
                    names.add(name)
                packages = kernel.get("packages")
                if not isinstance(packages, list):
                    self.error(where, f"{label}.packages must be a list of python3Packages names (it may be empty).")
                    continue
                for package in packages:
                    if not isinstance(package, str) or not JUPYTER_PACKAGE_RE.match(package):
                        self.error(where, f"{label}.packages: {package!r} isn't a python3Packages name.")
                if "pyspark" in packages:
                    self.warn(where, f"{label}.packages has pyspark: the pin's is newer than its Spark, so a kernel "
                                     "gets Spark's own through spark: (docs/plans/completed/JUPYTER.md, phase 2).")
            ldap = settings.get("ldap") if isinstance(settings.get("ldap"), dict) else {}
            if settings.get("auth") == "ldap" and not ldap.get("host"):
                self.error(where, "auth is ldap, so settings.ldap.host must name a host that offers ldap.")
            elif settings.get("auth") == "ldap" and "." in str(ldap.get("host")):
                self.warn(where, f"settings.ldap.host {ldap.get('host')} is on another network: LDAP logins are "
                                 "plain, so users' passwords cross the transit gateway or the upstream in clear.")
            local_users = settings.get("local_users") or []
            if not isinstance(local_users, list):
                self.error(where, "settings.local_users must be a list of user names.")
                local_users = []
            keys = {}
            for user in local_users:
                if not isinstance(user, str) or not re.match(r"^[a-z_][a-z0-9_-]{0,31}$", user) \
                        or user in ("root", "admin", "nobody", "jupyterhub"):
                    self.error(where, f"settings.local_users: {user!r} must be a user name (lowercase letters, digits, "
                                      "'-' and '_') the VM doesn't already have (root, admin).")
                    continue
                key = re.sub(r"[^A-Z0-9]", "_", user.upper())
                if key in keys:
                    self.error(where, f"settings.local_users: {keys[key]} and {user} would share a password.")
                keys[key] = user
            limits = settings.get("limits") if isinstance(settings.get("limits"), dict) else {}
            if limits.get("memory") and not re.match(r"^[1-9][0-9]*[KMGT]$", str(limits["memory"])):
                self.error(where, f"settings.limits.memory must be a size such as 4G, not {limits['memory']!r}.")
            if limits.get("idle") and not re.match(r"^[1-9][0-9]*[smhd]$", str(limits["idle"])):
                self.error(where, f"settings.limits.idle must be a time such as 1h or 30m, not {limits['idle']!r}.")
            if ldap.get("group") and not re.match(r"^[A-Za-z0-9_.-]+$", str(ldap.get("group"))):
                self.error(where, "settings.ldap.group must be a group's name: letters, digits, '.', '_' and '-'.")
            port = _int(settings.get("port", JUPYTER_DEFAULT_PORT))
            for entry in host.get("expose") or []:
                if isinstance(entry, dict) and _int(entry.get("port")) == port:
                    self.error(where, f"expose: port {port} is the hub's plain HTTP, which carries passwords. "
                                      "Reach it from outside with an external proxy: route instead.")
            if not host.get("proxy"):
                self.warn(where, "it has no proxy: route, and its hub only takes connections from the network's "
                                 "proxy, so nothing can reach it.")

    def check_workstation_tools(self, where, settings):
        """A workstation's settings.tools, checked by workstation.py as its
        deploy checks them (docs/plans/GITHUB-TOOLS.md, decision 11): as
        warnings, so one workstation's mistake doesn't stop saving the file
        or deploying the network's other hosts. Its own deploy still stops."""
        if "tools" in settings:
            for problem in _workstation_module().workstation_tools_errors(settings["tools"]):
                self.warn(where, problem)

    def check_workstation_gitea(self, net, hosts):
        """The Gitea a workstation's tools come from (docs/plans/GITHUB-TOOLS.md,
        "Gitea servers"; check_services says whether it exists and offers
        git): on its own network or its upstream (decision 15), serving
        HTTPS to it (decision 14), with a certificate it trusts, and from
        the upstream through a reach: entry."""
        def own_bao(name):
            return next((h.get("name") for h in self.hosts_by_network.get(name, []) if h.get("type") == "openbao"),
                        None)
        for host in hosts:
            if host.get("type") != "workstation":
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            for use in _workstation_uses(host):
                ref, at = use["ref"], f"settings.{use['setting']}"
                if ref is None:
                    giteas = [h for h in hosts if offering(h.get("type"), "git")]
                    if len(giteas) != 1:
                        continue
                    network, target = net["name"], giteas[0]
                elif not isinstance(ref, str) or not ref:
                    continue
                else:
                    network, _, name = ref.rpartition(".") if "." in ref else (net["name"], "", ref)
                    if network not in (net["name"], net.get("upstream")):
                        self.error(where, f"{at} is '{ref}': a workstation installs tools from a gitea on its own "
                                          "network" + (f", or on its upstream ({net['upstream']}) through a reach: "
                                                       "entry" if net.get("upstream") else "") + ".")
                        continue
                    target = next((h for h in self.hosts_by_network.get(network, []) if h.get("name") == name), None)
                if target is None or not offering(target.get("type"), "git"):
                    continue
                label = f"{network}.{target.get('name')}"
                port = _int(_setting(target, "http_port")) or DEFAULT_GITEA_HTTP_PORT
                tnet = self.networks.get(network) or net
                same = network == net["name"]
                route = same and any(isinstance(p, dict) and _int(p.get("port")) == port
                                     for p in target.get("proxy") or [])
                tpki = _resolve_security(network, tnet.get("security"), own_bao(network))["pki"]
                wpki = _resolve_security(net["name"], net.get("security"), own_bao(net["name"]))["pki"]
                serves_https = (tnet.get("type") == "home" and tpki["provider"] == "openbao"
                                and _setting(target, "https") is not False)
                if not route and not serves_https:
                    self.error(where, f"{at}: {label} serves Gitea over plain HTTP"
                                      + ("" if same else " to other networks")
                                      + ", so downloads and any token would cross in clear. "
                                      + (f"Give it a proxy: route for port {port}, or put it" if same else "Use one")
                                      + " on a home network with an OpenBao PKI, with its settings.https on.")
                    continue
                if not route and (wpki["provider"] != "openbao" or wpki.get("instance") != tpki.get("instance")):
                    self.warn(where, f"{at}: {label}'s certificate is from {tpki.get('instance')}'s PKI, which "
                                     "this network doesn't use, so the workstation won't trust it and its deploy "
                                     f"will stop. Set this network's security.pki to {tpki.get('instance')}.")
                if not same and not any(isinstance(e, dict) and e.get("host") == label and _int(e.get("port")) == port
                                        for e in host.get("reach") or []):
                    self.warn(where, f"{at} is {label}, on the upstream network, whose connections the router "
                                     f"drops without a reach: entry, so the workstation's deploy will stop. "
                                     f"Add {{host: {label}, port: {port}}} to its reach:.")

    def check_services(self, net, hosts):
        """Each service a host uses (SERVICE_USES) names a host that offers
        it (offers.yml): checked by service, never by the target's type."""
        for host in hosts:
            uses = SERVICE_USES.get(host.get("type"))
            if not uses:
                continue
            where = f"host {host.get('name')} (network {net['name']})"
            for use in uses(host):
                ref = use["ref"]
                if ref is None and use.get("default"):
                    offered = [h.get("name") for h in hosts if offering(h.get("type"), use["service"])]
                    if len(offered) != 1:
                        self.error(where, f"settings.{use['setting'].rsplit('.', 1)[0]} names no server, and "
                                          f"{'several hosts' if offered else 'no host'} on this network offer "
                                          f"{use['service']}{' (' + ', '.join(offered) + ')' if offered else ''}. "
                                          f"Name one with server:.")
                        continue
                    ref = offered[0]
                if not isinstance(ref, str) or not ref:
                    self.error(where, f"settings.{use['setting']} must name a host, not {ref!r}.")
                    continue
                network, _, name = ref.rpartition(".") if "." in ref else (net["name"], "", ref)
                target = next((h for h in self.hosts_by_network.get(network, []) if h.get("name") == name), None)
                find = lambda n, network=network: next(
                    (h for h in self.hosts_by_network.get(network, []) if h.get("name") == n), None)
                if target is None:
                    self.error(where, f"settings.{use['setting']} is '{ref}', which isn't a host"
                                      f"{' on network ' + network if network else ''}.")
                elif use["service"] is None and _only_service(target.get("type")) is None:
                    offered = ", ".join(sorted(type_offers(target.get("type")))) or "nothing"
                    self.error(where, f"settings.{use['setting']} is '{ref}', which offers {offered}: name the service.")
                elif use["service"] is not None and not offering(target.get("type"), use["service"]):
                    offered = ", ".join(sorted(type_offers(target.get("type")))) or "nothing"
                    self.error(where, f"settings.{use['setting']} is '{ref}', which doesn't offer {use['service']} "
                                      f"(it offers {offered}).")
                elif use["service"] is not None and not host_offers(target, use["service"], find):
                    offer = type_offers(target.get("type"))[use["service"]]
                    if offer.get("when_set"):
                        self.error(where, f"settings.{use['setting']} is '{ref}', which doesn't offer {use['service']} "
                                          f"without settings.{offer['when_set']}. Give it one, or name a host that has it.")
                    else:
                        listed = offer["when_listed"]
                        whose = " (its cluster's first node's)" if listed.get("from") == "cluster" else ""
                        self.error(where, f"settings.{use['setting']} is '{ref}', which doesn't offer {use['service']} "
                                          f"unless settings.{listed['setting']}{whose} lists {listed['has']}. Add it, "
                                          "or name a host that has it.")
                else:
                    service = use["service"] or _only_service(target.get("type"))
                    login = (type_offers(target.get("type")).get(service) or {}).get("login")
                    users = login.get("users") if isinstance(login, dict) and login.get("secrets") == "own" else None
                    if users and use.get("user"):
                        owner = target
                        if login.get("from") == "cluster":
                            first = _cluster_first_name(target)
                            owner = (find(first) if first and first != target.get("name") else None) or target
                        if use["user"] not in _declared_names(owner, users["setting"]):
                            self.error(where, f"settings.{use['setting']}: user '{use['user']}' isn't one of "
                                              f"{owner.get('name')}'s settings.{users['setting']}. Declare it there, "
                                              "or leave user out to log in as its app user.")
                    if use["service"] == "spark-connect":
                        self.check_spark_client(net, where, host, use, target, network)
                    if isinstance(login, dict) and login.get("secrets") == "users" and not use.get("user"):
                        self.error(where, f"settings.{use['setting']}: {service} on '{ref}' logs in as one of its "
                                          "declared users: name it with user.")
                    if host.get("type") == "jupyter" and ".connections[" in use["setting"] \
                            and service not in JUPYTER_CONNECTION_SERVICES:
                        self.error(where, f"settings.{use['setting']}: kernels have no helper for {service} yet; they "
                                          f"connect to {', '.join(JUPYTER_CONNECTION_SERVICES)}.")

    def check_spark_client(self, net, where, host, use, driver, network):
        """A Spark Connect client the project builds (a Jupyter kernel's
        spark:): PySpark must match its cluster, and the template's release
        decides both its Python and the cluster's (docs/plans/SPARK.md,
        decision 10)."""
        release = self.host_release(net["name"], host)
        # A driver on Kubernetes has no master: its release is the cluster's.
        master = None if spark_on_kubernetes(driver) else next(
            (h for h in self.hosts_by_network.get(network, [])
             if h.get("name") == _cluster_settings(driver).get("cluster")), None)
        theirs = self.host_release(network, master or driver)
        if release and theirs and release != theirs:
            self.error(where, f"settings.{use['setting']} is a Spark cluster on release {theirs}, but this host's "
                              f"template is release {release}. Its PySpark and Python must be the cluster's: "
                              "move them to one release.")

    def check_cluster(self, net, first, nodes):
        """One cluster's rules: zone, release, cluster-wide settings, quorum."""
        rule = CLUSTER_RULES.get(first.get("type"), {})
        first_where = f"host {first.get('name')} (network {net['name']})"
        first_zone = first.get("zone", "lan")
        first_release = self.host_release(net["name"], first)
        for node in nodes:
            where = f"host {node.get('name')} (network {net['name']})"
            same_zone = rule.get("same_zone", True)
            if (same_zone(node) if callable(same_zone) else same_zone) and node.get("zone", "lan") != first_zone:
                self.error(where, f"it is in zone {node.get('zone', 'lan')}, but its cluster's first node, "
                                  f"{first.get('name')}, is in {first_zone}. A cluster's nodes reach each other "
                                  "on many ports, so they share a zone.")
            release = self.host_release(net["name"], node)
            if rule.get("same_release", True) and release and first_release and release != first_release:
                self.error(where, f"its template is release {release}, but its cluster's first node, "
                                  f"{first.get('name')}, is on {first_release}. A cluster's nodes run one "
                                  "release; move them together.")
            for key in rule.get("cluster_wide", ()):
                if key in _cluster_settings(node):
                    self.error(where, f"settings.{key} is set for the whole cluster on its first node, "
                                      f"{first.get('name')}; remove it here.")
        voters_of = rule.get("voters")
        if voters_of is None:
            return
        voters = voters_of([first] + list(nodes))
        count = len(voters)
        if count == 2:
            message = (f"its cluster has two voting nodes ({', '.join(v.get('name') for v in voters)}). A quorum "
                       "needs a majority, so it stops when either is down; use one, or three or more.")
            (self.error if rule.get("two_voters", "warn") == "error" else self.warn)(first_where, message)
        elif count > 2 and count % 2 == 0:
            self.warn(first_where, f"its cluster has {count} voting nodes. A quorum of {count} tolerates no more "
                                   f"failures than {count - 1}; an odd number is the usual choice.")

    def check_secrets_mount(self, net, openbao):
        """The network's name is also the KV mount its openbao host keeps
        the network's secrets in (network_secrets_store), so it must be a
        mount path OpenBao accepts and not one the host mounts itself.
        NAME_RE already limits it to 63 lowercase letters, digits and '-'."""
        where = f"host {openbao.get('name')} (network {net['name']})"
        if net["name"] in OPENBAO_RESERVED_MOUNTS:
            self.error(net["where"], f"a network with an openbao host can't be named '{net['name']}': the host keeps "
                                     f"the network's secrets in a KV mount named after the network, and OpenBao "
                                     f"reserves {', '.join(OPENBAO_RESERVED_MOUNTS)}.")
        settings = openbao.get("settings")
        mounts = settings.get("kv_mounts", DEFAULT_OPENBAO_KV_MOUNTS) if isinstance(settings, dict) else DEFAULT_OPENBAO_KV_MOUNTS
        if isinstance(mounts, list) and net["name"] in mounts:
            self.error(where, f"settings.kv_mounts lists '{net['name']}', the network's own mount, which every deploy "
                              "of this host makes for the network's secrets. Remove it from kv_mounts.")

    def check_openbao_authority(self, where, settings):
        """What an openbao host provides: TLS on its listener, an SSH user
        or host CA, a PKI intermediate."""
        tls = settings.get("tls", "none")
        if tls not in OPENBAO_TLS:
            self.error(where, f"settings.tls must be one of {', '.join(OPENBAO_TLS)}, not '{tls}'.")
        for key in OPENBAO_AUTHORITY_BOOLS:
            if key in settings and not isinstance(settings[key], bool):
                self.error(where, f"settings.{key} must be true or false.")
        if "pki" in settings:
            self.check_pki_settings(where, settings["pki"])
        signs = [k for k in OPENBAO_AUTHORITY_BOOLS if settings.get(k) is True]
        if pki_settings(settings):
            signs.append("pki")
        if signs and tls == "none":
            self.error(where, f"settings.{' and '.join(signs)} needs settings.tls (self-signed or pki): "
                              "logins and signing requests to an authority must not cross the network in clear.")
        for key in ("admin_mfa",):
            if key in settings and not isinstance(settings[key], bool):
                self.error(where, f"settings.{key} must be true or false.")
        for key in ("ssh_cert_max_ttl", "ssh_host_cert_ttl"):
            ttl = settings.get(key)
            if ttl is not None and not (isinstance(ttl, str) and TTL_RE.match(ttl)):
                self.error(where, f"settings.{key} must be a duration such as 24h or 90m, not {ttl!r}.")
        sources = settings.get("admin_sources", [])
        if not isinstance(sources, list) or not all(
                _addr(x) is not None or _net(x) is not None for x in sources):
            self.error(where, "settings.admin_sources must be a list of IPv4 addresses or subnets (host bits zero).")
        admins = settings.get("admins", [])
        if not isinstance(admins, list):
            self.error(where, "settings.admins must be a list of {name, roles, mfa}.")
            admins = []
        seen = set()
        for admin in admins:
            if not isinstance(admin, dict):
                self.error(where, f"settings.admins: {admin!r} must be a mapping with name and roles.")
                continue
            name = admin.get("name")
            label = f"settings.admins entry {name}"
            if not isinstance(name, str) or not ADMIN_NAME_RE.match(name):
                self.error(where, f"settings.admins: name '{name}' must be lowercase letters, digits, '_' and '-', "
                                  "starting with a letter.")
            elif name in seen:
                self.error(where, f"{label} is listed twice.")
            seen.add(name)
            for key in sorted(set(admin) - OPENBAO_ADMIN_KEYS):
                self.error(where, f"{label}: unknown setting {key}.")
            roles = admin.get("roles")
            if not isinstance(roles, list) or not roles or not all(
                    isinstance(r, str) and PRINCIPAL_RE.match(r) for r in roles):
                self.error(where, f"{label}: roles must be a list of principals such as homelab-admin.")
            if "mfa" in admin and not isinstance(admin["mfa"], bool):
                self.error(where, f"{label}: mfa must be true or false.")
        if admins and settings.get("ssh_user_ca") is not True:
            self.error(where, "settings.admins needs settings.ssh_user_ca: true; admins ask its SSH user CA for certificates.")

    def check_pki_settings(self, where, pki):
        """settings.pki: true, false, or a mapping of PKI_SETTINGS_DEFAULTS'
        keys."""
        if isinstance(pki, bool):
            return
        if not isinstance(pki, dict):
            self.error(where, "settings.pki must be true, false or a mapping.")
            return
        for key in sorted(set(pki) - set(PKI_SETTINGS_DEFAULTS)):
            self.error(where, f"settings.pki: unknown setting {key}.")
        domains = pki.get("permitted_domains", PKI_SETTINGS_DEFAULTS["permitted_domains"])
        if not isinstance(domains, list) or not domains or not all(
                isinstance(d, str) and DOMAIN_RE.match(d) for d in domains):
            self.error(where, "settings.pki.permitted_domains must be a list of DNS names such as home.arpa.")
        for key in ("root_ttl", "intermediate_ttl", "cert_ttl"):
            ttl = pki.get(key)
            if ttl is not None and not (isinstance(ttl, str) and TTL_RE.match(ttl)):
                self.error(where, f"settings.pki.{key} must be a duration such as 8760h, not {ttl!r}.")

    def check_security(self, net, config):
        """A network's security: block (docs/plans/completed/NETWORK-SECURITY.md,
        section 2.4). Runs once every network's hosts are known, since
        administrative_identity may name a host on the home network."""
        sec = net["security"]
        where = f"{net['where']} security"
        if sec is None:
            return
        if not isinstance(sec, dict):
            self.error(where, "must be a mapping.")
            return
        for key in sorted(set(sec) - SECURITY_KEYS):
            self.error(where, f"unknown setting {key}.")
        strategy = sec.get("strategy", "current")
        if strategy not in SECURITY_STRATEGIES:
            self.error(where, f"strategy must be one of {', '.join(SECURITY_STRATEGIES)}, not '{strategy}'.")
            return
        blocks = {}
        for key, allowed, providers in (("administrative_identity", ADMIN_IDENTITY_KEYS, ADMIN_IDENTITY_PROVIDERS),
                                        ("secrets", SECRETS_KEYS, SECRETS_PROVIDERS),
                                        ("pki", PKI_KEYS, PKI_PROVIDERS)):
            block = sec.get(key, {})
            if not isinstance(block, dict):
                self.error(where, f"{key} must be a mapping.")
                return
            for k in sorted(set(block) - allowed):
                self.error(where, f"{key}: unknown setting {k}.")
            if "provider" in block and block["provider"] not in providers:
                self.error(where, f"{key}.provider must be one of {', '.join(providers)}, not '{block['provider']}'.")
                return
            if "instance" in block and not (isinstance(block["instance"], str) and INSTANCE_RE.match(block["instance"])):
                self.error(where, f"{key}.instance must be a host as <network>.<host>, such as home.openbao, "
                                  f"not '{block['instance']}'.")
                return
            blocks[key] = block

        ai = blocks["administrative_identity"]
        if "ssh_host_ca" in ai and not isinstance(ai["ssh_host_ca"], bool):
            self.error(where, "administrative_identity.ssh_host_ca must be true or false.")
        if "principals" in ai:
            self.check_principals(where, ai["principals"])

        hosts = self.hosts_by_network.get(net["name"], [])
        own = next((h.get("name") for h in hosts if h.get("type") == "openbao"), None)
        resolved = _resolve_security(net["name"], sec, own)
        admin, secrets, pki = resolved["administrative_identity"], resolved["secrets"], resolved["pki"]

        # Presets can be overridden, but not into their opposite (rule 8).
        if strategy == "current" and ai.get("provider") == "openbao":
            self.error(where, "strategy current uses static SSH keys; for administrative_identity.provider openbao, "
                              "use strategy centralized (or centralized-local, independent).")
        if strategy != "current" and ai.get("provider") == "keys":
            self.error(where, f"strategy {strategy} means hosts trust an SSH user CA; "
                              "administrative_identity.provider keys contradicts it. Use strategy current.")
        if strategy in ("centralized-local", "independent"):
            if own is None:
                self.error(where, f"strategy {strategy} needs an openbao host on network {net['name']} "
                                  "for the network's secrets.")
            if blocks["secrets"].get("provider") == "files":
                self.error(where, f"strategy {strategy} keeps secrets in the network's own OpenBao; "
                                  "secrets.provider files contradicts it. Use strategy centralized or current.")

        if admin["provider"] == "openbao":
            if not admin["instance"]:
                self.error(where, "administrative_identity needs an instance: the openbao host whose SSH user CA "
                                  "this network's hosts trust, such as home.openbao.")
            else:
                bao = self.authority(where, "administrative_identity.instance", admin["instance"])
                if bao is not None:
                    other_net, settings = bao
                    if strategy == "independent" and other_net != net["name"]:
                        self.error(where, f"strategy independent uses the network's own SSH user CA, not "
                                          f"{admin['instance']} on network {other_net}.")
                    elif other_net != net["name"] and self.networks[other_net]["type"] != "home":
                        self.error(where, f"administrative_identity.instance {admin['instance']} is on network "
                                          f"{other_net}, which isn't a home network. A network may only trust its "
                                          "own CA or the home network's; one isolated network never depends on another.")
                    if settings.get("ssh_user_ca") is not True:
                        self.error(where, f"administrative_identity.instance {admin['instance']} doesn't have "
                                          "settings.ssh_user_ca: true.")
                    if admin["ssh_host_ca"] and settings.get("ssh_host_ca") is not True:
                        self.error(where, f"administrative_identity.ssh_host_ca needs {admin['instance']} to have "
                                          "settings.ssh_host_ca: true.")
        elif "instance" in ai or "ssh_host_ca" in ai or "principals" in ai:
            self.error(where, "administrative_identity.instance, ssh_host_ca and principals only apply with "
                              "provider openbao (strategy centralized, centralized-local or independent).")

        for key, block in (("secrets", secrets), ("pki", pki)):
            if block["provider"] != "openbao":
                if "instance" in blocks[key]:
                    self.error(where, f"{key}.instance only applies with {key}.provider openbao.")
                continue
            if not block["instance"]:
                self.error(where, f"{key}.provider openbao needs an openbao host on network {net['name']}.")
                continue
            bao = self.authority(where, f"{key}.instance", block["instance"])
            if bao is None:
                continue
            other_net, settings = bao
            if key == "secrets" and other_net != net["name"]:
                self.error(where, f"secrets.instance {block['instance']} is on network {other_net}. A network "
                                  "keeps its secrets in its own OpenBao, never another network's.")
            if key != "pki":
                continue
            # Certificates may come from the network's own OpenBao or the
            # home network's, like administrative identity; never from
            # another isolated network (docs/plans/completed/INTERNAL-CA.md, 3.2).
            if other_net != net["name"] and self.networks[other_net]["type"] != "home":
                self.error(where, f"pki.instance {block['instance']} is on network {other_net}, which isn't a "
                                  "home network. A network may only get certificates from its own OpenBao or the "
                                  "home network's; one isolated network never depends on another.")
            pki_set = pki_settings(settings)
            if not pki_set:
                self.error(where, f"pki.instance {block['instance']} doesn't have settings.pki set.")
            elif isinstance(pki_set.get("permitted_domains"), list) and not any(
                    isinstance(d, str) and domain_under(net["domain"], d) for d in pki_set["permitted_domains"]):
                self.error(where, f"the network's domain {net['domain']} isn't under the permitted domains of "
                                  f"{block['instance']}'s root ({', '.join(map(str, pki_set['permitted_domains']))}), "
                                  "so browsers would refuse its certificates. Change the domain, or use a root made "
                                  "with it in settings.pki.permitted_domains.")

    def check_openbao_tls_pki(self, net):
        """settings.tls: pki means the listener's certificate comes from the
        network's PKI instance, so the network must have one."""
        own = self.hosts_by_network.get(net["name"], [])
        resolved = _resolve_security(net["name"], net["security"],
                                     next((h.get("name") for h in own if h.get("type") == "openbao"), None))
        for h in own:
            settings = h.get("settings")
            if h.get("type") != "openbao" or not isinstance(settings, dict) or settings.get("tls") != "pki":
                continue
            if resolved["pki"]["provider"] != "openbao":
                self.error(f"host {h.get('name')} (network {net['name']})",
                           f"settings.tls: pki needs network {net['name']} to get certificates from an OpenBao "
                           "(security.pki.provider openbao, such as {provider: openbao, instance: home.openbao}). "
                           "Use self-signed, or set security.pki.")

    def check_principals(self, where, principals):
        if not isinstance(principals, dict):
            self.error(where, "administrative_identity.principals must map admin and/or operator to lists of principals.")
            return
        for user, names in principals.items():
            if user not in PRINCIPAL_USERS:
                self.error(where, f"administrative_identity.principals: '{user}' isn't one of "
                                  f"{', '.join(PRINCIPAL_USERS)} (operator is a workstation's user).")
            elif not isinstance(names, list) or not all(isinstance(n, str) and PRINCIPAL_RE.match(n) for n in names):
                self.error(where, f"administrative_identity.principals.{user} must be a list of names of lowercase "
                                  "letters, digits and '-', starting with a letter.")

    def authority(self, where, label, instance):
        """(network, settings) of the openbao host named <network>.<host>,
        or None after reporting why it can't be one."""
        net_name, name = INSTANCE_RE.match(instance).groups()
        if net_name not in self.networks:
            self.error(where, f"{label} {instance}: there's no network {net_name} in networks/.")
            return None
        host = next((h for h in self.hosts_by_network.get(net_name, []) if h.get("name") == name), None)
        if host is None:
            self.error(where, f"{label} {instance}: network {net_name} has no host {name}.")
            return None
        if host.get("type") != "openbao":
            self.error(where, f"{label} {instance} is a {host.get('type')} host, not an openbao host.")
            return None
        settings = host.get("settings")
        return net_name, settings if isinstance(settings, dict) else {}

    def check_allowed_networks(self, where, settings):
        allowed = settings.get("allowed_networks")
        if allowed is None:
            return
        if not isinstance(allowed, list):
            self.error(where, "settings.allowed_networks must be a list of network names or subnets.")
            return
        for item in allowed:
            if not (str(item) in self.networks or _net(item) is not None):
                self.error(where, f"settings.allowed_networks: '{item}' is neither a network in networks/ "
                                  "nor a subnet like 10.1.0.0/24 (host bits zero).")

    def check_postgres_extensions(self, where, settings):
        """settings.extensions (docs/plans/completed/PG-EXTENSIONS.md, 3.1): nixpkgs
        package names, once each. postgres.nix quotes them, but a name that
        isn't one would only fail the Nix build."""
        given = settings.get("extensions")
        if given is None:
            return
        if not isinstance(given, list):
            self.error(where, "settings.extensions must be a list of package names, such as [postgis, pgvector].")
            return
        seen = set()
        for name in given:
            if not isinstance(name, str) or not PG_PACKAGE_RE.match(name):
                self.error(where, f"settings.extensions: {name!r} isn't a package name (letters, digits, "
                                  "_ . + and -), such as pgvector.")
            elif name in seen:
                self.error(where, f"settings.extensions lists {name} twice.")
            seen.add(name)

    def check_postgres_create_extensions(self, where, settings):
        """settings.create_extensions (docs/plans/completed/PG-EXTENSIONS.md, 3.2):
        {database, extensions, schema} entries; database defaults to
        users_database. The deploy checks the database exists and the
        names are available."""
        given = settings.get("create_extensions")
        if given is None:
            return
        if not isinstance(given, list):
            self.error(where, "settings.create_extensions must be a list of {database, extensions, schema}.")
            return
        users_database = settings.get("users_database")
        seen = set()
        for i, entry in enumerate(given):
            at = f"settings.create_extensions[{i}]"
            if not isinstance(entry, dict):
                self.error(where, f"{at} must be a mapping: {{database, extensions, schema}}.")
                continue
            unknown = sorted(set(entry) - {"database", "extensions", "schema"})
            if unknown:
                self.error(where, f"{at} takes database, extensions and schema, not {', '.join(map(str, unknown))}.")
            database = entry.get("database") or users_database
            if not database:
                self.error(where, f"{at} names no database, and there's no settings.users_database to default to.")
            elif not isinstance(database, str) or not PG_DATABASE_RE.match(database):
                self.error(where, f"{at}.database: {database!r} isn't a database name (letters, digits, _ and -).")
            schema = entry.get("schema")
            if schema not in (None, "") and (not isinstance(schema, str) or not PG_SCHEMA_RE.match(schema)):
                self.error(where, f"{at}.schema: {schema!r} isn't a schema name (lowercase letters, digits, "
                                  "underscores).")
            names = entry.get("extensions")
            if not isinstance(names, list) or not names:
                self.error(where, f"{at}.extensions must list one or more extension names, such as [vector].")
                continue
            for name in names:
                if not isinstance(name, str) or not PG_EXTENSION_RE.match(name):
                    self.error(where, f"{at}.extensions: {name!r} isn't an extension name (letters, digits, "
                                      "_ and -), such as vector.")
                elif (database, name) in seen:
                    self.error(where, f"settings.create_extensions lists {name} twice for database {database}.")
                seen.add((database, name))

    def check_postgres_catalogue(self, where, network, host, settings):
        """settings.extensions and create_extensions against the catalogue
        of the host's release and major version (docs/plans/completed/PG-EXTENSIONS.md,
        3.6). Warnings: the catalogue may lag the pin, and the Nix build
        and the deploy's own check stop a real mistake."""
        release = self.host_release(network, host)
        catalogue, used, exact = pg_extensions_catalogue(release)
        if catalogue is None:
            return
        version = settings.get("version", (settings_schema("postgres") or {}).get("properties", {})
                               .get("version", {}).get("default", 17))
        packages_by_version = {v: e.get("packages", {}) for v, e in catalogue.get("versions", {}).items()}
        entry = catalogue.get("versions", {}).get(str(version))
        if entry is None:
            return
        packages, nixos = entry.get("packages", {}), f"NixOS {used}"
        listed = [n for n in settings.get("extensions") or [] if isinstance(n, str)] \
            if isinstance(settings.get("extensions"), list) else []
        creates = [c for c in settings.get("create_extensions") or [] if isinstance(c, dict)] \
            if isinstance(settings.get("create_extensions"), list) else []
        checked = False
        for name in listed:
            if not PG_PACKAGE_RE.match(name):
                continue
            checked = True
            package = packages.get(name)
            if package is None:
                others = sorted((v for v, p in packages_by_version.items() if (p.get(name) or {}).get("available", True)
                                 and name in p), key=int)
                by_sql = sorted(n for n, p in packages.items() if name in (p.get("sql") or []))
                if others:
                    hint = f" It is for PostgreSQL {', '.join(others)}."
                elif by_sql:
                    hint = f" {name} is the SQL name; the package is {by_sql[0]}."
                else:
                    import difflib
                    near = difflib.get_close_matches(name, list(packages), n=1, cutoff=0.7)
                    hint = f" Did you mean {near[0]}?" if near else ""
                self.warn(where, f"settings.extensions: {name} isn't a PostgreSQL {version} extension package in "
                                 f"{nixos}'s nixpkgs, so the build would fail.{hint}")
            elif package.get("available") is False:
                self.warn(where, f"settings.extensions: {name} is broken or unavailable for PostgreSQL {version} in "
                                 f"{nixos}'s nixpkgs, so the build would fail.")
            elif package.get("unfree"):
                self.warn(where, f"settings.extensions: {name} is under a licence nixpkgs marks unfree; listing it "
                                 "allows it on this VM (roles/postgres/README.md#unfree-packages).")
        # What the server will have. Unfree packages' SQL names are unknown,
        # so with one listed a name can't be said to be missing.
        provided = set(entry.get("contrib", []))
        known = True
        for name in listed:
            package = packages.get(name) or {}
            if "sql" in package:
                provided.update(package["sql"])
            elif package.get("available", True) and name in packages:
                known = False
        for create in creates:
            names = create.get("extensions") if isinstance(create.get("extensions"), list) else []
            for name in names:
                if not known or not isinstance(name, str) or name in provided or not PG_EXTENSION_RE.match(name):
                    continue
                checked = True
                from_packages = sorted(n for n, p in packages.items() if name in (p.get("sql") or []))
                if from_packages:
                    self.warn(where, f"settings.create_extensions: {name} comes from package "
                                     f"{' or '.join(from_packages)}, which settings.extensions doesn't list.")
                else:
                    self.warn(where, f"settings.create_extensions: {name} isn't contrib in PostgreSQL {version}, "
                                     "and no package in settings.extensions provides it, so the deploy would stop.")
        if checked and not exact:
            self.warn(where, f"there's no catalogue of PostgreSQL extensions for release {release} yet, so the "
                             f"extensions were checked against release {used}'s. Make one with "
                             f"scripts/postgres-extensions --template <a {release} template>.")

    def check_home_names(self):
        """Every host on a home network is <name>.home.arpa, and each alias
        <alias>.home.arpa: unique across every home network, and never a
        network's own domain (<network>.home.arpa) or the UI's name."""
        taken = {n: f"network {n}'s domain" for n in self.networks}
        taken.update({n: "the UI machine's name" for n in RESERVED_NETWORK_NAMES})
        for net_name, net in sorted(self.networks.items()):
            if net.get("type") != "home":
                continue
            for host in self.hosts_by_network.get(net_name, []):
                aliases = host.get("aliases") if isinstance(host.get("aliases"), list) else []
                for label in [host.get("name")] + [a for a in aliases if isinstance(a, str)]:
                    owner = f"host {host.get('name')} (network {net_name})"
                    if label in taken:
                        self.error(owner, f"{label}.{HOME_SUFFIX} is already {taken[label]}; rename it.")
                    else:
                        taken[label] = f"the name of {owner}"

    # Driver

    def check_app_settings(self, app_settings):
        """Each app-settings/<network>/<host>.yaml: its host exists, its
        type takes application settings, and the values pass its spec."""
        app_settings = app_settings or {}
        for message in app_settings.get("errors", []):
            self.errors.append(message)
        for network, hosts in sorted(app_settings.get("files", {}).items()):
            if network not in self.hosts_by_network:
                self.errors.append(f"{APP_SETTINGS_DIR}/{network}/: there's no network {network}. "
                                   "Delete the folder, or move its files to the network the hosts are on.")
                continue
            by_name = {h.get("name"): h for h in self.hosts_by_network[network]}
            for name, values in sorted(hosts.items()):
                where = f"{APP_SETTINGS_DIR}/{network}/{name}.yaml"
                host = by_name.get(name)
                if host is None:
                    self.errors.append(f"{where}: network {network} has no host {name}. Move the file to the "
                                       "host's new name, or delete it.")
                    continue
                kind = host.get("type")
                spec = app_settings_spec(kind)
                if spec is None:
                    self.errors.append(f"{where}: {name} is a {kind} host, and {kind} hosts take no application "
                                       "settings. Delete the file.")
                    continue
                release = self.host_release(network, host)
                catalogue, used, exact = app_settings_catalogue(kind, release)
                errors, warnings = app_settings_problems(spec, values, where, kind, catalogue)
                if catalogue and not exact and values:
                    warnings.append(f"{where}: there's no catalogue of {catalogue.get('application', kind)}'s "
                                    f"settings for release {release} yet, so they were checked against release "
                                    f"{used}'s ({catalogue.get('application', kind)} {catalogue.get('version', '')}). "
                                    f"Make one with scripts/app-settings-keys --template <a {release} template> "
                                    f"{kind}.")
                self.errors += errors
                self.warnings += warnings
        self.check_moved_settings(app_settings)

    # settings: that moved to application settings (docs/plans/completed/APP-SETTINGS.md,
    # decision 10): (type, setting, the application setting). Their schema
    # properties are gone; a file that still has one gets an error naming
    # where it went, rather than the schema's "isn't a known setting" warning.
    MOVED_SETTINGS = (
        ("gitea", "migrations_allow_local_networks", ("migrations", "ALLOW_LOCALNETWORKS")),
        ("gitea", "migrations_allowed_domains", ("migrations", "ALLOWED_DOMAINS")),
    )

    def check_moved_settings(self, app_settings=None):
        for network, hosts in sorted(self.hosts_by_network.items()):
            for host in hosts:
                settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
                for kind, setting, path in self.MOVED_SETTINGS:
                    if host.get("type") != kind or setting not in settings:
                        continue
                    name = host.get("name")
                    self.error(f"host {name} (network {network})",
                               f"settings.{setting} moved to application settings: set [{path[0]}] {path[1]} in "
                               f"{APP_SETTINGS_DIR}/{network}/{name}.yaml instead, and remove it here.")

    def run(self, network_files, app_settings=None):
        # Each host's application settings, {network: {host: values}}, for
        # checks that look at them (check_spark).
        self.app_settings_files = (app_settings or {}).get("files") or {}
        self.pending_wan = []
        self.pending_vpn_ports = []
        self.pending_reach = []
        self.pending_upstream_reach = []
        self.pending_expose_from = []
        # (net, where, label, from: as written), for the UI machine warning.
        self.limited_forwards = []
        self.pending_uses = []
        self.pending_ignores = []
        parsed = []
        # Networks first, so hosts can check against any network's settings.
        self.raw_configs = {item["file"]: item["config"] for item in network_files
                            if isinstance(item.get("config"), dict)}
        for item in network_files:
            net = self.check_network(item["file"], item["config"])
            if net is not None:
                parsed.append((net, item["config"]))
        for net, config in parsed:
            if net["type"] in ("isolated", "transit") and isinstance(net["upstream"], str):
                upstream = self.networks.get(net["upstream"])
                if upstream is None:
                    self.error(net["where"], f"upstream '{net['upstream']}' is not a network in networks/.")
                elif upstream["type"] != "home":
                    self.error(net["where"], f"upstream '{net['upstream']}' must be a home network.")
        self.hosts_by_network = {}
        for net, config in parsed:
            hosts = [h for h in self.check_hosts(net, config) if isinstance(h, dict)]
            self.hosts_by_network[net["name"]] = hosts
            proxies = [h.get("name") for h in hosts if h.get("type") == "proxy"]
            if len(proxies) > 1:
                self.error(net["where"], f"a network can have only one proxy host, not {len(proxies)}: {', '.join(proxies)}.")
            openbaos = [h for h in hosts if h.get("type") == "openbao"]
            if len(openbaos) > 1:
                self.error(net["where"], f"a network can have only one openbao host, not {len(openbaos)} "
                                         f"({', '.join(h.get('name') for h in openbaos)}); it holds the network's secrets.")
            elif openbaos:
                self.check_secrets_mount(net, openbaos[0])
            self.check_gitea_runners(net, hosts)
            self.check_clusters(net, hosts)
            routes =self.routes.get(net["name"], {})
            if routes and not proxies:
                self.error(net["where"], f"hosts here have proxy: routes ({', '.join(sorted(routes))}) "
                                         "but the network has no host of type proxy.")
            external = self.external_routes.get(net["name"])
            if external:
                ports = self.forward_ports.get(net["name"], {})
                for _, port in EXTERNAL_PROXY_PORTS:
                    if ("tcp", port) in ports:
                        self.error(net["where"], f"the external proxy routes ({', '.join(external)}) need the router's "
                                                 f"tcp/{port}, which is already forwarded to {ports[('tcp', port)]}.")
            host_names = {h.get("name") for h in hosts}
            if net.get("dmz") is not None:
                self.check_dmz_exposure(net, hosts, external)
            for route, owner in routes.items():
                if route in host_names:
                    self.error(f"host {owner} (network {net['name']})",
                               f"proxy route '{route}' has the same name as host {route}; "
                               "both would be the same DNS name.")
        self.transit_configs = {}
        for net, config in parsed:
            if net["type"] == "transit":
                self.check_transit(net, config)
        for net, config in parsed:
            self.check_k3s(net, self.hosts_by_network.get(net["name"], []))
            self.check_jupyter(net, self.hosts_by_network.get(net["name"], []))
            self.check_spark(net, self.hosts_by_network.get(net["name"], []))
            self.check_rabbitmq(net, self.hosts_by_network.get(net["name"], []))
            self.check_kafka(net, self.hosts_by_network.get(net["name"], []))
            self.check_services(net, self.hosts_by_network.get(net["name"], []))
            self.check_workstation_gitea(net, self.hosts_by_network.get(net["name"], []))
        for net, where, label, target in self.pending_reach:
            hosts = {h.get("name"): h for h in self.hosts_by_network.get(net["name"], [])}
            other = hosts.get(target)
            if other is None:
                self.error(where, f"{label}: host must be a host of network {net['name']}, not '{target}'.")
            elif other.get("zone", "lan") != "lan" or other.get("type") == "router":
                self.error(where, f"{label}: {target} isn't a LAN host. reach only opens DMZ → LAN; "
                                  "DMZ hosts already reach each other.")
        for args in self.pending_upstream_reach:
            self.check_upstream_reach(*args)
        for args in self.pending_expose_from:
            self.check_expose_from_source(*args)
        for args in self.pending_uses:
            self.check_use_target(*args)
        for args in self.pending_ignores:
            self.check_ignore_target(*args)
        self.check_home_names()
        for net, config in parsed:
            self.check_security(net, config)
            self.check_openbao_tls_pki(net)
        for net, where, port in self.pending_vpn_ports:
            owner = self.forward_ports.get(net["name"], {}).get(("udp", port))
            if owner:
                self.error(where, f"settings.vpn.port {port}: the router's udp/{port} is already forwarded to {owner}.")
        for net, where, wan_ip in self.pending_wan:
            upstream = self.networks.get(net["upstream"])
            if upstream is not None:
                self.check_address(upstream, where, "wan_ip", wan_ip)
        self.check_app_settings(app_settings)
        self.check_unused_templates(parsed)
        if not self.errors:
            self.check_relations(parsed, app_settings)
        return self.errors


def network_config_errors(network_files, templates=None, template_ip=None, app_settings=None,
                          scratch_vm_ids=None):
    """templates: site/templates.yaml's data, scratch_vm_ids the site's
    scratch IDs (see _Checker). app_settings: what app_settings_load read
    beside the files."""
    return _Checker(templates, template_ip, scratch_vm_ids).run(network_files, app_settings)


def network_config_warnings(network_files, templates=None, template_ip=None, app_settings=None,
                            scratch_vm_ids=None, ui_ip=None):
    """Things in valid files that work but are likely mistakes. ui_ip: the
    UI machine's address (ui-host/settings.yaml), when known: a forward
    limited with from: that leaves it out can't be checked from there."""
    checker = _Checker(templates, template_ip, scratch_vm_ids)
    checker.run(network_files, app_settings)
    ui = _addr(ui_ip) if ui_ip else None
    if ui is not None:
        for net, where, label, sources in checker.limited_forwards:
            subnets = [ipaddress.IPv4Network(c) for c in
                       _expose_from(sources, checker.hosts_by_network.get(net.get("upstream"), []))]
            if subnets and not any(ui in n for n in subnets):
                checker.warn(where, f"{label}: from doesn't list the UI machine's address {ui}, so the "
                                    "deploy's checks can't reach the forward from there; they expect it to time out.")
    return checker.warnings


def resolved_templates(network_configs, templates):
    """Each host's template name, by host ID: its own template:, else its
    network's, else templates' default (site/templates.yaml's data)."""
    default = (templates or {}).get("default")
    out = {}
    for name, config in (network_configs or {}).items():
        if not isinstance(config, dict):
            continue
        net = config.get("network") or {}
        for host in config.get("hosts") or []:
            if isinstance(host, dict) and isinstance(host.get("name"), str):
                found = host.get("template") or net.get("template") or default
                out[host_id(name, host["name"])] = found if isinstance(found, str) or found is None else str(found)
    return out


def template_changes(old_configs, new_configs, old_templates, new_templates):
    """The hosts whose template a change of network files or of
    site/templates.yaml changes: [{host, old, new}], sorted by host ID.
    Hosts that are new, or removed, aren't changes. Each change needs a
    move (docs/plans/completed/NIXOS-TEMPLATES.md, 3.3 and 4)."""
    before = resolved_templates(old_configs, old_templates)
    after = resolved_templates(new_configs, new_templates)
    return [{"host": h, "old": before[h], "new": after[h]}
            for h in sorted(set(before) & set(after)) if before[h] != after[h]]


def template_change_warnings(old_configs, new_configs, old_templates, new_templates, limit=10):
    """template_changes as messages: one for the hosts a new default moves,
    then one per host whose own or network's template: changed."""
    changes = template_changes(old_configs, new_configs, old_templates, new_templates)
    old_default = (old_templates or {}).get("default")
    new_default = (new_templates or {}).get("default")
    by_default, others = [], []
    if old_default != new_default:
        # Hosts that took the default before and after.
        unset_before = {h for h, t in resolved_templates(old_configs, {"default": None}).items() if t is None}
        unset_after = {h for h, t in resolved_templates(new_configs, {"default": None}).items() if t is None}
        for c in changes:
            (by_default if c["host"] in unset_before & unset_after else others).append(c)
    else:
        others = changes
    messages = []
    if by_default:
        shown = ", ".join(c["host"] for c in by_default[:limit])
        more = f" and {len(by_default) - limit} more" if len(by_default) > limit else ""
        count = f"{len(by_default)} host" + ("s" if len(by_default) != 1 else "")
        messages.append(f"site/templates.yaml: changing the default from {old_default} to {new_default} changes "
                        f"the template of {count} ({shown}{more}). Each needs a move "
                        "(move-template.yaml) before its next deploy; set template: on a host or network "
                        "to keep its current one.")
    for c in others:
        messages.append(f"host {c['host']}: its template changes from {c['old']} to {c['new']}. "
                        "It needs a move (move-template.yaml) before its next deploy.")
    return messages


def _release_key(release):
    """A NixOS release's place in order (nixos_templates.release_key), or
    None for anything that isn't YY.05 or YY.11."""
    match = re.match(r"^([0-9]{2})\.(05|11)$", str(release))
    return int(match.group(1)) * 2 + (0 if match.group(2) == "05" else 1) if match else None


def _templates_module():
    """nixos_templates.py beside this file. Ansible loads each filter file
    on its own, so it isn't importable by name."""
    import importlib.util
    path = pathlib.Path(__file__).resolve().parent / "nixos_templates.py"
    spec = importlib.util.spec_from_file_location("nixlab_nixos_templates", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_TRANSIT = []


def _transit_module():
    """transit.py beside this file, loaded as _templates_module loads
    nixos_templates.py, once."""
    if not _TRANSIT:
        import importlib.util
        path = pathlib.Path(__file__).resolve().parent / "transit.py"
        spec = importlib.util.spec_from_file_location("nixlab_transit", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _TRANSIT.append(module)
    return _TRANSIT[0]


_WORKSTATION = []


def _workstation_module():
    """workstation.py beside this file, loaded as _transit_module loads
    transit.py, once."""
    if not _WORKSTATION:
        import importlib.util
        path = pathlib.Path(__file__).resolve().parent / "workstation.py"
        spec = importlib.util.spec_from_file_location("nixlab_workstation", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _WORKSTATION.append(module)
    return _WORKSTATION[0]


def template_proxmox_errors(network_configs, vms, templates, allow_unchecked=False):
    """The template checks that need Proxmox (docs/plans/completed/NIXOS-TEMPLATES.md,
    3.7 and 3.11). templates: site/templates.yaml's data.

    - every template a host not created yet resolves to exists, is a
      template and has a cloud-init drive; one used only by existing hosts
      may be missing, which is what lets it be retired;
    - a host's file may not ask for an older release than its VM's notes
      say it runs;
    - a move may skip at most one release, unless the host sets
      skip_release_check: true;
    - only a usable (checked or stale) template may be cloned for a new
      host or be a move's target (decision 13). A change of default is
      caught here too, as the moves it makes. allow_unchecked
      (-e template_unchecked=true, from a terminal, for testing) turns
      this rule off;
    - a template's release can't change once it's built
      (nixos_templates.template_release_errors).
    """
    declared = (templates or {}).get("templates") or {}
    by_id = {int(vm["vmid"]): vm for vm in vms}
    wanted_by = {}
    moved_to = {}
    errors = []
    resolved = resolved_templates(network_configs, templates)
    for name, config in network_configs.items():
        for host in config.get("hosts") or []:
            hid = host_id(name, host["name"])
            template = resolved.get(hid)
            entry = declared.get(template) or {}
            vm = by_id.get(int(host["vm_id"]))
            if vm is None:
                wanted_by.setdefault(template, []).append(hid)
                continue
            runs = recorded_nixpkgs((vm.get("config") or {}).get("description"))
            if runs.get("template") and template and runs["template"] != template:
                moved_to.setdefault(template, []).append(hid)
            have, want = _release_key(runs.get("release")), _release_key(entry.get("release"))
            if have is None or want is None:
                continue
            if want < have:
                errors.append(f"host {hid}: its template {template} is release {entry['release']}, but its VM runs "
                              f"{runs['release']}. Releases only go forward: NixOS doesn't support going back "
                              "once services have moved their data. Choose a template on "
                              f"{runs['release']} or later.")
            elif want - have > 1 and host.get("skip_release_check") is not True:
                errors.append(f"host {hid}: moving from {runs['release']} to {entry['release']} skips a release. "
                              "NixOS keeps renamed options for about one release, and services only promise "
                              "migrations from the previous one; move through each release in turn, or set "
                              "skip_release_check: true on the host.")
    for template, hosts in sorted(wanted_by.items(), key=lambda item: str(item[0])):
        entry = declared.get(template) or {}
        vm_id = entry.get("vm_id")
        shown = ", ".join(hosts[:5]) + (f" and {len(hosts) - 5} more" if len(hosts) > 5 else "")
        vm = by_id.get(int(vm_id)) if isinstance(vm_id, int) else None
        if vm is None:
            errors.append(f"template {template}: VM {vm_id} does not exist, and new hosts ({shown}) are cloned "
                          f"from it. Build it with ./bootstrap.sh --template {template}.")
            continue
        config = vm.get("config") or {}
        if not (vm.get("template") or str(config.get("template", "")) in ("1", "True", "true")):
            errors.append(f"template {template}: VM {vm_id} ({vm.get('name')}) isn't a Proxmox template, and new "
                          f"hosts ({shown}) are cloned from it.")
        elif config and not proxmox_has_cloudinit(config):
            errors.append(f"template {template}: VM {vm_id} has no cloud-init drive, so new hosts ({shown}) "
                          f"wouldn't get their own address. Rebuild it with ./bootstrap.sh --template {template} --force.")
        elif not allow_unchecked:
            errors += _unusable_template(template, entry, vms, f"new hosts ({shown}) are cloned from it")
    if not allow_unchecked:
        for template, hosts in sorted(moved_to.items(), key=lambda item: str(item[0])):
            shown = ", ".join(hosts[:5]) + (f" and {len(hosts) - 5} more" if len(hosts) > 5 else "")
            errors += _unusable_template(template, declared.get(template) or {}, vms,
                                         f"hosts ({shown}) would move to it")
    # A template's release can't change (3.8).
    errors += _templates_module().template_release_errors(templates, vms)
    return errors


def _unusable_template(name, entry, vms, use):
    """[message] when the template called name isn't checked or stale
    (nixos_templates.template_state), else []."""
    if not entry:
        return []
    state = _templates_module().template_state(
        {"name": name, "vm_id": entry.get("vm_id"), "nixpkgs": entry.get("nixpkgs") or {}}, vms, True)
    if state["usable"]:
        return []
    return [f"template {name}: it is {state['state']}, not checked, and {use}. Only a checked template "
            f"can be used. {state['message']} (From a terminal, -e template_unchecked=true allows it, "
            "for testing.)"]


def network_config_proxmox_errors(network_configs, vms, ifaces, templates, node, allow_unchecked=False):
    """Compares valid network files with what exists in Proxmox.

    network_configs: network name -> parsed file.
    vms: proxmox_vm_info's proxmox_vms, with config. ifaces:
    proxmox_node_network_info's proxmox_node_networks.
    templates: site/templates.yaml's data (template_proxmox_errors), or,
    where names don't matter, the one template's VM ID, which must exist.
    allow_unchecked: -e template_unchecked=true (template_proxmox_errors).
    """
    errors = []
    by_id = {int(vm["vmid"]): vm.get("name") for vm in vms}
    nets_by_id = {s["vmid"]: s["networks"] for s in map(_vm_summary, vms)}
    by_iface = {i.get("iface"): i for i in ifaces}
    if isinstance(templates, dict):
        errors += template_proxmox_errors(network_configs, vms, templates, allow_unchecked)
    elif int(templates) not in by_id:
        errors.append(f"The template, VM {templates}, does not exist. Run ./bootstrap.sh first.")
    for name, config in network_configs.items():
        net = config["network"]
        iface = by_iface.get(net["bridge"])
        if net["type"] == "home" and iface is None:
            errors.append(f"network {name}: bridge {net['bridge']} does not exist on {node}.")
        elif net["type"] == "isolated":
            # The router's deploy creates missing ones; existing ones must be
            # isolated already.
            bridges = [net["bridge"]] + ([net["dmz"]["bridge"]] if net.get("dmz") else [])
            for bridge in bridges:
                iface = by_iface.get(bridge)
                if iface is None:
                    continue
                ports = iface.get("bridge_ports") or ""
                cidr = iface.get("cidr") or ""
                if iface.get("type") != "bridge" or ports not in ("", "none") or cidr:
                    errors.append(
                        f"network {name}: {bridge} exists but is not an isolated bridge "
                        f"(type {iface.get('type')}, ports '{ports}', address '{cidr}').")
        elif net["type"] == "transit":
            # The gateway's deploy creates it; an existing one must be
            # isolated and VLAN-aware, since each attachment is a VLAN on it.
            iface = by_iface.get(net["bridge"])
            if iface is not None:
                ports = iface.get("bridge_ports") or ""
                cidr = iface.get("cidr") or ""
                aware = str(iface.get("bridge_vlan_aware", "")).lower() in ("1", "true", "yes")
                if iface.get("type") != "bridge" or ports not in ("", "none") or cidr or not aware:
                    errors.append(
                        f"network {name}: {net['bridge']} exists but is not an isolated, VLAN-aware bridge "
                        f"(type {iface.get('type')}, ports '{ports}', address '{cidr}', "
                        f"VLAN-aware {'yes' if aware else 'no'}).")
        for host in config.get("hosts") or []:
            vm_id = int(host["vm_id"])
            found = by_id.get(vm_id)
            if found is not None and found != host["name"]:
                errors.append(f"host {host_id(name, host['name'])}: VM {vm_id} exists but is named '{found}'.")
            # Host names repeat across networks, so only a VM tagged for this
            # network, or not tagged for any, can be this host's.
            for other_id, other_name in by_id.items():
                other_nets = nets_by_id[other_id]
                if (other_name == host["name"] and other_id != vm_id
                        and (not other_nets or name in other_nets)):
                    errors.append(
                        f"host {host_id(name, host['name'])}: a VM with this name already exists as VM {other_id}, "
                        f"not {vm_id}. Fix vm_id, or deploying would create a second VM.")
    return errors


def network_config_summary(network_configs, vms):
    """One line per network: how many of its hosts exist in Proxmox."""
    ids = {int(vm["vmid"]) for vm in vms}
    lines = []
    for name, config in network_configs.items():
        hosts = config.get("hosts") or []
        missing = [h["name"] for h in hosts if int(h["vm_id"]) not in ids]
        line = f"{name}: {len(hosts) - len(missing)} of {len(hosts)} hosts exist"
        if missing:
            line += ", to create: " + ", ".join(missing)
        lines.append(line)
    return lines


def _cpu_type(value):
    """The CPU type in a Proxmox cpu option, such as
    "cputype=host,flags=+aes" -> "host". Empty means Proxmox's default."""
    first = str(value or "").split(",", 1)[0]
    return first[len("cputype="):] if first.startswith("cputype=") else first or "kvm64"


# Proxmox's value for an option a VM doesn't set, and how to compare one.
HARDWARE_OPTIONS = {
    "cpu": ("kvm64", _cpu_type),
    "cores": ("1", lambda v: str(int(v))),
    "memory": ("512", lambda v: str(int(v))),
}


def proxmox_hardware_state(pending, keys=("cpu", "cores", "memory"), disks=()):
    """A VM's hardware options from GET /nodes/<node>/qemu/<vmid>/pending: a
    list of {key, value, pending, delete}. Returns
      options  {key: {current, next, pending}}: what the VM runs with, what
               it gets on its next stop and start, and whether they differ
      pending  whether any of them differs
      changes  text for each that differs, such as "cores 2 -> 4"
    Values are text, normalized: a cpu like "cputype=host,flags=+aes" is
    "host", and a missing option is Proxmox's default (kvm64, 1 core,
    512 MB).

    disks are slots, such as scsi0, whose discard option is reported too,
    as "<slot>.discard" (docs/plans/completed/DISCARD.md, 3.2): Proxmox changes it on
    a running VM only at its next stop and start. A disk that doesn't run
    yet (only pending, or being deleted) isn't counted."""
    entries = {e.get("key"): e for e in pending or [] if isinstance(e, dict)}
    options, changes = {}, []
    for key in keys:
        default, norm = HARDWARE_OPTIONS[key]
        entry = entries.get(key, {})
        current = norm(entry["value"]) if entry.get("value") not in (None, "") else default
        if entry.get("delete"):
            upcoming = default
        elif "pending" in entry:
            upcoming = norm(entry["pending"])
        else:
            upcoming = current
        options[key] = {"current": current, "next": upcoming, "pending": upcoming != current}
        if upcoming != current:
            unit = " MB" if key == "memory" else ""
            changes.append(f"{key} {current} -> {upcoming}{unit}")
    for slot in disks or ():
        entry = entries.get(slot, {})
        if entry.get("value") in (None, "") or entry.get("delete"):
            continue
        current = _disk_options(entry["value"]).get("discard", "ignore")
        upcoming = _disk_options(entry["pending"]).get("discard", "ignore") if "pending" in entry else current
        options[f"{slot}.discard"] = {"current": current, "next": upcoming, "pending": upcoming != current}
        if upcoming != current:
            changes.append(f"{slot} discard {current} -> {upcoming}")
    return {"options": options, "pending": bool(changes), "changes": changes}


def proxmox_hardware_changes(state, wanted):
    """The options to send to Proxmox: those in wanted ({key: value}) that
    differ from what the VM gets next. Compared with next, so a change
    already waiting for a restart isn't sent again."""
    changes = {}
    for key, value in wanted.items():
        norm = HARDWARE_OPTIONS[key][1]
        if state["options"][key]["next"] != norm(value):
            changes[key] = str(value)
    return changes


def _disk_options(value):
    """A Proxmox drive's options, such as "local-lvm:vm-114-disk-1,serial=x,
    size=40G" -> {serial: x, size: 40G}. The volume, before the first comma,
    isn't one of them."""
    options = {}
    for part in str(value or "").split(",")[1:]:
        key, _, val = part.partition("=")
        options[key.strip()] = val.strip()
    return options


def _disk_volume(value):
    """The volume a Proxmox drive names, such as local-lvm:vm-114-disk-1, or
    "" when it names none: local-lvm:20, which would make a new 20 GB disk,
    or a bare word such as none."""
    volume = str(value or "").split(",", 1)[0].strip()
    storage, colon, name = volume.partition(":")
    if not colon or not storage or not name or name.isdigit():
        return ""
    return volume


def _next_value(entry):
    """A /pending entry's value after the next stop and start."""
    return entry.get("pending") if "pending" in entry else entry.get("value")


def proxmox_disk_discard_changes(pending, slots):
    """The drives to send so that each disk in slots passes the guest's
    TRIM to the storage (docs/plans/completed/DISCARD.md, 3.2): {changes, problems}.
    pending is GET /nodes/<node>/qemu/<vmid>/pending; slots are scsi0 and
    the data disks in use. changes maps a slot to its own value with
    discard=on, keeping its volume, serial, size and other options, so only
    that option changes. Only scsi0 to scsi8 are changed, never an unused
    volume or an ide slot. A slot that is empty, being deleted, a CD-ROM or
    the cloud-init drive, or already discard=on next, is left out.

    problems, when there are any, mean nothing may be sent: a template VM,
    or a drive that names no volume, which sent back would make a new disk
    rather than change this one."""
    entries = {e.get("key"): e for e in pending or [] if isinstance(e, dict)}
    template = entries.get("template", {})
    if str(_next_value(template) or "0") == "1" or str(template.get("value") or "0") == "1":
        return {"changes": {}, "problems": ["the VM is a template; its disks' options are never changed."]}
    changes, problems = {}, []
    allowed = {f"scsi{n}" for n in range(0, DATA_DISKS_MAX + 1)}
    for slot in slots or ():
        entry = entries.get(slot)
        if slot not in allowed or not entry or entry.get("delete"):
            continue
        value = str(_next_value(entry) or "")
        if not value or "media=cdrom" in value or "cloudinit" in value.split(",", 1)[0]:
            continue
        if not _disk_volume(value):
            problems.append(f"{slot} is {value!r}, which names no volume, so its options weren't changed.")
            continue
        if _disk_options(value).get("discard") == "on":
            continue
        parts = [p for p in value.split(",") if p.partition("=")[0].strip() != "discard"]
        changes[slot] = ",".join(parts[:1] + ["discard=on"] + parts[1:])
    return {"changes": {} if problems else changes, "problems": problems}


def proxmox_disk_volumes(pending, slots):
    """The volume each slot has next ({slot: volume}), to check that changing
    a drive's options left it on the same volume."""
    entries = {e.get("key"): e for e in pending or [] if isinstance(e, dict)}
    return {slot: _disk_volume(_next_value(entries[slot])) for slot in slots or () if slot in entries}


def proxmox_hardware_wanted(cpu_type, cores, memory_mb):
    """The hardware options a deploy sets: only those given (an empty type
    or 0 leaves that option alone)."""
    wanted = {}
    if cpu_type:
        wanted["cpu"] = str(cpu_type)
    if int(cores or 0) > 0:
        wanted["cores"] = str(int(cores))
    if int(memory_mb or 0) > 0:
        wanted["memory"] = str(int(memory_mb))
    return wanted


CLOUDINIT_DRIVE_RE = re.compile(r"^(?:ide|sata|scsi)\d+$")


def proxmox_has_cloudinit(config):
    """Whether a VM's Proxmox configuration has a cloud-init drive."""
    return any(CLOUDINIT_DRIVE_RE.match(str(k)) and "cloudinit" in str(v)
               for k, v in (config or {}).items())


def _proxmox_disk_serial(value):
    """The serial of a Proxmox disk option, such as
    "local-lvm:vm-114-disk-1,serial=gitea-data,size=40G", or ""."""
    match = re.search(r"(?:^|,)serial=([^,]+)", str(value or ""))
    return match.group(1) if match else ""


def proxmox_data_disk_slots(config, disks, host=""):
    """Why the data disks can't go on a VM whose Proxmox configuration is
    config, or [] (docs/plans/completed/DATA-DISK.md, 3.3). disks are vm.data_disks
    (slot, serial, remove). Only scsi1 to scsi8 are read: never scsi0, the
    OS disk. Problems: a listed slot holding another disk (the template's,
    say), a slot past the list holding a data disk the file no longer lists,
    and a disk marked remove that is still attached. Reordered entries pass:
    their serials follow their slots, so the mount check catches them."""
    config = config or {}
    wanted = {d["slot"]: d for d in disks or []}
    playbook = f"playbooks/remove-data-disk.yaml -e host={host}" if host else "playbooks/remove-data-disk.yaml"
    problems = []
    for n in range(1, DATA_DISKS_MAX + 1):
        slot = f"scsi{n}"
        value = config.get(slot)
        if value is None:
            continue
        found = _proxmox_disk_serial(value)
        disk = wanted.get(slot)
        if disk is None:
            if re.search(r"-data\d*$", found):
                problems.append(f"{slot} holds the data disk {found}, which the network file no longer lists. "
                                f"Put its entry back with remove: true and run {playbook} to remove it.")
            continue
        if found != disk["serial"]:
            what = f"the disk {found}" if found else "a disk with no serial"
            problems.append(f"{slot} already holds {what} ({str(value).split(',')[0]}), not {disk['serial']}, "
                            "so the data disk can't go there. If it came with the template, rebuild the template "
                            "without it.")
        elif disk.get("remove"):
            problems.append(f"{slot} ({found}) is marked remove: true but is still attached. Run {playbook} to "
                            "remove it, or take remove: out to keep it.")
    return problems


def proxmox_data_disk_removable(config, disks, tags=(), required_tags=()):
    """What playbooks/remove-data-disk.yaml may remove from a VM whose
    Proxmox configuration is config (docs/plans/completed/DATA-DISK.md, 3.10):
    {problems, disks}. disks are the entries of vm.data_disks marked remove
    whose slot still holds a disk; problems, when there are any, mean
    nothing may be removed. tags are the VM's, required_tags the ones it
    must carry to be the project's.

    Never removed: scsi0 (the OS disk, which a linked clone shares with its
    template) or anything else outside scsi1 to scsi8; the cloud-init drive;
    a template's base image, or a volume backed by one; a disk whose serial
    isn't its entry's; the service's disk; any disk of a template, or of a
    VM that isn't the project's."""
    config = config or {}
    problems = []
    if str(config.get("template", "0")) == "1":
        problems.append("the VM is a template; its disks are never removed.")
    missing = [t for t in required_tags if t not in set(tags or ())]
    if missing:
        problems.append(f"the VM doesn't have the tags {', '.join(missing)}, so this project doesn't treat it "
                        "as its own.")
    removing = []
    for disk in disks or []:
        if not disk.get("remove"):
            continue
        slot = disk["slot"]
        if slot not in {f"scsi{n}" for n in range(1, DATA_DISKS_MAX + 1)}:
            problems.append(f"{slot} isn't a data disk slot; only scsi1 to scsi{DATA_DISKS_MAX} are.")
            continue
        if disk.get("service_path"):
            problems.append(f"{slot} ({disk['serial']}) is where the service keeps its data "
                            f"({disk['service_path']}): it can grow but can't be removed.")
            continue
        value = config.get(slot)
        if value is None:
            continue  # already gone: a placeholder
        volume = str(value).split(",")[0]
        found = _proxmox_disk_serial(value)
        if "cloudinit" in str(value) or "media=cdrom" in str(value):
            problems.append(f"{slot} is the cloud-init drive ({volume}), not a data disk.")
        elif re.search(r"(?:^|[:/])base-\d+-disk-\d+", volume):
            problems.append(f"{slot} ({volume}) is, or is backed by, a template's base image.")
        elif found != disk["serial"]:
            problems.append(f"{slot} holds {('the disk ' + found) if found else 'a disk with no serial'} "
                            f"({volume}), not {disk['serial']}.")
        else:
            removing.append({**disk, "volume": volume})
    return {"problems": problems, "disks": [] if problems else removing}


def proxmox_cloudinit_wanted(attach, searchdomain=""):
    """The cloud-init options that give a VM's first boot the address its
    deploy moves it to (vm.attach): ipconfig0, nameserver and, when given,
    searchdomain. proxmox/template/first-address.py reads them in the VM."""
    wanted = {"ipconfig0": f"ip={attach['ip']}/{attach['prefix_length']},gw={attach['gateway']}",
              "nameserver": str(attach["nameserver"])}
    if searchdomain:
        wanted["searchdomain"] = str(searchdomain)
    return wanted


def proxmox_cloudinit_changes(config, wanted):
    """The options in wanted that a VM's configuration doesn't have yet."""
    config = config or {}
    return {k: v for k, v in (wanted or {}).items() if str(config.get(k, "")) != str(v)}


def network_config_capacity_errors(network_configs, node_cpus):
    """Hosts asking for more cores than the Proxmox node has: their VM
    wouldn't start."""
    errors = []
    for name, config in network_configs.items():
        for h in config.get("hosts") or []:
            cores = h.get("cores")
            if isinstance(cores, int) and not isinstance(cores, bool) and node_cpus and cores > int(node_cpus):
                errors.append(f"host {host_id(name, h['name'])}: cores {cores} is more than the "
                              f"{node_cpus} CPUs the Proxmox node has, so the VM wouldn't start.")
    return errors


def network_config_capacity_warnings(network_configs, vms, node_memory_bytes, template_memory_mb):
    """A warning when every declared host's memory together is more than the
    node has. Proxmox allows that (VMs rarely use all of it), so it's not an
    error. A host without memory_mb counts with its VM's current memory, or
    the template's for a VM still to be made."""
    by_id = {int(vm["vmid"]): (vm.get("config") or {}).get("memory") for vm in vms or []}
    total = 0
    for config in network_configs.values():
        for h in config.get("hosts") or []:
            asked = h.get("memory_mb")
            if not isinstance(asked, int) or isinstance(asked, bool):
                asked = by_id.get(int(h["vm_id"])) or template_memory_mb
            total += int(asked)
    node_mb = int(node_memory_bytes or 0) // (1024 * 1024)
    if node_mb and total > node_mb:
        return [f"The hosts in networks/ together have {total} MB of memory, more than the "
                f"{node_mb} MB the Proxmox node has. Proxmox allows this, but under load the "
                "node may swap or stop VMs."]
    return []


def _serves_tls(host, port, hosts):
    """Whether a host serves a port over TLS itself, with its certificate:
    a RabbitMQ node's management UI, or its web_mqtt's or web_stomp's TLS
    listener, where its network has an OpenBao PKI. hosts: the inventory's
    hosts, for a joining node's cluster's plugins."""
    if host.get("type") == "rabbitmq":
        provider = host["network"]["security"]["pki"]["provider"]
        settings = host.get("settings") or {}
        tls_on = _int(settings.get("tls_port", RABBITMQ_DEFAULTS["tls_port"])) != 0
        if provider == "openbao" and tls_on and dict(rabbitmq_ports(host, provider)).get("management.port") == port:
            return True
        # The web plugins' TLS listeners, wherever their plugin's on.
        find = lambda name: next((h for h in hosts.values()
                                  if h["network"]["name"] == host["network"]["name"] and h["name"] == name), None)
        tls = {p for what, p in rabbitmq_ports(host, provider, rabbitmq_plugins(host, find))
               if what in ("web_mqtt.tls_port", "web_stomp.tls_port")}
        return provider == "openbao" and port in tls
    return False


def network_config_inventory(network_configs):
    """Turns valid network files into what the deploy playbooks use.

    Returns {"networks": {name: network}, "hosts": {id: vm}}, keyed by host
    ID (<network>.<host>, see host_id), where each vm has its declared
    settings (name is the short host name, also its Proxmox VM name; cpu is
    "" when not set, for the project default vm_cpu_type; cores and
    memory_mb are 0 when not set, which leaves the VM's own) plus:
      id       its host ID, also its name in the Ansible inventory
      network  the network it belongs to
      template the template it asks for: its own template:, else its
               network's, else None for the site's default
               (nixos_templates.resolve, docs/plans/completed/NIXOS-TEMPLATES.md 3.3)
      zone     "lan" or "dmz": which of its network's bridges it is on.
               Routers are "lan".
      attach   where its first network card (net0, ens18) sits: the bridge,
               its address there, and the gateway and DNS server it uses.
               via_router is the host ID of the router it is reached
               through, or "".
               For a router that is the upstream network at wan_ip; for
               everything else its own network's bridge for its zone, at ip.
      nics     extra network cards: a router's LAN card (net1) on its own
               bridge, its DMZ card (net2) when the network has a DMZ, and
               its transit card (net3, with tag) when the network is
               attached to a transit gateway; a transit gateway's trunk
               card (net1, with trunks)
      nics_absent
               cards to take off: a router's net2 when its network has no
               DMZ, and its net3 when it isn't attached to a transit gateway
      expose   ports forwarded to it from its router's WAN address
      reached_from
               the isolated networks whose upstream rules name it:
               {network, router_id, wan_ip, ports} by network name. Their
               routers hold its address, so they are redeployed when it
               changes; it sees their connections from wan_ip.
      dns_name its name in its router's DNS server, <name>.<domain>, or ""
               on a home network, which has no DNS server here
      reach    its reach: entries as written, {host, port, proto}
      uses     its uses: entries, {host (the host ID), port (None when
               not given), proto, why, opened (see host_relations)}
      uses_ignore
               its uses_ignore: entries, {host (the host ID), why}; [] for
               "all", which uses_ignore_all says
      uses_ignore_all
               whether it ignores every detected relationship
      deploy_blocked
               why it can't be deployed yet, though the files are valid:
               each use a router would drop (host_relations). Deploys of
               it stop before changing anything; validation warns
    and each network has:
      router         the name of its router host, or ""
      router_id      that router's host ID, or ""
      router_wan_ip  that router's upstream address, or ""
      domain         its DNS domain
      dns_records    {name, fqdn, ip} for every host on it, which its
                     router's DNS server answers
      port_forwards  {name, host, zone, proto, wan_port, lan_ip, lan_port}
                     built from its hosts' expose: entries, for its router
      dmz            its DMZ, or {}: bridge, cidr, prefix_length, gateway
                     (the router's DMZ address, also the DMZ's DNS server)
                     and dhcp ({} when the DMZ has no DHCP)
      dmz_rules      what DMZ hosts may reach on the LAN: {name, src_host,
                     src_ip, dst_host, dst_ip, proto, port}. Built from proxy
                     routes (a DMZ proxy to its LAN backends) and reach:.
      upstream_rules what its hosts may reach on the upstream network, from
                     reach: entries naming <upstream>.<host>: {name,
                     src_host, src_ip, src_zone, dst_host (the host ID),
                     dst_ip, proto, port}. [] on a home network.
      upstream_dns_records
                     {names, ip} for each upstream host its rules name, which
                     its router's DNS server answers too: the host's full
                     names (<name>.home.arpa and each alias), as in its
                     certificate. Nothing else of the upstream is published.
      transit        on an isolated network attached to a transit gateway
                     (docs/plans/completed/TRANSIT-GATEWAY.md), its router's side of
                     the link, else {}: gateway (the transit network),
                     gateway_id (its transit_gateway host), bridge, vlan,
                     link, prefix_length, address (the router's), peer (the
                     gateway's), route_table, and routes: every other
                     attached network's subnets, which the router sends to
                     the gateway, whose tables decide.
      transit_rules_out
                     what its hosts may reach through the gateway, from
                     reach: entries naming a host on an attached network:
                     {name, src_host, src_ip, src_zone, dst_host (the host
                     ID), dst_network, dst_ip, dst_zone, proto, port}
      transit_rules_in
                     what hosts on other attached networks may reach here:
                     {name, src_host (the host ID), src_network, src_ip,
                     dst_host, dst_ip, dst_zone, proto, port}
      transit_dns_records
                     {names, ip} for each host its transit rules reach, for
                     its router's DNS server, as upstream_dns_records
      attachments    on a transit network, its attachments: {network,
                     router_id, vlan, link, prefix_length, interface (the
                     gateway's, tgw<vlan>), address (the gateway's), peer
                     (the router's), route_table, kernel_table, subnets
                     (every subnet of the network, the only sources the
                     gateway accepts from it)}; [] elsewhere
      route_tables   on a transit network, {name, kernel_table,
                     associations, propagations, routes}, routes being
                     transit_effective_routes'; [] elsewhere
      transit_gateway_id
                     on a transit network, its transit_gateway host's ID
      vpn            its router's WireGuard VPN, or {}: cidr, prefix_length,
                     address (the router's), port, endpoint, peers
                     ({name, ip, public_key}; public_key "" means the deploy
                     makes a key pair) and allowed_ips (what clients route
                     through it)
      proxy          the name of its proxy host, or ""
      proxy_id       that proxy's host ID, or ""
      proxy_routes   {name, fqdn, host, backend_ip, port, external} built
                     from its hosts' proxy: entries, for its proxy. Their
                     names are also in dns_records, at the proxy's address.
                     When any is external, port_forwards also sends the
                     router's tcp 443 and 80 to the proxy.
      proxy_internal_sources
                     subnets allowed to use routes that aren't external:
                     the network's, its VPN's and the proxy's own loopback
      security       its security: block with the strategy's preset filled
                     in; read it with network_security
    """
    networks = {}
    for name, config in network_configs.items():
        net = config["network"]
        cidr = ipaddress.IPv4Network(str(net["cidr"]))
        router = next((h["name"] for h in config.get("hosts") or [] if h["type"] == "router"), "")
        proxy = next((h["name"] for h in config.get("hosts") or [] if h["type"] == "proxy"), "")
        tgw = next((h["name"] for h in config.get("hosts") or [] if h["type"] == TRANSIT_GATEWAY), "")
        networks[name] = {
            "name": name,
            "type": net["type"],
            "bridge": net["bridge"],
            "cidr": str(cidr),
            "prefix_length": cidr.prefixlen,
            # A transit network has neither: only its gateway VM is on it.
            "gateway": str(net.get("gateway") or ""),
            "nameserver": str(net.get("nameserver") or ""),
            "upstream": net.get("upstream", ""),
            "dhcp": net.get("dhcp") or {},
            "router": router,
            "router_id": host_id(name, router) if router else "",
            "router_wan_ip": "",
            "domain": network_domain(net),
            "dns_records": [],
            "port_forwards": [],
            "proxy": proxy,
            "proxy_id": host_id(name, proxy) if proxy else "",
            "proxy_routes": [],
            "proxy_internal_sources": [],
            "vpn": {},
            "dmz": _dmz(net.get("dmz")),
            "dmz_rules": [],
            "upstream_rules": [],
            "upstream_dns_records": [],
            "transit": {},
            "transit_rules_out": [],
            "transit_rules_in": [],
            "transit_dns_records": [],
            "attachments": [],
            "route_tables": [],
            "transit_gateway_id": host_id(name, tgw) if tgw else "",
            "security": _resolve_security(
                name, net.get("security"),
                next((h["name"] for h in config.get("hosts") or [] if h["type"] == "openbao"), None)),
        }
    for name, config in network_configs.items():
        for h in config.get("hosts") or []:
            if h["type"] == "router":
                networks[name]["router_wan_ip"] = str(h["wan_ip"])
                vpn = (h.get("settings") or {}).get("vpn")
                if vpn:
                    networks[name]["vpn"] = _vpn(vpn, networks[name], str(h["wan_ip"]))
            net = networks[name]
            net["dns_records"].append({"name": h["name"], "fqdn": f"{h['name']}.{net['domain']}",
                                       "ip": str(h["ip"])})
            upstream_hosts = (network_configs.get(config["network"].get("upstream")) or {}).get("hosts") or []
            for e in _expose_entries(h, upstream_hosts):
                net["port_forwards"].append({"name": e["name"], "host": h["name"], "zone": _zone(h),
                                             "proto": e["proto"], "wan_port": e["wan_port"],
                                             "lan_ip": str(h["ip"]), "lan_port": e["port"],
                                             "from": e["from"], "from_names": e["from_names"]})
            for r in h.get("proxy") or []:
                net["proxy_routes"].append({"name": r["name"], "fqdn": f"{r['name']}.{net['domain']}",
                                            "host": h["name"], "backend_ip": str(h["ip"]),
                                            "port": int(r["port"]),
                                            "external": bool(r.get("external", False))})
        net = networks[name]
        if net["proxy"]:
            proxy_ip = next(str(h["ip"]) for h in config["hosts"] if h["name"] == net["proxy"])
            for r in net["proxy_routes"]:
                net["dns_records"].append({"name": r["name"], "fqdn": r["fqdn"], "ip": proxy_ip})
            proxy_zone = next(_zone(h) for h in config["hosts"] if h["name"] == net["proxy"])
            if any(r["external"] for r in net["proxy_routes"]):
                for label, port in EXTERNAL_PROXY_PORTS:
                    net["port_forwards"].append({"name": f"{net['proxy']}-{label}", "host": net["proxy"],
                                                 "zone": proxy_zone, "proto": "tcp", "wan_port": port,
                                                 "lan_ip": proxy_ip, "lan_port": port, "from": [],
                                                 "from_names": []})
        # The DMZ isn't included: a DMZ host could otherwise use internal
        # routes to get around the router's DMZ → LAN rules.
        net["proxy_internal_sources"] = ([net["cidr"]] + ([net["vpn"]["cidr"]] if net["vpn"] else [])
                                         + ["127.0.0.0/8"])
        if net["dmz"]:
            net["dmz_rules"] = _dmz_rules(net, config["hosts"])
    reached_from = {}
    for name, config in network_configs.items():
        net = networks[name]
        if net["type"] != "isolated":
            continue
        upstream_hosts = (network_configs.get(net["upstream"]) or {}).get("hosts") or []
        net["upstream_rules"] = _upstream_rules(config["hosts"], upstream_hosts, net["upstream"])
        by_name = {h["name"]: h for h in upstream_hosts}
        for dst in dict.fromkeys(r["dst_host"] for r in net["upstream_rules"]):
            h = by_name[dst.partition(".")[2]]
            net["upstream_dns_records"].append({
                "names": [f"{n}.{HOME_SUFFIX}" for n in [h["name"]] + list(h.get("aliases") or [])]
                         # A reached proxy's routes: a reach to the upstream is
                         # masqueraded to the router's WAN address, on the
                         # upstream's own subnet, so internal routes take it too.
                         + (_route_names(networks.get(net["upstream"]), external_only=False)
                            if h.get("type") == "proxy" else []),
                "ip": str(h["ip"])})
        for r in net["upstream_rules"]:
            entry = reached_from.setdefault(r["dst_host"], {}).setdefault(
                name, {"network": name, "router_id": net["router_id"], "wan_ip": net["router_wan_ip"], "ports": []})
            port = f"{r['proto']}/{r['port']}"
            if port not in entry["ports"]:
                entry["ports"].append(port)

    _transit_inventory(network_configs, networks)

    hosts = {}
    for name, config in network_configs.items():
        net = networks[name]
        for h in config.get("hosts") or []:
            is_router = h["type"] == "router"
            is_tgw = h["type"] == TRANSIT_GATEWAY
            zone = _zone(h)
            attach_net = networks[net["upstream"]] if is_router or is_tgw else net
            # Where net0 sits: the bridge's settings, for the host's zone.
            segment = net["dmz"] if zone == "dmz" else attach_net
            disks = resolve_data_disks(h)
            hosts[host_id(name, h["name"])] = {
                "id": host_id(name, h["name"]),
                "name": h["name"],
                "type": h["type"],
                "vm_id": int(h["vm_id"]),
                "template": h.get("template") or config["network"].get("template") or None,
                "ip": str(h["ip"]),
                "full_clone": bool(h.get("full_clone", False)),
                "core": h.get("core") is True,
                # "" means the project default, vm_cpu_type.
                "cpu": h.get("cpu", ""),
                # 0 means not set: the VM keeps what it has.
                "cores": int(h.get("cores", 0)),
                "memory_mb": int(h.get("memory_mb", 0)),
                # {} without swap: (resolve_swap, docs/plans/completed/SWAP.md).
                "swap": resolve_swap(h),
                "settings": h.get("settings") or {},
                # Each disk with its slot, serial and mount (resolve_data_disks).
                # data_disk is the first, the service's disk: {} when there's
                # none, or it is being removed.
                "data_disks": disks,
                "data_disk": disks[0] if disks and not disks[0]["remove"] else {},
                "network": net,
                "zone": zone,
                "attach": {
                    "network": attach_net["name"],
                    "zone": zone,
                    "bridge": segment["bridge"],
                    "ip": str(h["wan_ip"] if is_router else h["ip"]),
                    "prefix_length": segment["prefix_length"],
                    "gateway": segment["gateway"],
                    "nameserver": segment["nameserver"],
                    "via_router": attach_net["router_id"] if attach_net["type"] == "isolated" else "",
                },
                "nics": _nics(net, is_router, is_tgw),
                # A router's DMZ card once its DMZ is removed, and its transit
                # card once its network is detached.
                "nics_absent": ((["net2"] if is_router and not net["dmz"] else [])
                                + (["net3"] if is_router and not net["transit"] else [])),
                "expose": _expose_entries(
                    h, (network_configs.get(config["network"].get("upstream")) or {}).get("hosts") or []),
                # From app-settings/<network>/<host>.yaml, and the option
                # its type merges them into ("" when it takes none).
                "app_settings": (config.get("app_settings") or {}).get(h["name"], {}),
                "app_settings_option": (app_settings_spec(h["type"]) or {}).get("option", ""),
                "app_settings_depth": (app_settings_spec(h["type"]) or {}).get("depth", 2),
                "reached_from": [v for _, v in sorted(reached_from.get(host_id(name, h["name"]), {}).items())],
                "dns_name": f"{h['name']}.{net['domain']}" if net["type"] == "isolated" else "",
                "aliases": list(h.get("aliases") or []),
                # Its full names, for certificates: on a home network
                # <name>.home.arpa and each alias, elsewhere <name>.<domain>.
                "names": ([f"{n}.{HOME_SUFFIX}" for n in [h["name"]] + list(h.get("aliases") or [])]
                          if net["type"] == "home" else [f"{h['name']}.{net['domain']}"]),
                "reach": [{"host": str(e["host"]), "port": int(e["port"]), "proto": e.get("proto", "tcp")}
                          for e in h.get("reach") or []],
                "uses": [{"host": str(u["host"]) if "." in str(u["host"]) else host_id(name, u["host"]),
                          "port": int(u["port"]) if u.get("port") is not None else None,
                          "proto": u.get("proto", "tcp"), "why": u.get("why", ""), "opened": ""}
                         for u in h.get("uses") or []],
                "uses_ignore": [{"host": str(i["host"]) if "." in str(i["host"]) else host_id(name, i["host"]),
                                 "why": i.get("why", "")}
                                for i in (h.get("uses_ignore") if isinstance(h.get("uses_ignore"), list) else [])],
                "uses_ignore_all": h.get("uses_ignore") == "all",
                "deploy_blocked": [],
            }
    inventory = {"networks": networks, "hosts": hosts}
    # A route whose backend serves its port over TLS itself: the proxy
    # connects with https://, checking the backend's certificate by name.
    for net in networks.values():
        for r in net.get("proxy_routes") or []:
            backend = hosts.get(host_id(net["name"], r["host"]))
            r["backend_tls"] = bool(backend) and _serves_tls(backend, r["port"], hosts)
            r["backend_name"] = (backend.get("dns_name") or (backend.get("names") or [""])[0]) if backend else ""
    for e in host_relations(inventory):
        if e["source"] != "uses":
            continue
        for u in hosts[e["from"]]["uses"]:
            if (u["host"], u["port"], u["proto"]) == (e["to"], e["port"], e["proto"]):
                u["opened"] = e["opened"]
        if e["blocked"]:
            hosts[e["from"]]["deploy_blocked"].append(e["blocked"])
    return inventory


def _nics(net, is_router, is_tgw):
    """A host's extra network cards. A router's LAN card (net1), its DMZ
    card (net2) when the network has a DMZ, and its transit card (net3,
    tagged with the attachment's vlan) when the network is attached to a
    transit gateway. A transit gateway's one trunk card (net1), carrying
    every attachment's vlan."""
    if is_router:
        return ([{"interface": "net1", "bridge": net["bridge"]}]
                + ([{"interface": "net2", "bridge": net["dmz"]["bridge"]}] if net["dmz"] else [])
                + ([{"interface": "net3", "bridge": net["transit"]["bridge"], "tag": net["transit"]["vlan"]}]
                   if net["transit"] else []))
    if is_tgw:
        return [{"interface": "net1", "bridge": net["bridge"],
                 "trunks": [a["vlan"] for a in net["attachments"]]}]
    return []


def _route_names(net, external_only):
    """The full names of a network's proxy routes, for another network's
    router to answer when its hosts reach that proxy
    (docs/plans/NEW-ROLES-DEVELOPMENT.md, F7)."""
    return [r["fqdn"] for r in (net or {}).get("proxy_routes") or [] if r["external"] or not external_only]


def _transit_inventory(network_configs, networks):
    """Fills in the transit keys of network_config_inventory's networks:
    each transit network's attachments and route tables, each attached
    network's transit link and routes, and the transit rules and DNS
    records from reach: entries naming hosts on attached networks."""
    transit = _transit_module()
    for name, config in network_configs.items():
        net = networks[name]
        if net["type"] != "transit":
            continue
        block = config["network"]
        effective = transit.transit_effective_routes(config, network_configs)
        kernel = transit.transit_kernel_tables(config)
        attachments = block.get("attachments") or []
        for a in attachments:
            link = ipaddress.IPv4Network(str(a["link"]))
            gw_address, router_address = (str(ip) for ip in link.hosts())
            other = networks[a["network"]]
            subnets = [cidr for _, cidr in transit.transit_attachment_subnets(network_configs, a["network"])]
            routes = [cidr for b in attachments if b["network"] != a["network"]
                      for _, cidr in transit.transit_attachment_subnets(network_configs, b["network"])]
            net["attachments"].append({
                "network": a["network"], "router_id": other["router_id"], "vlan": int(a["vlan"]),
                "link": str(link), "prefix_length": link.prefixlen, "interface": f"tgw{int(a['vlan'])}",
                "address": gw_address, "peer": router_address, "route_table": a["route_table"],
                "kernel_table": kernel[a["route_table"]], "subnets": subnets})
            other["transit"] = {
                "gateway": name, "gateway_id": net["transit_gateway_id"], "bridge": net["bridge"],
                "vlan": int(a["vlan"]), "link": str(link), "prefix_length": link.prefixlen,
                "address": router_address, "peer": gw_address, "route_table": a["route_table"],
                "routes": routes}
        for t in block.get("route_tables") or []:
            net["route_tables"].append({
                "name": t["name"], "kernel_table": kernel[t["name"]],
                "associations": [a["network"] for a in attachments if a["route_table"] == t["name"]],
                "propagations": list(t.get("propagations") or []),
                "routes": effective[t["name"]]})
    for name, config in network_configs.items():
        net = networks[name]
        if not net["transit"]:
            continue
        seen = set()
        for h in config.get("hosts") or []:
            for e in h.get("reach") or []:
                network, _, dst_name = str(e["host"]).partition(".")
                if not dst_name or network == net["upstream"]:
                    continue
                dst_net = networks.get(network)
                if not dst_net or dst_net["transit"].get("gateway") != net["transit"]["gateway"]:
                    continue
                proto, port = e.get("proto", "tcp"), int(e["port"])
                key = (h["name"], e["host"], proto, port)
                if key in seen:
                    continue
                seen.add(key)
                dst = next(d for d in network_configs[network]["hosts"] if d["name"] == dst_name)
                net["transit_rules_out"].append({
                    "name": f"{h['name']} to {e['host']} {proto}/{port}",
                    "src_host": h["name"], "src_ip": str(h["ip"]), "src_zone": _zone(h),
                    "dst_host": e["host"], "dst_network": network, "dst_ip": str(dst["ip"]),
                    "dst_zone": _zone(dst), "proto": proto, "port": port})
                dst_net["transit_rules_in"].append({
                    "name": f"{host_id(name, h['name'])} to {dst_name} {proto}/{port}",
                    "src_host": host_id(name, h["name"]), "src_network": name, "src_ip": str(h["ip"]),
                    "dst_host": dst_name, "dst_ip": str(dst["ip"]), "dst_zone": _zone(dst),
                    "proto": proto, "port": port})
                if not any(r["ip"] == str(dst["ip"]) for r in net["transit_dns_records"]):
                    # A reached proxy's routes too, the external ones: transit
                    # isn't NATed, and internal routes take only the proxy's
                    # own network (proxy_internal_sources).
                    net["transit_dns_records"].append({
                        "names": [f"{dst_name}.{dst_net['domain']}"]
                                 + (_route_names(dst_net, external_only=True) if dst.get("type") == "proxy" else []),
                        "ip": str(dst["ip"])})


def _vpn(vpn, net, wan_ip):
    cidr = ipaddress.IPv4Network(str(vpn["cidr"]))
    port = int(vpn.get("port", DEFAULT_VPN_PORT))
    return {
        "cidr": str(cidr),
        "prefix_length": cidr.prefixlen,
        "address": str(next(cidr.hosts())),
        "port": port,
        # Where clients send their packets. The router's WAN address only
        # works from the upstream network.
        "endpoint": f"{vpn.get('endpoint') or wan_ip}:{port}",
        "peers": [{"name": p["name"], "ip": str(p["ip"]), "public_key": p.get("public_key", "")}
                  for p in vpn.get("peers") or []],
        "allowed_ips": [net["cidr"]] + ([net["dmz"]["cidr"]] if net["dmz"] else []) + [str(cidr)],
    }


def _zone(host):
    return "lan" if host["type"] == "router" else host.get("zone", "lan")


def _dmz(dmz):
    """A network's dmz: block as the inventory carries it, or {}."""
    if not dmz:
        return {}
    cidr = ipaddress.IPv4Network(str(dmz["cidr"]))
    return {
        "bridge": dmz["bridge"],
        "cidr": str(cidr),
        "prefix_length": cidr.prefixlen,
        "gateway": str(dmz["gateway"]),
        # The router's DNS server answers on its DMZ address too.
        "nameserver": str(dmz["gateway"]),
        "dhcp": dmz.get("dhcp") or {},
    }


def _dmz_rules(net, hosts):
    """What DMZ hosts may reach on the LAN: a DMZ proxy's LAN backends, then
    each DMZ host's reach: entries. Duplicates are dropped."""
    by_name = {h["name"]: h for h in hosts}
    wanted = []
    if net["proxy"] and _zone(by_name[net["proxy"]]) == "dmz":
        for r in net["proxy_routes"]:
            if _zone(by_name[r["host"]]) == "lan":
                wanted.append((net["proxy"], r["host"], "tcp", r["port"], f"proxy route {r['name']}"))
    for h in hosts:
        for e in h.get("reach") or []:
            if "." in str(e["host"]):  # a host on the upstream: _upstream_rules
                continue
            wanted.append((h["name"], e["host"], e.get("proto", "tcp"), int(e["port"]), "reach"))
    rules, seen = [], set()
    for src, dst, proto, port, why in wanted:
        if (src, dst, proto, port) in seen:
            continue
        seen.add((src, dst, proto, port))
        rules.append({"name": f"{src} to {dst} {proto}/{port} ({why})",
                      "src_host": src, "src_ip": str(by_name[src]["ip"]),
                      "dst_host": dst, "dst_ip": str(by_name[dst]["ip"]),
                      "proto": proto, "port": port})
    return rules


def _upstream_rules(hosts, upstream_hosts, upstream):
    """What a network's hosts may reach on its upstream: each host's reach:
    entries naming <upstream>.<host>, in host order. Duplicates are dropped.
    Entries naming another network's host go through a transit gateway
    (_transit_inventory)."""
    by_name = {h["name"]: h for h in upstream_hosts}
    rules, seen = [], set()
    for h in hosts:
        for e in h.get("reach") or []:
            if str(e["host"]).partition(".")[0] != upstream or "." not in str(e["host"]):
                continue
            proto, port = e.get("proto", "tcp"), int(e["port"])
            key = (h["name"], e["host"], proto, port)
            if key in seen:
                continue
            seen.add(key)
            dst = by_name[str(e["host"]).partition(".")[2]]
            rules.append({"name": f"{h['name']} to {e['host']} {proto}/{port}",
                          "src_host": h["name"], "src_ip": str(h["ip"]), "src_zone": _zone(h),
                          "dst_host": e["host"], "dst_ip": str(dst["ip"]),
                          "proto": proto, "port": port})
    return rules


def host_client_networks(vm, inventory):
    """Subnets that can reach a host: its own network's, its router's VPN
    when there is one, and the upstream network's when the host exposes
    ports through its router (forwarded connections keep their upstream
    source address), or only the from: sources when every expose: entry
    has them. A LAN host also gets each DMZ host that a DMZ rule lets
    reach it, as a /32. A DMZ host also gets its DMZ subnet. A host that
    isolated networks' upstream rules name gets each of their routers'
    WAN addresses as a /32: the source address it sees."""
    net = vm["network"]
    dmz = net.get("dmz") or {}
    cidrs = [dmz["cidr"], net["cidr"]] if vm.get("zone") == "dmz" else [net["cidr"]]
    for rule in net.get("dmz_rules") or []:
        if rule["dst_host"] == vm["name"] and f"{rule['src_ip']}/32" not in cidrs:
            cidrs.append(f"{rule['src_ip']}/32")
    if net.get("vpn"):
        cidrs.append(net["vpn"]["cidr"])
    if vm.get("expose") and net["type"] == "isolated" and net["upstream"] in inventory["networks"]:
        # Narrowed to the from: sources when every entry has them
        # (docs/plans/completed/EXPOSE-FROM.md, decision 6).
        if all(e.get("from") for e in vm["expose"]):
            for source in sorted({s for e in vm["expose"] for s in e["from"]},
                                 key=lambda c: ipaddress.IPv4Network(c).network_address):
                if source not in cidrs:
                    cidrs.append(source)
        else:
            cidrs.append(inventory["networks"][net["upstream"]]["cidr"])
    for r in vm.get("reached_from") or []:
        if r["wan_ip"] and f"{r['wan_ip']}/32" not in cidrs:
            cidrs.append(f"{r['wan_ip']}/32")
    # Hosts on other networks whose reach: entries name it through a
    # transit gateway: nothing is NATed, so they arrive as themselves.
    for r in net.get("transit_rules_in") or []:
        if r["dst_host"] == vm["name"] and f"{r['src_ip']}/32" not in cidrs:
            cidrs.append(f"{r['src_ip']}/32")
    # Hosts on home networks that use it from another network: they
    # connect with their own address, directly or through a port forward.
    # (Uses from isolated networks arrive as their router's wan_ip, above.)
    me = vm.get("id") or host_id(net["name"], vm["name"])
    for other in inventory["hosts"].values():
        if other["network"]["name"] == net["name"] or other["network"]["type"] != "home":
            continue
        if any(u["host"] == me for u in other.get("uses") or []):
            ip = ipaddress.IPv4Address(other["ip"])
            if not any(ip in ipaddress.IPv4Network(c) for c in cidrs):
                cidrs.append(f"{other['ip']}/32")
    return cidrs


def network_cidrs(entries, inventory):
    """entries with each network name replaced by that network's subnet.
    Subnets are kept as they are. Duplicates are dropped."""
    result = []
    for item in entries or []:
        item = str(item)
        cidr = inventory["networks"][item]["cidr"] if item in inventory["networks"] else item
        if cidr not in result:
            result.append(cidr)
    return result


ADDRESS_RE = re.compile(r"^nixlab-address: (\S+) on (\S+)$", re.M)


def recorded_address(description):
    """The address a deploy recorded in a VM's Proxmox notes, or {}."""
    match = ADDRESS_RE.search(description or "")
    return {"ip": match.group(1), "bridge": match.group(2)} if match else {}


DNS_RE = re.compile(r"^nixlab-dns: (\S+)$", re.M)
# What a VM runs, as a deploy records it after each switch
# (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4): rev is channel:<rev> for a host
# adopted but not pinned yet.
NIXPKGS_RE = re.compile(r"^nixpkgs: template=(\S+) release=(\S+) rev=(\S+)$", re.M)


def recorded_nixpkgs(description):
    """What a VM's Proxmox notes say it runs: {template, release, rev,
    pinned}, or {} when they don't say."""
    match = NIXPKGS_RE.search(description or "")
    if not match:
        return {}
    rev = match.group(3)
    return {"template": match.group(1), "release": match.group(2),
            "rev": rev.removeprefix("channel:"), "pinned": not rev.startswith("channel:")}


def recorded_dns_name(description):
    """The DNS name a deploy recorded in a VM's Proxmox notes, or ""."""
    match = DNS_RE.search(description or "")
    return match.group(1) if match else ""


def _set_line(description, pattern, line):
    """description with the line matching pattern replaced by line, or line
    added at the end. An empty line removes the matching one."""
    if pattern.search(description):
        if line:
            return pattern.sub(line, description, count=1)
        return re.sub(r"\n{2,}", "\n", pattern.sub("", description, count=1)).strip("\n")
    if not line:
        return description
    return (description.rstrip("\n") + "\n" + line) if description.strip() else line


def record_nixpkgs(description, template, release, rev, pinned=True):
    """The VM's notes with its nixpkgs: line set to what it now runs
    (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4), keeping every other line. rev is
    the pin's, or the channel's revision (written channel:<rev>) for a host
    adopted but not pinned yet."""
    shown = rev if pinned else f"channel:{rev}"
    return _set_line(description or "", NIXPKGS_RE, f"nixpkgs: template={template} release={release} rev={shown}")


# A host's last template move (docs/plans/completed/NIXOS-TEMPLATES.md, 4.3, step 6).
MOVED_RE = re.compile(r"^nixlab-moved: from=(\S+) to=(\S+) date=(\S+) snapshot=(\S+)$", re.M)


def record_move(description, from_template, to_template, date, snapshot):
    """Proxmox notes with the host's last move as one line, replacing any
    earlier one: where from (a template, or channel), where to, when, and
    the snapshot it kept. Other lines are kept."""
    line = (f"nixlab-moved: from={from_template or 'channel'} to={to_template} date={date} "
            f"snapshot={snapshot}")
    return _set_line(description or "", MOVED_RE, line)


def clear_move(description, snapshot):
    """The notes without the nixlab-moved: line, when that move's snapshot
    is the one the VM was just rolled back to: the move is undone. A line
    for another snapshot is kept."""
    if recorded_move(description).get("snapshot") != snapshot:
        return description or ""
    return _set_line(description or "", MOVED_RE, "")


def recorded_move(description):
    """The host's last move from its notes: {from, to, date, snapshot}, or {}."""
    match = MOVED_RE.search(description or "")
    if not match:
        return {}
    return dict(zip(("from", "to", "date", "snapshot"), match.groups()))


# Where each data disk was mounted, as a deploy records it after its check
# (docs/plans/completed/DATA-DISK.md, 3.6): "scsi1=/var/lib/postgresql scsi2=/srv/b".
DATA_DISKS_RE = re.compile(r"^nixlab-data-disks: ?(.*)$", re.M)


def record_data_disks(description, disks):
    """The VM's notes with its nixlab-data-disks: line set to where each
    disk of vm.data_disks not marked remove is mounted, or the line taken
    out when there are none. Other lines are kept."""
    mounts = " ".join(f"{d['slot']}={d['mount']}" for d in disks or [] if not d.get("remove"))
    return _set_line(description or "", DATA_DISKS_RE, f"nixlab-data-disks: {mounts}" if mounts else "")


def recorded_data_disk_mounts(description, config, disks):
    """Where the VM's data disks were mounted: {slot: mount}, from its notes.
    A VM deployed before the record has only the one disk a type mounted
    at its path: when the record is missing and scsi1 holds the first disk
    of disks, that is its service_path. A disk on a type that used none
    was never mounted, so it isn't in the result."""
    match = DATA_DISKS_RE.search(description or "")
    if match:
        return dict(item.split("=", 1) for item in match.group(1).split() if "=" in item)
    first = next((d for d in disks or [] if d["slot"] == "scsi1"), None)
    if first and first.get("service_path") and _proxmox_disk_serial((config or {}).get("scsi1")) == first["serial"]:
        return {"scsi1": first["service_path"]}
    return {}


def data_disk_mount_changes(recorded, disks):
    """The disks of vm.data_disks whose recorded mount ({slot: mount}) isn't
    the one they now have: [{slot, serial, old, new}]. A new disk, or one
    marked remove, isn't a change. A reordered list looks the same as
    mounts that changed (3.6)."""
    return [{"slot": d["slot"], "serial": d["serial"], "old": recorded[d["slot"]], "new": d["mount"]}
            for d in disks or [] if not d.get("remove") and d["slot"] in recorded and recorded[d["slot"]] != d["mount"]]


def record_address(description, ip, bridge, dns_name=""):
    """The VM's notes with its recorded address set to ip on bridge, and its
    DNS name set to dns_name (or removed, when dns_name is empty).

    Other lines in the notes are kept.
    """
    description = _set_line(description or "", ADDRESS_RE, f"nixlab-address: {ip} on {bridge}")
    return _set_line(description, DNS_RE, f"nixlab-dns: {dns_name}" if dns_name else "")


def placement_candidates(vm, inventory, net0, description, new_clone, template_ip, template_bridge):
    """Where to look for a VM over SSH, in order.

    Each candidate is {ip, bridge, via_router, delay, timeout}. via_router
    names the router to go through ("" for direct). A candidate on another
    bridge than net0's means moving net0 there before looking.
    """
    # A new clone boots on its own address and bridge: roles/proxmox_vm
    # puts net0 there and sets its cloud-init address before the first start.
    if new_clone:
        return [_candidate(inventory, vm["attach"]["ip"], vm["attach"]["bridge"], 5, 300)]

    match = re.search(r"bridge=([^,]+)", net0 or "")
    current_bridge = match.group(1) if match else vm["attach"]["bridge"]
    recorded = recorded_address(description)
    attach = vm["attach"]
    wanted = []
    # Where the last deploy left it.
    if recorded and recorded["bridge"] == current_bridge:
        wanted.append((recorded["ip"], current_bridge, 0, 60))
    # Where it should be, if its card is already on that bridge.
    if attach["bridge"] == current_bridge:
        wanted.append((attach["ip"], current_bridge, 0, 60))
    # A first deploy from the template before cloud-init addresses
    # (docs/plans/TEMPLATE-IP.md) that stopped before the VM left the
    # template's address. Kept for one release.
    if current_bridge == template_bridge:
        wanted.append((template_ip, current_bridge, 0, 20))
    # A move that stopped after the address changed but before the card
    # moved, or the other way round.
    if attach["bridge"] != current_bridge:
        wanted.append((attach["ip"], attach["bridge"], 0, 60))
    if recorded and recorded["bridge"] != current_bridge:
        wanted.append((recorded["ip"], recorded["bridge"], 0, 60))

    result, seen = [], set()
    for ip, bridge, delay, timeout in wanted:
        if (ip, bridge) not in seen:
            seen.add((ip, bridge))
            result.append(_candidate(inventory, ip, bridge, delay, timeout))
    return result


def _candidate(inventory, ip, bridge, delay, timeout):
    net = next((n for n in inventory["networks"].values()
                if bridge in (n["bridge"], (n.get("dmz") or {}).get("bridge"))), None)
    via = net["router_id"] if net and net["type"] == "isolated" else ""
    return {"ip": ip, "bridge": bridge, "via_router": via, "delay": delay, "timeout": timeout}


# Host types whose deploys read secrets (roles/host_secrets, from their
# prepare.yml), so they use their network's secrets store. openbao makes
# its own; gitea_runner reads its gitea's, which its runner edge covers.
SECRET_TYPES = ("garage", "gitea", "ldap", "monitoring", "nats", "postgres", "workstation", "k3s_server", "jupyter",
                "spark_master", "spark_driver", "rabbitmq", "kafka")
# Edges in host_relations whose target must be up before the host that
# uses it is deployed. The rest (a proxy's backends, monitoring targets)
# only describe traffic: either side can be deployed first.
ORDERING_SOURCES = ("uses", "router", "secrets", "pki", "runner", "cluster", "rolling", "service")
DEFAULT_GITEA_HTTP_PORT = 3000


def _host_lookup(inventory):
    """Every name and address a host is known by -> its host ID: its ip,
    its full names (dns_name, and on a home network <name>.home.arpa and
    each alias) and, per network, its bare name ((network, name) keys)."""
    by = {}
    for hid, h in inventory["hosts"].items():
        by[h["ip"]] = hid
        for n in ([h["dns_name"]] if h.get("dns_name") else []) + list(h.get("names") or []):
            by[n] = hid
        by[(h["network"]["name"], h["name"])] = hid
    return by


def _target_host(target, network, lookup):
    """The host ID a host:port or URL target names, or None: its host
    part matched against addresses, full names, then the bare names of
    network."""
    text = str(target)
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0].rsplit("@", 1)[-1]
    name = text.rsplit(":", 1)[0] if text.count(":") == 1 else text
    return lookup.get(name) or lookup.get((network, name))


def _runner_gitea(h, inventory):
    """The host ID of the gitea a gitea_runner registers with:
    settings.gitea, or its network's only gitea (as
    roles/gitea_runner/defaults/main.yml finds it). None when neither."""
    net = h["network"]["name"]
    giteas = [g for g in inventory["hosts"].values()
              if g["network"]["name"] == net and g["type"] == "gitea"]
    wanted = (h.get("settings") or {}).get("gitea") or ""
    if wanted:
        return next((g["id"] for g in giteas if g["name"] == wanted), None)
    return giteas[0]["id"] if len(giteas) == 1 else None


def _use_path(src_net, src_zone, dst_net, dst_zone, dst_is_router):
    """What stands between a host and one it uses: "open" when nothing
    does, "reach" when the source's router drops it unless a reach: entry
    (or, from a DMZ proxy, a proxy route) opens it, "expose" when the
    target's router lets it in only through an expose: port forward, or
    None when no rule can open it. src_net and dst_net are networks with
    name, type and upstream, as the checker and the inventory have them."""
    if src_net["name"] == dst_net["name"]:
        return "reach" if src_zone == "dmz" and dst_zone == "lan" and not dst_is_router else "open"
    if src_net["type"] == "isolated":
        if dst_net["name"] == src_net["upstream"]:
            return "reach"
        gateway = (src_net.get("transit") or {}).get("gateway")
        if gateway and (dst_net.get("transit") or {}).get("gateway") == gateway and not dst_is_router:
            return "transit"
        return None
    if src_net["type"] == "transit" or dst_net["type"] == "transit":
        return None
    if dst_net["type"] == "home" or dst_is_router:
        return "open"
    return "expose"


def _use_opening(src, dst, use):
    """(opened, blocked) for a use from host src to host dst: see
    host_relations. A use without a port is opened by any rule between the
    two with its proto."""
    port, proto = use["port"], use["proto"]
    path = _use_path(src["network"], src["zone"], dst["network"], dst["zone"], dst["type"] == "router")
    if path == "open":
        return "none needed", ""

    def fits(rule_port, rule_proto):
        return rule_proto == proto and (port is None or int(rule_port) == port)

    what = f"{proto} {port}" if port is not None else f"any {proto} port"
    port_text = port if port is not None else "<port>"
    lead = f"host {src['name']} (network {src['network']['name']}): uses {use['host']} ({what})"
    tail = f" Deploying {src['name']} stops until then."
    if path == "transit":
        if any(r["src_host"] == src["name"] and r["dst_host"] == dst["id"] and fits(r["port"], r["proto"])
               for r in src["network"]["transit_rules_out"]):
            return "transit", ""
        router = src["network"]["router_id"]
        proto_text = "" if proto == "tcp" else f", proto: {proto}"
        return "", (f"{lead} through transit gateway {src['network']['transit']['gateway']}, which {router} "
                    f"drops. Add {{host: {dst['id']}, port: {port_text}{proto_text}}} to its reach:, then redeploy "
                    f"{router} and {dst['network']['router_id']}.{tail}")
    if path == "reach":
        same = src["network"]["name"] == dst["network"]["name"]
        rules, target = ((src["network"]["dmz_rules"], dst["name"]) if same
                         else (src["network"]["upstream_rules"], dst["id"]))
        if any(r["src_host"] == src["name"] and r["dst_host"] == target and fits(r["port"], r["proto"])
               for r in rules):
            return "reach", ""
        router = src["network"]["router_id"]
        where = "from the DMZ" if same else "on another network"
        proto_text = "" if proto == "tcp" else f", proto: {proto}"
        return "", (f"{lead} {where}, which {router} drops. Add {{host: {target}, "
                    f"port: {port_text}{proto_text}}} to its reach:, then redeploy {router}.{tail}")
    if any(fits(e["port"], e["proto"]) for e in dst["expose"]):
        return "expose", ""
    router = dst["network"]["router_id"]
    return "", (f"{lead}, which {router} lets in only through a port forward. Add an expose: entry for "
                f"{proto} {port_text} to {dst['name']} in networks/{dst['network']['name']}.yaml, then "
                f"redeploy {router}.{tail}")


# ---- Clusters (docs/plans/NEW-ROLES-DEVELOPMENT.md, F1) ----
# A cluster is named by its first node. Hosts of a peer type join it with
# settings.join; hosts of a member type attach to it with settings.cluster.
# Both name a host on the same network by its bare name: a cluster never
# spans networks. CLUSTER_RULES has one entry per type that can be a first
# node, each a dict with:
#   peers         types that join with join: (default: the first node's own)
#   members       types that attach with cluster:
#   cluster_wide  settings only the first node may set; the rest follow it
#   same_zone     every node in the first node's zone (default True), or a
#                 function(node) saying whether that node must be
#   same_release  every node on the first node's template release (default True)
#   voters        a function(nodes as host dicts, first first) returning the
#                 nodes that vote in the cluster's quorum, or None for none
#   two_voters    "error" or "warn" for exactly two voters (default "warn");
#                 other even counts only warn
#   why           a few words for an edge to the first node, such as "joins
#                 its k3s cluster"
#   port          (setting, default) on the first node that the edge names,
#                 or None
#   member_uses   {member type: (member types, why)}: members that use the
#                 cluster's other members, such as a Spark driver its
#                 workers; edges that don't order deploys
#   rolling       whose deploys go one at a time, each after the one before
#                 it, so a deploy never restarts two at once: "peers" (the
#                 first node and those that join it), "all" (members too),
#                 or None (docs/plans/NEW-ROLES-DEVELOPMENT.md, F4)
# A type adds itself here with its role; nothing else names cluster types.
CLUSTER_RULES = {}

# jupyter (docs/plans/completed/JUPYTER.md): with auth: ldap, it logs users in
# against a host that offers ldap.
def _jupyter_uses(host):
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    ldap = settings.get("ldap") if isinstance(settings.get("ldap"), dict) else {}
    uses = []
    if settings.get("auth") == "ldap" and ldap.get("host"):
        uses.append({"ref": ldap["host"], "service": "ldap", "setting": "ldap.host", "why": "logs its users in"})
    kernels = settings.get("kernels") if isinstance(settings.get("kernels"), list) else []
    for i, kernel in enumerate(kernels):
        spark = kernel.get("spark") if isinstance(kernel, dict) and isinstance(kernel.get("spark"), dict) else {}
        if spark.get("connect"):
            uses.append({"ref": spark["connect"], "service": "spark-connect", "setting": f"kernels[{i}].spark.connect",
                         "why": f"kernel {kernel.get('name')} runs Spark on it"})
        for j, conn in enumerate((kernel.get("connections") or []) if isinstance(kernel, dict) else []):
            if isinstance(conn, dict) and conn.get("host"):
                uses.append({"ref": conn["host"], "service": conn.get("service") or None, "user": conn.get("user"),
                             "setting": f"kernels[{i}].connections[{j}]",
                             "why": f"kernel {kernel.get('name')} connects to it"})
    return uses


# The services Jupyter's nixlab module has a helper for (a kernel's
# connections:). RabbitMQ's and Kafka's come with their plans.
JUPYTER_CONNECTION_SERVICES = ("postgresql", "nats", "s3", "amqp", "kafka")


JUPYTER_DEFAULT_PORT = 8000
JUPYTER_DEFAULT_KERNELS = [{"name": "data", "display_name": "Python 3",
                            "packages": ["numpy", "pandas", "matplotlib", "requests"]}]
# Names jupyter_client gives its own Python, whatever a kernel by that name is.
JUPYTER_RESERVED_KERNELS = ("python", "python3")
JUPYTER_KERNEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
JUPYTER_PACKAGE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")

# k3s (docs/plans/completed/K3S.md): agents attach to the first server; more servers
# join it (phase 2), and every server votes in etcd.
K3S_DEFAULTS = {"cluster_cidr": "10.42.0.0/16", "service_cidr": "10.43.0.0/16", "api_port": 6443}
CLUSTER_RULES["k3s_server"] = {
    "members": ("k3s_agent",),
    "cluster_wide": ("cluster_cidr", "service_cidr", "cluster_init", "ingress", "node_ports", "registry"),
    "voters": lambda nodes: [n for n in nodes if n.get("type") == "k3s_server"],
    "two_voters": "error",
    "why": "its k3s cluster's API",
    "port": ("api_port", K3S_DEFAULTS["api_port"]),
    # Servers vote in etcd: restarting two at once can lose its quorum.
    "rolling": "peers",
}

# What cluster: means when it names a host of another type than its rule
# takes: (the host's type, the named host's type) -> a hint.
CLUSTER_TARGET_HINTS = {
    ("spark_driver", "k3s_server"): "To run its executors on that k3s cluster, set manager: kubernetes.",
}

# RabbitMQ (docs/plans/completed/RABBITMQ.md). Plain AMQP on port, AMQPS on tls_port
# where the network has an OpenBao PKI; 0 turns either off. Erlang's port
# mapper and distribution are fixed, and only for a cluster's own nodes.
RABBITMQ_DEFAULTS = {"port": 5672, "tls_port": 5671, "management": {"enabled": True, "port": 15672},
                     "prometheus": {"enabled": True, "port": 15692}}
RABBITMQ_EPMD_PORT = 4369
RABBITMQ_DIST_PORT = 25672
# Declared users and vhosts (docs/plans/completed/RABBITMQ.md, 3.1), on the first
# node. Names as the deploy's own users are; / always exists. A user's
# password is RABBITMQ_USER_<NAME>_PASSWORD at <first node>-users.
RABBITMQ_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RABBITMQ_VHOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
RABBITMQ_USER_TAGS = ("management", "policymaker", "monitoring", "administrator")
RABBITMQ_USER_KEYS = ("name", "vhost", "configure", "write", "read", "tags")
# LDAP logins (3.3): against a host that offers ldap, binding as the user;
# a group lets its members use one vhost, another the management UI.
RABBITMQ_LDAP_DEFAULTS = {"group": "rabbitmq", "vhost": "/", "management_group": ""}
RABBITMQ_LDAP_GROUP_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _rabbitmq_uses(host):
    """With auth: ldap, a first node logs users in against settings.ldap.host;
    the nodes that join it follow."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    ldap = settings.get("ldap") if isinstance(settings.get("ldap"), dict) else {}
    if settings.get("auth") == "ldap" and ldap.get("host") and not settings.get("join"):
        return [{"ref": ldap["host"], "service": "ldap", "setting": "ldap.host", "why": "logs its users in"}]
    return []


def rabbitmq_users(settings):
    """A node's declared users, each with its defaults: [{name, vhost,
    configure, write, read, tags}]. Entries that aren't mappings are left
    out (validation names them)."""
    users = (settings or {}).get("users")
    out = []
    for user in users if isinstance(users, list) else []:
        if isinstance(user, dict):
            out.append({"name": user.get("name"), "vhost": user.get("vhost", "/"),
                        "configure": user.get("configure", ".*"), "write": user.get("write", ".*"),
                        "read": user.get("read", ".*"), "tags": list(user.get("tags") or [])})
    return out


def _rabbitmq_secret_key(name):
    """RABBITMQ_USER_<NAME>_PASSWORD, as host_secrets_key makes it."""
    return "_".join(("RABBITMQ_USER", re.sub(r"[^A-Z0-9]", "_", str(name).upper()), "PASSWORD"))


# A cluster's nodes join its first node with join: (phase 2). They vote in
# quorum queues and streams, so two nodes are warned about; every node
# reaches every other on epmd and distribution, so they share a zone.
CLUSTER_RULES["rabbitmq"] = {
    "cluster_wide": ("plugins", "users", "vhosts", "auth", "ldap"),
    "voters": lambda nodes: list(nodes),
    "two_voters": "warn",
    "why": "joins its RabbitMQ cluster",
    "port": None,
    # Quorum queues need most of their members: restarting two nodes of
    # three at once stops them (decision 5).
    "rolling": "peers",
}


# Plugins a cluster may turn on (docs/plans/completed/RABBITMQ.md, 3.2), on its first
# node: each one's RabbitMQ plugin, its listeners' defaults (plain, and TLS
# where the network has an OpenBao PKI; 0 turns either off), and the
# management UI's own plugin for it.
RABBITMQ_PLUGINS = {
    "mqtt": {"plugin": "rabbitmq_mqtt", "port": 1883, "tls_port": 8883},
    "stomp": {"plugin": "rabbitmq_stomp", "port": 61613, "tls_port": 61614},
    "stream": {"plugin": "rabbitmq_stream", "port": 5552, "tls_port": 5551,
               "management": "rabbitmq_stream_management"},
    "web_mqtt": {"plugin": "rabbitmq_web_mqtt", "port": 15675, "tls_port": 15676},
    "web_stomp": {"plugin": "rabbitmq_web_stomp", "port": 15674, "tls_port": 15673},
    "shovel": {"plugin": "rabbitmq_shovel", "management": "rabbitmq_shovel_management"},
    "federation": {"plugin": "rabbitmq_federation", "management": "rabbitmq_federation_management"},
}


def rabbitmq_plugins(host, find):
    """The plugins a RabbitMQ node runs: its cluster's, from the first
    node's settings.plugins. find(name) returns a host of its network by
    name, or None. Names it doesn't know are left out (validation names
    them)."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    first = find(settings["join"]) if isinstance(settings.get("join"), str) else host
    first_settings = (first or {}).get("settings") if isinstance((first or {}).get("settings"), dict) else {}
    plugins = first_settings.get("plugins")
    return [p for p in plugins if p in RABBITMQ_PLUGINS] if isinstance(plugins, list) else []


def rabbitmq_plugin_ports(host, name):
    """A plugin's {port, tls_port} on a node: the plugin's defaults, then
    the node's settings.<plugin>."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    given = settings.get(name) if isinstance(settings.get(name), dict) else {}
    spec = RABBITMQ_PLUGINS[name]
    return {k: _int(given.get(k, spec[k])) for k in ("port", "tls_port") if k in spec}


def rabbitmq_ports(host, pki_provider, plugins=()):
    """A RabbitMQ node's listening ports, as [(what, port)]: the ones that
    are on (TLS only with an OpenBao PKI), its plugins' (mqtt.port,
    mqtt.tls_port and so on), then epmd's and distribution's."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    ports = []
    for key in ("port", "tls_port"):
        value = _int(settings.get(key, RABBITMQ_DEFAULTS[key]))
        if value and (key == "port" or pki_provider == "openbao"):
            ports.append((key, value))
    for key in ("management", "prometheus"):
        block = dict(RABBITMQ_DEFAULTS[key], **(settings.get(key) if isinstance(settings.get(key), dict) else {}))
        if block.get("enabled") is not False:
            ports.append((f"{key}.port", _int(block.get("port"))))
    for name in plugins or ():
        for key, value in rabbitmq_plugin_ports(host, name).items():
            if value and (key == "port" or pki_provider == "openbao"):
                ports.append((f"{name}.{key}", value))
    return ports + [("epmd", RABBITMQ_EPMD_PORT), ("distribution", RABBITMQ_DIST_PORT)]


# Kafka (docs/plans/completed/KAFKA.md), in KRaft mode: each node a broker, a
# controller or both. CLIENT on port (SASL_SSL with an OpenBao PKI, else
# SASL_PLAINTEXT), EXTERNAL on external_port only with an expose: of it
# (advertising the router's address), INTERNAL between brokers and
# CONTROLLER for the quorum.
KAFKA_ROLES = ("broker", "controller")
KAFKA_DEFAULTS = {"roles": ["broker", "controller"], "node_id": 1, "port": 9092, "external_port": 9095,
                  "internal_port": 9091, "controller_port": 9093, "heap": "1g",
                  # Metrics (3.3): the Prometheus JMX exporter's Java agent.
                  "prometheus": {"enabled": True, "port": 9404}}
KAFKA_PORT_KEYS = ("port", "external_port", "internal_port", "controller_port")
# Kafka's node.id is an int; this keeps it well inside.
KAFKA_MAX_NODE_ID = 2147483647
KAFKA_HEAP_RE = re.compile(r"^[1-9][0-9]*[mMgG]$")
# A cluster's nodes join its first node with join: (phase 2); its
# controllers vote in the metadata quorum (static voters, decision 2).
CLUSTER_RULES["kafka"] = {
    "cluster_wide": ("users", "acls", "topics"),
    "voters": lambda nodes: [n for n in nodes
                             if "controller" in ((_cluster_settings(n).get("roles")) or KAFKA_DEFAULTS["roles"])],
    "two_voters": "warn",
    "why": "joins its Kafka cluster",
    "port": ("controller_port", KAFKA_DEFAULTS["controller_port"]),
    # Restarting brokers at once takes partitions offline, and most of the
    # controllers the quorum (decision 7).
    "rolling": "peers",
}


# Declared users and ACLs (docs/plans/completed/KAFKA.md, 3.1), on the first node.
# A user's password is KAFKA_USER_<NAME>_PASSWORD at <first node>-users.
# Each resource's operations, as Kafka allows them (snake case here; the
# role gives kafka-acls their CamelCase).
KAFKA_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
KAFKA_ACL_RESOURCES = {
    "topic": ("read", "write", "create", "delete", "alter", "describe", "describe_configs", "alter_configs", "all"),
    "group": ("read", "describe", "delete", "all"),
    "transactional_id": ("describe", "write", "all"),
    "cluster": ("create", "cluster_action", "describe_configs", "alter_configs", "idempotent_write", "alter",
                "describe", "all"),
}
KAFKA_ACL_KEYS = {"user", "resource", "name", "pattern", "operations"}
# Declared topics (3.2): Kafka's own name rule; names starting __ are its
# internal topics, and nixlab-verify is the deploy's.
KAFKA_TOPIC_RE = re.compile(r"^[A-Za-z0-9._-]{1,249}$")
KAFKA_TOPIC_KEYS = {"name", "partitions", "replication_factor", "config"}
KAFKA_TOPIC_CONFIG_RE = re.compile(r"^[a-z][a-z0-9.]*$")


def kafka_topics_declared(settings, brokers):
    """A first node's topics, with their defaults: [{name, partitions (1),
    replication_factor (the smaller of 3 and the brokers), config}]."""
    topics = (settings or {}).get("topics")
    out = []
    for t in topics if isinstance(topics, list) else []:
        if isinstance(t, dict):
            out.append({"name": t.get("name"), "partitions": t.get("partitions", 1),
                        "replication_factor": t.get("replication_factor", min(3, brokers)),
                        "config": {str(k): v for k, v in (t.get("config") or {}).items()}
                        if isinstance(t.get("config"), dict) else {}})
    return out


def kafka_users(settings):
    """A first node's declared users' names, those that are text."""
    users = (settings or {}).get("users")
    return [u for u in users if isinstance(u, str)] if isinstance(users, list) else []


def kafka_acls(settings):
    """A first node's ACLs, with their defaults: [{user, resource, name,
    pattern, operations}]. Entries that aren't mappings are left out
    (validation names them)."""
    acls = (settings or {}).get("acls")
    out = []
    for acl in acls if isinstance(acls, list) else []:
        if isinstance(acl, dict):
            out.append({"user": acl.get("user"), "resource": acl.get("resource"),
                        "name": "kafka-cluster" if acl.get("resource") == "cluster" else acl.get("name"),
                        "pattern": acl.get("pattern", "literal"), "operations": list(acl.get("operations") or [])})
    return out


def kafka_exposed(host):
    """Whether a kafka host has an expose: of its external_port: only then
    does it run the EXTERNAL listener."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    external = _int(settings.get("external_port", KAFKA_DEFAULTS["external_port"]))
    return any(isinstance(e, dict) and _int(e.get("port")) == external for e in host.get("expose") or [])


def kafka_ports(host, exposed=None):
    """A Kafka node's listening ports, as [(setting, port)]: its client,
    internal and controller listeners, external_port when it's exposed
    (exposed None: work it out), and the metrics' port when they're on."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    exposed = kafka_exposed(host) if exposed is None else exposed
    ports = [(key, _int(settings.get(key, KAFKA_DEFAULTS[key]))) for key in KAFKA_PORT_KEYS
             if key != "external_port" or exposed]
    prometheus = kafka_prometheus(host)
    return ports + ([("prometheus.port", prometheus["port"])] if prometheus["enabled"] else [])


def kafka_prometheus(host):
    """A Kafka node's {enabled, port} for its metrics (3.3)."""
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    given = settings.get("prometheus") if isinstance(settings.get("prometheus"), dict) else {}
    block = dict(KAFKA_DEFAULTS["prometheus"], **given)
    return {"enabled": block.get("enabled") is not False, "port": _int(block.get("port"))}


def kafka_cluster_id(network, first):
    """A Kafka cluster's ID (docs/plans/completed/KAFKA.md, decision 3): a name-based
    UUID of <network>.<first node>, as Kafka writes one (URL-safe base64 of
    its 16 bytes, no padding). Stable without a store, the same on every
    node. Kafka's own never start with '-', which its tools would read as a
    flag, so such a name is hashed again with a counter."""
    import base64
    import uuid
    for attempt in range(100):
        name = f"{network}.{first}" + (f"#{attempt}" if attempt else "")
        text = base64.urlsafe_b64encode(uuid.uuid5(uuid.NAMESPACE_DNS, name).bytes).decode().rstrip("=")
        if not text.startswith("-"):
            return text
    raise ValueError(f"no Kafka cluster ID for {network}.{first}")


# Spark (docs/plans/SPARK.md): workers and drivers attach to a master,
# which sets what the whole cluster runs. Every port is fixed: Spark tries
# port, port+1 and so on, so a range is opened for each port several
# executors or applications share.
SPARK_VERSIONS = ("4.0", "3.5")
SPARK_DRIVER_DEFAULTS = {"driver_port": 7100, "block_manager_port": 7200, "ui_port": 4040, "max_apps": 4}
# Executors take their ports from their driver's configuration, not their
# worker's, so the executors' ports and the shuffle service are the whole
# cluster's, on the master; each worker says how many executors it runs at
# once, and so how many of those ports it opens.
SPARK_DEFAULTS = {
    "spark_master": {"manager": "standalone", "version": "4.0", "port": 7077, "ui_port": 8080,
                     "executor_port": 7079, "shuffle_service": {"enabled": False, "port": 7337}},
    "spark_worker": {"port": 7078, "ui_port": 8081, "max_executors": 4},
    "spark_driver": dict(SPARK_DRIVER_DEFAULTS),
}
SPARK_MEMORY_RE = re.compile(r"^[1-9][0-9]*[mMgG]$")
# Spark Connect (phase 2), on a driver host: one gRPC port for clients the
# project doesn't manage. Only Spark 4.0's package ships its server.
SPARK_CONNECT_DEFAULT_PORT = 15002
# S3 (phase 3): a bucket name as S3 takes it.
SPARK_S3_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
SPARK_S3_ENDPOINT_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?$")
SPARK_CONNECT_VERSIONS = ("4.0",)
# Spark on Kubernetes (phase 5): a driver whose executors run as pods on a
# k3s cluster, in its pod network (decision 11).
# Each such driver's service account on the cluster is this and its name
# (plugins/filter/k3s.py), which Kubernetes takes up to 63 characters.
SPARK_KUBERNETES_ACCOUNT_PREFIX = "nixlab-"
# The namespace such drivers' executors run in, and their image's name,
# which the cluster's nodes build (plugins/filter/k3s.py, decision 12).
SPARK_KUBERNETES_NAMESPACE = "spark"
SPARK_KUBERNETES_IMAGE = "nixlab/spark"


def spark_on_kubernetes(host):
    """Whether a host is a Spark driver whose executors run on a k3s cluster
    (manager: kubernetes): it isn't in a Spark cluster then, but uses the
    cluster's kubernetes-api."""
    return host.get("type") == "spark_driver" and _cluster_settings(host).get("manager") == "kubernetes"


def spark_connect_auth(host, pki_provider):
    """A driver host's Connect authentication: its connect.auth, or by
    default token (with TLS in front of the server) where the network has
    an OpenBao PKI to give it a certificate, and none elsewhere. "" when it
    has no connect:."""
    connect = _cluster_settings(host).get("connect")
    if not isinstance(connect, dict):
        return ""
    return connect.get("auth") or ("token" if pki_provider == "openbao" else "none")


def _spark_same_zone(node):
    # A Connect driver (phase 2) is reached over one port and nothing
    # connects back to it, so it may sit in the DMZ; the rest talk to each
    # other both ways on many ports.
    return not (node.get("type") == "spark_driver" and isinstance(_cluster_settings(node).get("connect"), dict))


CLUSTER_RULES["spark_master"] = {
    "members": ("spark_worker", "spark_driver"),
    "cluster_wide": ("manager", "version", "s3", "executor_port", "shuffle_service"),
    "same_zone": _spark_same_zone,
    "why": "its Spark cluster's master",
    # A driver with manager: kubernetes names a k3s cluster instead, as a
    # service (kubernetes-api), not a Spark cluster's master.
    "members_unless": spark_on_kubernetes,
    # A driver's executors run on the workers, and it fetches their blocks.
    "member_uses": {"spark_driver": (("spark_worker",), "runs its executors there")},
    "port": ("port", SPARK_DEFAULTS["spark_master"]["port"]),
}


def spark_port_ranges(host, master=None):
    """The ports a Spark host listens on, as [(what, first, last)]: one
    port each, or a range for the ports executors or applications share
    (max_executors, max_apps). A master's driver: block adds a driver's.
    A worker's executors' ports are its master's settings: master is the
    master's host entry (no master, the defaults)."""
    kind = host.get("type")
    settings = _cluster_settings(host)
    defaults = SPARK_DEFAULTS.get(kind, {})

    def get(values, key, fallback):
        value = _int(values.get(key, fallback.get(key)))
        return value if value is not None else fallback.get(key)

    def driver_ranges(values, prefix):
        size = get(values, "max_apps", SPARK_DRIVER_DEFAULTS) or 1
        return [(f"{prefix}{key}", get(values, key, SPARK_DRIVER_DEFAULTS),
                 get(values, key, SPARK_DRIVER_DEFAULTS) + size - 1)
                for key in ("driver_port", "block_manager_port", "ui_port")]

    if kind == "spark_driver":
        ranges = driver_ranges(settings, "")
        if isinstance(settings.get("connect"), dict):
            port = get(settings["connect"], "port", {"port": SPARK_CONNECT_DEFAULT_PORT})
            ranges.append(("connect.port", port, port))
        return ranges
    ranges = [(key, get(settings, key, defaults), get(settings, key, defaults)) for key in ("port", "ui_port")]
    if kind == "spark_master" and isinstance(settings.get("driver"), dict):
        ranges += driver_ranges(settings["driver"], "driver.")
    if kind == "spark_worker":
        cluster = _cluster_settings(master or {})
        master_defaults = SPARK_DEFAULTS["spark_master"]
        first = get(cluster, "executor_port", master_defaults)
        ranges.append(("max_executors", first, first + (get(settings, "max_executors", defaults) or 1) - 1))
        shuffle = cluster.get("shuffle_service") if isinstance(cluster.get("shuffle_service"), dict) else {}
        if shuffle.get("enabled"):
            port = _int(shuffle.get("port", master_defaults["shuffle_service"]["port"]))
            ranges.append(("shuffle_service.port", port, port))
    return ranges


def _cluster_settings(host):
    return host.get("settings") if isinstance(host.get("settings"), dict) else {}


def _cluster_roles(kind, host=None):
    """How a host type takes part in clusters: (first-node types it may
    join as a peer, first-node types it may attach to as a member). With
    host, a rule's members_unless leaves out a member it says isn't one (a
    Spark driver on Kubernetes)."""
    peer_of = [first for first, rule in CLUSTER_RULES.items() if kind in rule.get("peers", (first,))]
    member_of = [first for first, rule in CLUSTER_RULES.items() if kind in rule.get("members", ())
                 and not (host is not None and rule.get("members_unless", lambda _h: False)(host))]
    return peer_of, member_of


def required_host_refs():
    """The settings naming another host that a new host of each type must
    have to pass the checks, for the web UI's add dialog
    (docs/plans/DRAFT-DIFF-AND-COMMANDS.md, D0.4): {type: [{key, types,
    when}]}, key a key of its settings:, types the types the named host
    may be, when "always", or "several" when only a network with more than
    one such host needs it (and one with none can't take the type).

    A cluster member's cluster: comes from CLUSTER_RULES (a member a rule's
    members_unless leaves out, such as a Spark driver on Kubernetes, sets
    settings a new host hasn't); others are marked x-required in their
    type's schema."""
    out = {}
    for kind in HOST_TYPES:
        _, member_of = _cluster_roles(kind, {"type": kind})
        if member_of:
            out.setdefault(kind, []).append({"key": "cluster", "types": list(member_of), "when": "always"})
        schema = settings_schema(kind) or {}
        for key, prop in (schema.get("properties") or {}).items():
            when = prop.get("x-required")
            if not when or key == "cluster" and member_of:
                continue
            ref = prop.get("x-host-ref")
            out.setdefault(kind, []).append({"key": key, "types": ref if isinstance(ref, list) else [ref],
                                             "when": "always" if when is True else when})
    return out


def _cluster_first_name(host):
    """The name of the first node a host names (join: or cluster:), the
    host's own name when it is a first node, or None when it is in no
    cluster. No checks: validation has made sure the names are right."""
    kind = host.get("type")
    peer_of, member_of = _cluster_roles(kind, host)
    settings = _cluster_settings(host)
    if member_of:
        return settings.get("cluster")
    if peer_of:
        return settings.get("join") or host.get("name")
    return None


def host_cluster(inventory, hid):
    """The cluster a host is in, or None: {first, peers, members, nodes,
    addresses}. first is the first node's host ID; peers the hosts that
    join it, in file order; members those that attach to it; nodes all of
    them, first node first; addresses each node's address, in that order."""
    hosts = inventory["hosts"]
    h = hosts.get(hid)
    if h is None:
        return None
    first_name = _cluster_first_name(h)
    if not first_name:
        return None
    first = host_id(h["network"]["name"], first_name)
    if first not in hosts:
        return None
    peers, members = [], []
    for oid, o in hosts.items():
        if oid == first or o["network"]["name"] != h["network"]["name"] or _cluster_first_name(o) != first_name:
            continue
        (members if _cluster_roles(o["type"])[1] else peers).append(oid)
    nodes = [first] + peers + members
    return {"first": first, "peers": peers, "members": members, "nodes": nodes,
            "addresses": [hosts[n]["ip"] for n in nodes]}


# ---- Service contracts (docs/plans/NEW-ROLES-DEVELOPMENT.md, F8) ----
# What a type offers hosts outside its own cluster is in
# roles/<type>/offers.yml, and other roles learn about a host only through
# service_endpoint: never from its role's settings names, defaults or
# secret keys. Each service:
#   port    the setting holding its port; the default is the schema's
#   tls     none; pki: served with the network's certificate when it has
#           a PKI from OpenBao; pki_on_home: the same, on a home network only
#           (an isolated network's proxy serves it instead); own: always
#           TLS, under a CA of the service's own (k3s's API)
#   tls_port  with tls pki, the setting holding the TLS port, when TLS is
#           on another port than port's: clients use it where the network
#           has an OpenBao PKI (and it isn't 0), else port without TLS
#   login   none; hand (made by hand, never read from the store); or
#           {secrets: own, user: KEY or {value: text}, password: KEY}, its
#           own secrets; or {secrets: users, password: "{USER}_PASSWORD"},
#           a declared user's password at <host>-users. With secrets: own,
#           from: cluster reads its cluster's first node's secrets, and
#           users: {setting, password: "..._{USER}_..."} lets a client name
#           one of that node's declared users (the setting's entries'
#           names) instead, whose password is at <first node>-users
#   extras  {name: {setting, or, from}}: values a client needs; or:
#           domain_dn falls back to the network's domain as dc=...
#           components; from: cluster reads the setting from the host's
#           cluster's first node (a Spark driver's version is its master's)
#   when_set  a setting the host must have for the service to be on (a
#           Spark driver offers spark-connect only with connect:)
#   when_listed  {setting, has, from}: the service is on only when the
#           list setting has that entry; from: cluster reads it from the
#           first node (a RabbitMQ cluster's plugins)
#   plain_when  {setting, is}: when the host's setting has that value, the
#           service is plain (tls none, login none) whatever tls and login
#           say (a Spark Connect server with auth: none). unset: pki: the
#           setting unset is plain unless the network has an OpenBao PKI
#   outside  the setting holding the port a consumer on the network's
#           upstream uses instead, when the host has an expose: of it: the
#           router's address and the forward's wan_port (a Kafka broker's
#           EXTERNAL listener, which advertises them)
#   default  true on the one service a consumer gets by naming only the
#           host, for a type that offers several (a RabbitMQ host's amqp)
#   Settings may be dotted (connect.port).
_OFFERS = {}


def type_offers(kind):
    """roles/<kind>/offers.yml's services, or {} when the type offers none."""
    if kind not in _OFFERS:
        path = ROLES_DIR / str(kind) / "offers.yml"
        offers = {}
        if re.match(r"^[a-z][a-z0-9_]*$", str(kind)) and path.is_file():
            import yaml
            offers = (yaml.safe_load(path.read_text()) or {}).get("services") or {}
        _OFFERS[kind] = offers
    return _OFFERS[kind]


def offering(kind, service):
    """Whether hosts of a type offer a service."""
    return service in type_offers(kind)


def host_offers(host, service, find=None):
    """Whether one host offers a service: its type does, the setting the
    offer's when_set names is set (a Spark driver's connect), and the list
    its when_listed names has the entry (a RabbitMQ cluster's plugins).
    find(name) returns a host of its network by name, for its cluster's
    first node; without it, the host's own settings are read."""
    offer = type_offers(host.get("type")).get(service)
    if offer is None:
        return False
    needed = offer.get("when_set")
    if needed and (host.get("settings") or {}).get(needed) is None:
        return False
    listed = offer.get("when_listed")
    if listed:
        source = host
        if listed.get("from") == "cluster" and find is not None:
            first = _cluster_first_name(host)
            source = (find(first) if first and first != host.get("name") else None) or host
        values = _setting(source, listed["setting"])
        return isinstance(values, list) and listed["has"] in values
    return True


def _secret_slug(name):
    """A name as a secret key's part: upper case, anything but letters and
    digits as '_' (host_secrets_key's rule)."""
    return re.sub(r"[^A-Z0-9]", "_", str(name).upper())


def _declared_names(host, setting):
    """The names of a host's declared entries in a list setting: strings,
    or mappings' name."""
    values = _setting(host, setting)
    return [v.get("name") if isinstance(v, dict) else v for v in values] if isinstance(values, list) else []


def _only_service(kind):
    """The service a consumer gets by naming only the host: the one its type
    offers, or the one marked default: true among several; else None."""
    offers = type_offers(kind)
    if len(offers) == 1:
        return next(iter(offers))
    marked = [name for name, offer in offers.items() if offer.get("default")]
    return marked[0] if len(marked) == 1 else None


def _setting(host, name):
    """A host's setting, or its schema's default. name may be dotted
    (connect.port) for a setting inside another."""
    value = host.get("settings") or {}
    props = (settings_schema(host.get("type")) or {}).get("properties", {})
    default = None
    for part in str(name).split("."):
        prop = props.get(part) or {}
        props, default = prop.get("properties") or {}, prop.get("default")
        value = value.get(part) if isinstance(value, dict) else None
    return default if value is None else value


def service_endpoint(inventory, target, service, consumer=None, user=None):
    """How a host reaches another host's service, from the target's
    offers.yml and the network files only: {host, name, address, port,
    tls, ca_file, same_network, login, extras}. target is a host ID;
    consumer, the consuming host's ID (for whether it's on the same
    network); user, the declared user a consumer asks for, for a login
    by user. login is {kind: none|hand|secrets, path, user_key, user,
    password_key}; with kind secrets and another network, the consumer
    can't read it (docs/plans/completed/HOST-SECRETS-SHARING.md): same_network says
    which. Raises ValueError when the host doesn't offer the service."""
    hosts = inventory["hosts"]
    h = hosts[target]
    service = service or _only_service(h["type"])
    offer = type_offers(h["type"]).get(service)
    if offer is None:
        raise ValueError(f"{target}, a {h['type']} host, doesn't offer {service}.")
    port = _int(_setting(h, offer["port"])) if offer.get("port") else None
    pki = h["network"]["security"]["pki"]
    cluster = host_cluster(inventory, target)
    first = hosts[cluster["first"]] if cluster else h
    plain = offer.get("plain_when")
    if plain:
        value = _setting(h, plain["setting"])
        if value is None and plain.get("unset") == "pki":
            value = None if pki["provider"] == "openbao" else plain["is"]
        plain = value == plain["is"]
    serves_https = not plain and pki["provider"] == "openbao" and (
        offer.get("tls") == "pki" or (offer.get("tls") == "pki_on_home" and h["network"]["type"] == "home"))
    if offer.get("tls_port"):
        tls_port = _int(_setting(h, offer["tls_port"]))
        if serves_https and tls_port:
            port = tls_port
        else:
            serves_https = False
    tls = "pki" if serves_https else ("own" if offer.get("tls") == "own" and not plain else "none")
    # The proxy routes to the service, for a consumer that wants its HTTPS name.
    routes = [{"fqdn": r["fqdn"], "external": r["external"]} for r in h["network"].get("proxy_routes") or []
              if r["host"] == h["name"] and r["port"] == port]
    login_spec = "none" if plain else (offer.get("login") or "none")
    if login_spec in ("none", "hand"):
        login = {"kind": login_spec}
    elif login_spec.get("secrets") == "own" and user and login_spec.get("users"):
        owner = first if login_spec.get("from") == "cluster" else h
        login = {"kind": "secrets", "path": f"{owner['name']}-users", "user_key": "", "user": user,
                 "password_key": login_spec["users"]["password"].replace("{USER}", _secret_slug(user))}
    elif login_spec.get("secrets") == "own":
        owner = first if login_spec.get("from") == "cluster" else h
        u = login_spec.get("user")
        login = {"kind": "secrets", "path": owner["name"], "user_key": u if isinstance(u, str) else "",
                 "user": u["value"] if isinstance(u, dict) else "", "password_key": login_spec["password"]}
    else:
        if not user:
            raise ValueError(f"{service} on {target} logs in as a declared user: name one.")
        login = {"kind": "secrets", "path": f"{h['name']}-users", "user_key": "", "user": user,
                 "password_key": login_spec["password"].replace("{USER}", str(user).upper())}
    extras = {}
    for name, spec in (offer.get("extras") or {}).items():
        source = first if spec.get("from") == "cluster" else h
        value = _setting(source, spec["setting"])
        if not value and spec.get("or") == "domain_dn":
            value = ",".join(f"dc={part}" for part in h["network"]["domain"].split("."))
        extras[name] = value
    consumer_net = hosts[consumer]["network"]["name"] if consumer in hosts else None
    name, address = h.get("dns_name") or (h.get("names") or [h["ip"]])[0], h["ip"]
    via = "network"
    # A consumer on the upstream network reaches the host only through its
    # router's forward, where the offer has a listener for that.
    if offer.get("outside") and consumer_net and consumer_net == h["network"].get("upstream"):
        outside = _int(_setting(h, offer["outside"]))
        forward = next((e for e in h.get("expose") or [] if _int(e.get("port")) == outside), None)
        if forward and h["network"].get("router_wan_ip"):
            name = address = h["network"]["router_wan_ip"]
            port, via = _int(forward.get("wan_port", outside)), "expose"
    return {"host": target, "service": service,
            "name": name, "address": address, "via": via,
            "port": port, "tls": tls, "routes": routes, "pki": pki["provider"],
            "same_network": consumer_net == h["network"]["name"],
            "login": login, "extras": extras}


# What a host uses of other hosts' services, by type: a function of the
# host entry returning [{ref, service, setting, why}], ref a host name on
# its network or <network>.<host>. A consuming type adds itself here with
# its role; host_relations and validation do the rest.
def _k3s_uses(host):
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    registry = settings.get("registry") if isinstance(settings.get("registry"), dict) else {}
    if registry.get("host") and not settings.get("join"):
        return [{"ref": registry["host"], "service": "oci-registry", "setting": "registry.host",
                 "why": "its cluster pulls images from it"}]
    return []


# A Spark master's s3: (docs/plans/SPARK.md, decision 8): the cluster
# reads and writes there, so the master, its workers and drivers use it;
# the edge is the master's, which the others follow.
def _spark_master_uses(host):
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    s3 = settings.get("s3") if isinstance(settings.get("s3"), dict) else {}
    if s3.get("host"):
        return [{"ref": s3["host"], "service": "s3", "setting": "s3.host", "why": "its Spark cluster's storage"}]
    return []


# A Spark driver with manager: kubernetes (docs/plans/SPARK.md, phase 5):
# its executors run on the k3s cluster, which goes first.
def _spark_driver_uses(host):
    settings = _cluster_settings(host)
    if not spark_on_kubernetes(host):
        return []
    uses = []
    if settings.get("cluster") is not None:
        uses.append({"ref": settings["cluster"], "service": "kubernetes-api", "setting": "cluster",
                     "why": "runs its executors there"})
    # Its own s3: (decision 18), as it has no master.
    s3 = settings.get("s3") if isinstance(settings.get("s3"), dict) else {}
    if s3.get("host"):
        uses.append({"ref": s3["host"], "service": "s3", "setting": "s3.host", "why": "its applications' storage"})
    return uses


# A workstation's tools from a Gitea (docs/plans/GITHUB-TOOLS.md, "Gitea
# servers"): one use of git for each server its gitea tools and its uv and
# npm tools with server: name. A tool without server: uses the network's
# only host that offers git (ref None, default: true).
def _workstation_uses(host):
    settings = host.get("settings") if isinstance(host.get("settings"), dict) else {}
    tools = settings.get("tools") if isinstance(settings.get("tools"), list) else []
    uses, seen = [], set()
    for index, tool in enumerate(tools):
        if not isinstance(tool, dict):
            continue
        if "gitea" not in tool and not (("uv" in tool or "npm" in tool) and "server" in tool):
            continue
        ref = tool.get("server")
        key = ref if isinstance(ref, str) else repr(ref)
        if key in seen:
            continue
        seen.add(key)
        uses.append({"ref": ref, "service": "git", "setting": f"tools[{index}].server",
                     "why": "installs tools from it", "default": ref is None})
    return uses


SERVICE_USES = {"jupyter": _jupyter_uses, "k3s_server": _k3s_uses, "spark_master": _spark_master_uses,
                "spark_driver": _spark_driver_uses,
                "rabbitmq": _rabbitmq_uses, "workstation": _workstation_uses}


def _service_target(network, ref, hosts_by_id):
    """The host ID a service reference names, or None."""
    hid = ref if "." in str(ref) else host_id(network, ref)
    return hid if hid in hosts_by_id else None


def _default_provider(hosts_by_id, network, service):
    """The host ID of the one host on network that offers service, for a
    use without a ref (default: true); None with none or several."""
    found = [hid for hid, h in hosts_by_id.items()
             if h["network"]["name"] == network and offering(h["type"], service)]
    return found[0] if len(found) == 1 else None


def service_default(inventory, consumer, service):
    """For roles: the host ID of the one host on the consumer's network
    that offers service, or None."""
    return _default_provider(inventory["hosts"], inventory["hosts"][consumer]["network"]["name"], service)


def service_target(inventory, consumer, ref):
    """The host ID a consumer's reference names: a bare name on its own
    network, or <network>.<host>. For roles, with service_endpoint."""
    return _service_target(inventory["hosts"][consumer]["network"]["name"], ref, inventory["hosts"])


# host_relations sources whose host reads its target's secrets in its
# deploy (docs/plans/completed/HOST-SECRETS-SHARING.md, story 1): a gitea_runner its
# gitea's admin login, a cluster's nodes their first node's.
SECRET_READING_SOURCES = ("runner", "cluster", "service")


def host_secrets_readers(inventory, hid, relations=None):
    """The host IDs whose deploys read hid's secrets: the hosts to redeploy
    when hid's secrets change, sorted. A cluster's first node is read by
    its other nodes, a gitea by its runners."""
    relations = host_relations(inventory) if relations is None else relations
    # A service read without its secrets (a login made by hand, or none)
    # doesn't read them: only a secrets login does.
    return sorted({e["from"] for e in relations if e["to"] == hid and e["source"] in SECRET_READING_SOURCES
                   and (e["source"] != "service" or e.get("login", "secrets") == "secrets")})


def cluster_addresses(inventory, hid, kinds=None, without_self=False):
    """The addresses of the nodes of a host's cluster, optionally only
    those of the given types and without the host's own: for firewall
    rules that let in the cluster and nothing else (F2)."""
    cluster = host_cluster(inventory, hid)
    if cluster is None:
        return []
    hosts = inventory["hosts"]
    return [hosts[n]["ip"] for n in cluster["nodes"]
            if (kinds is None or hosts[n]["type"] in kinds) and not (without_self and n == hid)]


def host_relations(inventory):
    """Every relationship between hosts that the network files declare,
    name or imply (docs/plans/completed/HOST-DEPENDENCIES.md, section 2), as edges:
      from    the host ID that uses the other
      to      the host ID it uses
      port    the port it uses, or None when it isn't one port (a router)
              or the connection is made by the deploy (OpenBao)
      proto   tcp or udp
      source  where the edge comes from: router, secrets, pki, runner,
              cluster (a join: or cluster: to its first node), rolling (a
              cluster's node to the one deployed before it, CLUSTER_RULES'
              rolling), service (a use of another host's service,
              SERVICE_USES), proxy or monitoring
      why     a few words for diagrams and messages
      where   the setting it comes from, for messages
      order   whether to has to be up before from is deployed
              (ORDERING_SOURCES); network_config_deploy_order uses it
    and uses edges (source uses, from a host's uses: entries) also have:
      opened  what lets the connection through: "none needed", "reach"
              (a reach: entry, or a DMZ proxy's route), "expose" (a port
              forward on the target's router), or "" when nothing does
      blocked when opened is "", the message saying so and what to add,
              which also goes in the host's deploy_blocked; else ""
    in host order, without duplicates. reach: entries aren't edges: they
    open the firewall, and say nothing about what depends on what."""
    hosts = inventory["hosts"]
    edges, seen = [], set()

    def add(src, dst, source, why, where, port=None, proto="tcp", **extra):
        if not dst or src == dst or dst not in hosts:
            return
        key = (src, dst, source, port, proto)
        if key in seen:
            return
        seen.add(key)
        edges.append({"from": src, "to": dst, "port": port, "proto": proto, "source": source,
                      "why": why, "where": where, "order": source in ORDERING_SOURCES, **extra})

    lookup = _host_lookup(inventory)
    for hid, h in hosts.items():
        net = h["network"]
        file = f"networks/{net['name']}.yaml"
        for u in h.get("uses") or []:
            if u["host"] in hosts:
                opened, blocked = _use_opening(h, hosts[u["host"]], u)
                add(hid, u["host"], "uses", u["why"], f"{file}: host {h['name']}, uses", port=u["port"],
                    proto=u["proto"], opened=opened, blocked=blocked)
        if h["type"] != "router" and net["router_id"]:
            add(hid, net["router_id"], "router", "its gateway and DNS server", f"{file}: its router")
        if h["type"] in SECRET_TYPES:
            store = network_secrets_store(inventory, net["name"])
            if store:
                add(hid, store["host_id"], "secrets", "its deploy reads its secrets there",
                    f"{file}: security.secrets")
        pki = net["security"]["pki"]
        if pki["provider"] == "openbao" and pki["instance"]:
            add(hid, pki["instance"], "pki", "signs its TLS certificate", f"{file}: security.pki")
        if h["type"] == "gitea_runner":
            gitea = _runner_gitea(h, inventory)
            if gitea:
                port = int((hosts[gitea].get("settings") or {}).get("http_port", DEFAULT_GITEA_HTTP_PORT))
                add(hid, gitea, "runner", "registers and fetches jobs", f"{file}: host {h['name']}, settings.gitea",
                    port=port)
                # Jobs clone from Gitea's ROOT_URL, the proxy's name when
                # Gitea has a route there; the runner's deploy trusts the
                # proxy's authority, which the proxy's deploy makes.
                route = any(r["host"] == hosts[gitea]["name"] and r["port"] == port
                            for r in hosts[gitea]["network"]["proxy_routes"])
                if route and hosts[gitea]["network"]["proxy_id"]:
                    add(hid, hosts[gitea]["network"]["proxy_id"], "runner", "jobs clone through it",
                        f"{file}: host {h['name']}, its gitea's proxy route", port=443)
        cluster = host_cluster(inventory, hid)
        if cluster and cluster["first"] != hid:
            first = hosts[cluster["first"]]
            rule = CLUSTER_RULES.get(first["type"], {})
            joins = hid in cluster["peers"]
            port = None
            if rule.get("port"):
                setting, default = rule["port"]
                port = _int((first.get("settings") or {}).get(setting, default))
            add(hid, cluster["first"], "cluster", rule.get("why") or ("joins its cluster" if joins else
                                                                       "attaches to its cluster"),
                f"{file}: host {h['name']}, settings.{'join' if joins else 'cluster'}", port=port)
            rolling = rule.get("rolling")
            chain = ([cluster["first"]] + cluster["peers"] + (cluster["members"] if rolling == "all" else [])
                     if rolling in ("peers", "all") else [])
            if hid in chain:
                before = chain[chain.index(hid) - 1]
                add(hid, before, "rolling", f"restarts after {hosts[before]['name']}",
                    f"{file}: host {h['name']}, its cluster's nodes go one at a time")
            # Members that use other members, without waiting for them.
            kinds, why = (rule.get("member_uses") or {}).get(h["type"], ((), ""))
            for other in cluster["members"]:
                if hosts[other]["type"] in kinds:
                    add(hid, other, "cluster", why, f"{file}: host {h['name']}, settings.cluster", order=False)
        for use in (SERVICE_USES.get(h["type"]) or (lambda _h: []))(h):
            target = (_default_provider(hosts, net["name"], use["service"]) if use["ref"] is None and use.get("default")
                      else _service_target(net["name"], use["ref"], hosts))
            if target and offering(hosts[target]["type"], use["service"] or _only_service(hosts[target]["type"])):
                endpoint = service_endpoint(inventory, target, use["service"], hid, use.get("user"))
                add(hid, target, "service", use["why"], f"{file}: host {h['name']}, settings.{use['setting']}",
                    port=endpoint["port"], login=endpoint["login"]["kind"])
                # Reached through a route under the proxy's own CA: the
                # consumer's deploy copies that CA, so the proxy goes first.
                proxy_id = hosts[target]["network"].get("proxy_id")
                if endpoint["routes"] and endpoint["pki"] != "openbao" and proxy_id:
                    add(hid, proxy_id, "service", f"trusts its CA for {hosts[target]['name']}",
                        f"{file}: host {h['name']}, settings.{use['setting']}", port=443)
        if h["type"] == "monitoring":
            for job in (h.get("settings") or {}).get("scrape") or []:
                if not isinstance(job, dict):
                    continue
                for target in job.get("targets") or []:
                    dst = _target_host(target, net["name"], lookup)
                    port = _int(str(target).rsplit(":", 1)[-1]) if ":" in str(target) else None
                    add(hid, dst, "monitoring", f"scrapes {job.get('job', 'a job')}",
                        f"{file}: host {h['name']}, settings.scrape", port=port)
    for net in inventory["networks"].values():
        for r in net["proxy_routes"]:
            add(net["proxy_id"], host_id(net["name"], r["host"]), "proxy", f"route {r['name']}",
                f"networks/{net['name']}.yaml: host {r['host']}, proxy", port=r["port"])
    return edges


_IP_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])(?::(\d{1,5}))?")


def _evidence_names(inventory):
    """What counts as naming a host in a value, by host ID: its address
    and full names (dns_name, <name>.home.arpa and aliases), and the full
    names of the proxy routes to it, as (text, what it is). Bare names are
    separate (_bare_name_re): they're common words."""
    names = {}
    for hid, h in inventory["hosts"].items():
        own = [(h["ip"], f"{h['name']}'s address")]
        for n in ([h["dns_name"]] if h.get("dns_name") else []) + list(h.get("names") or []):
            own.append((n, f"{h['name']}'s name"))
        names[hid] = own
    for net in inventory["networks"].values():
        for r in net["proxy_routes"]:
            hid = host_id(net["name"], r["host"])
            names[hid].append((r["fqdn"], f"{r['host']}'s proxy name"))
    return names


def _bare_name_re(name):
    """A bare host name where only a host goes: name:port or scheme://name."""
    n = re.escape(name)
    return re.compile(rf"(?:(?<![A-Za-z0-9.@-]){n}:(\d{{1,5}})(?!\d)|://(?:[^/@\s]*@)?{n}(?![A-Za-z0-9.-])(?::(\d{{1,5}}))?)")


def _values(values, path=()):
    """(path, text) for every scalar in nested settings, path as a dotted
    key with list indexes in brackets."""
    if isinstance(values, dict):
        for key, value in values.items():
            yield from _values(value, path + (str(key),))
    elif isinstance(values, list):
        for i, value in enumerate(values):
            yield from _values(value, path[:-1] + (f"{path[-1]}[{i}]",) if path else (f"[{i}]",))
    elif values is not None and not isinstance(values, bool):
        yield ".".join(path), str(values)


def _find_in(text, hid, h, names, bare):
    """[(port or None, what)] for each mention of host hid in text."""
    found = []
    for name, what in names[hid]:
        if name == h["ip"]:
            for m in _IP_RE.finditer(text):
                if m.group(1) == name:
                    found.append((_int(m.group(2)), what))
        else:
            pattern = re.compile(rf"(?<![A-Za-z0-9.-]){re.escape(name)}(?![A-Za-z0-9-]|\.[A-Za-z0-9])(?::(\d{{1,5}}))?")
            found += [(_int(m.group(1)), what) for m in pattern.finditer(text)]
    if bare is not None:
        for m in bare.finditer(text):
            found.append((_int(m.group(1) or m.group(2)), f"{h['name']}'s name"))
    return found


def host_relations_suggested(inventory, relations=None):
    """Relationships nothing declares, found in the files
    (docs/plans/completed/HOST-DEPENDENCIES.md, section 3): another host's address,
    full name or proxy name in a host's application settings or settings
    (its bare name only as name:port or scheme://name), a client listed in
    a postgres's allowed_networks or an openbao's admin_sources (an
    address, or a subnet holding just that host), and reach: entries with
    no uses: to the same host. A pair already joined by an edge of
    host_relations, either way round, isn't suggested.

    Returns one finding per pair, in host order: {from, to, key
    (<from>-><to>), ignored (by the from host's uses_ignore), evidence:
    [{where, key, value, port, what}]}."""
    hosts = inventory["hosts"]
    relations = host_relations(inventory) if relations is None else relations
    joined = {(e["from"], e["to"]) for e in relations} | {(e["to"], e["from"]) for e in relations}
    names = _evidence_names(inventory)
    findings = {}

    def note(src, dst, where, key, value, port, what):
        if src == dst or (src, dst) in joined:
            return
        f = findings.setdefault((src, dst), {"from": src, "to": dst, "key": f"{src}->{dst}", "evidence": []})
        item = {"where": where, "key": key, "value": value, "port": port, "what": what}
        if item not in f["evidence"]:
            f["evidence"].append(item)

    for hid, h in hosts.items():
        net = h["network"]["name"]
        others = [(oid, o) for oid, o in hosts.items() if oid != hid and o["type"] != "router"]
        bares = {oid: _bare_name_re(o["name"]) if o["network"]["name"] == net else None for oid, o in others}
        client_key = CLIENT_SETTINGS.get(h["type"])
        sources = [(f"app-settings/{net}/{h['name']}.yaml", "", h.get("app_settings") or {}),
                   (f"networks/{net}.yaml: host {h['name']}", "settings.",
                    {k: v for k, v in (h.get("settings") or {}).items() if k != client_key})]
        for where, prefix, values in sources:
            for key, text in _values(values):
                for oid, o in others:
                    for port, what in _find_in(text, oid, o, names, bares[oid]):
                        note(hid, oid, where, prefix + key, text, port, what)
        # Clients it lets in: each is a client using it.
        for i, entry in enumerate((h.get("settings") or {}).get(client_key) or [] if client_key else []):
            subnet = _net(entry) if isinstance(entry, str) and entry not in inventory["networks"] else None
            if subnet is None:
                continue
            inside = [(oid, o) for oid, o in others if ipaddress.IPv4Address(o["ip"]) in subnet]
            if len(inside) == 1:
                oid, o = inside[0]
                note(oid, hid, f"networks/{net}.yaml: host {h['name']}", f"settings.{client_key}[{i}]", entry,
                     None, f"{o['name']}'s address")
        for e in h.get("reach") or []:
            target = str(e["host"]) if "." in str(e["host"]) else host_id(net, e["host"])
            if target in hosts and not any(u["host"] == target for u in h.get("uses") or []):
                note(hid, target, f"networks/{net}.yaml: host {h['name']}", "reach", f"{e['host']}:{e['port']}",
                     int(e["port"]), "a reach: entry to it")
    out = []
    for (src, dst), f in findings.items():
        ignore = hosts[src]
        f["ignored"] = ignore.get("uses_ignore_all", False) or any(i["host"] == dst for i in ignore.get("uses_ignore") or [])
        out.append(f)
    return out


def _short(target, h):
    """A host ID as a host on h's network writes it: bare when it's there."""
    network, _, name = target.partition(".")
    return name if network == h["network"]["name"] else target


def _finding_message(inventory, f):
    """The warning for a finding of host_relations_suggested."""
    src, dst = inventory["hosts"][f["from"]], inventory["hosts"][f["to"]]
    target = _short(f["to"], src)
    first = f["evidence"][0]
    more = len(f["evidence"]) - 1
    if first["key"] == "reach":
        said = f"{first['where']} has reach: {first['value']}"
    elif first["key"].startswith("settings.") and first["key"].split("[")[0].split(".")[1] in CLIENT_SETTINGS.values():
        said = f"{first['where']} lets {src['name']} in ({first['key']}: {first['value']})"
    else:
        said = f"{first['where']} has {first['key']}: {first['value']}, which is {first['what']}"
    return (f"host {src['name']} (network {src['network']['name']}): {said}"
            f"{f' (and {more} more)' if more else ''}, but {src['name']} doesn't declare uses: {target}. "
            f"Declare it, or add {{host: {target}}} to its uses_ignore.")


def _deploy_needs(inventory, network, relations=None):
    """A network's hosts split for ordering: (first, rest, needs). first
    is its routers then its openbao hosts, in file order; rest the other
    host IDs in file order; needs maps each of rest to the set of hosts in
    rest it waits for (host_relations edges with order set, on this
    network only)."""
    hosts = [h for h in inventory["hosts"].values() if h["network"]["name"] == network]
    first = [h["id"] for h in hosts if h["type"] == "router"] + [h["id"] for h in hosts if h["type"] == "openbao"]
    rest = [h["id"] for h in hosts if h["id"] not in first]
    needs = {hid: set() for hid in rest}
    for e in host_relations(inventory) if relations is None else relations:
        if e["order"] and e["from"] in needs and e["to"] in needs:
            needs[e["from"]].add(e["to"])
    return first, rest, needs


# The most hosts deploy-network deploys at the same time (-e deploy_parallel).
DEPLOY_PARALLEL_DEFAULT = 3
DEPLOY_PARALLEL_MAX = 8


def deploy_parallel_error(value):
    """'' when value is a whole number of hosts to deploy at once, from 1
    to DEPLOY_PARALLEL_MAX; else the message saying so."""
    text = str(value).strip()
    if isinstance(value, bool) or not text.isdigit() or not 1 <= int(text) <= DEPLOY_PARALLEL_MAX:
        return (f"deploy_parallel must be a whole number of hosts from 1 to {DEPLOY_PARALLEL_MAX}, "
                f"not '{value}'.")
    return ""


def network_config_deploy_batches(inventory, network, parallel=1, relations=None, transit_routers=False):
    """How deploy-network deploys a network's hosts, up to parallel at a
    time (docs/plans/completed/PARALLEL-DEPLOY.md, section 3):

      levels   lists of host IDs: each router alone, then each openbao
               host alone, then the other hosts, each in the first level
               after every host on this network it depends on (the edges
               network_config_deploy_order follows). File order within a
               level. Hosts in a cycle, and those waiting on one, get a
               level each, in file order, as they deploy today.
      batches  each level cut into lists of at most parallel hosts
      sizes    the length of each batch, for the play's serial
      order    the batches flattened, the order hosts are added in

    With parallel 1, order is network_config_deploy_order's and every
    batch is one host. parallel must pass deploy_parallel_error.

    transit_routers, for a transit network: also the routers of its
    attached networks, as a last level after its gateway, since their
    transit cards and routes come from its file."""
    parallel = int(parallel)
    first, rest, needs = _deploy_needs(inventory, network, relations)
    levels = [[hid] for hid in first]
    placed = set()
    while rest:
        level = [hid for hid in rest if needs[hid] <= placed]
        if not level:
            levels += [[hid] for hid in rest]
            break
        levels.append(level)
        placed.update(level)
        rest = [hid for hid in rest if hid not in placed]
    routers = []
    if transit_routers and inventory["networks"][network]["type"] == "transit":
        routers = [a["router_id"] for a in inventory["networks"][network]["attachments"]]
        if routers:
            levels.append(routers)
    if parallel == 1:
        batches = [[hid] for hid in network_config_deploy_order(inventory, network, relations) + routers]
    else:
        batches = [level[i:i + parallel] for level in levels for i in range(0, len(level), parallel)]
    return {"levels": levels, "batches": batches, "sizes": [len(b) for b in batches],
            "order": [hid for b in batches for hid in b]}


def network_config_deploy_order(inventory, network, relations=None):
    """IDs of a network's hosts in the order to deploy them: its router
    first (everything else reaches the network through it), then its
    openbao host (the other hosts' deploys read their secrets from it, see
    network_secrets_store), then the rest in the order the network file
    lists them, except that a host waits for the hosts on its network it
    depends on (host_relations edges with order set), such as a gitea
    runner for its gitea. A cycle, which validation warns about, falls
    back to file order for the hosts in it and after it."""
    first, rest, needs = _deploy_needs(inventory, network, relations)
    order, placed = [], set()
    while rest:
        ready = next((hid for hid in rest if needs[hid] <= placed), None)
        if ready is None:
            order += rest
            break
        order.append(ready)
        placed.add(ready)
        rest.remove(ready)
    return first + order


def network_config_move_order(inventory, network, relations=None):
    """IDs of a network's hosts in the order to move or update them
    (docs/plans/completed/NIXOS-TEMPLATES.md, 4.4): the deploy order reversed, so
    hosts nothing on the network depends on come first, then the hosts
    they depend on, the network's openbao host late and its router last.
    While the router reboots the whole network is cut off, the deploy's own
    path to every other host included."""
    return list(reversed(network_config_deploy_order(inventory, network, relations)))


def move_update_plan(inventory, network, vms, settings_loaded, only_template=None):
    """Which of a network's hosts -e hosts=all -e nixos_update=true updates,
    in order (network_config_move_order), from what each VM's notes say it
    runs. Each host's own preflight then judges from the VM itself.
    only_template: only the hosts whose file asks for that template (-e
    update_template=, the UI's Update all hosts on <template>); the others
    are listed in others and don't refuse the run.

    Returns {hosts, current, skipped, refused, others}: hosts to update, in
    order; hosts already on their template's pin; hosts left out, with why;
    hosts whose file asks for another release (a move, never done for a
    whole network), which refuse the run; and hosts on other templates."""
    nt = _templates_module()
    by_id = {int(vm["vmid"]): vm for vm in vms or []}
    plan = {"hosts": [], "current": [], "skipped": [], "refused": [], "others": []}
    for hid in network_config_move_order(inventory, network):
        host = inventory["hosts"][hid]
        name = host.get("name", hid)
        template = nt.nixlab_template(settings_loaded, host.get("template"))
        if only_template and template["name"] != only_template:
            plan["others"].append(name)
            continue
        vm = by_id.get(int(host["vm_id"]))
        if vm is None:
            plan["skipped"].append(f"{name}: VM {host['vm_id']} doesn't exist yet; deploy it.")
            continue
        runs = recorded_nixpkgs(((vm.get("config") or {}).get("description")) or "")
        if not runs:
            plan["skipped"].append(f"{name}: its notes don't say what it runs; deploy it first.")
            continue
        if str(runs["release"]) != str(template["release"]):
            plan["refused"].append(f"{name} runs {runs['release']} and its file asks for {template['name']} "
                                   f"({template['release']}): that's a move, one host at a time.")
            continue
        if runs["pinned"] and runs["rev"] == (template.get("nixpkgs") or {}).get("rev"):
            plan["current"].append(name)
            continue
        plan["hosts"].append(name)
    return plan


def _resolve_security(network, sec, own_openbao):
    """A network's security: block with its strategy's preset filled in
    (docs/plans/completed/NETWORK-SECURITY.md, section 2.3). own_openbao is the name of
    the network's openbao host, or None. Tolerates invalid blocks, which
    the checker reports separately. No block at all is strategy current:
    exactly how the project behaved before security: existed."""
    sec = sec if isinstance(sec, dict) else {}
    strategy = sec.get("strategy", "current")
    own = host_id(network, own_openbao) if own_openbao else ""

    def block(key):
        value = sec.get(key)
        return value if isinstance(value, dict) else {}

    ai, s, p = block("administrative_identity"), block("secrets"), block("pki")

    admin_provider = ai.get("provider", "keys" if strategy == "current" else "openbao")
    admin_instance = ""
    if admin_provider == "openbao":
        admin_instance = ai.get("instance", own if strategy == "independent" else "")
    principals = {"admin": ["homelab-admin", f"{network}-admin"], "operator": [f"{network}-operator"]}
    if isinstance(ai.get("principals"), dict):
        principals.update({k: list(v) for k, v in ai["principals"].items() if isinstance(v, list)})

    # current and centralized keep the rule from docs/plans/completed/OPENBAO-SECRETS.md:
    # a network's own openbao host, if it has one, holds its secrets.
    secrets_provider = s.get("provider", "openbao" if own else "files")
    pki_provider = p.get("provider", "proxy-internal")
    return {
        "strategy": strategy,
        "administrative_identity": {
            "provider": admin_provider,
            "instance": admin_instance,
            "ssh_host_ca": admin_provider == "openbao" and ai.get("ssh_host_ca") is True,
            "principals": principals if admin_provider == "openbao" else {},
        },
        "secrets": {
            "provider": secrets_provider,
            "instance": s.get("instance", own) if secrets_provider == "openbao" else "",
        },
        "pki": {
            "provider": pki_provider,
            "instance": p.get("instance", own) if pki_provider == "openbao" else "",
        },
    }


def network_security(inventory, network):
    """Which authorities a network uses, with its strategy's preset filled
    in: {strategy, administrative_identity: {provider, instance,
    ssh_host_ca, principals}, secrets: {provider, instance}, pki: {provider,
    instance}}. Instances are host IDs such as home.openbao, or "". The one
    place that decides; roles read this, never the raw security: block."""
    return inventory["networks"][network]["security"]


def openbao_ssh_roles(inventory, instance):
    """The SSH signing roles an openbao host with ssh_user_ca needs, one per
    principal: homelab-admin, then every principal of every network whose
    administrative_identity is this host (by default <network>-admin and
    <network>-operator). Sorted, homelab-admin first."""
    names = set()
    for net in inventory["networks"].values():
        ai = net["security"]["administrative_identity"]
        if ai["provider"] == "openbao" and ai["instance"] == instance:
            for principals in ai["principals"].values():
                names.update(principals)
    names.discard("homelab-admin")
    return ["homelab-admin"] + sorted(names)


def openbao_ssh_admin_roles(inventory, instance):
    """Which of openbao_ssh_roles are admin roles: homelab-admin and every
    network's admin principals. Their certificates also allow port
    forwarding, which ssh -J through an isolated network's router needs;
    they give root already, so it adds nothing they can't do. Operator
    roles get a terminal only."""
    names = {"homelab-admin"}
    for net in inventory["networks"].values():
        ai = net["security"]["administrative_identity"]
        if ai["provider"] == "openbao" and ai["instance"] == instance:
            names.update(ai["principals"].get("admin", []))
    return sorted(names)


def ssh_host_principals(vm):
    """The names a host's SSH host certificate is valid for: its name, its
    full names (names: <name>.home.arpa and its aliases on a home network,
    <name>.<domain> elsewhere), its address, and a router's upstream
    address too (it is reached there)."""
    names = [vm["name"]] + vm["names"] + [vm["ip"], vm["attach"]["ip"]]
    return list(dict.fromkeys(names))


def openbao_ssh_host_roles(inventory, instance):
    """The SSH host CA's signing roles on an openbao host: one per network
    whose administrative_identity is this host with ssh_host_ca, named
    hosts-<network>, allowed only that network's hosts' principals. Sorted
    by network."""
    roles = []
    for name, net in sorted(inventory["networks"].items()):
        ai = net["security"]["administrative_identity"]
        if ai["provider"] == "openbao" and ai["instance"] == instance and ai["ssh_host_ca"]:
            principals = []
            for vm in inventory["hosts"].values():
                if vm["network"]["name"] == name:
                    principals.extend(ssh_host_principals(vm))
            roles.append({"name": f"hosts-{name}", "network": name,
                          "principals": list(dict.fromkeys(principals))})
    return roles


def openbao_endpoint(inventory, host):
    """How this machine reaches an openbao host's API, by host ID: url, the
    certificate to trust ("" without TLS), the init file with its root
    token and the admin token's file (roles/openbao, admin-token.yml), all
    relative to the repository."""
    bao = inventory["hosts"][host]
    settings = bao.get("settings") or {}
    tls = settings.get("tls", "none") != "none"
    net, name = bao["network"]["name"], bao["name"]
    return {
        "url": f"{'https' if tls else 'http'}://{bao['ip']}:{int(settings.get('port', DEFAULT_OPENBAO_PORT))}",
        "ca_file": f"secrets/{net}/{name}-tls.crt" if tls else "",
        "init_file": f"secrets/{net}/{name}-init.json",
        "admin_file": f"secrets/{net}/{name}-admin-token",
        "via_router": bao["attach"]["via_router"],
    }


def ssh_trust_principals(security, operator_user=""):
    """Which principals each local user of a host accepts, for
    /etc/ssh/auth_principals/<user>: admin always, and operator_user (a
    workstation's user) when there is one. {} when the network uses static
    keys only."""
    ai = security["administrative_identity"]
    if ai["provider"] != "openbao":
        return {}
    result = {"admin": list(ai["principals"].get("admin", []))}
    if operator_user and operator_user != "admin":
        result[operator_user] = list(ai["principals"].get("operator", []))
    return result


def network_secrets_store(inventory, network):
    """Where a network's hosts' secrets are kept when it has an openbao
    host, or {} when it has none (then they are only in files, see
    secrets/README.md). The one place that decides; roles/host_secrets and
    roles/openbao use it. The result has:
      host_id     the openbao host's ID, such as lab.openbao
      name        its host name
      mount       the KV version 2 mount holding the secrets: the network's
                  name. Each host's secrets are at <mount>/<host>, with the
                  same keys as its secrets/<network>/<host>.env file
      url         OpenBao's API, http://<ip>:<port>
      via_router  the ID of the router to reach it through, or "" when
                  it is reachable from this machine (a home network)
      init_file   secrets/<network>/<host>-init.json, relative to the
                  repository: the root token, used when there's no deploy
                  token yet
      deploy_token_file
                  secrets/<network>/<host>-deploy-token: the token the
                  deploys use once the openbao host has made it
      ca_file     secrets/<network>/<host>-tls.crt with tls, else ""
    """
    secrets = network_security(inventory, network)["secrets"]
    # secrets: {provider: files} keeps a network's secrets in files even
    # when it has an openbao host.
    if secrets["provider"] != "openbao" or secrets["instance"] not in inventory["hosts"]:
        return {}
    bao = inventory["hosts"][secrets["instance"]]
    endpoint = openbao_endpoint(inventory, bao["id"])
    return {
        "host_id": bao["id"],
        "name": bao["name"],
        "mount": network,
        "url": endpoint["url"],
        "via_router": bao["attach"]["via_router"],
        "init_file": endpoint["init_file"],
        "deploy_token_file": f"secrets/{network}/{bao['name']}-deploy-token",
        "ca_file": endpoint["ca_file"],
    }


def openbao_deploy_token(network, openbao_name):
    """The deploy token a network's openbao host makes for the other hosts'
    deploys (roles/host_secrets): {name, file, policy}. The policy reads
    and writes the network's secrets and reads its KV mount's settings,
    which host_secrets checks first."""
    policy = (f"# Written by roles/openbao for the deploys of {network}'s hosts.\n"
              f'path "{network}/config" {{\n  capabilities = ["read"]\n}}\n'
              f'path "{network}/data/*" {{\n  capabilities = ["create", "read", "update"]\n}}\n'
              f'path "{network}/metadata/*" {{\n  capabilities = ["read", "list"]\n}}\n')
    return {"name": f"deploy-{network}", "file": f"secrets/{network}/{openbao_name}-deploy-token",
            "policy": policy}


def openbao_read_tokens(inventory, network):
    """The read-only tokens a network's openbao host makes, one per host
    that may have secrets (not routers, not the openbao host): {host, name,
    paths, file}. paths are the secrets it may read: <host>, and
    <host>-users for postgres (docs/plans/completed/NETWORK-SECURITY.md, 4.4)."""
    tokens = []
    for vm in inventory["hosts"].values():
        if vm["network"]["name"] != network or vm["type"] in ("router", "openbao"):
            continue
        paths = [vm["name"]] + ([f"{vm['name']}-users"] if vm["type"] == "postgres" else [])
        # Exact paths, no globs: postgres can't read postgres2.
        policy = f"# Written by roles/openbao: {vm['name']} reads its own secrets.\n" + "".join(
            f'path "{network}/{kind}/{p}" {{\n  capabilities = ["read"]\n}}\n'
            for p in paths for kind in ("data", "metadata"))
        tokens.append({"host": vm["name"], "name": f"{network}-{vm['name']}-read", "paths": paths,
                       "file": f"secrets/{network}/{vm['name']}-read-token", "policy": policy})
    return tokens


# Ownership: tags the project puts on the VMs it deploys. Only these kinds
# of tag are ever changed; any others on a VM are kept.
OWNER_TAG = "nixlab"
# A template's VM (or a build of one) and a template check's scratch VM
# (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11): never pruned or destroyed with a
# network, whatever else they are tagged.
TEMPLATE_VM_TAGS = {"nixlab-template", "nixlab-template-check"}


def _tags(value):
    """Proxmox stores tags as one string, separated by ';' (or ',' or spaces)."""
    return [t for t in re.split(r"[;, ]+", value or "") if t]


# The project's kinds of tag. tpl-<template> says which template a VM
# runs, written after each switch (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4).
TAG_PREFIXES = ("net-", "type-", "tpl-")


def _tag_kind(tag):
    """The project's kind of a tag ("nixlab", "net-", "type-", "tpl-"), or
    None for anyone else's."""
    if tag == OWNER_TAG:
        return OWNER_TAG
    return next((p for p in TAG_PREFIXES if tag.startswith(p)), None)


def _is_managed_tag(tag):
    return _tag_kind(tag) is not None


def nixlab_tags(vm):
    """The tags a deployed VM should carry before its switch. Its tpl- tag
    is written after the switch (template_tag), since it says what runs."""
    return [OWNER_TAG, f"net-{vm['network']['name']}", f"type-{vm['type']}"]


def template_tag(template_name):
    """The tag naming the template a VM runs."""
    return f"tpl-{template_name}"


def proxmox_tags_merge(existing, desired):
    """existing (a Proxmox tags string) with each of the project's kinds of
    tag that desired has replaced by desired's, keeping every other tag:
    anyone else's, and the project's kinds desired doesn't mention (so the
    tpl- tag survives the pre-switch tags, and one tpl- tag replaces
    another). Returns a Proxmox tags string."""
    kinds = {_tag_kind(t) for t in desired} - {None}
    others = [t for t in _tags(existing) if _tag_kind(t) not in kinds]
    return ";".join(others + [t for t in desired if t not in others])


def template_tags_cleared(tags):
    """A Proxmox tags string without a template VM's own tags
    (nixlab-template, nixlab-template-check). A VM cloned from a template
    gets its tags, which would make a host look like a template: never
    pruned or destroyed with its network."""
    return ";".join(t for t in _tags(tags) if t not in TEMPLATE_VM_TAGS)


def template_notes_cleared(description):
    """Proxmox notes without a template VM's own record (its
    nixlab-template: and nixlab-template-checked: lines), which a clone
    copies from its template. Other lines are kept."""
    nt = _templates_module()
    out = description or ""
    for pattern in (nt.BUILT_RE, nt.CHECKED_RE):
        out = nt._set_note(out, pattern, "")
    return out


def proxmox_template_record_cleared(config):
    """The options to PUT on a VM just cloned from a template to take the
    template's own record off it (its tags and notes, as above): tags,
    description, and delete for either that ends up empty. {} when there's
    nothing of the template's."""
    config = config or {}
    changes, delete = {}, []
    tags, notes = config.get("tags") or "", config.get("description") or ""
    cleared = {"tags": (template_tags_cleared(tags), not proxmox_tags_same(tags, template_tags_cleared(tags))),
               "description": (template_notes_cleared(notes), template_notes_cleared(notes) != notes)}
    for key, (value, changed) in cleared.items():
        if changed and value:
            changes[key] = value
        elif changed:
            delete.append(key)
    if delete:
        changes["delete"] = ",".join(delete)
    return changes


def proxmox_tags_same(a, b):
    """Whether two Proxmox tags strings hold the same tags. Proxmox sorts
    tags when it stores them, so their order says nothing."""
    return sorted(set(_tags(a))) == sorted(set(_tags(b)))


def _vm_summary(vm):
    config = vm.get("config") or {}
    tags = _tags(config.get("tags") or vm.get("tags"))
    kind = next((t[len("type-"):] for t in tags if t.startswith("type-")), "")
    nets = [t[len("net-"):] for t in tags if t.startswith("net-")]
    template = next((t[len("tpl-"):] for t in tags if t.startswith("tpl-")), "")
    return {"vmid": int(vm["vmid"]), "name": vm.get("name"), "type": kind,
            "owned": OWNER_TAG in tags, "networks": nets, "template": template,
            # A template, its build or its check VM: never a host.
            "template_vm": bool(set(tags) & TEMPLATE_VM_TAGS),
            "address": recorded_address(config.get("description"))}


def network_config_ownership(inventory, network, vms):
    """Compares a network's file with the VMs Proxmox has tagged for it.

    vms: proxmox_vm_info's proxmox_vms, with config. Returns
      orphans    VMs tagged for this network that no network file declares:
                 removed from the file. Pruning deletes these.
      moved      VMs tagged for this network but declared in another file,
                 not yet redeployed there. Never pruned.
      untagged   this network's declared hosts that exist with the right ID
                 and name but without the project's tag, because they were
                 deployed before tagging. The next deploy tags them.
      conflicts  orphans still holding an address a declared host uses.
    Each entry is {vmid, name, type, address, ...}.
    """
    declared = {(h["vm_id"], h["name"]): h for h in inventory["hosts"].values()}
    attach_ips = {h["attach"]["ip"]: h["id"] for h in inventory["hosts"].values()}
    result = {"orphans": [], "moved": [], "untagged": [], "conflicts": []}
    for raw in vms:
        vm = _vm_summary(raw)
        if vm["template_vm"]:
            continue
        host = declared.get((vm["vmid"], vm["name"]))
        if host and host["network"]["name"] == network and not vm["owned"]:
            result["untagged"].append(vm)
        if not (vm["owned"] and network in vm["networks"]):
            continue
        if host is None:
            result["orphans"].append(vm)
            ip = vm["address"].get("ip")
            if ip in attach_ips:
                result["conflicts"].append(dict(vm, used_by=attach_ips[ip]))
        elif host["network"]["name"] != network:
            result["moved"].append(dict(vm, declared_in=host["network"]["name"]))
    return result


def network_config_destroy_order(inventory, network, vms):
    """VMs to delete when destroying a network: every VM tagged for it,
    except ones declared in another network file (moved there). Routers
    last, since the others reach the network through them."""
    declared = {(h["vm_id"], h["name"]): h for h in inventory["hosts"].values()}
    chosen = []
    for raw in vms:
        vm = _vm_summary(raw)
        if vm["template_vm"] or not (vm["owned"] and network in vm["networks"]):
            continue
        host = declared.get((vm["vmid"], vm["name"]))
        if host and host["network"]["name"] != network:
            continue
        chosen.append(vm)
    return ([v for v in chosen if v["type"] != "router"]
            + [v for v in chosen if v["type"] == "router"])


def proxmox_bridge_users(vms, bridge):
    """Names of VMs with a network card on bridge."""
    users = []
    for vm in vms:
        config = vm.get("config") or {}
        for key, value in config.items():
            if re.match(r"^net[0-9]+$", key) and re.search(rf"(^|,)bridge={re.escape(bridge)}(,|$)", str(value)):
                users.append(vm.get("name") or str(vm["vmid"]))
                break
    return users


def router_dmz_stranded(vms, router_vmid):
    """When a router's deploy takes its DMZ card (net2) away: the names of
    the other VMs still with a card on that card's bridge, sorted. Their
    old address goes with the router's card, so their deploy couldn't find
    them; each is deployed first, while the router still has its DMZ
    (docs/plans/NETWORK-FEATURES-UI.md, N0.1). [] when the router has no
    net2."""
    router = next((v for v in vms if str(v.get("vmid")) == str(router_vmid)), None)
    net2 = str(((router or {}).get("config") or {}).get("net2") or "")
    found = re.search(r"(^|,)bridge=([^,]+)", net2)
    if not found:
        return []
    others = [v for v in vms if str(v.get("vmid")) != str(router_vmid)]
    return sorted(proxmox_bridge_users(others, found.group(2)))


# Deployment checks (roles/network_verify)

def nixlab_ssh_args(router_wan_ip, key_path):
    """SSH options for reaching a VM: directly, or through the router at
    router_wan_ip ("" for direct). The deployment key also logs in to the
    router; the inner ssh needs it given explicitly."""
    if not router_wan_ip:
        return "-o StrictHostKeyChecking=accept-new"
    return ("-o StrictHostKeyChecking=accept-new "
            f"-o ProxyCommand=\"ssh -i '{key_path}' -o StrictHostKeyChecking=accept-new "
            f"-o BatchMode=yes -W %h:%p admin@{router_wan_ip}\"")


LISTEN_RE = re.compile(r"^\S+\s+\d+\s+\d+\s+(\S+):(\d+)\s", re.M)


def unexpected_listeners(ss_output, expected_ports):
    """Addresses from 'ss -Htln' output listening on a port not in
    expected_ports. Loopback addresses are left out: nothing else can
    reach them."""
    expected = {int(p) for p in expected_ports}
    found = []
    for address, port in LISTEN_RE.findall(ss_output or ""):
        bare = address.strip("[]").split("%")[0]
        if bare.startswith("::ffff:"):  # an IPv4 address in IPv6 form
            bare = bare[len("::ffff:"):]
        if bare.startswith("127.") or bare == "::1" or "%lo" in address:
            continue
        if int(port) not in expected:
            entry = f"{address}:{port}"
            if entry not in found:
                found.append(entry)
    return found


def blocked_targets(vm, inventory, proxmox_ip=""):
    """Places a host on an isolated network must not reach: its upstream
    network's gateway, the Proxmox web interface, and every other network's
    gateway. [] for routers and hosts on home networks."""
    net = vm["network"]
    if net["type"] != "isolated" or vm["type"] == "router":
        return []
    targets = []
    upstream = inventory["networks"].get(net["upstream"])
    if upstream:
        targets.append({"name": f"{upstream['name']}'s gateway", "host": upstream["gateway"], "port": 53})
    if proxmox_ip:
        targets.append({"name": "the Proxmox web interface", "host": proxmox_ip, "port": 8006})
    for other in inventory["networks"].values():
        if other["name"] not in (net["name"], net["upstream"]) and other["type"] != "transit":
            targets.append({"name": f"{other['name']}'s gateway", "host": other["gateway"], "port": 53})
            if other.get("dmz"):
                targets.append({"name": f"{other['name']}'s DMZ gateway", "host": other["dmz"]["gateway"],
                                "port": 53})
    # Every other network's OpenBao, the home one included: an isolated
    # network has no business with another's secrets or CA
    # (docs/plans/completed/NETWORK-SECURITY.md, 4.4).
    for other in inventory["hosts"].values():
        if other["type"] == "openbao" and other["network"]["name"] != net["name"]:
            port = int((other.get("settings") or {}).get("port", DEFAULT_OPENBAO_PORT))
            targets.append({"name": f"{other['id']}'s OpenBao", "host": other["ip"], "port": port})
    # Each upstream host that upstream rules name: SSH unless a rule from
    # this host allows it (every VM listens on 22, so a timeout shows the
    # router dropped it), and each rule's port that isn't this host's, so
    # the rules are shown to be per host.
    mine = {(r["dst_host"], r["proto"], r["port"]) for r in net.get("upstream_rules") or []
            if r["src_host"] == vm["name"]}
    checked = set()
    for r in net.get("upstream_rules") or []:
        for port in (22, r["port"]):
            key = (r["dst_host"], port)
            if r["proto"] != "tcp" or key in checked or (r["dst_host"], "tcp", port) in mine:
                continue
            checked.add(key)
            why = "SSH, which no rule from this host allows" if port == 22 else "a port only other hosts' rules allow"
            targets.append({"name": f"{r['dst_host']} tcp {port} ({why})", "host": r["dst_ip"], "port": port})
    # The same for each host transit rules name, so they are shown to be
    # per host and per port across the gateway too.
    mine = {(r["dst_host"], r["proto"], r["port"]) for r in net.get("transit_rules_out") or []
            if r["src_host"] == vm["name"]}
    for r in net.get("transit_rules_out") or []:
        for port in (22, r["port"]):
            key = (r["dst_host"], port)
            if r["proto"] != "tcp" or key in checked or (r["dst_host"], "tcp", port) in mine:
                continue
            checked.add(key)
            why = "SSH, which no rule from this host allows" if port == 22 else "a port only other hosts' rules allow"
            targets.append({"name": f"{r['dst_host']} tcp {port} through the transit gateway ({why})",
                            "host": r["dst_ip"], "port": port})
    # From the DMZ, SSH on each LAN host: every VM listens on 22, so a
    # timeout shows the router dropped it, not that nothing was there.
    if vm.get("zone") == "dmz":
        allowed = {(r["dst_host"], r["port"]) for r in net.get("dmz_rules") or []
                   if r["src_host"] == vm["name"] and r["proto"] == "tcp"}
        for h in inventory["hosts"].values():
            if (h["network"]["name"] == net["name"] and h["zone"] == "lan" and h["type"] != "router"
                    and (h["name"], 22) not in allowed):
                targets.append({"name": f"LAN host {h['name']}", "host": h["ip"], "port": 22})
    return targets


def reachable_targets(vm, inventory):
    """Places a host must reach through its router: each TCP upstream rule
    from this host, each TCP transit rule from it, and on a network with a DMZ, from the LAN SSH on each
    DMZ host and from the DMZ each TCP rule from this host to the LAN. A
    refusal counts as reached: the packet got through, the service just
    isn't up."""
    net = vm["network"]
    if net["type"] != "isolated" or vm["type"] == "router":
        return []
    targets = [{"name": f"{r['dst_host']} ({r['name']})", "host": r["dst_ip"], "port": r["port"]}
               for r in net.get("upstream_rules") or [] if r["src_host"] == vm["name"] and r["proto"] == "tcp"]
    # Through the transit gateway, which only lets them through if its
    # route tables, and both routers, do.
    targets += [{"name": f"{r['dst_host']} through transit gateway {net['transit']['gateway']} ({r['name']})",
                 "host": r["dst_ip"], "port": r["port"]}
                for r in net.get("transit_rules_out") or [] if r["src_host"] == vm["name"] and r["proto"] == "tcp"]
    if not net.get("dmz"):
        return targets
    if vm["zone"] == "lan":
        for h in inventory["hosts"].values():
            if h["network"]["name"] == net["name"] and h["zone"] == "dmz":
                targets.append({"name": f"DMZ host {h['name']}", "host": h["ip"], "port": 22})
    else:
        for r in net.get("dmz_rules") or []:
            if r["src_host"] == vm["name"] and r["proto"] == "tcp":
                targets.append({"name": f"{r['dst_host']} ({r['name']})", "host": r["dst_ip"], "port": r["port"]})
    return targets


def network_verify_proxmox(inventory, names, vms):
    """Problems with the VMs of the deployed hosts in Proxmox: missing, not
    running, or a network card on the wrong bridge. vms: proxmox_vm_info's
    proxmox_vms, with config. names are host IDs. Returns
    {host ID: [problem, ...]}."""
    by_id = {int(v["vmid"]): v for v in vms}
    problems = {}
    for name in names:
        vm = inventory["hosts"][name]
        found = by_id.get(vm["vm_id"])
        issues = []
        if found is None:
            issues.append(f"VM {vm['vm_id']} doesn't exist in Proxmox.")
        else:
            if found.get("status") not in (None, "running"):
                issues.append(f"VM {vm['vm_id']} is {found.get('status')}, not running.")
            config = found.get("config") or {}
            wanted = {"net0": vm["attach"]["bridge"]}
            for nic in vm["nics"]:
                wanted[nic["interface"]] = nic["bridge"]
            for key, bridge in wanted.items():
                match = re.search(r"(?:^|,)bridge=([^,]+)", str(config.get(key, "")))
                actual = match.group(1) if match else None
                if actual != bridge:
                    issues.append(f"{key} is on {actual or 'no bridge'}, not {bridge}.")
            # A transit card's VLAN, and a transit gateway's trunk.
            for nic in vm["nics"]:
                card = str(config.get(nic["interface"], ""))
                if "tag" in nic:
                    match = re.search(r"(?:^|,)tag=(\d+)", card)
                    if not match or int(match.group(1)) != nic["tag"]:
                        issues.append(f"{nic['interface']} has vlan {match.group(1) if match else 'none'}, "
                                      f"not {nic['tag']}.")
                if "trunks" in nic:
                    match = re.search(r"(?:^|,)trunks=([\d;]+)", card)
                    actual = sorted(int(v) for v in match.group(1).split(";")) if match else []
                    if actual != sorted(nic["trunks"]):
                        issues.append(f"{nic['interface']} carries vlans {', '.join(map(str, actual)) or 'none'}, "
                                      f"not {', '.join(map(str, sorted(nic['trunks'])))}.")
            for key in vm.get("nics_absent") or []:
                if config.get(key):
                    issues.append(f"{key} is still there, though the VM no longer needs it; redeploy it.")
        if issues:
            problems[name] = issues
    return problems


def transit_drift_problems(vm, rules="", routes="", forward=""):
    """What a transit gateway or an attached router has that its network
    files no longer say (docs/plans/completed/TRANSIT-GATEWAY.md, phase 4), from
    what it printed: rules from 'ip -4 rule show', routes from 'ip -4 route
    show table all', forward from 'nft list ruleset'. Each problem names
    the host to redeploy. [] for any other host."""
    problems = []
    redeploy = f"redeploy {vm['id']}"
    net = vm["network"]
    if vm["type"] == TRANSIT_GATEWAY:
        wanted = {(a["interface"], a["kernel_table"]) for a in net.get("attachments") or []}
        found = set(re.findall(r"^\s*1\d{3}:\s+from all iif (\S+) lookup (\d+)", rules, re.M))
        found = {(i, int(t)) for i, t in found}
        for iface, table in sorted(wanted - found):
            problems.append(f"no rule sends {iface}'s traffic to table {table}; {redeploy}.")
        for iface, table in sorted(found - wanted):
            problems.append(f"a rule still sends {iface}'s traffic to table {table}, which nothing asks for; "
                            f"{redeploy}.")
        for t in net.get("route_tables") or []:
            have = set()
            for line in routes.splitlines():
                words = line.split()
                if not words or not re.search(rf"\btable {t['kernel_table']}\b", line):
                    continue
                target = words[1] if words[0] in ("blackhole", "unreachable") else words[0]
                have.add(target if "/" in target or target == "default" else f"{target}/32")
            want = {r["cidr"] for r in t["routes"]} | {"default"}
            for cidr in sorted(want - have):
                problems.append(f"route table {t['name']} has no route to {cidr}; {redeploy}.")
            for cidr in sorted(have - want):
                problems.append(f"route table {t['name']} still has a route to {cidr}, which nothing asks for; "
                                f"{redeploy}.")
    elif vm["type"] == "router" and (net.get("transit") or net.get("type") == "isolated"):
        wanted = ({f'"transit: {r["name"]}"' for r in net.get("transit_rules_out") or []}
                  | {f'"transit in: {r["name"]}"' for r in net.get("transit_rules_in") or []})
        found = set(re.findall(r'"transit(?: in)?: [^"]*"', forward))
        for comment in sorted(wanted - found):
            problems.append(f"the forward rules lack {comment}; {redeploy}.")
        for comment in sorted(found - wanted):
            problems.append(f"the forward rules still have {comment}, which nothing asks for; {redeploy}.")
        transit = net.get("transit") or {}
        have = {line.split()[0] for line in routes.splitlines() if " dev ens21" in line and " table " not in line
                and line.split() and "/" in line.split()[0]}
        for cidr in sorted(set(transit.get("routes") or []) - have):
            problems.append(f"no route sends {cidr} to the transit gateway; {redeploy}.")
        for cidr in sorted(have - set(transit.get("routes") or []) - ({transit["link"]} if transit else set())):
            problems.append(f"{cidr} is still routed to a transit gateway; {redeploy}.")
    return problems


def transit_reminders(inventory, host_ids):
    """What to redeploy by hand after deploying host_ids, because their
    transit rules or routes live on another network's router or the
    gateway (docs/plans/completed/TRANSIT-GATEWAY.md, decision 7). Messages, one per
    host and reason; [] when nothing touches a transit gateway. Routers
    among host_ids, deployed in the same run, aren't named."""
    out = []
    hosts = inventory["hosts"]
    deployed = set(host_ids)
    for hid in host_ids:
        h = hosts.get(hid)
        if h is None:
            continue
        net = h["network"]
        if h["type"] == TRANSIT_GATEWAY:
            routers = [a["router_id"] for a in net.get("attachments") or [] if a["router_id"] not in deployed]
            if routers:
                out.append(f"{hid} routes for {', '.join(routers)}. A route table change needs nothing more; "
                           f"if an attachment was added or removed, redeploy its network's router (or run "
                           f"deploy-network -e network={net['name']} -e transit_routers=true).")
            continue
        own = [] if net["router_id"] in deployed else [net["router_id"]]
        targets = sorted({hosts[r["dst_host"]]["network"]["router_id"]
                          for r in net.get("transit_rules_out") or [] if r["src_host"] == h["name"]
                          and r["dst_host"] in hosts} - deployed)
        if targets:
            out.append(f"{hid}'s reach: entries across transit gateway {net['transit']['gateway']} are also on "
                       f"{', '.join(targets)}. If they changed, redeploy {', '.join(targets + own)}.")
        sources = sorted({hosts[r["src_host"]]["network"]["router_id"]
                          for r in net.get("transit_rules_in") or [] if r["dst_host"] == h["name"]
                          and r["src_host"] in hosts} - deployed)
        if sources:
            out.append(f"{hid} is reached across transit gateway {net['transit']['gateway']} from "
                       f"{', '.join(sources)}. If its address changed, redeploy {', '.join(sources + own)}.")
    return out


def unforwarded_ports(inventory, network, listening):
    """Ports that hosts on an isolated network listen on but that its router
    doesn't forward: from the upstream network, the router's WAN address
    must not answer on them. listening: {host ID: [port, ...]}. Port 22
    is left out; it is the router's own SSH."""
    net = inventory["networks"][network]
    if net["type"] != "isolated":
        return []
    forwarded = {f["wan_port"] for f in net["port_forwards"] if f["proto"] == "tcp"}
    ports = set()
    for name, host_ports in listening.items():
        if inventory["hosts"][name]["network"]["name"] == network:
            ports.update(int(p) for p in host_ports)
    return sorted(ports - forwarded - {22})


def expose_from_allows(sources, address):
    """Whether a port forward's from: (subnets, as in port_forwards) lets
    address use it: always when it has none."""
    if not sources:
        return True
    ip = _addr(address)
    return ip is not None and any(ip in ipaddress.IPv4Network(s) for s in sources)


class FilterModule:
    def filters(self):
        return {
            "expose_from_allows": expose_from_allows,
            "network_config_errors": network_config_errors,
            "network_config_warnings": network_config_warnings,
            "network_config_proxmox_errors": network_config_proxmox_errors,
            "network_config_template_changes": template_changes,
            "network_config_template_change_warnings": template_change_warnings,
            "network_config_summary": network_config_summary,
            "network_config_inventory": network_config_inventory,
            "network_config_with_app_settings": network_config_with_app_settings,
            "app_settings_load": app_settings_load,
            "app_settings_diff": app_settings_diff,
            "network_config_cpu_type_errors": network_config_cpu_type_errors,
            "proxmox_hardware_state": proxmox_hardware_state,
            "proxmox_hardware_changes": proxmox_hardware_changes,
            "proxmox_hardware_wanted": proxmox_hardware_wanted,
            "proxmox_disk_discard_changes": proxmox_disk_discard_changes,
            "proxmox_disk_volumes": proxmox_disk_volumes,
            "proxmox_has_cloudinit": proxmox_has_cloudinit,
            "proxmox_data_disk_slots": proxmox_data_disk_slots,
            "proxmox_data_disk_removable": proxmox_data_disk_removable,
            "data_disk_mounts": data_disk_mounts,
            "record_data_disks": record_data_disks,
            "recorded_data_disk_mounts": recorded_data_disk_mounts,
            "data_disk_mount_changes": data_disk_mount_changes,
            "proxmox_cloudinit_wanted": proxmox_cloudinit_wanted,
            "proxmox_cloudinit_changes": proxmox_cloudinit_changes,
            "network_config_capacity_errors": network_config_capacity_errors,
            "network_config_capacity_warnings": network_config_capacity_warnings,
            "host_client_networks": host_client_networks,
            "network_cidrs": network_cidrs,
            "placement_candidates": placement_candidates,
            "recorded_address": recorded_address,
            "record_address": record_address,
            "recorded_dns_name": recorded_dns_name,
            "recorded_nixpkgs": recorded_nixpkgs,
            "record_nixpkgs": record_nixpkgs,
            "record_move": record_move,
            "recorded_move": recorded_move,
            "clear_move": clear_move,
            "network_config_move_order": network_config_move_order,
            "move_update_plan": move_update_plan,
            "template_tag": template_tag,
            "network_config_deploy_order": network_config_deploy_order,
            "network_config_deploy_batches": network_config_deploy_batches,
            "deploy_parallel_error": deploy_parallel_error,
            "host_relations": host_relations,
            "host_cluster": host_cluster,
            "cluster_addresses": cluster_addresses,
            "host_secrets_readers": host_secrets_readers,
            "service_endpoint": service_endpoint,
            "service_default": service_default,
            "service_target": service_target,
            "type_offers": type_offers,
            "kafka_cluster_id": kafka_cluster_id,
            "host_relations_suggested": host_relations_suggested,
            "network_secrets_store": network_secrets_store,
            "network_security": network_security,
            "openbao_ssh_roles": openbao_ssh_roles,
            "openbao_ssh_admin_roles": openbao_ssh_admin_roles,
            "ssh_trust_principals": ssh_trust_principals,
            "ssh_host_principals": ssh_host_principals,
            "openbao_ssh_host_roles": openbao_ssh_host_roles,
            "openbao_endpoint": openbao_endpoint,
            "openbao_read_tokens": openbao_read_tokens,
            "openbao_deploy_token": openbao_deploy_token,
            "nixlab_tags": nixlab_tags,
            "proxmox_tags_merge": proxmox_tags_merge,
            "proxmox_template_record_cleared": proxmox_template_record_cleared,
            "template_notes_cleared": template_notes_cleared,
            "template_tags_cleared": template_tags_cleared,
            "proxmox_tags_same": proxmox_tags_same,
            "proxmox_tags_list": _tags,
            "network_config_ownership": network_config_ownership,
            "network_config_destroy_order": network_config_destroy_order,
            "proxmox_bridge_users": proxmox_bridge_users,
            "router_dmz_stranded": router_dmz_stranded,
            "nixlab_ssh_args": nixlab_ssh_args,
            "unexpected_listeners": unexpected_listeners,
            "blocked_targets": blocked_targets,
            "reachable_targets": reachable_targets,
            "network_verify_proxmox": network_verify_proxmox,
            "transit_drift_problems": transit_drift_problems,
            "transit_reminders": transit_reminders,
            "unforwarded_ports": unforwarded_ports,
        }
