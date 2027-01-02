"""Tests for required_host_refs (docs/plans/DRAFT-DIFF-AND-COMMANDS.md,
D0.4): the host references the web UI's add dialog asks for are the ones
the checks refuse a new host without, and no more.

    .venv/bin/python -m unittest discover -s tests
"""

import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 40, "storage": "local-lvm"}


class RequiredRefs(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.lab = next(f["config"] for f in self.files if f["file"] == "lab")
        self.next = 60

    def add(self, kind, **extra):
        name = f"{kind.replace('_', '-')}-{self.next}"
        entry = {"name": name, "type": kind, "vm_id": 900 + self.next, "ip": f"10.1.0.{self.next}", **extra}
        if kind in nc.DATA_DISK_TYPES:
            entry.setdefault("data_disk", dict(DISK))
        self.next += 1
        self.lab["hosts"].append(entry)
        return name

    def about(self, name, key):
        """The checks' errors about host name's settings.<key>."""
        errors = nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)
        return [e for e in errors if e.startswith(f"host {name} (network lab)") and f"settings.{key}" in e]

    def test_each_always_required_ref_is_refused_without(self):
        for kind, refs in nc.required_host_refs().items():
            for ref in refs:
                if ref["when"] != "always":
                    continue
                with self.subTest(kind=kind, key=ref["key"]):
                    self.setUp()
                    first = self.add(ref["types"][0])
                    name = self.add(kind)
                    self.assertTrue(self.about(name, ref["key"]), f"{kind} without settings.{ref['key']} passes")
                    self.setUp()
                    first = self.add(ref["types"][0])
                    name = self.add(kind, settings={ref["key"]: first})
                    self.assertEqual(self.about(name, ref["key"]), [])

    def test_a_runner_names_its_gitea_only_among_several(self):
        self.assertIn({"key": "gitea", "types": ["gitea"], "when": "several"}, nc.required_host_refs()["gitea_runner"])
        self.add("gitea")
        name = self.add("gitea_runner")
        self.assertEqual(self.about(name, "gitea"), [])
        self.add("gitea")
        self.assertTrue(self.about(name, "gitea"))

    def test_no_other_host_ref_is_needed(self):
        # Every other x-host-ref setting may be left out of a new host.
        required = {(kind, r["key"]) for kind, refs in nc.required_host_refs().items() for r in refs}
        for kind in nc.HOST_TYPES:
            for key, prop in ((nc.settings_schema(kind) or {}).get("properties") or {}).items():
                if "x-host-ref" not in prop or (kind, key) in required:
                    continue
                with self.subTest(kind=kind, key=key):
                    self.setUp()
                    ref = prop["x-host-ref"]
                    self.add(ref[0] if isinstance(ref, list) else ref)
                    name = self.add(kind)
                    self.assertEqual(self.about(name, key), [])


if __name__ == "__main__":
    unittest.main()
