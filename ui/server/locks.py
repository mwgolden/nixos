"""The run locks as the app sees them: which networks are busy, and with
what. The locks belong to the playbooks (plugins/callback/nixlab_lock.py);
this only tries them without waiting, and lets go straight away."""

import importlib.util
import os
import pathlib


def _load_plugin(root):
    path = pathlib.Path(root) / "plugins" / "callback" / "nixlab_lock.py"
    spec = importlib.util.spec_from_file_location("nixlab_lock_plugin", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Locks:
    def __init__(self, root):
        self.dir = pathlib.Path(root) / ".locks"
        self.plugin = _load_plugin(root)

    def busy(self, kind, network=None):
        """None if a run of this kind could take its locks now, else the
        message the playbook would stop with."""
        if not self.dir.is_dir():
            return None
        held, problem = self.plugin.acquire(str(self.dir), kind, network)
        for fd in held:
            os.close(fd)
        return problem

    def status(self, networks):
        """{"template": message or None, "networks": {name: message or None}}."""
        return {
            "template": self.busy("template"),
            "networks": {name: self.busy("network", name) for name in networks},
            "runs": [self.plugin.describe(r) for r in self.plugin.live_runs(str(self.dir)) if r.get("locked")]
            if self.dir.is_dir() else [],
        }
