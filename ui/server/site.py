"""The Site settings page (docs/plans/completed/NIXOS-TEMPLATES.md, 3.8): the network
repository branch's site/proxmox.yaml as a form from its schema
(proxmox/schema/site-proxmox.json), each value marked "site" (set in the
file) or "default" (proxmox/defaults.yaml), and site/templates.yaml's
default template.

Changes are previewed (the files' new texts and diffs, every network file
checked with them, and what they change) and then saved and committed in
one commit, as the editor saves a network file. A changed API host or node
is warned about: the UI reads Proxmox with the selected release's settings,
so its own view of Proxmox moves once a release with the change is
selected. A new default template moves every host that takes the default
(neither it nor its network names a template). Pin current hosts sets
template: to the old default on each of those hosts that is deployed, and
on no network, so they stay where they are while undeployed hosts, and
hosts added later, clone the new default (docs/plans/completed/TEMPLATES-PAGE.md, 4.1).
Which hosts are deployed comes from Proxmox: without it, pinning is refused."""

import json
import pathlib

from . import editor
from .networks import load_filter

FILES = ("proxmox.yaml", "templates.yaml")


class SiteError(Exception):
    def __init__(self, message, status=400, errors=()):
        super().__init__(message)
        self.status = status
        self.errors = list(errors)


def _get(data, dotted):
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


class SiteSettings:
    def __init__(self, root, networks, proxmox=None):
        self.root = pathlib.Path(root)
        self.networks = networks  # the branch's files, as the editor has them
        self.nc = networks.nc
        self.proxmox = proxmox  # ui.server.proxmox.Proxmox: which hosts are deployed

    @property
    def site(self):
        return self.networks.dir / "site"

    def schema(self):
        return json.loads((self.root / "proxmox" / "schema" / "site-proxmox.json").read_text())

    def defaults(self):
        import yaml
        return yaml.safe_load((self.root / "proxmox" / "defaults.yaml").read_text()) or {}

    def fields(self):
        """[{key, type, description, enum, minimum, maximum}]: the schema's
        settings, nested ones dotted (template_build.address)."""
        out = []

        def walk(props, prefix=""):
            for key, prop in props.items():
                if prop.get("type") == "object" and prop.get("properties"):
                    walk(prop["properties"], f"{prefix}{key}.")
                    continue
                out.append({"key": prefix + key, "type": prop.get("type"), "description": prop.get("description", ""),
                            **{k: prop[k] for k in ("enum", "minimum", "maximum") if k in prop}})

        walk(self.schema().get("properties") or {})
        return out

    def texts(self):
        return {f: (self.site / f).read_text() if (self.site / f).exists() else "" for f in FILES}

    def state(self):
        """The page: every setting with its value and where it comes from,
        the default template and the declared ones, and the files' state."""
        loaded = self.networks.vars.loaded
        values, sources = loaded.get("values") or {}, loaded.get("sources") or {}
        texts = self.texts()
        site_data = editor.data(texts["proxmox.yaml"]) or {}
        defaults = self.defaults()
        templates = loaded.get("templates") or {}
        return {
            "fields": [{**f, "value": _get(values, f["key"]), "site": _get(site_data, f["key"]),
                        "default": _get(defaults, f["key"]),
                        "from": sources.get(f["key"]) or ("site" if _get(site_data, f["key"]) is not None else "unset")}
                       for f in self.fields()],
            "default_template": templates.get("default"),
            "templates": [{"name": n, "release": str((t or {}).get("release") or "")}
                          for n, t in sorted((templates.get("templates") or {}).items())],
            "errors": loaded.get("errors") or [],
            "hashes": {f: editor.text_hash(t) for f, t in texts.items()},
            "folder": self.networks.folder,
        }

    # Changes

    def changed(self, request, refresh=False):
        """What a request changes: {texts: {file: new text}, networks: {name:
        new text}} for every file it changes, after checking its keys, with
        the hosts that take the default (default_hosts) and those it pins.
        request: {values: {key: value or None (back to the default)},
        default_template, pin_hosts}. refresh reads Proxmox again."""
        known = {f["key"]: f for f in self.fields()}
        texts = self.texts()
        problems, changes = [], []
        site_data = editor.data(texts["proxmox.yaml"]) or {}
        for key, value in (request.get("values") or {}).items():
            if key not in known:
                problems.append(f"'{key}' isn't a site setting.")
                continue
            path = key.split(".")
            if value in (None, ""):
                if _get(site_data, key) is not None:
                    changes.append({"op": "delete", "path": path})
            elif value != _get(site_data, key):
                changes.append({"op": "set", "path": path, "value": value})
        if problems:
            raise SiteError("The settings weren't changed.", errors=problems)
        new = {}
        if changes:
            try:
                new["proxmox.yaml"] = editor.apply(texts["proxmox.yaml"] or "{}\n", changes)
            except editor.EditError as err:
                raise SiteError(f"site/proxmox.yaml can't be changed: {err}", 409)
            # Emptied mappings, such as template_build with nothing left, go too.
            new["proxmox.yaml"] = editor.prune_empty(new["proxmox.yaml"])
        templates_data = editor.data(texts["templates.yaml"]) or {}
        old_default = templates_data.get("default")
        wanted = request.get("default_template")
        networks, pinned, takers = {}, [], None
        if wanted and wanted != old_default:
            if wanted not in (templates_data.get("templates") or {}):
                raise SiteError(f"There is no template '{wanted}' in site/templates.yaml.")
            new["templates.yaml"] = editor.apply(texts["templates.yaml"], [{"op": "set", "path": ["default"],
                                                                            "value": wanted}])
            takers = self.default_takers(refresh)
            if request.get("pin_hosts") and old_default:
                if takers["deployed"] is None:
                    raise SiteError(f"Not changed: Proxmox can't be read ({takers['error']}), so which hosts that "
                                    "take the default are deployed isn't known, and pinning could leave a deployed "
                                    "host without its pin. Try again once Proxmox can be read.", 409)
                networks, pinned = self.pin_hosts(old_default, takers["deployed"])
        return {"texts": new, "networks": networks, "pinned": pinned, "default_hosts": takers,
                "old_default": old_default, "new_default": wanted if wanted and wanted != old_default else old_default}

    def default_takers(self, refresh=False):
        """The hosts that take the default (neither they nor their network
        names a template), as network.host IDs: {all, deployed, undeployed,
        error}. deployed and undeployed are None, and error says why, when
        Proxmox can't be read. A host is deployed when a VM has its vm_id
        and its name, as a move checks."""
        takers = self._takers()
        ids = [self.nc.host_id(n, h["name"]) for n, _, h in takers]
        vms = self._vms(refresh)
        if isinstance(vms, str):
            return {"all": ids, "deployed": None, "undeployed": None, "error": vms}
        deployed = {self.nc.host_id(n, h["name"]) for n, _, h in takers if (h.get("vm_id"), h["name"]) in vms}
        return {"all": ids, "deployed": [i for i in ids if i in deployed],
                "undeployed": [i for i in ids if i not in deployed], "error": None}

    def _takers(self):
        """[(network, index in hosts, host)] for each host that takes the default."""
        out = []
        for name in self.networks.names():
            data = editor.data(self.networks.read_text(name) or "") or {}
            net = data.get("network") if isinstance(data.get("network"), dict) else {}
            if net.get("template"):
                continue
            for i, host in enumerate(data.get("hosts") or []):
                if isinstance(host, dict) and isinstance(host.get("name"), str) and not host.get("template"):
                    out.append((name, i, host))
        return out

    def _vms(self, refresh=False):
        """{(vmid, name)} of Proxmox's VMs, or why they can't be read."""
        if self.proxmox is None:
            return "Proxmox isn't configured for this page."
        state = self.proxmox.vms(refresh)
        if not state["available"]:
            return state.get("error") or "Proxmox can't be read."
        return {(v["vmid"], v["name"]) for v in state["vms"]}

    def pin_hosts(self, template, deployed):
        """({network: new text}, [network.host]): template: <template> set on
        each host in deployed (network.host IDs of hosts that take the
        default). Network blocks, and every template: line already there,
        are left alone."""
        by_network = {}
        for network, index, host in self._takers():
            if self.nc.host_id(network, host["name"]) in deployed:
                by_network.setdefault(network, []).append((index, host["name"]))
        out, pinned = {}, []
        for network, hosts in sorted(by_network.items()):
            out[network] = editor.apply(self.networks.read_text(network) or "",
                                        [{"op": "set", "path": ["hosts", i, "template"], "value": template}
                                         for i, _ in hosts])
            pinned += [self.nc.host_id(network, name) for _, name in hosts]
        return out, sorted(pinned)

    def preview(self, request, refresh=False):
        """The request's changes, diffs, checks and warnings. Writes nothing."""
        got = self.changed(request, refresh)
        texts = self.texts()
        site_texts = {**texts, **got["texts"]}
        net_texts = {n: self.networks.read_text(n) for n in self.networks.names()}
        net_texts.update(got["networks"])
        _, parse_errors, errors, _ = self.networks._check(net_texts, None, site_texts)
        warnings = []
        old_data = editor.data(texts["proxmox.yaml"]) or {}
        new_data = editor.data(site_texts["proxmox.yaml"]) or {}
        for key, what in (("api_host", "Proxmox API host"), ("node", "Proxmox node")):
            if old_data.get(key) != new_data.get(key):
                warnings.append(f"The {what} changes from {old_data.get(key) or 'the default'} to "
                                f"{new_data.get(key) or 'the default'}. Deploys use it once a release with this change "
                                "is selected, and so does this UI's own view of Proxmox: its VMs, templates and "
                                "snapshots then come from there.")
        settings_module = load_filter(self.root, "nixlab_settings")
        old_t = settings_module.load_texts(str(self.root.resolve()), texts).get("templates")
        new_t = settings_module.load_texts(str(self.root.resolve()), site_texts).get("templates")
        old_files = {n: editor.data(t) for n, t in {n: self.networks.read_text(n) for n in self.networks.names()}.items()}
        new_files = {n: editor.data(t) for n, t in net_texts.items()}
        moves = self.nc.template_changes(old_files, new_files, old_t, new_t)
        diffs = {f"site/{f}": editor.diff(texts[f], t, f, label=f"site/{f}") for f, t in got["texts"].items()}
        diffs.update({f"{n}.yaml": editor.diff(self.networks.read_text(n), t, n) for n, t in got["networks"].items()})
        return {"diffs": diffs, "errors": list(parse_errors.values()) + errors, "warnings": warnings,
                "template_changes": moves, "pinned": got["pinned"],
                "default_hosts": got["default_hosts"],
                "old_default": got["old_default"], "new_default": got["new_default"],
                "changed": bool(diffs)}

    # Moves: the template: line on chosen hosts (docs/plans/completed/TEMPLATES-PAGE.md, decision 2)

    def host_templates(self, request):
        """{networks: {name: new text}, hosts, template}: template: <template>
        set on each host in request["hosts"] (network.host IDs). Only those
        lines change; nothing else in the files does."""
        target = request.get("template")
        declared = (editor.data(self.texts()["templates.yaml"]) or {}).get("templates") or {}
        if not isinstance(target, str) or target not in declared:
            raise SiteError(f"There is no template '{target}' in site/templates.yaml.")
        hosts = request.get("hosts")
        if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) for h in hosts):
            raise SiteError("Choose at least one host.")
        names = set(self.networks.names())
        by_network, problems = {}, []
        for hid in sorted(set(hosts)):
            network, _, name = hid.partition(".")
            if network not in names or not name:
                problems.append(f"{hid} isn't a host in the network files.")
                continue
            by_network.setdefault(network, []).append(name)
        out = {}
        for network, wanted in sorted(by_network.items()):
            text = self.networks.read_text(network) or ""
            listed = (editor.data(text) or {}).get("hosts") or []
            index = {h.get("name"): i for i, h in enumerate(listed) if isinstance(h, dict)}
            ops = []
            for name in wanted:
                if name not in index:
                    problems.append(f"{network}.{name} isn't a host in {network}.yaml.")
                elif listed[index[name]].get("template") != target:
                    ops.append({"op": "set", "path": ["hosts", index[name], "template"], "value": target})
            if ops:
                out[network] = editor.apply(text, ops)
        if problems:
            raise SiteError("No template: lines were changed.", errors=problems)
        return {"networks": out, "hosts": sorted(set(hosts)), "template": target}

    def preview_host_templates(self, request):
        """What host_templates writes: diffs, every network file's checks, the
        hosts whose template changes, and the files' hashes. Writes nothing."""
        got = self.host_templates(request)
        current = {n: self.networks.read_text(n) or "" for n in self.networks.names()}
        net_texts = {**current, **got["networks"]}
        _, parse_errors, errors, _ = self.networks._check(net_texts, None, self.texts())
        settings_module = load_filter(self.root, "nixlab_settings")
        templates = settings_module.load_texts(str(self.root.resolve()), self.texts()).get("templates")
        moves = self.nc.template_changes({n: editor.data(t) for n, t in current.items()},
                                         {n: editor.data(t) for n, t in net_texts.items()}, templates, templates)
        return {"diffs": {f"{n}.yaml": editor.diff(current[n], t, n) for n, t in got["networks"].items()},
                "errors": list(parse_errors.values()) + errors, "template_changes": moves,
                "hosts": got["hosts"], "template": got["template"], "changed": bool(got["networks"]),
                "hashes": {n: editor.text_hash(current[n]) for n in got["networks"]}}

    def host_templates_message(self, got):
        return f"templates: move {', '.join(got['hosts'])} to {got['template']}"

    def message(self, request, got):
        parts = []
        if got["texts"].get("proxmox.yaml"):
            keys = sorted(k for k in (request.get("values") or {}))
            parts.append(f"change {', '.join(keys)}")
        if got["texts"].get("templates.yaml"):
            parts.append(f"make {got['new_default']} the default template")
        if got["pinned"]:
            n = len(got["pinned"])
            parts.append(f"keep {n} deployed host{'' if n == 1 else 's'} on {got['old_default']}")
        return "site: " + "; ".join(parts)
