"""Moving a host to another network: the change to the network files
(docs/plans/completed/MOVE-HOST.md, 3.1 and section 5).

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
               text}, group kept, changed, dropped, offered, login (a
               service's login moving between the store and hand: keys)
               or check (detected relationships, and uses left unopened)
    offers     the rules offered to open uses the move would leave
               unopened: {id, network, where, text}; ticked unless their id
               is in declined
    app_settings  {from, to}: the application settings file to move, under
               app-settings/, if it exists
    layout     {network, host}: the layout entry to drop, if it exists
    ...        and the host, new_id, src, dst, name, ip and zone

The source file's changes are made before the entry is cut out of it, so
their host indexes are the file's as it is (moved_configs does that).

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
             "full_clone", "data_disk", "data_disks", "swap")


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
                "new_id": m.nc.host_id(m.dst, m.name),
                "refused": self.refused, "blockers": self.blockers, "entry": self.entry,
                "files": self.files, "changes": self.changes, "offers": self.offers,
                # Moved and dropped beside the files, if they're there.
                "app_settings": {"from": f"{m.src}/{m.name}.yaml", "to": f"{m.dst}/{m.name}.yaml"},
                "layout": {"network": m.src, "host": m.name}}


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
                   "networks, and moving a whole cluster isn't offered (docs/plans/completed/MOVE-HOST.md, decision 4).")
    if h["type"] == "gitea":
        runners = sorted(r for r, o in m.hosts.items()
                         if o["type"] == "gitea_runner" and m.nc._runner_gitea(o, m.inventory) == m.hid)
        if runners:
            out.append(f"{m.hid} has runners registered with it ({', '.join(runners)}): move or remove them first "
                       "(docs/plans/completed/MOVE-HOST.md, decision 4).")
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


def _others(plan):
    """3.1, other entries that name the host: their reach:, uses:,
    uses_ignore: and service references, rewritten for where it now is."""
    m = plan.m
    for net, config in m.configs.items():
        for i, raw in enumerate(config.get("hosts") or []):
            if not isinstance(raw, dict) or (net == m.src and raw.get("name") == m.name):
                continue
            hid = m.nc.host_id(net, raw.get("name"))
            if hid not in m.hosts:
                continue
            where = f"networks/{net}.yaml: host {raw['name']}"
            _other_reach(plan, net, i, raw, hid, where)
            _other_uses(plan, net, i, raw, where)
            _other_services(plan, net, i, raw, hid, where)


def _names_mover(m, net, ref):
    network, name = _resolve(net, ref)
    return network == m.src and name == m.name


def _other_reach(plan, net, i, raw, hid, where):
    m = plan.m
    entries = raw.get("reach")
    if not isinstance(entries, list) or not any(isinstance(e, dict) and _names_mover(m, net, e.get("host"))
                                                for e in entries):
        return
    new = []
    for entry in entries:
        if not (isinstance(entry, dict) and _names_mover(m, net, entry.get("host"))):
            new.append(entry)
            continue
        label = f"{where}, reach {entry['host']}"
        kept, why = reach_entry(m, m.where_of(hid), m.after, entry)
        if kept is None:
            plan.note("dropped", label, why)
            continue
        new.append(kept)
        plan.note("changed" if kept["host"] != entry["host"] else "kept", label,
                  f"→ {kept['host']}" if kept["host"] != entry["host"] else "still opened the same way.")
    if new != entries:
        plan.file_change(net, {"op": "set", "path": ["hosts", i, "reach"], "value": new} if new else
                         {"op": "delete", "path": ["hosts", i, "reach"]})


def _other_uses(plan, net, i, raw, where):
    m = plan.m
    for key in ("uses", "uses_ignore"):
        entries = raw.get(key)
        if not isinstance(entries, list):
            continue
        new, changed = [], False
        for entry in entries:
            if isinstance(entry, dict) and _names_mover(m, net, entry.get("host")):
                ref = _ref(net, m.dst, m.name)
                plan.note("changed", f"{where}, {key} {entry['host']}", f"→ {ref}")
                entry, changed = dict(entry, host=ref), True
            new.append(entry)
        if changed:
            plan.file_change(net, {"op": "set", "path": ["hosts", i, key], "value": new})


def _other_services(plan, net, i, raw, hid, where):
    m = plan.m
    find = m.nc.SERVICE_USES.get(raw.get("type"))
    for use in find(raw) if find else []:
        if not _names_mover(m, net, use["ref"]):
            continue
        label = f"{where}, settings.{use['setting']}"
        kind, problem = m.path(m.where_of(hid), m.after)
        if kind is None:
            plan.blockers.append(f"{label}: {hid} couldn't reach {m.name} on {m.dst} "
                                 f"({problem or 'no rule can open it'}). Change the setting, or move it too.")
            continue
        ref = _ref(net, m.dst, m.name)
        path = _setting_path(use["setting"])
        if isinstance(_get(raw, path), dict):
            path.append("host")
        plan.file_change(net, {"op": "set", "path": ["hosts", i] + path, "value": ref})
        plan.note("changed", label, f"{use['ref']} → {ref}")


# ---- The files after the move, and what they say ----

def _apply_plain(doc, changes):
    """changes (the editor's set, delete and append) made to plain data."""
    for change in changes:
        path, op = change["path"], change["op"]
        node = doc
        for key in path[:-1]:
            if isinstance(node, dict) and node.get(key) is None:
                node[key] = {}
            node = node[key]
        key = path[-1]
        if op == "set":
            node[key] = copy.deepcopy(change["value"])
        elif op == "delete":
            if isinstance(node, dict):
                node.pop(key, None)
            elif isinstance(node, list) and -len(node) <= key < len(node):
                del node[key]
        elif op == "append":
            if not isinstance(node.get(key) if isinstance(node, dict) else node[key], list):
                node[key] = []
            node[key].append(copy.deepcopy(change["value"]))
    return doc


def moved_configs(configs, plan):
    """The network files as data after plan: the other entries' changes
    made, then the host's entry, changed, taken from the source and
    appended to the target."""
    after = copy.deepcopy(configs)
    for net, changes in plan["files"].items():
        _apply_plain(after[net], changes)
    hosts = after[plan["src"]]["hosts"]
    index = next(i for i, e in enumerate(hosts) if isinstance(e, dict) and e.get("name") == plan["name"])
    entry = _apply_plain(hosts.pop(index), plan["entry"])
    after[plan["dst"]].setdefault("hosts", []).append(entry)
    return after


def _after(plan):
    """(configs, inventory) after the plan, or (configs, None) with a
    blocker when the inventory can't be made from them."""
    m = plan.m
    after = moved_configs(m.configs, plan.result())
    try:
        return after, m.nc.network_config_inventory(copy.deepcopy(after))
    except Exception as err:
        plan.blockers.append(f"The files after the move can't be read ({err}); the checks say why.")
        return after, None


def _where_after(inventory, hid):
    return _Where.of(inventory["hosts"][hid])


def _offers(plan, after, inv):
    """Uses into or out of the host that the move leaves unopened: the
    reach: (or expose:) that opens each is offered, ticked unless declined.
    Unopened uses of its own would stop the move-host run, so leaving one
    out is a blocker; another host's only blocks deploying that host."""
    m = plan.m
    new = m.nc.host_id(m.dst, m.name)
    mover_after = Mover.__new__(Mover)
    mover_after.nc, mover_after.configs = m.nc, after
    for e in m.nc.host_relations(inv):
        if e["source"] != "uses" or not e.get("blocked") or new not in (e["from"], e["to"]):
            continue
        a, b = _where_after(inv, e["from"]), _where_after(inv, e["to"])
        own = e["from"] == new
        label = f"networks/{a.net['name']}.yaml: host {a.name}, uses {_ref(a.net['name'], b.net['name'], b.name)}"
        kind, problem = Mover.path(mover_after, a, b)
        if e["port"] is None or kind not in ("reach", "transit", "expose"):
            text = (f"{label}: nothing can open it ({problem or _why_not(kind, problem, a, b)})" if e["port"]
                    else f"{label}: it names no port, so no rule can be offered; add one")
            (plan.blockers.append(text + "." + (" Remove the use, or don't move it there." if own else ""))
             if own else plan.note("check", label, text + f"; it blocks deploying {e['from']}."))
            continue
        offer_id = f"{e['from']}->{e['to']}:{e['port']}/{e['proto']}"
        rule = {"port": e["port"]} if e["proto"] == "tcp" else {"port": e["port"], "proto": e["proto"]}
        if kind == "expose":
            owner, key = b, "expose"
            if a.net["name"] == b.net.get("upstream"):
                rule["from"] = [e["from"]]
            text = f"forward port {e['port']} on {b.net['name']}'s router to {b.name} (expose:)"
        else:
            owner, key = a, "reach"
            rule = {"host": _ref(a.net["name"], b.net["name"], b.name), **rule}
            text = f"open {a.name}'s use of {rule['host']} with reach: {rule['host']}:{e['port']}"
        offer = {"id": offer_id, "network": owner.net["name"], "where": label, "text": text,
                 "ticked": offer_id not in plan.declined}
        plan.offers.append(offer)
        if not offer["ticked"]:
            if own:
                plan.blockers.append(f"{label} would be left unopened, which stops the move-host run: tick "
                                     f"the offered rule, or remove the use.")
            else:
                plan.note("check", label, f"left unopened: it blocks deploying {e['from']}.")
            continue
        plan.note("offered", label, text)
        if owner.name == m.name and owner.net["name"] == m.dst:
            plan.entry.append({"op": "append", "path": [key], "value": rule})
        else:
            i, _ = m.raw_entry(owner.net["name"], owner.name)
            plan.file_change(owner.net["name"], {"op": "append", "path": ["hosts", i, key], "value": rule})


def _crosses(endpoint):
    return endpoint["login"]["kind"] == "secrets" and not endpoint["same_network"]


def _logins(plan, inv):
    """Service uses into or out of the host whose login moves between the
    store and hand: keys (docs/plans/completed/HOST-SECRETS-SHARING.md, story 3)."""
    m = plan.m
    new = m.nc.host_id(m.dst, m.name)
    before_id = {new: m.hid}
    for cid, c in inv["hosts"].items():
        find = m.nc.SERVICE_USES.get(c["type"])
        for use in find(c) if find else []:
            target = m.nc._service_target(c["network"]["name"], use["ref"], inv["hosts"])
            if target is None or new not in (cid, target):
                continue
            try:
                after = m.nc.service_endpoint(inv, target, use["service"], cid, use.get("user"))
                before = m.nc.service_endpoint(m.inventory, before_id.get(target, target), use["service"],
                                               before_id.get(cid, cid), use.get("user"))
            except (ValueError, KeyError):
                continue
            if _crosses(before) == _crosses(after):
                continue
            login = after["login"]
            label = f"networks/{c['network']['name']}.yaml: host {c['name']}, settings.{use['setting']}"
            if _crosses(after):
                plan.note("login", label, f"{after['service']} on {target} is now on another network: {cid} can't "
                                          f"read its login from the store, so it is put in by hand (hand: keys in "
                                          f"{cid}'s secrets, from {login['path']}: {login['password_key']}).")
            else:
                plan.note("login", label, f"{after['service']} on {target} is now on the same network: {cid} reads "
                                          f"its login from the store, and its hand: keys for it are no longer used.")


def _detected(plan):
    """Relationships validation detects but nothing declares (HOST-DEPENDENCIES.md,
    section 3): listed to check by hand, with their evidence."""
    m = plan.m
    for f in m.nc.host_relations_suggested(m.inventory):
        if f["ignored"] or m.hid not in (f["from"], f["to"]):
            continue
        plan.note("check", f["evidence"][0]["where"], m.nc._finding_message(m.inventory, f))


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
    _others(plan)
    after, inv = _after(plan)
    if inv is not None:
        _offers(plan, after, inv)
        _logins(plan, inv)
    _detected(plan)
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


# ---- The run: playbooks/move-host.yaml (3.2) ----

def _vm_tags(vm):
    config = vm.get("config") or {}
    return [t for t in re.split(r"[;, ]+", config.get("tags") or vm.get("tags") or "") if t]


def move_host_state(vms, vm_id, name, source, network):
    """Step 2: whether the run is a move. vms: proxmox_vm_info's
    proxmox_vms; vm_id and name the host's entry in network's file; source
    the network the VM should be on (-e from). Returns {state, message,
    networks}: state move (the VM is on source), redeploy (already tagged
    for network: the move happened, or was interrupted after its tags were
    written) or stop, with message saying why and what to run."""
    vm = next((v for v in vms or [] if int(v.get("vmid", -1)) == int(vm_id)), None)
    if vm is None:
        return {"state": "stop", "networks": [],
                "message": f"VM {vm_id} doesn't exist; this isn't a move. Deploy it with deploy-host: "
                           f"ansible-playbook playbooks/deploy-host.yaml -e network={network} -e host={name}"}
    if vm.get("name") != name:
        return {"state": "stop", "networks": [],
                "message": f"VM {vm_id} is named '{vm.get('name')}', not '{name}'. A move keeps the VM's name; "
                           f"rename it in Proxmox first (qm set {vm_id} --name {name}), or fix vm_id in "
                           f"networks/{network}.yaml."}
    tagged = [t[len("net-"):] for t in _vm_tags(vm) if t.startswith("net-")]
    if network in tagged:
        return {"state": "redeploy", "networks": tagged,
                "message": f"VM {vm_id} is already tagged for {network}: the move happened (or stopped after its "
                           f"tags were written), so this run carries on as a redeploy."}
    if source in tagged:
        return {"state": "move", "networks": tagged,
                "message": f"VM {vm_id} ({name}) is on {source}; moving it to {network}."}
    if not tagged:
        return {"state": "stop", "networks": [],
                "message": f"VM {vm_id} has no network tag, so where it is can't be checked (it was deployed before "
                           f"tagging). Deploy it once on {source} to tag it, then run the move again."}
    return {"state": "stop", "networks": tagged,
            "message": f"VM {vm_id} is tagged for {', '.join(tagged)}, not {source}: run with "
                       f"-e from={tagged[0]} if that's where it is."}


# Types with a second set of secrets at <host>-users, made from their
# declared entries (docs/plans/completed/HOST-SECRETS-SHARING.md, story 2). A
# RabbitMQ or Kafka node's is its first node's, and a move takes only a
# lone first node, so it is the host's own.
USERS_TYPES = ("postgres", "jupyter", "rabbitmq", "kafka")


def move_secret_names(vm):
    """The sets of secrets a move copies for a host: <host> for a type that
    reads secrets of its own, and <host>-users for one with declared entries."""
    nc = _nc()
    names = [vm["name"]] if vm["type"] in nc.SECRET_TYPES else []
    if vm["type"] in USERS_TYPES:
        names.append(f"{vm['name']}-users")
    return names


def move_secrets(source, target, name, src, dst, src_where="", dst_where=""):
    """Step 3 and 4 for one set of secrets: source and target the values
    each network has under name. Returns {action, message, keys}: action
    copy (the target has none), same, keep (only the target has some:
    the host gets those), none (neither has any: the deploy makes them),
    or differ (both have some, not the same: the run stops). keys are the
    keys that differ, never the values."""
    source, target = dict(source or {}), dict(target or {})
    src_where = src_where or f"{src}'s {name}"
    dst_where = dst_where or f"{dst}'s {name}"
    if not source and not target:
        return {"action": "none", "keys": [],
                "message": f"{name}: neither {src} nor {dst} has any; the deploy makes what the host needs."}
    if not target:
        return {"action": "copy", "keys": sorted(source),
                "message": f"{name}: copied from {src_where} to secrets/{dst}/{name}.env "
                           f"({len(source)} key{'s' if len(source) != 1 else ''}), which the deploy imports. "
                           f"{src_where} is kept."}
    if not source:
        return {"action": "keep", "keys": [],
                "message": f"{name}: {src} has none, {dst_where} has some: the host gets those."}
    if source == target:
        return {"action": "same", "keys": [],
                "message": f"{name}: {dst_where} already holds the same values; nothing to copy."}
    keys = sorted(k for k in set(source) | set(target) if source.get(k) != target.get(k))
    return {"action": "differ", "keys": keys,
            "message": f"Nothing was changed. {dst_where} holds other values for {name} than {src_where} "
                       f"(keys {', '.join(keys)}), so the moved host would get another host's credentials "
                       f"(docs/MOVING-HOSTS.md, \"Secrets are found by name\"). If {dst}'s are left over from "
                       f"an earlier host, remove them, then run again; to keep {dst}'s, copy them to {src} "
                       f"first."}


def move_followups(inventory, host, source):
    """Step 7: what to redeploy after host (its ID where it now is) moved
    from source, and why, from its edges in host_relations: [{host, why}]
    in the order to deploy them, without the host itself. Routers first:
    the new network's (its DNS record, DMZ rules and port forwards), then
    the old one's (to drop them); proxies whose routes changed; then the
    hosts that read its secrets, use its services or declare uses: of it
    (their settings may hold its old address). Each is {host, why,
    command}, the deploy-host run that redeploys it. transit_reminders and
    upstream-reminder.yml say what is on other networks' routers."""
    nc = _nc()
    hosts, nets = inventory["hosts"], inventory["networks"]
    h = hosts[host]
    dst = h["network"]
    out, seen = [], {host}

    def add(hid, why):
        if hid and hid in hosts and hid not in seen:
            seen.add(hid)
            network, _, name = hid.partition(".")
            out.append({"host": hid, "why": why,
                        "command": f"ansible-playbook playbooks/deploy-host.yaml -e network={network} -e host={name}"})

    if dst["type"] == "isolated":
        add(dst.get("router_id"), f"{dst['name']}'s router: {h['name']}'s DNS record, and its DMZ rules and port "
                                  f"forwards if it has any")
    old = nets.get(source) or {}
    if old.get("type") == "isolated":
        add(old.get("router_id"), f"{source}'s router: to drop {h['name']}'s DNS record and rules there")
    if h.get("proxy") or any(r["host"] == h["name"] for r in dst.get("proxy_routes") or []):
        add(dst.get("proxy_id"), f"{dst['name']}'s proxy: {h['name']}'s routes are now there")
    if old.get("proxy_id"):
        old_proxy = hosts.get(old["proxy_id"])
        if old_proxy is not None:
            add(old["proxy_id"], f"{source}'s proxy: to drop {h['name']}'s routes, if it had any")
    relations = nc.host_relations(inventory)
    for e in relations:
        if e["to"] == host and e["source"] in ("service", "uses", "runner", "cluster"):
            add(e["from"], f"{e['why']} ({e['where']}): its settings may hold {h['name']}'s old address")
    for reader in nc.host_secrets_readers(inventory, host, relations):
        add(reader, f"reads {h['name']}'s secrets in its deploy")
    return out


def move_host_lock_error(source, network, also, lock="network"):
    """Why the run's locks don't cover both networks, or "". also: the
    run's nixlab_lock_also. The run must hold the source network's lock
    too, so nothing deploys it while its host moves out."""
    if str(lock).lower() in ("false", "no", "off", "0", ""):
        return ""
    names = [n.strip() for n in str(also or "").split(",") if n.strip()]
    if source not in names:
        return (f"Run with -e nixlab_lock_also={source}, so the run holds {source}'s lock as well as "
                f"{network}'s: nothing else may deploy {source} while its host moves out.")
    return ""


class FilterModule:
    def filters(self):
        # Ansible's filter names are global: these are host_move_*, since
        # the template move's filters have move_plan.
        return {"host_move_plan": move_plan, "host_move_suggest_ip": move_suggest_ip,
                "host_move_state": move_host_state, "host_move_lock_error": move_host_lock_error,
                "host_move_secret_names": move_secret_names, "host_move_secrets": move_secrets,
                "host_move_followups": move_followups}
