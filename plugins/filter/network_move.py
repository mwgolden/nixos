"""Moving a host to another network: the change to the network files
(docs/plans/MOVE-HOST.md, 3.1 and section 5).

move_plan works on the network files as data ({network name: parsed
YAML}), files that validation has passed. It changes nothing. It returns
what the move would do, as changes in the web UI editor's form
(ui/server/editor.py: {"op": "set" | "delete" | "append", "path", "value"}):

    refused    why the move can't be made at all (section 5), [] when it can
    blockers   what has to change before it can be saved
    entry      changes to the host's own entry, with paths from the entry
               itself (["ip"], ["reach"]); the entry is cut out of the
               source file and appended to the target's
    files      {network: [changes]} to the other entries that name the host,
               paths from the top of the file ("hosts", index, ...)
    changes    every change, for the dialog and the review: {group, where,
               text}, group kept, changed, dropped, offered or check
    offers     the rules offered to open uses the move would leave
               unopened: {id, network, where, text}; ticked unless their id
               is in declined
    ...        and the host, src, dst, name, ip and zone

move_texts (ui/server/move.py) applies it to the files' texts, keeping
their comments, and checks the result as a whole.
"""

import copy
import importlib.util
import ipaddress
import pathlib
import re

_MODULES = {}


def _module(name):
    """A filter file beside this one: Ansible loads each on its own, so
    they aren't importable by name."""
    if name not in _MODULES:
        path = pathlib.Path(__file__).resolve().parent / f"{name}.py"
        spec = importlib.util.spec_from_file_location(f"nixlab_move_{name}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _MODULES[name] = module
    return _MODULES[name]


def _nc():
    return _module("network_config")


# Types a move refuses, and why (section 5).
REFUSED_TYPES = {
    "router": "it is its network's way out; moving it means rebuilding the network",
    "openbao": "the network's secrets, PKI and SSH CAs are keyed to it, and other networks pin its identity",
    "proxy": "moving it reroutes every route of both networks (decision 7)",
    "transit_gateway": "it is the only host of its transit network",
}

# Keys of a host entry the move keeps as they are.
KEPT_KEYS = ("name", "type", "vm_id", "template", "skip_release_check", "cores", "memory_mb", "cpu",
             "full_clone", "data_disk")


class MoveError(Exception):
    pass


# ---- References to hosts ----

def _ref(owner_net, target_net, name):
    """How a host on owner_net names a host: a bare name on its own
    network, else <network>.<host>."""
    return name if owner_net == target_net else f"{target_net}.{name}"


def _resolve(net, ref):
    """(network, name) a reference written on net names."""
    ref = str(ref)
    if "." in ref:
        network, _, name = ref.partition(".")
        return network, name
    return net, ref


def _setting_path(setting):
    """A service use's setting ("kernels[0].spark.connect") as a path from
    the host entry: ["settings", "kernels", 0, "spark", "connect"]."""
    path = ["settings"]
    for part in setting.split("."):
        m = re.fullmatch(r"([^\[\]]+)((?:\[\d+\])*)", part)
        if not m:
            raise MoveError(f"Can't follow the setting {setting}.")
        path.append(m.group(1))
        path += [int(i) for i in re.findall(r"\[(\d+)\]", m.group(2))]
    return path


def _get(node, path):
    for key in path:
        if isinstance(node, dict) and not isinstance(key, int):
            node = node.get(key)
        elif isinstance(node, list) and isinstance(key, int) and key < len(node):
            node = node[key]
        else:
            return None
    return node


# ---- What opens a connection ----

class _Where:
    """A host as the move sees it: its network (the inventory's), zone,
    address, type and name, before or after the move."""

    def __init__(self, net, zone, ip, kind, name):
        self.net, self.zone, self.ip, self.kind, self.name = net, zone, ip, kind, name

    @classmethod
    def of(cls, h):
        return cls(h["network"], h.get("zone") or "lan", h["ip"], h["type"], h["name"])


class Mover:
    """The data a plan is made from: the files, their inventory, the host
    and where it goes."""

    def __init__(self, configs, host, dst, ip, zone):
        self.nc = _nc()
        self.configs = configs
        try:
            self.inventory = self.nc.network_config_inventory(copy.deepcopy(configs))
        except Exception as err:  # the files must be valid; validation says why
            raise MoveError(f"The network files have problems; fix them first ({err}).") from err
        self.hosts = self.inventory["hosts"]
        self.nets = self.inventory["networks"]
        if host not in self.hosts:
            raise MoveError(f"There is no host {host}.")
        self.hid = host
        self.h = self.hosts[host]
        self.src = self.h["network"]["name"]
        self.name = self.h["name"]
        self.dst = dst
        self.ip = ip
        self.zone = zone or "lan"
        self.dst_net = self.nets.get(dst)
        self.after = _Where(self.dst_net, self.zone, ip, self.h["type"], self.name) if self.dst_net else None

    def raw_entry(self, network, name):
        """(index, entry) of a host in a network file."""
        for i, e in enumerate(self.configs[network].get("hosts") or []):
            if isinstance(e, dict) and e.get("name") == name:
                return i, e
        raise MoveError(f"{network} has no host {name}.")

    def where_of(self, hid):
        """A host after the move: the mover where it goes, others where they are."""
        return self.after if hid == self.hid else _Where.of(self.hosts[hid])

    def path(self, a, b):
        """What opens a connection from a to b (_Where), as _use_path says,
        with the transit gateway's tables checked: (kind, problem). kind is
        open, reach, expose, transit or None."""
        kind = self.nc._use_path(a.net, a.zone, b.net, b.zone, b.kind == "router")
        if kind == "transit":
            gateway_id = (a.net.get("transit") or {}).get("gateway_id") or ""
            gateway_net = gateway_id.partition(".")[0]
            config = self.configs.get(gateway_net)
            if config is not None:
                found = _module("transit").transit_path(config, self.configs, a.net["name"], a.ip,
                                                        b.net["name"], b.ip)
                if not found["ok"]:
                    return None, found["problem"]
        return kind, ""


def _why_not(kind, problem, a, b):
    """Why a reach: entry from a to b isn't needed or can't be kept."""
    if problem:
        return problem
    if kind == "open":
        return f"nothing stands between {a.net['name']} and {b.net['name']}.{b.name} that a reach: entry opens"
    if kind == "expose":
        return (f"{b.net['name']}'s router lets it in only through a port forward (expose:), "
                "not a reach: entry")
    return f"no rule can open {a.net['name']} to {b.net['name']}"


def reach_entry(mover, a, b, entry):
    """A reach: entry from a to b after the move: (new entry or None,
    reason). Kept as written when nothing changes."""
    kind, problem = mover.path(a, b)
    if kind == "reach":
        host = b.name if a.net["name"] == b.net["name"] else f"{b.net['name']}.{b.name}"
    elif kind == "transit":
        host = f"{b.net['name']}.{b.name}"
    else:
        return None, _why_not(kind, problem, a, b)
    new = dict(entry)
    new["host"] = host
    return new, ""


# ---- The plan ----

class Plan:
    def __init__(self, mover):
        self.m = mover
        self.refused, self.blockers = [], []
        self.entry, self.files, self.changes, self.offers = [], {}, [], []

    def note(self, group, where, text):
        self.changes.append({"group": group, "where": where, "text": text})

    def file_change(self, network, change):
        self.files.setdefault(network, []).append(change)

    def result(self):
        m = self.m
        return {"host": m.hid, "src": m.src, "dst": m.dst, "name": m.name, "ip": m.ip, "zone": m.zone,
                "refused": self.refused, "blockers": self.blockers, "entry": self.entry,
                "files": self.files, "changes": self.changes, "offers": self.offers}


def _refusals(m):
    """Section 5: why the move can't be made at all."""
    out = []
    h = m.h
    if m.dst == m.src:
        out.append(f"{m.hid} is already on {m.dst}.")
    if m.dst_net is None:
        out.append(f"There is no network {m.dst}.")
    elif m.dst_net["type"] == "transit":
        out.append(f"{m.dst} is a transit network: it holds only its transit gateway.")
    if h["type"] in REFUSED_TYPES:
        out.append(f"{m.hid} is a {h['type']}: {REFUSED_TYPES[h['type']]}.")
    if h.get("core"):
        out.append(f"{m.hid} is part of the home core (core: true), which is set up and migrated deliberately "
                   "(docs/plans/HOME-CORE.md, 6.4).")
    cluster = m.nc.host_cluster(m.inventory, m.hid)
    if cluster and len(cluster["nodes"]) > 1:
        others = ", ".join(n for n in cluster["nodes"] if n != m.hid)
        out.append(f"{m.hid} is a node of the cluster of {cluster['first']} (with {others}): a cluster never spans "
                   "networks, and moving a whole cluster isn't offered (docs/plans/MOVE-HOST.md, decision 4).")
    if h["type"] == "gitea":
        runners = sorted(r for r, o in m.hosts.items()
                         if o["type"] == "gitea_runner" and m.nc._runner_gitea(o, m.inventory) == m.hid)
        if runners:
            out.append(f"{m.hid} has runners registered with it ({', '.join(runners)}): move or remove them first "
                       "(docs/plans/MOVE-HOST.md, decision 4).")
    if m.zone not in ("lan", "dmz"):
        out.append(f"zone must be lan or dmz, not {m.zone}.")
    elif m.zone == "dmz" and m.dst_net is not None and not m.dst_net.get("dmz"):
        out.append(f"{m.dst} has no DMZ.")
    if not m.ip:
        out.append("The host needs an address on the target network.")
    return out


def _own_entry(plan):
    """3.1, the host's own entry: changes with paths from the entry."""
    m = plan.m
    _, raw = m.raw_entry(m.src, m.name)
    where = f"networks/{m.dst}.yaml: host {m.name}"
    src_home, dst_home = m.h["network"]["type"] == "home", m.dst_net["type"] == "home"

    kept = [k for k in KEPT_KEYS if k in raw]
    plan.note("kept", where, f"{', '.join(kept)}: as they are; vm_id {raw.get('vm_id')} is what makes this a move.")

    if raw.get("ip") != m.ip:
        plan.entry.append({"op": "set", "path": ["ip"], "value": m.ip})
        plan.note("changed", f"{where}, ip", f"{raw.get('ip')} → {m.ip}")
    old_zone = raw.get("zone") or "lan"
    if m.zone == "dmz":
        if raw.get("zone") != "dmz":
            plan.entry.append({"op": "set", "path": ["zone"], "value": "dmz"})
        plan.note("changed" if old_zone != "dmz" else "kept", f"{where}, zone", "dmz")
    elif "zone" in raw:
        plan.entry.append({"op": "delete", "path": ["zone"]})
        if old_zone != "lan":
            plan.note("changed", f"{where}, zone", f"{old_zone} → lan")

    _own_reach(plan, raw, where)

    if raw.get("expose"):
        if m.dst_net["type"] == "isolated":
            plan.note("kept", f"{where}, expose", f"{m.dst} is isolated: its router forwards the same ports.")
        else:
            plan.entry.append({"op": "delete", "path": ["expose"]})
            plan.note("dropped", f"{where}, expose", f"{m.dst} is a home network, with no router of its own to "
                                                    "forward ports.")
    if raw.get("proxy"):
        if m.dst_net.get("proxy_id"):
            names = ", ".join(f"{r.get('name')}.{m.dst_net['domain']}" for r in raw["proxy"] if isinstance(r, dict))
            plan.note("changed", f"{where}, proxy", f"served by {m.dst_net['proxy_id']} as {names}.")
        else:
            plan.entry.append({"op": "delete", "path": ["proxy"]})
            plan.note("dropped", f"{where}, proxy", f"{m.dst} has no proxy host.")
    for key in ("aliases", "core"):
        if key in raw:
            if src_home and dst_home:
                plan.note("kept", f"{where}, {key}", "both networks are home networks.")
            else:
                plan.entry.append({"op": "delete", "path": [key]})
                plan.note("dropped", f"{where}, {key}", "only home networks have it.")

    if m.h["type"] == "gitea_runner":
        _runner_gitea(plan, raw, where)
    _own_uses(plan, raw, where)
    _own_services(plan, raw, where)


def _own_reach(plan, raw, where):
    m = plan.m
    entries = raw.get("reach")
    if not isinstance(entries, list) or not entries:
        return
    new = []
    for entry in entries:
        net, name = _resolve(m.src, entry.get("host"))
        target = m.nc.host_id(net, name)
        label = f"{where}, reach {entry.get('host')}"
        if target not in m.hosts:
            plan.note("dropped", label, f"{entry.get('host')} isn't a host.")
            continue
        kept, why = reach_entry(m, m.after, m.where_of(target), entry)
        if kept is None:
            plan.note("dropped", label, why)
            continue
        new.append(kept)
        if kept["host"] != entry.get("host"):
            plan.note("changed", label, f"→ {kept['host']}")
        else:
            plan.note("kept", label, "still opened the same way.")
    if new != entries:
        plan.entry.append({"op": "set", "path": ["reach"], "value": new} if new else
                          {"op": "delete", "path": ["reach"]})


def _runner_gitea(plan, raw, where):
    """A runner's settings.gitea: cleared if its gitea isn't on the target,
    or set to the one asked for."""
    m = plan.m
    giteas = sorted(o["name"] for o in m.hosts.values() if o["network"]["name"] == m.dst and o["type"] == "gitea")
    settings = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    named = settings.get("gitea") or ""
    label = f"{where}, settings.gitea"
    wanted = plan.gitea
    if wanted:
        if wanted not in giteas:
            plan.blockers.append(f"{m.dst} has no gitea {wanted}; its giteas: {', '.join(giteas) or 'none'}.")
        elif wanted != named:
            plan.entry.append({"op": "set", "path": ["settings", "gitea"], "value": wanted})
            plan.note("changed", label, f"registers with {m.dst}.{wanted}.")
        return
    if named and named in giteas:
        plan.note("kept", label, f"{m.dst} has a gitea {named} too.")
        return
    if named:
        plan.entry.append({"op": "delete", "path": ["settings", "gitea"]})
        plan.note("dropped", label, f"{m.dst} has no gitea {named}.")
    if not giteas:
        plan.blockers.append(f"{m.dst} has no gitea for the runner to register with.")
    elif len(giteas) > 1:
        plan.blockers.append(f"{m.dst} has more than one gitea ({', '.join(giteas)}): say which one the runner "
                             "registers with.")
    else:
        plan.note("changed", label, f"registers with {m.dst}.{giteas[0]}, its only gitea.")


def _rewrite_ref(m, owner_net_after, ref, ref_net):
    """A reference written on ref_net, naming some host, as written by a
    host that will be on owner_net_after. None when it names no host."""
    net, name = _resolve(ref_net, ref)
    target = m.nc.host_id(net, name)
    if target not in m.hosts:
        return None, None
    target_net = m.dst if target == m.hid else net
    return target, _ref(owner_net_after, target_net, name)


def _own_uses(plan, raw, where):
    """Its own uses: and uses_ignore: entries, rewritten for where it now is."""
    m = plan.m
    for key in ("uses", "uses_ignore"):
        entries = raw.get(key)
        if not isinstance(entries, list):
            continue
        new = []
        for entry in entries:
            if not isinstance(entry, dict) or "host" not in entry:
                new.append(entry)
                continue
            target, ref = _rewrite_ref(m, m.dst, entry["host"], m.src)
            if target is None:
                new.append(entry)
                continue
            changed = dict(entry, host=ref)
            new.append(changed)
            if ref != entry["host"]:
                plan.note("changed", f"{where}, {key} {entry['host']}", f"→ {ref}")
        if new != entries:
            plan.entry.append({"op": "set", "path": [key], "value": new})


def _own_services(plan, raw, where):
    """Service references in its settings (SERVICE_USES), rewritten like
    uses:; one the target can't reach at all is a blocker."""
    m = plan.m
    find = m.nc.SERVICE_USES.get(m.h["type"])
    if not find:
        return
    for use in find(raw):
        target, ref = _rewrite_ref(m, m.dst, use["ref"], m.src)
        if target is None:
            continue
        label = f"{where}, settings.{use['setting']}"
        kind, problem = m.path(m.after, m.where_of(target))
        if kind is None:
            plan.blockers.append(f"{label}: {m.dst} can't reach {target} ({use['service'] or 'its service'}): "
                                 f"{problem or 'no rule can open it'}. Change the setting first.")
            continue
        if ref == use["ref"]:
            continue
        path = _setting_path(use["setting"])
        if isinstance(_get(raw, path), dict):
            path.append("host")
        plan.entry.append({"op": "set", "path": path, "value": ref})
        plan.note("changed", label, f"{use['ref']} → {ref}")


def move_plan(configs, host, dst, ip=None, zone="lan", gitea=None, declined=()):
    """What moving host (a host ID) to network dst, at ip in zone, changes in
    the network files: see the module's docstring. configs: {network: the
    file as data}. gitea: for a runner, the gitea on dst it registers with.
    declined: ids of offered rules to leave out. Raises MoveError when the
    files or the host can't be read."""
    m = Mover(configs, host, dst, ip, zone)
    plan = Plan(m)
    plan.gitea = gitea
    plan.declined = set(declined or ())
    plan.refused = _refusals(m)
    if plan.refused:
        return plan.result()
    _own_entry(plan)
    return plan.result()


def move_suggest_ip(configs, network, zone="lan"):
    """A free address on network's LAN (or DMZ) for a moved host: the
    first one from .10 that no host of any network has, outside DHCP and
    the reserved addresses. None when there is none."""
    net = configs.get(network, {}).get("network") or {}
    cidr = (net.get("dmz") or {}).get("cidr") if zone == "dmz" else net.get("cidr")
    if not cidr:
        return None
    subnet = ipaddress.ip_network(str(cidr), strict=False)
    used = {str(h.get("ip")) for c in configs.values() for h in (c.get("hosts") or []) if isinstance(h, dict)}
    used |= {str(h.get("wan_ip")) for c in configs.values() for h in (c.get("hosts") or []) if isinstance(h, dict)}
    for key in ("gateway", "nameserver"):
        used.add(str(net.get(key)))
    if zone == "dmz":
        used.add(str((net.get("dmz") or {}).get("gateway")))
    dhcp = net.get("dhcp") if zone == "lan" else (net.get("dmz") or {}).get("dhcp")
    lo = hi = None
    if isinstance(dhcp, dict) and dhcp.get("start") and dhcp.get("end"):
        lo, hi = ipaddress.ip_address(str(dhcp["start"])), ipaddress.ip_address(str(dhcp["end"]))
    reserved = set()
    for r in net.get("reserved") or []:
        try:
            reserved |= {str(a) for a in ipaddress.ip_network(str(r), strict=False)}
        except ValueError:
            reserved.add(str(r))
    for address in subnet.hosts():
        if int(address) - int(subnet.network_address) < 10:
            continue
        if str(address) in used or str(address) in reserved or (lo and lo <= address <= hi):
            continue
        return str(address)
    return None


class FilterModule:
    def filters(self):
        return {"move_plan": move_plan, "move_suggest_ip": move_suggest_ip}
