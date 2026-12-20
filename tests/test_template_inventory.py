"""Tests for the template inventory filters (playbooks/template-inventory.yaml).

    .venv/bin/python -m unittest discover -s tests
"""

import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "template_inventory", os.path.join(HERE, "..", "plugins", "filter", "template_inventory.py"))
ti = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ti)

REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"


def ok(stdout):
    return {"rc": 0, "stdout": stdout}


FAILED = {"rc": 1, "stdout": ""}


class Refusal(unittest.TestCase):
    def test_agent_developer_refused(self):
        self.assertIn("agent-developer", ti.template_inventory_refusal("agent-developer", []))

    def test_vm_in_refused_range(self):
        msg = ti.template_inventory_refusal("other", [118, 305, 310])
        self.assertIn("305, 310", msg)

    def test_edges_allowed(self):
        self.assertEqual(ti.template_inventory_refusal("home", [300, 311, 118]), "")

    def test_string_ids(self):
        self.assertNotEqual(ti.template_inventory_refusal("x", ["301"]), "")


class Row(unittest.TestCase):
    def raw(self, **over):
        raw = {
            "host": "home.nats", "vm_id": 118,
            "version": ok('{"nixosVersion": "26.05.20260918.cf9d2fb", "nixpkgsRevision": "%s"}' % REV),
            "channel_version": ok("26.05"),
            "channel_revision": ok(REV + "\n"),
            "channel_suffix": ok(".20260918.cf9d2fb"),
            "channels": ok("https://nixos.org/channels/nixos-26.05 nixos\n"),
            "state_version": ok('"26.05"'),
            "generation": ok("system-42-link"),
            "nixpkgs_json": FAILED,
            "state_version_nix": FAILED,
        }
        raw.update(over)
        return raw

    def test_full(self):
        row = ti.template_inventory_row(self.raw())
        self.assertEqual(row["release"], "26.05")
        self.assertEqual(row["revision"], REV)
        self.assertEqual(row["channel_revision"], REV)
        self.assertEqual(row["channels"], {"nixos": "https://nixos.org/channels/nixos-26.05"})
        self.assertEqual(row["state_version"], "26.05")
        self.assertEqual(row["generation"], "system-42-link")
        self.assertFalse(row["has_nixpkgs_json"])
        self.assertFalse(row["has_state_version_nix"])

    def test_missing_files_are_none(self):
        row = ti.template_inventory_row(self.raw(
            channel_revision=FAILED, channels=FAILED, state_version=FAILED, version=FAILED))
        self.assertIsNone(row["channel_revision"])
        self.assertEqual(row["channels"], {})
        self.assertIsNone(row["state_version"])
        self.assertIsNone(row["release"])

    def test_channel_without_name(self):
        row = ti.template_inventory_row(self.raw(
            channels=ok("https://nixos.org/channels/nixos-26.05\n")))
        self.assertEqual(row["channels"], {"nixos-26.05": "https://nixos.org/channels/nixos-26.05"})

    def test_version_not_json(self):
        row = ti.template_inventory_row(self.raw(version=ok("26.05.20260918.cf9d2fb (Yarara)")))
        self.assertEqual(row["release"], "26.05")
        self.assertIsNone(row["revision"])

    def test_generation_path(self):
        row = ti.template_inventory_row(self.raw(generation=ok("/nix/var/nix/profiles/system-7-link")))
        self.assertEqual(row["generation"], "system-7-link")

    def test_files_present(self):
        row = ti.template_inventory_row(self.raw(nixpkgs_json=ok(""), state_version_nix=ok("")))
        self.assertTrue(row["has_nixpkgs_json"])
        self.assertTrue(row["has_state_version_nix"])


class Table(unittest.TestCase):
    def test_sorted_and_short(self):
        rows = [
            {"host": "home.ws", "vm_id": 119, "nixos_version": "26.05.x", "revision": REV,
             "channel_revision": None, "channels": {}, "state_version": "26.05", "generation": "system-3-link"},
            {"host": "home.nats", "vm_id": 118, "nixos_version": None, "revision": None,
             "channel_revision": REV, "channels": {"nixos": "u"}, "state_version": None, "generation": None},
        ]
        lines = ti.template_inventory_table(rows).splitlines()
        self.assertTrue(lines[2].startswith("| home.nats | 118 | ? | `?` | `cf9d2fb` | u |"))
        self.assertIn("| home.ws | 119 | 26.05.x | `cf9d2fb` | `?` | none | 26.05 |", lines[3])


if __name__ == "__main__":
    unittest.main()
