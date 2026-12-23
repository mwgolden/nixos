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
selected. A new default template moves every host that takes the default;
Pin current hosts sets template: to the old default on each network file
that doesn't name its own, so those hosts stay where they are."""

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
    def __init__(self, root, networks):
        self.root = pathlib.Path(root)
        self.networks = networks  # the branch's files, as the editor has them
        self.nc = networks.nc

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

    def changed(self, request):
        """What a request changes: {texts: {file: new text}, networks: {name:
        new text}} for every file it changes, after checking its keys.
        request: {values: {key: value or None (back to the default)},
        default_template, pin_hosts}."""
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
        networks = {}
        if wanted and wanted != old_default:
            if wanted not in (templates_data.get("templates") or {}):
                raise SiteError(f"There is no template '{wanted}' in site/templates.yaml.")
            new["templates.yaml"] = editor.apply(texts["templates.yaml"], [{"op": "set", "path": ["default"],
                                                                            "value": wanted}])
            if request.get("pin_hosts") and old_default:
                networks = self.pin_networks(old_default)
        return {"texts": new, "networks": networks, "old_default": old_default,
                "new_default": wanted if wanted and wanted != old_default else old_default}

    def pin_networks(self, template):
        """{network: new text} with network.template set to template on each
        network file that doesn't name its own and has hosts taking the
        default: Pin current hosts."""
        out = {}
        for name in self.networks.names():
            text = self.networks.read_text(name) or ""
            data = editor.data(text) or {}
            net = data.get("network") if isinstance(data.get("network"), dict) else {}
            if net.get("template"):
                continue
            hosts = [h for h in data.get("hosts") or [] if isinstance(h, dict) and not h.get("template")]
            if hosts:
                out[name] = editor.apply(text, [{"op": "set", "path": ["network", "template"], "value": template}])
        return out

    def preview(self, request):
        """The request's changes, diffs, checks and warnings. Writes nothing."""
        got = self.changed(request)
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
                "template_changes": moves, "pinned": sorted(got["networks"]),
                "old_default": got["old_default"], "new_default": got["new_default"],
                "changed": bool(diffs)}

    def message(self, request, got):
        parts = []
        if got["texts"].get("proxmox.yaml"):
            keys = sorted(k for k in (request.get("values") or {}))
            parts.append(f"change {', '.join(keys)}")
        if got["texts"].get("templates.yaml"):
            parts.append(f"make {got['new_default']} the default template")
        if got["networks"]:
            parts.append(f"keep {', '.join(sorted(got['networks']))} on {got['old_default']}")
        return "site: " + "; ".join(parts)
