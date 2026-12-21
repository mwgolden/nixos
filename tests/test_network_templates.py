"""Tests for template: in the network files (docs/plans/NIXOS-TEMPLATES.md,
3.3 and 3.7): the validator's checks and the inventory's vm.template.

    .venv/bin/python -m unittest discover -s tests -p test_network_templates.py
"""

import copy
import importlib.util
import pathlib
import unittest

import yaml

from site_fixture import BUILD_ADDRESS, TEMPLATES

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
spec = importlib.util.spec_from_file_location("network_config", ROOT / "plugins" / "filter" / "network_config.py")
nc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nc)


def two_templates():
    """The fixture's templates plus nixos-2611 at VM 9011."""
    templates = copy.deepcopy(TEMPLATES)
    templates["templates"]["nixos-2611"] = {
        "release": "26.11", "vm_id": 9011, "vm_name": "nixos-2611",
        "nixpkgs": {"branch": "nixos-26.11", "rev": "a" * 40,
                    "narHash": "sha256-" + "A" * 43 + "=", "date": "2026-12-15"}}
    return templates


class TemplateKey(unittest.TestCase):
    def setUp(self):
        self.files = [{"file": p.stem, "config": yaml.safe_load(p.read_text())}
                      for p in sorted(FIXTURES.glob("*.yaml"))]
        self.templates = two_templates()

    def network(self, name):
        return next(f["config"] for f in self.files if f["file"] == name)

    def host(self, network, name):
        return next(h for h in self.network(network)["hosts"] if h["name"] == name)

    def errors(self, templates="declared"):
        templates = self.templates if templates == "declared" else templates
        return nc.network_config_errors(self.files, templates, BUILD_ADDRESS)

    def test_fixtures_are_valid_with_templates(self):
        self.assertEqual(self.errors(), [])

    def test_a_declared_template_on_a_host_and_a_network(self):
        self.network("lab")["network"]["template"] = "nixos-2611"
        self.host("lab", "postgres")["template"] = "nixos-2605"
        self.assertEqual(self.errors(), [])

    def test_an_unknown_template_lists_the_declared_ones(self):
        self.host("lab", "postgres")["template"] = "nixos-2511"
        found = self.errors()
        self.assertEqual(len(found), 1, found)
        self.assertIn("host postgres (network lab)", found[0])
        self.assertIn("'nixos-2511' isn't a template in site/templates.yaml", found[0])
        self.assertIn("Declared: nixos-2605, nixos-2611.", found[0])

    def test_an_unknown_template_on_a_network(self):
        self.network("lab")["network"]["template"] = "nope"
        found = self.errors()
        self.assertEqual(len(found), 1, found)
        self.assertIn("networks/lab.yaml: network.template 'nope'", found[0])

    def test_a_template_name_must_be_a_name(self):
        for value in (26.05, "Nixos", "", None, ["nixos-2605"]):
            with self.subTest(value=value):
                self.host("lab", "postgres")["template"] = value
                found = self.errors()
                self.assertEqual(len(found), 1, found)
                self.assertIn("template must be a template's name", found[0])

    def test_without_declared_templates_only_the_form_is_checked(self):
        # Callers that pass only VM IDs (as before templates had names).
        self.host("lab", "postgres")["template"] = "anything"
        self.assertEqual(self.errors(templates=[110]), [])
        self.host("lab", "postgres")["template"] = "Bad Name"
        self.assertEqual(len(self.errors(templates=[110])), 1)

    def test_every_template_id_is_refused_as_a_host_id(self):
        self.host("lab", "postgres")["vm_id"] = 9011
        found = self.errors()
        self.assertEqual(len(found), 1, found)
        self.assertIn("vm_id 9011 is the template's ID", found[0])

    def test_a_scratch_id_is_refused_as_a_host_id(self):
        scratch = {"template_build_vm_id": 998, "template_check_vm_id": 999}
        self.assertEqual(nc.network_config_errors(self.files, self.templates, BUILD_ADDRESS, None, scratch), [])
        for vm_id, key in ((998, "template_build_vm_id"), (999, "template_check_vm_id")):
            with self.subTest(vm_id=vm_id):
                self.host("lab", "postgres")["vm_id"] = vm_id
                found = nc.network_config_errors(self.files, self.templates, BUILD_ADDRESS, None, scratch)
                self.assertEqual(len(found), 1, found)
                self.assertIn(f"vm_id {vm_id} is {key} in the site's settings", found[0])

    def test_a_host_cant_have_a_templates_vm_name(self):
        self.host("lab", "postgres")["name"] = "nixos-template"
        found = [e for e in self.errors() if "VM name" in e]
        self.assertEqual(len(found), 1, found)
        self.assertIn("'nixos-template' is template nixos-2605's VM name in Proxmox", found[0])

    def test_warnings_take_the_templates_too(self):
        self.host("lab", "postgres")["template"] = "nixos-2611"
        nc.network_config_warnings(self.files, self.templates, BUILD_ADDRESS)


class Inventory(unittest.TestCase):
    def configs(self):
        return {p.stem: yaml.safe_load(p.read_text()) for p in sorted(FIXTURES.glob("*.yaml"))}

    def test_host_then_network_then_default(self):
        configs = self.configs()
        configs["lab"]["network"]["template"] = "nixos-2611"
        web = next(h for h in configs["lab"]["hosts"] if h["name"] == "postgres")
        web["template"] = "nixos-2605"
        hosts = nc.network_config_inventory(configs)["hosts"]
        self.assertEqual(hosts["lab.postgres"]["template"], "nixos-2605")
        others = [h for i, h in hosts.items() if i.startswith("lab.") and i != "lab.postgres"]
        self.assertTrue(others)
        self.assertEqual({h["template"] for h in others}, {"nixos-2611"})
        self.assertEqual({h["template"] for i, h in hosts.items() if i.startswith("home.")}, {None})


if __name__ == "__main__":
    unittest.main()
