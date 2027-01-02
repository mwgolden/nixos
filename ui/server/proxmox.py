"""Reading Proxmox, for which hosts are deployed and what was cloned from
the template. Read-only: the calls are the node's VM list (GET
/nodes/<node>/qemu) and, for the template page, each VM's configuration
(GET /nodes/<node>/qemu/<vmid>/config), snapshots, and the ISO storage's
list (GET /nodes/<node>/storage/<iso_storage>/content). Nothing here
changes anything in Proxmox.

The settings are the playbooks' (plugins/filter/nixlab_settings.py, under
their old names): the API host, user, token ID and node, and
PROXMOX_TOKEN_SECRET from the environment or, if it isn't set there, from
proxmox/.env.
"""

import os
import pathlib
import re
import shlex
import threading
import time
import warnings

ENV_FILE = pathlib.Path("proxmox") / ".env"


def read_env_file(path):
    """The NAME=value assignments in a shell file such as proxmox/.env
    (with or without 'export'). Values are unquoted but not expanded.
    Lines that aren't simple assignments are skipped."""
    values = {}
    try:
        text = pathlib.Path(path).read_text()
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            continue
        if words and words[0] == "export":
            words = words[1:]
        if len(words) != 1 or "=" not in words[0]:
            continue
        name, _, value = words[0].partition("=")
        if name.isidentifier():
            values[name] = value
    return values


def token_secret(root, environ=os.environ):
    return environ.get("PROXMOX_TOKEN_SECRET") or \
        read_env_file(pathlib.Path(root) / ENV_FILE).get("PROXMOX_TOKEN_SECRET", "")


def _client(settings, secret):
    from proxmoxer import ProxmoxAPI  # only needed when Proxmox is read

    return ProxmoxAPI(settings["proxmox_api_host"], user=settings["proxmox_api_user"],
                      token_name=settings["proxmox_api_token_id"], token_value=secret,
                      verify_ssl=bool(settings.get("proxmox_validate_certs", True)), timeout=10)


class Proxmox:
    """The node's VM list, kept for max_age seconds so that opening a few
    pages doesn't ask Proxmox each time."""

    def __init__(self, root, settings, max_age=15, client=_client, clock=time.monotonic):
        self.root = pathlib.Path(root)
        self.settings = settings
        self.max_age = max_age
        self.client = client
        self.clock = clock
        self.lock = threading.Lock()
        self.cached = None
        self.cached_at = None

    def vms(self, refresh=False):
        """{"available": bool, "error": str or None, "age": seconds,
        "vms": [{"vmid", "name", "status", "template", "tags"}]}."""
        with self.lock:
            now = self.clock()
            if refresh or self.cached is None or now - self.cached_at > self.max_age:
                self.cached = self._read()
                self.cached_at = now
            return {**self.cached, "age": round(now - self.cached_at, 1)}

    def _read(self):
        secret = token_secret(self.root)
        if not secret:
            return {"available": False, "vms": [],
                    "error": "PROXMOX_TOKEN_SECRET is not set, in the environment or proxmox/.env."}
        missing = [k for k in ("proxmox_api_host", "proxmox_api_user", "proxmox_api_token_id", "proxmox_node")
                   if not self.settings.get(k)]
        if missing:
            return {"available": False, "vms": [],
                    "error": f"The settings (site/proxmox.yaml) don't set {', '.join(missing)}."}
        try:
            with warnings.catch_warnings():
                # proxmox_validate_certs: false is the project's setting;
                # don't log a warning for every request.
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                rows = api.nodes(self.settings["proxmox_node"]).qemu.get()
        except Exception as err:  # noqa: BLE001 - any failure means "not available"
            message = str(err).replace(secret, "…") or type(err).__name__
            return {"available": False, "vms": [], "error": f"Couldn't read Proxmox: {message}"}
        vms = [{"vmid": int(r["vmid"]), "name": r.get("name"), "status": r.get("status"),
                "template": bool(r.get("template")), "tags": r.get("tags") or ""} for r in rows]
        return {"available": True, "vms": sorted(vms, key=lambda v: v["vmid"]), "error": None}

    def config(self, vmid):
        """One VM's configuration (GET /nodes/<node>/qemu/<vmid>/config), read
        fresh, with its notes as description. Raises if Proxmox can't be
        read; the message never has the token in it."""
        secret = token_secret(self.root)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                return api.nodes(self.settings["proxmox_node"]).qemu(int(vmid)).config.get() or {}
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err).replace(secret, "…") if secret else str(err)) from None

    def snapshots(self, vmid):
        """One VM's snapshots (GET /nodes/<node>/qemu/<vmid>/snapshot), read
        fresh: [{name, snaptime, description, ...}], without "current"."""
        secret = token_secret(self.root)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                rows = api.nodes(self.settings["proxmox_node"]).qemu(int(vmid)).snapshot.get() or []
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err).replace(secret, "…") if secret else str(err)) from None
        return [r for r in rows if r.get("name") != "current"]

    def storage(self):
        """The node's storages (GET /nodes/<node>/storage), read fresh:
        [{storage, type, used, total, active, enabled}], bytes. Needs
        Datastore.Audit, which the token's NixlabStorage role has."""
        secret = token_secret(self.root)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                rows = api.nodes(self.settings["proxmox_node"]).storage.get() or []
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err).replace(secret, "…") if secret else str(err)) from None
        return [{"storage": r.get("storage"), "type": r.get("type"), "used": int(r.get("used") or 0),
                 "total": int(r.get("total") or 0), "active": bool(r.get("active", 1)),
                 "enabled": bool(r.get("enabled", 1))} for r in rows if r.get("storage")]

    def isos(self):
        """The file names in the ISO storage (iso_storage, default local),
        read fresh (GET /nodes/<node>/storage/<storage>/content?content=iso).
        Raises as config does."""
        secret = token_secret(self.root)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                rows = api.nodes(self.settings["proxmox_node"]).storage(
                    self.settings.get("iso_storage") or "local").content.get(content="iso") or []
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err).replace(secret, "…") if secret else str(err)) from None
        return sorted(str(r.get("volid", "")).rpartition("/")[2] for r in rows if r.get("volid"))

    def linked_clones(self, template_id, template_name=None):
        """{"known": bool, "error": str or None, "storage_type": str,
        "clones": [{"vmid", "name", "why", "base_disk"}]}: the VMs that are,
        or may be, linked clones of the template, and the type of the
        storage its disk is on. Always read fresh: it guards a rebuild
        (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11).

        On storage such as ZFS or a directory, a linked clone's disk is named
        after the template's (base-110-disk-0/vm-301-disk-0), and Proxmox
        won't delete the template under it (base_disk true). On LVM-thin
        (local-lvm) it's a thin snapshot named like any other disk, which
        keeps working without its template; there only the VMs tagged
        tpl-<template_name> (which run it) are listed."""
        state = self.vms(refresh=True)
        if not state["available"]:
            return {"known": False, "error": state["error"], "storage_type": "", "clones": []}
        secret = token_secret(self.root)
        base = re.compile(rf"(^|[:/])base-{int(template_id)}-disk-\d+/")
        disk_key = re.compile(r"^(scsi|virtio|sata|ide|efidisk|tpmstate)\d+$")
        clones = []
        storage_type = ""
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                node = api.nodes(self.settings["proxmox_node"])
                template_config = node.qemu(int(template_id)).config.get()
                storage = next((str(v).split(":", 1)[0] for k, v in sorted(template_config.items())
                                if disk_key.match(k) and isinstance(v, str) and ":" in v and "cloudinit" not in v), "")
                if storage:
                    storage_type = str((api.storage(storage).get() or {}).get("type", ""))
                for vm in state["vms"]:
                    tags = set(re.split(r"[;, ]+", vm.get("tags") or ""))
                    # Templates, template builds and check VMs are never hosts
                    # (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11).
                    if vm["vmid"] == int(template_id) or vm["template"] or tags & {"nixlab-template",
                                                                                     "nixlab-template-check"}:
                        continue
                    config = node.qemu(vm["vmid"]).config.get()
                    if any(disk_key.match(k) and isinstance(v, str) and base.search(v) for k, v in config.items()):
                        clones.append({"vmid": vm["vmid"], "name": vm["name"], "base_disk": True,
                                       "why": "its disk is on the template's"})
                    elif template_name and f"tpl-{template_name}" in tags:
                        clones.append({"vmid": vm["vmid"], "name": vm["name"], "base_disk": False,
                                       "why": f"it runs {template_name}, so it may be a linked clone"})
        except Exception as err:  # noqa: BLE001
            message = str(err).replace(secret, "…") or type(err).__name__
            return {"known": False, "error": f"Couldn't read Proxmox: {message}", "storage_type": "", "clones": []}
        return {"known": True, "error": None, "storage_type": storage_type, "clones": clones}
