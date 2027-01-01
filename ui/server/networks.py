"""Reading and validating the network files, with the project's own rules.

Everything here calls plugins/filter/network_config.py, the same code the
playbooks use, so the app and Ansible can't disagree about what's valid.
Validation is read-only: nothing here writes a file or talks to Proxmox.
"""

import collections.abc
import importlib.util
import ipaddress
import os
import pathlib
import re

import yaml

NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def networks_dir(root, environ=os.environ):
    """The folder the network files are read from: $NIXLAB_NETWORKS_DIR
    when set (relative to root, as for the playbooks, which run there),
    else <root>/networks. The playbooks and scripts/ssh-cert read the same
    variable (roles/network_config/defaults/main.yml)."""
    root = pathlib.Path(root).resolve()
    chosen = environ.get("NIXLAB_NETWORKS_DIR")
    return (root / chosen).resolve() if chosen else root / "networks"


def load_filter(root, name):
    """Imports plugins/filter/<name>.py from the repository at root."""
    path = pathlib.Path(root) / "plugins" / "filter" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"nixlab_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings(root, directory):
    """The project's settings, as the playbooks get them
    (plugins/filter/nixlab_settings.py): proxmox/defaults.yaml, then
    directory's site/proxmox.yaml and site/templates.yaml. {values, sources,
    errors, names, templates, files}; names has the Proxmox client's names
    (proxmox_api_host, proxmox_node...)."""
    return load_filter(root, "nixlab_settings").load(str(pathlib.Path(root).resolve()),
                                                     str(pathlib.Path(directory).resolve()))


class LiveSettings(collections.abc.Mapping):
    """The settings' Proxmox names (proxmox_api_host...), read again whenever the folder they
    come from or its site files change: a release selected, a site file
    saved. folder: a function giving the folder of network files to read.
    errors: the problems found by the last read."""

    def __init__(self, root, folder):
        self.root = pathlib.Path(root)
        self.folder = folder
        self._key = None
        self._loaded = {"names": {}, "errors": []}

    def _current(self):
        folder = pathlib.Path(self.folder()).resolve()
        stamps = []
        for name in ("proxmox.yaml", "templates.yaml"):
            try:
                stamps.append((folder / "site" / name).stat().st_mtime_ns)
            except OSError:
                stamps.append(None)
        key = (str(folder), tuple(stamps))
        if key != self._key:
            self._loaded, self._key = settings(self.root, folder), key
        return self._loaded

    @property
    def errors(self):
        return self._current()["errors"]

    @property
    def loaded(self):
        """Everything the last read gave: {values, templates, names, errors...}."""
        return self._current()

    def default_template(self):
        """The default template, resolved (nixos_templates.nixlab_template),
        or None when there are no templates."""
        templates = load_filter(self.root, "nixos_templates")
        try:
            return templates.nixlab_template(self._current())
        except templates.TemplateError:
            return None

    def __getitem__(self, key):
        return self._current()["names"][key]

    def __iter__(self):
        return iter(self._current()["names"])

    def __len__(self):
        return len(self._current()["names"])


def selected_dir(root, environ=os.environ):
    """The folder deploys read: the release the UI selected
    (<root>/releases/selected) when there is one, else the network folder."""
    selected = pathlib.Path(root).resolve() / "releases" / "selected"
    return selected if selected.exists() else networks_dir(root, environ)


def _move_from(tags, network):
    """The network a host's VM is tagged for while its entry is on
    network, or None: tags are its net- tags."""
    if not tags or network in tags:
        return None
    return tags[0]


class Networks:
    """The network files in <root>/networks, and the checks on them."""

    @staticmethod
    def _build_address(loaded):
        """The template build's address from loaded settings, or None."""
        return ((loaded.get("values") or {}).get("template_build") or {}).get("address")

    def __init__(self, root, directory=None, environ=os.environ):
        self.root = pathlib.Path(root)
        self.dir = pathlib.Path(directory) if directory else networks_dir(root, environ)
        self.nc = load_filter(self.root, "network_config")
        self.nd = load_filter(self.root, "network_diagram")
        self.transit = load_filter(self.root, "transit")
        # The editor's view: the branch's site settings, beside its files.
        self.vars = LiveSettings(self.root, lambda: self.dir)

    # Files

    @property
    def folder(self):
        """The folder as shown: relative to the repository when inside it."""
        try:
            return f"{self.dir.resolve().relative_to(self.root.resolve())}/"
        except ValueError:
            return f"{self.dir}/"

    def label(self, name):
        return f"{self.folder}{name}.yaml"

    def names(self):
        return sorted(p.stem for p in self.dir.glob("*.yaml"))

    def path(self, name):
        """The file for a network name, or None if the name isn't one a
        network file could have (which also keeps paths inside networks/)."""
        if not NAME_RE.match(name or ""):
            return None
        return self.dir / f"{name}.yaml"

    def read_text(self, name):
        path = self.path(name)
        if path is None or not path.is_file():
            return None
        return path.read_text()

    def write_text(self, name, text):
        """Replaces networks/<name>.yaml in one step, keeping its mode."""
        path = self.path(name)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(text)
        if path.exists():
            tmp.chmod(path.stat().st_mode & 0o777)
        tmp.replace(path)

    def next_vm_id(self):
        """One more than the highest VM ID in any network file, for a new host."""
        ids = [110]
        for name in self.names():
            try:
                config = yaml.safe_load(self.read_text(name)) or {}
            except yaml.YAMLError:
                continue
            for host in config.get("hosts") or [] if isinstance(config, dict) else []:
                if isinstance(host, dict) and isinstance(host.get("vm_id"), int):
                    ids.append(host["vm_id"])
        return max(ids) + 1

    def host_names(self, name):
        """The host names in a network file as written, [] if it has none
        or doesn't parse."""
        text = self.read_text(name)
        try:
            config = yaml.safe_load(text) if text else None
        except yaml.YAMLError:
            return []
        hosts = config.get("hosts") if isinstance(config, dict) else None
        return [h["name"] for h in hosts or [] if isinstance(h, dict) and isinstance(h.get("name"), str)]

    def attachments(self, name):
        """The networks a transit network's file attaches, as written; []
        for any other network, or one whose file doesn't parse."""
        net = (self._configs().get(name) or {}).get("network") or {}
        if not isinstance(net, dict) or net.get("type") != "transit":
            return []
        found = net.get("attachments") if isinstance(net.get("attachments"), list) else []
        return [a["network"] for a in found if isinstance(a, dict) and isinstance(a.get("network"), str)]

    def core_hosts(self, name):
        """The names of the network's hosts with core: true, from its file
        as written (empty when it can't be read)."""
        try:
            doc = yaml.safe_load(self.read_text(name) or "")
        except yaml.YAMLError:
            return []
        hosts = doc.get("hosts") if isinstance(doc, dict) else None
        return [h["name"] for h in hosts or [] if isinstance(h, dict) and h.get("core") is True
                and isinstance(h.get("name"), str)]

    # New networks

    def _configs(self):
        """Every network file as data, skipping ones that don't parse."""
        out = {}
        for name in self.names():
            try:
                doc = yaml.safe_load(self.read_text(name) or "")
            except yaml.YAMLError:
                continue
            if isinstance(doc, dict):
                out[name] = doc
        return out

    def upstream_of(self, name):
        """The networks whose upstream is this one: it can't go while they use it."""
        return sorted(n for n, doc in self._configs().items()
                      if n != name and isinstance(doc.get("network"), dict) and doc["network"].get("upstream") == name)

    @staticmethod
    def _used_bridges(configs):
        """Every bridge the network files use: their own and their DMZs'."""
        nets = [doc.get("network") or {} for doc in configs.values()]
        return {v for net in nets if isinstance(net, dict)
                for v in (net.get("bridge"), (net.get("dmz") or {}).get("bridge")) if v}

    @staticmethod
    def _used_subnets(configs):
        """Every subnet the network files use: networks', DMZs' and routers' VPNs'."""
        found = []
        for doc in configs.values():
            net = doc.get("network") or {}
            cidrs = [net.get("cidr"), (net.get("dmz") or {}).get("cidr")] if isinstance(net, dict) else []
            for h in doc.get("hosts") or []:
                vpn = ((h.get("settings") or {}).get("vpn") if isinstance(h, dict) else None) or {}
                if isinstance(vpn, dict):
                    cidrs.append(vpn.get("cidr"))
            for c in cidrs:
                try:
                    found.append(ipaddress.ip_network(c, strict=False))
                except (TypeError, ValueError):
                    pass
        return found

    def _isolated(self, name, text=None):
        """(the file as data, its network: mapping, its router entry or None)
        of an isolated network, from text (a draft) or the file; None if it
        isn't one."""
        try:
            doc = yaml.safe_load(text if text is not None else (self.read_text(name) or ""))
        except yaml.YAMLError:
            return None
        net = doc.get("network") if isinstance(doc, dict) else None
        if not isinstance(net, dict) or net.get("type") != "isolated":
            return None
        router = next((h for h in doc.get("hosts") or [] if isinstance(h, dict) and h.get("type") == "router"), None)
        return doc, net, router

    def suggest_dmz(self, name, text=None):
        """Values for a new DMZ on an isolated network: a bridge and a /24 no
        file uses (the /24 after the LAN's, as lab's, when it's free), its
        gateway and a DHCP range. Only suggestions; the checks decide. None
        if the network isn't an isolated one."""
        found = self._isolated(name, text)
        if found is None:
            return None
        _, net, _ = found
        configs = {**self._configs(), name: found[0]}
        bridges = self._used_bridges(configs)
        subnets = self._used_subnets(configs)
        candidates = []
        try:
            # The /24s after the LAN's, in its /16: 10.9.1.0/24 for 10.9.0.0/24.
            lan = ipaddress.ip_network(net.get("cidr"), strict=False)
            candidates += [c for c in lan.supernet(new_prefix=16).subnets(new_prefix=24)
                           if c.network_address > lan.network_address] if lan.prefixlen >= 16 else []
        except (TypeError, ValueError):
            pass
        candidates += [ipaddress.ip_network(f"10.{i}.{j}.0/24") for i in range(1, 255) for j in (1, 0)]
        cidr = next((c for c in candidates if not any(c.overlaps(o) for o in subnets)), None)
        out = {"bridge": next(f"vmbr{i}" for i in range(1, 1000) if f"vmbr{i}" not in bridges),
               "cidr": "", "gateway": "", "dhcp_start": "", "dhcp_end": ""}
        if cidr is not None:
            hosts = list(cidr.hosts())
            out.update(cidr=str(cidr), gateway=str(hosts[0]), dhcp_start=str(hosts[99]), dhcp_end=str(hosts[198]))
        return out

    def suggest_vpn(self, name, text=None):
        """Values for the VPN of an isolated network's router: a /24 no file
        uses (10.(200+N).0.0/24 for a network in 10.N, as workstation-lab's),
        a UDP port its router doesn't forward, the endpoint clients get
        without one (the router's wan_ip), and the next free peer address,
        in the router's VPN when it has one. None if the network isn't an
        isolated one."""
        found = self._isolated(name, text)
        if found is None:
            return None
        doc, net, router = found
        settings = (router or {}).get("settings") or {}
        vpn = settings.get("vpn") if isinstance(settings.get("vpn"), dict) else None
        configs = {**self._configs(), name: doc}
        subnets = self._used_subnets(configs)
        cidr = None
        if vpn:
            try:
                cidr = ipaddress.ip_network(vpn.get("cidr"), strict=False)
            except (TypeError, ValueError):
                cidr = None
        else:
            candidates = []
            try:
                lan = ipaddress.ip_network(net.get("cidr"), strict=False)
                second = lan.network_address.packed[1]
                if lan.network_address.packed[0] == 10 and second < 55:
                    candidates.append(ipaddress.ip_network(f"10.{200 + second}.0.0/24"))
            except (TypeError, ValueError):
                pass
            candidates += [ipaddress.ip_network(f"10.{i}.0.0/24") for i in range(200, 255)]
            cidr = next((c for c in candidates if not any(c.overlaps(o) for o in subnets)), None)
        forwarded = set()
        for h in doc.get("hosts") or []:
            for e in (h.get("expose") or []) if isinstance(h, dict) else []:
                if isinstance(e, dict) and e.get("proto") == "udp":
                    forwarded.add(e.get("wan_port", e.get("port")))
        port = vpn.get("port", 51820) if vpn else next(p for p in range(51820, 65536) if p not in forwarded)
        taken = {str(p.get("ip")) for p in (vpn or {}).get("peers") or [] if isinstance(p, dict)}
        peer_ip = ""
        if cidr is not None:
            hosts = list(cidr.hosts())
            taken.add(str(hosts[0]))  # the router's
            peer_ip = next((str(a) for a in hosts if str(a) not in taken), "")
        return {"cidr": str(cidr) if cidr else "", "port": port,
                "endpoint": str((router or {}).get("wan_ip") or ""), "peer_ip": peer_ip, "exists": vpn is not None}

    def suggest_new(self, kind="isolated", upstream=None):
        """Values for a new network that no file uses yet: a bridge, a /24
        under 10.0.0.0/8, its gateway and DHCP range, the router's VM ID and
        a free WAN address on the upstream network. Only suggestions; the
        checks decide."""
        configs = self._configs()
        nets = {n: doc.get("network") or {} for n, doc in configs.items()}
        bridges = self._used_bridges(configs)
        bridge = next(f"vmbr{i}" for i in range(1, 1000) if f"vmbr{i}" not in bridges)
        homes = sorted(n for n, net in nets.items() if net.get("type") == "home")
        out = {"type": kind, "bridge": bridge, "homes": homes, "router_vm_id": self.next_vm_id()}
        if kind != "isolated":
            return out
        subnets = self._used_subnets(configs)
        # A /24 at the start of a 10.N.0.0/16 no network touches, so networks stay apart.
        cidr = next((ipaddress.ip_network(f"10.{i}.0.0/24") for i in range(1, 255)
                     if not any(ipaddress.ip_network(f"10.{i}.0.0/16").overlaps(o) for o in subnets)), None)
        if cidr:
            hosts = list(cidr.hosts())
            out.update(cidr=str(cidr), gateway=str(hosts[0]), nameserver=str(hosts[0]),
                       dhcp_start=str(hosts[99]), dhcp_end=str(hosts[198]))
            # For "With a DMZ": the next bridge, and the /24 after the LAN's in its /16, which no network touches.
            dmz = ipaddress.ip_network(f"{ipaddress.ip_address(int(cidr.network_address) + 256)}/24")
            out.update(dmz_bridge=next(f"vmbr{i}" for i in range(1, 1000) if f"vmbr{i}" not in bridges | {bridge}),
                       dmz_cidr=str(dmz), dmz_gateway=str(next(dmz.hosts())))
        upstream = upstream or (homes[0] if homes else None)
        out["upstream"] = upstream
        up = nets.get(upstream) or {}
        try:
            up_net = ipaddress.ip_network(up.get("cidr"), strict=False)
        except (TypeError, ValueError):
            return out
        used = {str(v) for doc in configs.values() for h in doc.get("hosts") or [] if isinstance(h, dict)
                for v in (h.get("ip"), h.get("wan_ip")) if v}
        used |= {str(v) for v in (up.get("gateway"), up.get("nameserver"), *(up.get("reserved") or []),
                                  self._build_address(self.vars.loaded)) if v}
        dhcp = up.get("dhcp") or {}
        def in_dhcp(a):
            try:
                return ipaddress.ip_address(dhcp["start"]) <= a <= ipaddress.ip_address(dhcp["end"])
            except (KeyError, TypeError, ValueError):
                return False
        out["wan_ip"] = next((str(a) for a in list(up_net.hosts())[9:] if str(a) not in used and not in_dhcp(a)), "")
        return out

    # Checks

    def _parse(self, texts):
        """texts: name -> YAML text. Returns (files for the checker, parse
        errors by name). A file that doesn't parse is left out of the
        checks, as an empty file would only add confusing errors."""
        files, parse_errors = [], {}
        for name, text in sorted(texts.items()):
            try:
                config = yaml.safe_load(text)
            except yaml.YAMLError as err:
                parse_errors[name] = f"{self.label(name)} is not valid YAML: {err}"
                continue
            files.append({"file": name, "config": config})
        return files, parse_errors

    # Application settings (docs/plans/completed/APP-SETTINGS.md):
    # app-settings/<network>/<host>.yaml beside the network files.

    def app_path(self, network, host):
        """A host's application settings file, or None for names a file
        couldn't have (which also keeps paths inside the folder)."""
        if not (NAME_RE.match(network or "") and NAME_RE.match(host or "")):
            return None
        return self.dir / self.nc.APP_SETTINGS_DIR / network / f"{host}.yaml"

    def app_rel(self, network, host):
        """The file's path in the network repository."""
        return f"{self.nc.APP_SETTINGS_DIR}/{network}/{host}.yaml"

    def app_texts(self, network):
        """{host: text} of a network's application settings files."""
        folder = self.dir / self.nc.APP_SETTINGS_DIR / network
        if not NAME_RE.match(network or "") or not folder.is_dir():
            return {}
        return {p.stem: p.read_text() for p in sorted(folder.glob("*.yaml")) if p.is_file()}

    def app_texts_with(self, network, drafts=None):
        """Every application settings file, as app_settings_parse takes
        them, with drafts ({host: text, or None for deleted}) in place of
        network's own."""
        base = self.dir / self.nc.APP_SETTINGS_DIR
        texts = {}
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    texts[path.relative_to(base).as_posix()] = path.read_text()
        for host, text in (drafts or {}).items():
            rel = f"{network}/{host}.yaml"
            if text is None:
                texts.pop(rel, None)
            else:
                texts[rel] = text
        return texts

    def write_app_text(self, network, host, text):
        """Writes, or with text None deletes, a host's application settings
        file, removing the network's folder when it's left empty."""
        path = self.app_path(network, host)
        if text is None:
            path.unlink(missing_ok=True)
            try:
                path.parent.rmdir()
            except OSError:
                pass
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(text)
        tmp.replace(path)

    def app_settings(self, app_texts=None):
        """Each host's application settings (docs/plans/completed/APP-SETTINGS.md):
        app_texts ({path under app-settings/: text}) when given, such as
        a commit's, else app-settings/ beside the network files."""
        if app_texts is not None:
            return self.nc.app_settings_parse(app_texts)
        return self.nc.app_settings_load(self.dir)

    def _check(self, texts, app_texts=None, site_texts=None):
        """site_texts: the site files' texts ({"proxmox.yaml": ..., "templates.yaml": ...}),
        such as a commit's, to check against instead of the folder's."""
        files, parse_errors = self._parse(texts)
        app = self.app_settings(app_texts)
        settings_module = load_filter(self.root, "nixlab_settings")
        if site_texts is None:
            loaded = self.vars.loaded
        else:
            loaded = settings_module.load_texts(str(self.root.resolve()), site_texts)
        templates = loaded.get("templates")
        scratch = settings_module.scratch_vm_ids(loaded)
        build_address = self._build_address(loaded)
        # A problem in the settings is every file's problem, as for a deploy.
        errors = list(loaded["errors"])
        errors += self.nc.network_config_errors(files, templates, build_address, app, scratch)
        errors += self.nc.network_config_cpu_type_errors((loaded.get("values") or {}).get("cpu_type"))
        # Warnings are only computed for valid files, as the playbooks do.
        warnings = [] if errors or parse_errors else \
            self.nc.network_config_warnings(files, templates, build_address, app, scratch)
        return files, parse_errors, errors, warnings

    # How the checker names where a problem is (see _Checker in
    # network_config.py). A network's name is its file's name once the
    # first form has passed.
    WHERE_RES = (
        re.compile(r"^networks/([^/:]+)\.yaml\b"),
        re.compile(r"^host [^:]*?\(network ([a-z][a-z0-9-]*)\)"),
        re.compile(r"^network ([a-z][a-z0-9-]*)\b"),
        re.compile(r"^app-settings/([a-z][a-z0-9-]*)/"),
    )

    @classmethod
    def _split(cls, messages, names):
        """Sorts messages by the network file they're about. Messages that
        name no known file go under None."""
        by_name = {name: [] for name in names}
        by_name[None] = []
        for message in messages:
            key = None
            for where in cls.WHERE_RES:
                match = where.match(message)
                if match:
                    key = match.group(1) if match.group(1) in by_name else None
                    break
            by_name[key].append(message)
        return by_name

    def _summary(self, config):
        """What a list of networks shows, from the file as written, so it
        works for files with errors too. Never raises."""
        net = config.get("network") if isinstance(config, dict) else None
        net = net if isinstance(net, dict) else {}
        hosts = config.get("hosts") if isinstance(config, dict) else None
        hosts = hosts if isinstance(hosts, list) else []
        out = []
        for host in hosts:
            if not isinstance(host, dict):
                continue
            out.append({key: host.get(key) for key in ("name", "type", "vm_id", "ip", "zone")
                        if isinstance(host.get(key), (str, int)) and not isinstance(host.get(key), bool)})
        # A transit network's attachments and route tables, by name
        # (docs/plans/completed/TRANSIT-GATEWAY.md); [] elsewhere.
        attachments = net.get("attachments") if isinstance(net.get("attachments"), list) else []
        tables = net.get("route_tables") if isinstance(net.get("route_tables"), list) else []
        return {
            "type": net.get("type") if isinstance(net.get("type"), str) else None,
            "cidr": net.get("cidr") if isinstance(net.get("cidr"), str) else None,
            "upstream": net.get("upstream") if isinstance(net.get("upstream"), str) else None,
            "hosts": out,
            "attachments": [a["network"] for a in attachments if isinstance(a, dict) and isinstance(a.get("network"), str)],
            "route_tables": [t["name"] for t in tables if isinstance(t, dict) and isinstance(t.get("name"), str)],
        }

    def overview(self):
        """Every network file with its checks. Files are checked together,
        as the playbooks do, since some rules span files (VM IDs, addresses,
        upstreams)."""
        names = self.names()
        texts = {name: (self.dir / f"{name}.yaml").read_text() for name in names}
        files, parse_errors, errors, warnings = self._check(texts)
        configs = {f["file"]: f["config"] for f in files}
        errors_by = self._split(errors, names)
        warnings_by = self._split(warnings, names)
        networks = []
        summaries = {name: self._summary(configs.get(name)) for name in names}
        # The transit gateway each network is attached to, as the files say.
        gateway_of = {a: name for name, s in summaries.items() if s["type"] == "transit" for a in s["attachments"]}
        for name in names:
            file_errors = ([parse_errors[name]] if name in parse_errors else []) + errors_by[name]
            networks.append({
                "name": name,
                "file": self.label(name),
                "valid": not file_errors,
                "errors": file_errors,
                "warnings": warnings_by[name],
                **summaries[name],
                "transit": gateway_of.get(name),
            })
        return {
            "folder": self.folder,
            "networks": networks,
            "errors": errors_by[None],
            "warnings": warnings_by[None],
            "valid": not errors and not parse_errors,
        }

    def validate(self, name, text, app_drafts=None):
        """Checks unsaved text for networks/<name>.yaml together with the
        other files as they are on disk. Nothing is written."""
        names = set(self.names()) | {name}
        texts = {n: (self.dir / f"{n}.yaml").read_text() for n in names if n != name}
        texts[name] = text
        app_texts = self.app_texts_with(name, app_drafts) if app_drafts else None
        _, parse_errors, errors, warnings = self._check(texts, app_texts)
        errors_by = self._split(errors, names)
        warnings_by = self._split(warnings, names)
        file_errors = ([parse_errors[name]] if name in parse_errors else []) + errors_by[name]
        # Problems this text causes in other files (a clashing VM ID is
        # reported on both) are shown too, so a save can't break them.
        others = sorted(m for n in names if n != name for m in errors_by[n] + (
            [parse_errors[n]] if n in parse_errors else []))
        valid = not file_errors and not others and not errors_by[None]
        moved_warnings, moved = self._template_changes(name, text) if valid else ([], [])
        return {
            "name": name,
            "valid": valid,
            "errors": file_errors,
            "warnings": warnings_by[name] + moved_warnings,
            # The hosts whose template this text changes; each needs a move.
            "template_changes": moved,
            "other_errors": others + errors_by[None],
        }

    def _template_changes(self, name, text):
        """(warnings, [{host, old, new}]) for the hosts whose template the
        unsaved text changes from the file on disk: each needs a move
        (docs/plans/completed/NIXOS-TEMPLATES.md, 3.3)."""
        path = self.dir / f"{name}.yaml"
        if not path.is_file():
            return [], []
        try:
            old, new = yaml.safe_load(path.read_text()), yaml.safe_load(text)
        except yaml.YAMLError:
            return [], []
        templates = self.vars.loaded.get("templates")
        return (self.nc.template_change_warnings({name: old}, {name: new}, templates, templates),
                self.nc.template_changes({name: old}, {name: new}, templates, templates))

    def template_choices(self):
        """{"templates": [{name, release}], "default_template": name}: what
        the editor's template: fields offer, from the branch's site files."""
        loaded = self.vars.loaded.get("templates") or {}
        declared = loaded.get("templates") if isinstance(loaded.get("templates"), dict) else {}
        return {"templates": [{"name": n, "release": str((t or {}).get("release") or "")}
                              for n, t in sorted(declared.items())],
                "default_template": loaded.get("default")}

    def inventory(self, drafts=None):
        """The playbooks' inventory of every network file
        (network_config_inventory). drafts: {name: text} read in place of
        those files. Raises InvalidNetworks if the files have errors, since
        the inventory needs valid files."""
        texts = {n: (self.dir / f"{n}.yaml").read_text() for n in self.names()}
        texts.update(drafts or {})
        files, parse_errors, errors, _ = self._check(texts)
        if parse_errors or errors:
            raise InvalidNetworks(list(parse_errors.values()) + errors)
        return self._inventory_of({f["file"]: f["config"] for f in files})

    # Topology

    def draft_diagram(self, name, vms, text):
        """diagram() of an unsaved draft of the file, drawn even when the
        draft has problems, as far as it can be, so a host that has one can
        still be seen and selected (docs/plans/DRAFT-DIFF-AND-COMMANDS.md,
        D0.2). With problems the answer also has errors (every message),
        problems ({host ID: [messages]} for this network's hosts) and
        left_out (the names of hosts with problems that had to be left out
        for the rest to be drawn). None if there's no such network.

        Raises InvalidNetworks when nothing can be drawn: a file that
        doesn't parse, or problems the model can't be built around."""
        if name not in self.names():
            return None
        texts = {n: (self.dir / f"{n}.yaml").read_text() for n in self.names()}
        texts[name] = text
        files, parse_errors, errors, _ = self._check(texts)
        if parse_errors:
            raise InvalidNetworks(list(parse_errors.values()) + errors)
        configs = {f["file"]: f["config"] for f in files}
        if not errors:
            return self._diagram(name, vms, self._inventory_of(configs))
        problems = {}
        for message in errors:
            host = self._problem_host(message, name)
            if host is not None:
                problems.setdefault(f"{name}.{host}", []).append(message)
        bad = {h.split(".", 1)[1] for h in problems}
        config = configs.get(name)
        without = dict(configs)
        if isinstance(config, dict) and isinstance(config.get("hosts"), list):
            without[name] = {**config, "hosts": [h for h in config["hosts"]
                                                 if not (isinstance(h, dict) and h.get("name") in bad)]}
        # First with every host; then, when a host's problem stops the model
        # being built (a data disk without its storage, say), without those
        # that have problems. Invalid data can fail anywhere in the filters,
        # hence the broad except: the checks have already said what's wrong.
        attempts = [(configs, [])] + ([(without, sorted(bad))] if bad else [])
        for attempt, left_out in attempts:
            try:
                data = self._diagram(name, vms, self._inventory_of(attempt))
            except Exception:  # noqa: BLE001
                continue
            return {**data, "errors": errors, "problems": problems, "left_out": left_out}
        raise InvalidNetworks(errors)

    # "host <name> (network <network>): ...", as the checker says it.
    HOST_RE = re.compile(r"^host (\S+) \(network ([a-z][a-z0-9-]*)\): ")

    @classmethod
    def _problem_host(cls, message, network):
        """The host on network a check's message is about, or None."""
        m = cls.HOST_RE.match(message)
        return m.group(1) if m and m.group(2) == network else None

    def _inventory_of(self, configs):
        return self.nc.network_config_inventory(self.nc.network_config_with_app_settings(configs, self.app_settings()))

    def diagram(self, name, vms=None, text=None):
        """The diagram model of a network (network_diagram_model) and its
        hosts with their state, or None if there's no such network.

        vms: the node's VMs ({"vmid", "name", "status"}), or None when
        Proxmox couldn't be read; then deployed is unknown (None) for
        every host, and the model draws them all as deployed, as the
        playbooks do with network_config_check_proxmox=false. text: an
        unsaved draft of the file, drawn instead of the file on disk.

        relations: the host_relations edges from or to its hosts;
        suggestions: the host_relations_suggested findings for its hosts,
        ignored ones included (docs/plans/completed/HOST-DEPENDENCIES.md).

        Raises InvalidNetworks if the files have errors, since the model
        is built from the playbooks' inventory, which needs valid files."""
        if name not in self.names():
            return None
        return self._diagram(name, vms, self.inventory({name: text} if text is not None else None))

    def _diagram(self, name, vms, inventory):
        known = vms is not None
        deployed = self.nd.network_diagram_deployed(inventory, vms if known else None)
        model = self.nd.network_diagram_model(inventory, name, deployed)
        status = {(v["vmid"], v.get("name")): v.get("status") for v in vms or []}
        runs = {(v["vmid"], v.get("name")): next((t[len("tpl-"):] for t in re.split(r"[;, ]+", str(v.get("tags") or ""))
                                                  if t.startswith("tpl-")), None) for v in vms or []}
        # The networks each VM is tagged for, for a move between the commit
        # and the run (docs/plans/completed/MOVE-HOST.md, 3.4).
        tagged = {(v["vmid"], v.get("name")): [t[len("net-"):] for t in re.split(r"[;, ]+", str(v.get("tags") or ""))
                                               if t.startswith("net-")] for v in vms or []}
        loaded = self.vars.loaded.get("templates") or {}
        declared = loaded.get("templates") if isinstance(loaded.get("templates"), dict) else {}

        def release(template):
            return str((declared.get(template) or {}).get("release") or "") or None

        hosts = []
        for host in inventory["hosts"].values():
            if host["network"]["name"] != name:
                continue
            hosts.append({
                "id": host["id"], "name": host["name"], "type": host["type"], "vm_id": host["vm_id"],
                "ip": host["ip"], "zone": "router" if host["type"] == "router" else host["zone"],
                "core": host.get("core", False),
                "deployed": (host["id"] in deployed) if known else None,
                "status": status.get((host["vm_id"], host["name"])) if known else None,
                # The template its file asks for (its own, its network's or the
                # site's default) and the one its VM's tpl- tag says it runs:
                # None when it isn't adopted, deployed or known.
                "template": (wanted := host.get("template") or loaded.get("default")),
                "release": release(wanted),
                "runs": runs.get((host["vm_id"], host["name"])) if known else None,
                "runs_release": release(runs.get((host["vm_id"], host["name"]))) if known else None,
                # Move pending: its VM is still tagged for the network it
                # comes from; move-host moves it. None when it isn't.
                "move_from": _move_from(tagged.get((host["vm_id"], host["name"])), name) if known else None,
            })
        mine = {h["id"] for h in hosts}
        # Ghosts: VMs still tagged for this network whose entry has moved to
        # another network's file.
        moved_out = []
        for other in inventory["hosts"].values():
            if other["network"]["name"] != name and name in (tagged.get((other["vm_id"], other["name"])) or []):
                moved_out.append({"id": other["id"], "name": other["name"], "vm_id": other["vm_id"],
                                  "to": other["network"]["name"]})
        relations = self.nc.host_relations(inventory)
        return {"name": name, "deployed_known": known, "model": model, "hosts": hosts, "moved_out": moved_out,
                "relations": [e for e in relations if e["from"] in mine or e["to"] in mine],
                "suggestions": [f for f in self.nc.host_relations_suggested(inventory, relations) if f["from"] in mine]}


    def transit_lookup(self, name, src, dst):
        """Where transit network name's gateway sends a connection from
        host src (<network>.<host>) to dst (a host ID or an address), and
        its replies, as transit_path says (plugins/filter/transit.py):
        {src, dst, forward, back, ok, problem}, src and dst each {host,
        network, ip}. None when name isn't a transit network. Raises
        InvalidNetworks if the files have errors, and ValueError when src
        or dst isn't a host or address."""
        if name not in self.names():
            return None
        inventory = self.inventory()
        net = inventory["networks"].get(name)
        if net is None or net["type"] != "transit":
            return None
        configs = self._configs()

        def end(value, host_only):
            h = inventory["hosts"].get(value)
            if h is not None:
                return {"host": h["id"], "network": h["network"]["name"], "ip": h["ip"]}
            if host_only:
                raise ValueError(f"{value} isn't a host. Give it as <network>.<host>.")
            try:
                ip = ipaddress.IPv4Address(value)
            except ValueError:
                raise ValueError(f"{value} isn't a host (<network>.<host>) or an IPv4 address.") from None
            for a in net["attachments"]:
                if any(ip in ipaddress.IPv4Network(c) for c in a["subnets"]):
                    return {"host": None, "network": a["network"], "ip": str(ip)}
            return {"host": None, "network": None, "ip": str(ip)}

        source, target = end(src, True), end(dst, False)
        if source["network"] not in [a["network"] for a in net["attachments"]]:
            raise ValueError(f"{src} is on {source['network']}, which isn't attached to {name}.")
        config = configs[name]
        if target["network"] is None:
            forward = self.transit.transit_lookup(config, configs, source["network"], target["ip"])
            return {"src": source, "dst": target, "forward": forward, "back": None, "ok": False,
                    "problem": f"{target['ip']} isn't in any network attached to {name}."}
        path = self.transit.transit_path(config, configs, source["network"], source["ip"],
                                         target["network"], target["ip"])
        return {"src": source, "dst": target, **path}


class InvalidNetworks(Exception):
    def __init__(self, errors):
        super().__init__("The network files have problems.")
        self.errors = errors
