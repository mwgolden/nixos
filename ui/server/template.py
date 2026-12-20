"""The template page: VM 110's state, what was cloned from it, the
installer ISOs on hand, and bootstrap.sh's prerequisite checks.

The ISO that built VM 110 isn't recorded anywhere in Proxmox, so the page
lists the ISOs in build/ instead, newest first."""

import datetime
import os
import pathlib
import subprocess
import threading
import time


class Template:
    def __init__(self, root, settings, proxmox, locks, check_max_age=30, clock=time.monotonic):
        self.root = pathlib.Path(root)
        self.settings = settings
        self.proxmox = proxmox
        self.locks = locks
        self.check_max_age = check_max_age
        self.clock = clock
        self.mutex = threading.Lock()
        self.checked = None
        self.checked_at = None

    @property
    def vm_id(self):
        """The default template's VM ID (docs/plans/NIXOS-TEMPLATES.md, 3.1)."""
        default = self.settings.default_template() if hasattr(self.settings, "default_template") else None
        if default is not None:
            return int(default["vm_id"])
        return int(self.settings.get("template_vm_id", 110))

    @property
    def name(self):
        """The default template's VM name."""
        default = self.settings.default_template() if hasattr(self.settings, "default_template") else None
        if default is not None:
            return str(default["vm_name"])
        return str(self.settings.get("template_vm_name") or "nixos-template")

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

    def isos(self):
        build = self.root / "build"
        files = sorted(build.glob("nixos-installer-*.iso"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if build.is_dir() else []
        return [{"name": p.name, "size_mb": round(p.stat().st_size / 2**20),
                 "built": datetime.datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")}
                for p in files]

    def vm(self):
        state = self.proxmox.vms()
        if not state["available"]:
            return None, state
        vm = next((v for v in state["vms"] if v["vmid"] == self.vm_id), None)
        return vm, state

    def status(self, refresh=False):
        vm, state = self.vm()
        clones = self.proxmox.linked_clones(self.vm_id) if vm else {"known": state["available"], "error": state["error"], "clones": []}
        return {
            "vm_id": self.vm_id,
            "name": self.name,
            "proxmox": {k: state[k] for k in ("available", "error")},
            "vm": vm,
            "state": None if not state["available"] else ("missing" if vm is None else
                                                          "template" if vm["template"] else "vm"),
            "clones": clones,
            "isos": self.isos(),
            "prerequisites": self.prerequisites(refresh),
            "busy": self.locks.busy("template"),
        }

    def guard(self, force):
        """Why a build can't start now, or None. Read fresh from Proxmox."""
        state = self.proxmox.vms(refresh=True)
        if not state["available"]:
            return f"Can't check VM {self.vm_id} first: {state['error']}"
        vm = next((v for v in state["vms"] if v["vmid"] == self.vm_id), None)
        if vm is None:
            return None
        if not force:
            return f"VM {self.vm_id} ({vm['name']}) already exists. Rebuilding it replaces it."
        clones = self.proxmox.linked_clones(self.vm_id)
        if not clones["known"]:
            return f"Can't check what was cloned from VM {self.vm_id}: {clones['error']}"
        if clones["clones"]:
            names = ", ".join(f"{c['name']} ({c['vmid']})" for c in clones["clones"])
            return (f"VM {self.vm_id} can't be rebuilt from here while VMs that are or may be linked clones of it "
                    f"exist, since Proxmox won't delete a template whose disk they use, and on LVM-thin storage it "
                    f"doesn't say which they are: {names}. Destroy them first, or rebuild from a terminal with "
                    f"./bootstrap.sh --force if you know they're full clones.")
        return None
