"""Tests for plugins/filter/nixos_templates.py (docs/plans/completed/NIXOS-TEMPLATES.md, F5.1).

    .venv/bin/python -m unittest tests.test_nixos_templates
"""

import datetime
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixlab_settings  # noqa: E402
import nixos_templates as nt  # noqa: E402

PIN = {"branch": "nixos-26.05", "rev": "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49",
       "narHash": "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk=", "date": "2026-09-18"}
TEMPLATES = {"default": "nixos-2605", "templates": {
    "nixos-2605": {"release": "26.05", "nixpkgs": PIN, "vm_id": 110, "vm_name": "nixos-template"},
    "nixos-2611": {"release": "26.11", "nixpkgs": dict(PIN, branch="nixos-26.11"), "vm_id": 9011,
                   "cores": 4, "eol": "2027-07-15"},
}}
VALUES = {"cores": 2, "memory_mb": 4096, "disk_size_gb": 20, "disk_storage": "local-lvm",
          "cloudinit_storage": "local-lvm", "cpu_type": "x86-64-v2-AES"}


class Resolve(unittest.TestCase):
    def test_default_with_the_sites_values(self):
        t = nt.resolve(TEMPLATES, VALUES)
        self.assertEqual((t["name"], t["release"], t["vm_id"], t["vm_name"]), ("nixos-2605", "26.05", 110, "nixos-template"))
        self.assertEqual((t["cores"], t["memory_mb"], t["cpu_type"]), (2, 4096, "x86-64-v2-AES"))
        self.assertEqual(t["eol"], "2026-12-31")
        self.assertEqual(t["nixpkgs"]["rev"], PIN["rev"])

    def test_a_templates_own_values_win(self):
        t = nt.resolve(TEMPLATES, VALUES, "nixos-2611")
        self.assertEqual((t["cores"], t["memory_mb"]), (4, 4096))
        self.assertEqual(t["vm_name"], "nixos-2611")  # defaults to the name
        self.assertEqual(t["eol"], "2027-07-15")  # the override

    def test_unknown_name_lists_the_declared(self):
        with self.assertRaises(nt.TemplateError) as caught:
            nt.resolve(TEMPLATES, VALUES, "nixos-2711")
        self.assertIn("Declared: nixos-2605, nixos-2611", str(caught.exception))

    def test_no_templates(self):
        with self.assertRaises(nt.TemplateError):
            nt.resolve(None, VALUES)

    def test_filter_from_this_sites_files(self):
        """networks/site/templates.yaml declares VM 110 as nixos-2605."""
        loaded = nixlab_settings.load(str(ROOT), str(ROOT / "networks"))
        t = nt.nixlab_template(loaded)
        self.assertEqual((t["name"], t["vm_id"], t["vm_name"], t["release"]), ("nixos-2605", 110, "nixos-template", "26.05"))
        self.assertEqual(t["cores"], loaded["values"]["cores"])


class Releases(unittest.TestCase):
    def test_order_and_steps(self):
        self.assertEqual(nt.release_steps("26.05", "26.11"), 1)
        self.assertEqual(nt.release_steps("26.11", "27.05"), 1)
        self.assertEqual(nt.release_steps("26.05", "27.05"), 2)
        self.assertEqual(nt.release_steps("26.05", "26.05"), 0)
        self.assertEqual(nt.release_steps("26.11", "26.05"), -1)
        self.assertLess(nt.release_key("26.11"), nt.release_key("27.05"))

    def test_not_a_release(self):
        for bad in ("26.04", "unstable", "2605", ""):
            with self.assertRaises(ValueError):
                nt.release_key(bad)

    def test_eol_rule_and_override(self):
        self.assertEqual(nt.release_eol("26.05"), "2026-12-31")
        self.assertEqual(nt.release_eol("26.11"), "2027-06-30")
        self.assertEqual(nt.release_eol("26.11", "2027-07-15"), "2027-07-15")
        self.assertEqual(nt.release_eol_days("26.05", datetime.date(2026, 12, 20)), 11)
        self.assertEqual(nt.release_eol_days("26.05", datetime.date(2027, 1, 1)), -1)


class Errors(unittest.TestCase):
    def test_good(self):
        self.assertEqual(nt.template_errors(TEMPLATES, {118: "home.nats"}, {"nats": "home.nats"}), [])

    def test_default_must_be_declared(self):
        e = nt.template_errors(dict(TEMPLATES, default="nope"))
        self.assertTrue(any("default 'nope' isn't one of its templates" in x for x in e), e)

    def test_ids_and_names_unique_and_clear_of_hosts(self):
        t = {"default": "a", "templates": {"a": {"release": "26.05", "vm_id": 9000},
                                            "b": {"release": "26.05", "vm_id": 9000, "vm_name": "a"}}}
        e = " ".join(nt.template_errors(t, {9000: "home.x"}, {"a": "home.a"}))
        for words in ("b and a have the same vm_id 9000",
                      "same VM name a", "vm_id 9000 is host home.x's", "VM name a is host home.a's"):
            self.assertIn(words, e)

    def test_clear_of_the_scratch_ids(self):
        scratch = {"template_build_vm_id": 998, "template_check_vm_id": 999}
        self.assertEqual(nt.template_errors(TEMPLATES, scratch_vm_ids=scratch), [])
        t = {"default": "a", "templates": {"a": {"release": "26.05", "vm_id": 999}}}
        e = nt.template_errors(t, scratch_vm_ids=scratch)
        self.assertEqual(len(e), 1, e)
        self.assertIn("a's vm_id 999 is the scratch ID template_check_vm_id", e[0])

    def test_scratch_ids_differ(self):
        self.assertEqual(nt.scratch_errors({"template_build_vm_id": 998, "template_check_vm_id": 999}), [])
        e = nt.scratch_errors({"template_build_vm_id": 999, "template_check_vm_id": 999})
        self.assertEqual(len(e), 1, e)
        self.assertIn("template_build_vm_id and template_check_vm_id are both 999", e[0])

    def test_branch_matches_release(self):
        t = {"default": "a", "templates": {"a": {"release": "26.11", "vm_id": 9000, "nixpkgs": PIN}}}
        self.assertTrue(any("isn't release 26.11's" in x for x in nt.template_errors(t)))


if __name__ == "__main__":
    unittest.main()
