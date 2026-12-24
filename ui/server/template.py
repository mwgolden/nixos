"""The Templates page (docs/plans/completed/NIXOS-TEMPLATES.md, 3.8): one card per
declared template, with its state, pin, Proxmox VM, the hosts that run it
and the hosts whose files ask for it; the installer ISOs on hand; and
bootstrap.sh's prerequisite checks. Also the guards that a build, rebuild
or check run passes before it starts.

The templates come from the selected release's site/templates.yaml (the
settings given), and the hosts asking for each from that release's
network files (network_configs), so the page shows what a run would use."""

import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time

from .networks import load_filter

# Not hosts: template builds and the check's linked clone (3.11).
NOT_HOSTS = {"nixlab-template", "nixlab-template-check"}


def _tags(vm):
    return [t for t in re.split(r"[;, ]+", str(vm.get("tags") or "")) if t]


_MOVE_DESCRIPTION = re.compile(r"from (?P<from>.+?) \((?P<from_release>[^)]*)\) to (?P<to>\S+) "
                               r"\((?P<to_release>[^)]*)\), generation (?P<generation>\d+)")
_MOVE_NAME = re.compile(r"^nixlab-pre-(?P<to>.+)-\d{12}$")


def _snapshot_move(name, description):
    """{from, to, generation} of a move's snapshot, from the description
    move-snapshot.yml writes ("before moving gitea from nixos-2605 (26.05)
    to nixos-2611 (26.11), generation 13"), else to from its name; None
    where neither says. from is "its channel" for a host that had no
    template."""
    found = _MOVE_DESCRIPTION.search(" ".join(str(description or "").split()))
    if found:
        return {"from": found["from"], "to": found["to"], "generation": int(found["generation"])}
    named = _MOVE_NAME.match(str(name or ""))
    return {"from": None, "to": named["to"] if named else None, "generation": None}


def _tagged(vm, prefix):
    return next((t[len(prefix):] for t in _tags(vm) if t.startswith(prefix)), None)


class Template:
    def __init__(self, root, settings, proxmox, locks, check_max_age=30, clock=time.monotonic,
                 network_configs=None, freshness=None, today=None):
        self.root = pathlib.Path(root)
        self.settings = settings
        self.proxmox = proxmox
        self.locks = locks
        self.check_max_age = check_max_age
        self.clock = clock
        # () -> {network: parsed file}: the files the hosts asking come from.
        self.network_configs = network_configs or (lambda: {})
        self.mutex = threading.Lock()
        self.checked = None
        self.checked_at = None
        self.tpl = load_filter(self.root, "nixos_templates")
        # The GitHub comparison (freshness.Freshness), or None to skip it.
        self.freshness = freshness
        self.today = today or datetime.date.today
        self.nc = load_filter(self.root, "network_config")
        # Where ISO builds keep the Nix store on this machine (3.11, "Space").
        self.nix_store = pathlib.Path("/nix")

    # The declared templates

    def declared(self):
        """(default name, {name: resolved template}) from the settings; the
        runs check a template's name against it."""
        loaded = getattr(self.settings, "loaded", None)
        if loaded is None:
            default = self.settings.default_template()
            return (default["name"], {default["name"]: default}) if default else (None, {})
        names, default = self.tpl.template_names(loaded)
        out = {}
        for name in names:
            try:
                out[name] = self.tpl.nixlab_template(loaded, name)
            except self.tpl.TemplateError:
                continue
        return default, out

    # Prerequisites and ISOs

    def prerequisites(self, refresh=False):
        """bootstrap.sh --check, as [{"ok", "text"}] and whether all passed."""
        with self.mutex:
            now = self.clock()
            if refresh or self.checked is None or now - self.checked_at > self.check_max_age:
                self.checked = self._check()
                self.checked_at = now
            return self.checked

    def _check(self):
        try:
            result = subprocess.run([str(self.root / "bootstrap.sh"), "--check"], cwd=self.root,
                                    capture_output=True, text=True, timeout=120, env=dict(os.environ))
        except (OSError, subprocess.TimeoutExpired) as err:
            return {"ok": False, "items": [{"ok": False, "text": f"bootstrap.sh --check didn't run: {err}"}]}
        items = []
        for line in (result.stdout + result.stderr).splitlines():
            for prefix, ok in (("ok: ", True), ("missing: ", False)):
                if line.startswith(prefix):
                    items.append({"ok": ok, "text": line[len(prefix):]})
        if result.returncode != 0 and all(i["ok"] for i in items):
            items.append({"ok": False, "text": (result.stderr.strip() or "bootstrap.sh --check failed")[-500:]})
        return {"ok": result.returncode == 0, "items": items}

    def _local_isos(self):
        """build/'s installer ISOs: [{name, mtime, size, record}], record
        being build/<iso>.json or None."""
        build = self.root / "build"
        out = []
        for path in sorted(build.glob("nixos-installer-*.iso")) if build.is_dir() else []:
            try:
                stat = path.stat()
            except OSError:
                continue
            try:
                record = json.loads(pathlib.Path(f"{path}.json").read_text())
            except (OSError, ValueError):
                record = None
            out.append({"name": path.name, "mtime": stat.st_mtime, "size": stat.st_size,
                        "record": record if isinstance(record, dict) else None})
        return out

    def isos(self, templates, vms=(), proxmox_isos=None):
        """Every installer ISO in build/ or Proxmox's ISO storage, with its
        state (nixos_templates.iso_states) and, for the page, size_mb and
        built (its record's, else the file's time). templates: {name:
        resolved}; vms: the template VMs, with config; proxmox_isos: the
        storage's file names, or None when not known."""
        out = []
        for iso in self.tpl.iso_states(self._local_isos(), proxmox_isos, list(templates.values()), list(vms)):
            stamp = iso["built"] or (datetime.datetime.fromtimestamp(iso["mtime"]).astimezone()
                                     .isoformat(timespec="seconds") if iso["mtime"] else None)
            out.append({**iso, "size_mb": round(iso["size"] / 2**20) if isinstance(iso["size"], int) else None,
                        "built": stamp})
        return out

    def space(self):
        """Free space where an ISO build writes, against the settings'
        minimums (3.11, "Space"): [{what, path, free_gb, min_gb, ok}] for
        build/ and, where this machine has one, the Nix store."""
        values = (getattr(self.settings, "loaded", None) or {}).get("values") or {}
        build = self.root / "build"
        out = []
        for what, path, shown, key, default in (
                ("build/", build if build.is_dir() else self.root, str(build), "iso_build_min_free_gb", 10),
                ("the Nix store", self.nix_store, str(self.nix_store), "nix_build_min_free_gb", 8)):
            if not path.is_dir():
                continue
            free = shutil.disk_usage(path).free
            need = values.get(key, default)
            out.append({"what": what, "path": shown, "free_gb": round(free / 2**30, 1), "min_gb": need,
                        "ok": free >= need * 2**30})
        return out

    # The page

    def _hosts_asking(self, templates):
        """{template: [{"id", "vm_id"}]}, from the network files."""
        configs = self.network_configs() or {}
        loaded = getattr(self.settings, "loaded", None) or {}
        resolved = self.nc.resolved_templates(configs, loaded.get("templates"))
        vm_ids = {}
        for network, config in configs.items():
            for host in (config.get("hosts") or []) if isinstance(config, dict) else []:
                if isinstance(host, dict) and isinstance(host.get("name"), str):
                    vm_ids[self.nc.host_id(network, host["name"])] = host.get("vm_id")
        out = {name: [] for name in templates}
        for host, name in sorted(resolved.items()):
            out.setdefault(name, []).append({"id": host, "vm_id": vm_ids.get(host)})
        return out

    def _hosts(self, default, templates, vms, available):
        """Every host in the files, for the page's Hosts tab
        (docs/plans/completed/TEMPLATES-PAGE.md, 4.2): [{id, network, name, vm_id,
        template, source, release, deployed, runs, skip_release_check}]. source says where its
        template comes from: "host", "network" or "default". deployed is
        whether a VM has its vm_id and its name, as a move checks, and None
        without Proxmox; runs is that VM's tpl- tag, None when it has none."""
        by_key = {(v["vmid"], v["name"]): v for v in vms}
        out = []
        for network, config in sorted((self.network_configs() or {}).items()):
            if not isinstance(config, dict):
                continue
            net = config.get("network") if isinstance(config.get("network"), dict) else {}
            for host in config.get("hosts") or []:
                if not (isinstance(host, dict) and isinstance(host.get("name"), str)):
                    continue
                name, source = (host["template"], "host") if host.get("template") else \
                    (net["template"], "network") if net.get("template") else (default, "default")
                name = name if isinstance(name, str) or name is None else str(name)
                vm = by_key.get((host.get("vm_id"), host["name"])) if available else None
                out.append({"id": self.nc.host_id(network, host["name"]), "network": network, "name": host["name"],
                            "vm_id": host.get("vm_id"), "template": name, "source": source,
                            "release": (templates.get(name) or {}).get("release") if name else None,
                            "deployed": (vm is not None) if available else None,
                            "runs": _tagged(vm, "tpl-") if vm else None,
                            "skip_release_check": host.get("skip_release_check") is True})
        return out

    def _host_revs(self, vms):
        """[{name, rev}] for host VMs, from each one's notes: the pin a
        pinned host runs, channel:<rev> for one on its channel, None when
        the notes don't say or can't be read."""
        out = []
        for vm in vms:
            try:
                ran = self.nc.recorded_nixpkgs((self.proxmox.config(vm["vmid"]) or {}).get("description"))
            except Exception:  # noqa: BLE001 - not known, so counted as not on the pin
                ran = {}
            rev = ran.get("rev") if ran.get("pinned") else (f"channel:{ran['rev']}" if ran.get("rev") else None)
            name = f"{_tagged(vm, 'net-')}.{vm['name']}" if _tagged(vm, "net-") else vm["name"]
            out.append({"name": name, "rev": rev})
        return out

    def _fresh(self, name, t, templates, on_vms):
        """template_freshness for one template, with the cached comparison."""
        pin = t.get("nixpkgs") or {}
        compare = self.freshness.compare(pin.get("branch"), pin.get("rev")) if self.freshness else None
        newer = next((n for n, o in sorted(templates.items(), key=lambda kv: self._order(kv[1]), reverse=True)
                      if self._order(o) > self._order(t)), None)
        return self.tpl.template_freshness(t, self.today(), compare, self._host_revs(on_vms), newer)

    def attention(self):
        """The templates that need attention, for the navigation's badge:
        {count, templates: [{name, reasons}]}."""
        _, templates = self.declared()
        state = self.proxmox.vms()
        vms = state["vms"] if state["available"] else []
        hosts = [v for v in vms if "nixlab" in _tags(v) and not v.get("template") and not set(_tags(v)) & NOT_HOSTS]
        out = []
        for name, t in sorted(templates.items()):
            fresh = self._fresh(name, t, templates, [v for v in hosts if _tagged(v, "tpl-") == name])
            if fresh["attention"]:
                out.append({"name": name, "reasons": fresh["reasons"]})
        return {"count": len(out), "templates": out}

    def _order(self, template):
        try:
            return self.tpl.release_key(template.get("release"))
        except ValueError:
            return 0

    def status(self, refresh=False):
        default, templates = self.declared()
        state = self.proxmox.vms(refresh)
        vms = state["vms"] if state["available"] else []
        by_id = {v["vmid"]: v for v in vms}
        asking = self._hosts_asking(templates)
        files_ask = {h["id"]: name for name, hosts in asking.items() for h in hosts}
        hosts = [v for v in vms if "nixlab" in _tags(v) and not v.get("template") and not set(_tags(v)) & NOT_HOSTS]
        cards = []
        loaded = getattr(self.settings, "loaded", None) or {}
        entries = (loaded.get("templates") or {}).get("templates") or {}
        values, sources = loaded.get("values") or {}, loaded.get("sources") or {}
        template_vms = []  # with their notes, for which ISO each was built from
        for name, t in sorted(templates.items(), key=lambda kv: (self._order(kv[1]), kv[0])):
            vm = by_id.get(t.get("vm_id"))
            own = entries.get(name) if isinstance(entries.get(name), dict) else {}
            card = {
                "name": name, "default": name == default, "release": t.get("release"), "eol": t.get("eol"),
                "vm_id": t.get("vm_id"), "vm_name": t.get("vm_name"), "nixpkgs": t.get("nixpkgs") or {},
                "vm": vm, "state": None,
                "hosts_on": [],
                # Its build settings: those its entry sets, and what the rest inherit.
                "build": {k: {"value": t.get(k), "own": k in own,
                              "inherited": values.get(k), "from": sources.get(k) or "default"}
                          for k in self.tpl.BUILD_KEYS},
                # Settings the file has now that its VM wasn't built with: rebuild to apply.
                "drift": [],
                # How current it is (3.10); without Proxmox, without its hosts.
                "freshness": None,
            }
            if state["available"]:
                config = {}
                if vm is not None:
                    try:
                        config = self.proxmox.config(vm["vmid"])
                    except Exception as err:  # noqa: BLE001 - shown on the card
                        card["error"] = f"Couldn't read VM {vm['vmid']}'s notes: {err}"
                found = [{**vm, "config": config}] if vm is not None else []
                template_vms += found
                if vm is not None and vm.get("template") and config:
                    card["drift"] = self.tpl.template_build_drift(t, config)
                on = [v for v in hosts if _tagged(v, "tpl-") == name]
                card["state"] = self.tpl.template_state(t, found, bool(on or asking.get(name)))
                card["freshness"] = self._fresh(name, t, templates, on)
                card["hosts_on"] = [{"vmid": v["vmid"], "name": v["name"], "network": _tagged(v, "net-"),
                                     "asks": files_ask.get(f"{_tagged(v, 'net-')}.{v['name']}")} for v in on]
            if card["freshness"] is None:
                card["freshness"] = self._fresh(name, t, templates, [])
            cards.append(card)
        proxmox_isos, iso_error = None, None
        if state["available"]:
            try:
                proxmox_isos = self.proxmox.isos()
            except Exception as err:  # noqa: BLE001 - shown on the page
                iso_error = f"Couldn't read Proxmox's ISO storage: {err}"
        else:
            iso_error = "Proxmox can't be read, so which ISOs it has isn't known."
        isos = self.isos(templates, template_vms, proxmox_isos)
        for card in cards:
            card["isos"] = [i for i in isos if i["template"] == card["name"]]
        not_adopted = [{"vmid": v["vmid"], "name": v["name"], "network": _tagged(v, "net-")}
                       for v in hosts if _tagged(v, "tpl-") is None]
        file_hosts = self._hosts(default, templates, vms, state["available"])
        takers = [h for h in file_hosts if h["source"] == "default"]
        undeclared = sorted({_tagged(v, "tpl-") for v in hosts} - set(templates) - {None})
        return {
            "proxmox": {k: state[k] for k in ("available", "error")},
            "default": default,
            "templates": cards,
            "not_adopted": not_adopted,
            # Every host in the files, its template and where it comes from (4.2).
            "hosts": file_hosts,
            # Those taking the default, split by whether they're deployed; unknown without Proxmox.
            "default_hosts": {"total": len(takers), "deployed": sum(h["deployed"] is True for h in takers),
                              "undeployed": sum(h["deployed"] is False for h in takers),
                              "unknown": sum(h["deployed"] is None for h in takers)},
            # Templates hosts run that site/templates.yaml no longer declares.
            "undeclared": [{"name": n, "hosts": [{"vmid": v["vmid"], "name": v["name"]} for v in hosts
                                                 if _tagged(v, "tpl-") == n]} for n in undeclared],
            "isos": isos,
            "iso_error": iso_error,
            "space": self.space(),
            # An ISO build or clean-up holds it alone; an upload or a template build shares it.
            "iso_busy": self.locks.busy("iso"),
            "prerequisites": self.prerequisites(refresh),
            "busy": self.locks.busy("template"),
        }

    # Guards

    def _find(self, name):
        default, templates = self.declared()
        name = name or default
        if name not in templates:
            return None, f"There is no template '{name or ''}' in site/templates.yaml."
        return templates[name], None

    def guard(self, name=None, force=False, rebuild=False):
        """Why a build or rebuild of the template can't start now, or None.
        Read fresh from Proxmox."""
        template, problem = self._find(name)
        if problem:
            return problem
        vm_id, name = int(template["vm_id"]), template["name"]
        state = self.proxmox.vms(refresh=True)
        if not state["available"]:
            return f"Can't check VM {vm_id} first: {state['error']}"
        vm = next((v for v in state["vms"] if v["vmid"] == vm_id), None)
        if vm is None:
            return f"VM {vm_id} doesn't exist, so there is nothing to rebuild: build it instead." if rebuild else None
        tags = _tags(vm)
        if not vm.get("template") and "nixlab-template" not in tags:
            return (f"VM {vm_id} ({vm['name']}) isn't a template or a template build. It might be someone else's VM, "
                    "so it is never touched: give the template another vm_id.")
        if not vm.get("template") and not rebuild:
            return None  # a build that stopped partway: building again replaces it
        if not force and not rebuild:
            return f"VM {vm_id} ({vm['name']}) already exists. Rebuilding it replaces it."
        # Per storage (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11): on LVM-thin a
        # linked clone stands on its own once made, so a rebuild is allowed
        # (the run asks for the template's name to be typed); on storage
        # that records a parent, Proxmox won't delete a template whose base
        # disk a VM uses.
        clones = self.proxmox.linked_clones(vm_id, name)
        if not clones["known"]:
            return f"Can't check what was cloned from VM {vm_id}: {clones['error']}"
        if clones.get("storage_type") == "lvmthin":
            return None
        blocking = [c for c in clones["clones"] if c.get("base_disk")]
        if blocking:
            names = ", ".join(f"{c['name']} ({c['vmid']})" for c in blocking)
            return (f"VM {vm_id} can't be rebuilt while VMs use its base disk, since Proxmox won't delete a "
                    f"template under its linked clones on {clones.get('storage_type') or 'this'} storage: {names}. "
                    f"Destroy or full-clone them first.")
        return None

    def move_guard(self, files, network, host):
        """Why a move of network.host can't start now, or None. files: the
        run's files (Runs.files_for): the move reads the selected release,
        so that release must ask for a template the VM doesn't run yet."""
        nets = files["networks"]
        try:
            inventory = nets.inventory()
        except Exception as err:  # noqa: BLE001 - InvalidNetworks, shown as the reason
            return f"The run's network files have problems: {'; '.join(getattr(err, 'errors', [str(err)]))}"
        entry = inventory["hosts"].get(f"{network}.{host}")
        if entry is None:
            return f"There is no host {network}.{host} in the run's network files."
        site = (nets.vars.loaded.get("templates") or {})
        wanted = entry.get("template") or site.get("default")
        tag = ((files.get("record") or {}).get("release") or {}).get("tag")
        where = f"The selected release ({tag})" if tag else "The network files"
        state = self.proxmox.vms(refresh=True)
        if not state["available"]:
            return f"Can't check {host}'s VM first: {state['error']}"
        vm = next((v for v in state["vms"] if v["vmid"] == entry["vm_id"] and v["name"] == host), None)
        if vm is None:
            return f"{host} isn't deployed, so there's nothing to move: its first deploy clones {wanted}."
        runs = _tagged(vm, "tpl-")
        if runs is None:
            return (f"It isn't recorded which template {host} runs. Deploy it first: that records it "
                    "(adopting it) without changing its NixOS.")
        if runs == wanted:
            return (f"{where} has {host} on {wanted}, which it runs already. To move it, change its template:, "
                    "save, then make and select a release.")
        return None

    def snapshots(self, now=None):
        """The template moves' snapshots on the project's VMs, oldest first
        (nixos_templates.move_snapshots), each with its network and whether
        the selected release's files declare its VM (only those can be
        removed or rolled back from the page)."""
        state = self.proxmox.vms()
        out = {"proxmox": {k: state[k] for k in ("available", "error")}, "snapshots": [], "errors": [],
               "old_days": self.tpl.SNAPSHOT_OLD_DAYS}
        if not state["available"]:
            return out
        declared = {}
        for network, config in (self.network_configs() or {}).items():
            for host in (config.get("hosts") or []) if isinstance(config, dict) else []:
                if isinstance(host, dict) and isinstance(host.get("name"), str):
                    declared[(host.get("vm_id"), host["name"])] = network
        vms = [v for v in state["vms"] if not v.get("template") and not set(_tags(v)) & NOT_HOSTS
               and ("nixlab" in _tags(v) or _tagged(v, "tpl-") is not None)]
        listings = []
        for vm in vms:
            try:
                listings.append({"vmid": vm["vmid"], "host": vm["name"], "snapshots": self.proxmox.snapshots(vm["vmid"])})
            except Exception as err:  # noqa: BLE001 - shown on the page
                out["errors"].append(f"Couldn't read {vm['name']} ({vm['vmid']})'s snapshots: {err}")
        found = self.tpl.move_snapshots(listings, time.time() if now is None else now)
        by_id = {v["vmid"]: v for v in vms}
        for snap in found:
            vm = by_id[snap["vmid"]]
            network = declared.get((snap["vmid"], snap["host"]))
            out["snapshots"].append({**snap, "network": network or _tagged(vm, "net-"), "declared": network is not None,
                                     **_snapshot_move(snap.get("name"), snap.get("description"))})
        return out

    def rollback_guard(self, files, network, host, snapshot):
        """Why rolling network.host back to snapshot can't start now, or None.
        Read fresh, against the run's own files."""
        nets = files["networks"]
        try:
            inventory = nets.inventory()
        except Exception as err:  # noqa: BLE001
            return f"The run's network files have problems: {'; '.join(getattr(err, 'errors', [str(err)]))}"
        entry = inventory["hosts"].get(f"{network}.{host}")
        if entry is None:
            return f"There is no host {network}.{host} in the run's network files."
        state = self.proxmox.vms(refresh=True)
        if not state["available"]:
            return f"Can't check {host}'s VM first: {state['error']}"
        vm = next((v for v in state["vms"] if v["vmid"] == entry["vm_id"] and v["name"] == host), None)
        if vm is None:
            return f"{host} isn't deployed as VM {entry['vm_id']}."
        try:
            names = [s.get("name") for s in self.proxmox.snapshots(vm["vmid"])]
        except Exception as err:  # noqa: BLE001
            return f"Can't read {host}'s snapshots: {err}"
        if snapshot not in names:
            return f"{host} has no snapshot named {snapshot}."
        return None

    def move_order(self, files):
        """{order: {network: [network.host, ...]}, release, error}: each
        network's hosts in the order to move them (network_config_move_order:
        hosts nothing depends on first, the router last), from the run's
        files (the selected release). The Move hosts page ticks the first
        movable one (docs/plans/completed/TEMPLATES-PAGE.md, decision 4)."""
        nets = files["networks"]
        tag = ((files.get("record") or {}).get("release") or {}).get("tag")
        try:
            inventory = nets.inventory()
        except Exception as err:  # noqa: BLE001
            return {"order": {}, "release": tag,
                    "error": f"The network files have problems: {'; '.join(getattr(err, 'errors', [str(err)]))}"}
        networks = sorted({h["network"]["name"] for h in inventory["hosts"].values()})
        return {"order": {n: self.nc.network_config_move_order(inventory, n) for n in networks}, "release": tag,
                "error": None}

    def update_plan(self, files, name):
        """What Update all hosts on <name> does, network by network: each
        network with a host whose file asks for it, with move_update_plan's
        {hosts (in order), current, skipped, refused, others}, as -e
        host=all -e nixos_update=true -e update_template=<name> would. From
        the run's files (the selected release) and each VM's notes, read
        fresh."""
        nets = files["networks"]
        tag = ((files.get("record") or {}).get("release") or {}).get("tag")
        out = {"template": name, "release": tag, "networks": [], "error": None}
        loaded = nets.vars.loaded
        if name not in ((loaded.get("templates") or {}).get("templates") or {}):
            out["error"] = f"There is no template '{name}' in the selected release's site/templates.yaml."
            return out
        try:
            inventory = nets.inventory()
        except Exception as err:  # noqa: BLE001
            out["error"] = f"The network files have problems: {'; '.join(getattr(err, 'errors', [str(err)]))}"
            return out
        state = self.proxmox.vms(refresh=True)
        if not state["available"]:
            out["error"] = f"Proxmox can't be read: {state['error']}"
            return out
        default = (loaded.get("templates") or {}).get("default")
        wanted = {hid: (h.get("template") or default) for hid, h in inventory["hosts"].items()}
        networks = sorted({inventory["hosts"][hid]["network"]["name"] for hid, t in wanted.items() if t == name})
        existing = {(v["vmid"], v["name"]) for v in state["vms"]}
        for network in networks:
            vms = []
            for hid, host in inventory["hosts"].items():
                if host["network"]["name"] != network or (host["vm_id"], host["name"]) not in existing:
                    continue
                try:
                    vms.append({"vmid": host["vm_id"], "config": self.proxmox.config(host["vm_id"])})
                except Exception as err:  # noqa: BLE001
                    out["error"] = f"Couldn't read {hid}'s notes: {err}"
                    return out
            plan = self.nc.move_update_plan(inventory, network, vms, loaded, name)
            out["networks"].append({"network": network, **plan})
        return out

    def update_guard(self, files, network, name):
        """Why Update all hosts on <name> can't start for network now, or None."""
        plan = self.update_plan(files, name)
        if plan["error"]:
            return plan["error"]
        found = next((n for n in plan["networks"] if n["network"] == network), None)
        if found is None:
            return f"No host on {network} asks for {name}."
        if found["refused"]:
            return " ".join(["Nothing was started:"] + found["refused"])
        if not found["hosts"]:
            return f"Every host on {network} that asks for {name} is on its pin already, or left out."
        return None

    def check_guard(self, name):
        """Why check-template.yaml can't run on the template now, or None."""
        template, problem = self._find(name)
        if problem:
            return problem
        vm_id = int(template["vm_id"])
        state = self.proxmox.vms(refresh=True)
        if not state["available"]:
            return f"Can't check VM {vm_id} first: {state['error']}"
        vm = next((v for v in state["vms"] if v["vmid"] == vm_id), None)
        if vm is None or not vm.get("template"):
            return f"VM {vm_id} isn't a template yet: build {template['name']} first."
        return None
