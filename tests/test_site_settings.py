"""Tests for the code's defaults (proxmox/defaults.yaml) and the site
files' schemas (proxmox/schema/), docs/plans/NIXOS-TEMPLATES.md 3.1.

    .venv/bin/python -m unittest tests.test_site_settings
"""

import json
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "proxmox" / "schema"
DEFAULTS = yaml.safe_load((ROOT / "proxmox" / "defaults.yaml").read_text())
PROXMOX = json.loads((SCHEMA_DIR / "site-proxmox.json").read_text())
TEMPLATES = json.loads((SCHEMA_DIR / "site-templates.json").read_text())

TYPES = {"string": str, "integer": int, "boolean": bool, "object": dict, "array": list}

# Today's proxmox/vars.yaml key for each default that replaces one (3.1's
# mapping). The values must match, so moving to the defaults changes
# nothing.
FROM_VARS = {
    "api_user": "proxmox_api_user", "api_token_id": "proxmox_api_token_id",
    "validate_certs": "proxmox_validate_certs", "iso_storage": "iso_storage",
    "cores": "template_cores", "memory_mb": "template_memory_mb", "cpu_type": "vm_cpu_type",
    "disk_size_gb": "template_disk_size_gb", "disk_storage": "template_disk_storage",
    "cloudinit_storage": "template_cloudinit_storage", "home_bridge": "network_bridge",
    "isolated_bridge": "isolated_bridge", "install_disk": "install_disk",
}


def walk(schema, where="$"):
    """Every (where, schema) in a schema, objects' properties and maps too."""
    yield where, schema
    for key, sub in (schema.get("properties") or {}).items():
        yield from walk(sub, f"{where}.{key}")
    if isinstance(schema.get("additionalProperties"), dict):
        yield from walk(schema["additionalProperties"], f"{where}.*")


class Schemas(unittest.TestCase):
    def test_every_object_is_closed_and_described(self):
        for schema in (PROXMOX, TEMPLATES):
            for where, sub in walk(schema):
                if where != "$":
                    self.assertTrue(sub.get("description"), f"{schema['title']} {where} has no description")
                if sub.get("type") == "object":
                    self.assertIn("additionalProperties", sub, f"{schema['title']} {where} must close its keys")

    def test_required_keys_exist(self):
        for schema in (PROXMOX, TEMPLATES):
            for where, sub in walk(schema):
                for key in sub.get("required") or []:
                    self.assertIn(key, sub.get("properties") or {}, f"{schema['title']} {where} requires {key}")

    def test_cpu_types_match_the_checks(self):
        import sys
        sys.path.insert(0, str(ROOT / "plugins" / "filter"))
        import network_config
        self.assertEqual(tuple(PROXMOX["properties"]["cpu_type"]["enum"]), network_config.CPU_TYPES)
        self.assertEqual(TEMPLATES["properties"]["templates"]["additionalProperties"]["properties"]["cpu_type"]["enum"],
                         list(network_config.CPU_TYPES))


class Defaults(unittest.TestCase):
    def test_every_default_is_a_known_key_of_the_right_type(self):
        props = PROXMOX["properties"]
        for key, value in DEFAULTS.items():
            self.assertIn(key, props, f"defaults.yaml: {key} isn't in site-proxmox.json")
            self.assertIsInstance(value, TYPES[props[key]["type"]], key)
            if "enum" in props[key]:
                self.assertIn(value, props[key]["enum"], key)
        for key, value in DEFAULTS["template_build"].items():
            self.assertIn(key, props["template_build"]["properties"])

    def test_no_default_for_what_a_site_must_give(self):
        for key in PROXMOX["required"]:
            if key != "template_build":
                self.assertNotIn(key, DEFAULTS)
        for key in PROXMOX["properties"]["template_build"]["required"]:
            self.assertNotIn(key, DEFAULTS["template_build"])

    def test_defaults_match_todays_vars(self):
        path = ROOT / "proxmox" / "vars.yaml"
        if not path.is_file():
            self.skipTest("proxmox/vars.yaml is gone (F5.6)")
        old = yaml.safe_load(path.read_text())
        for key, old_key in FROM_VARS.items():
            self.assertEqual(DEFAULTS[key], old[old_key], f"{key} (was {old_key})")
        self.assertEqual(DEFAULTS["template_build"]["prefix_length"], old["network_prefix_length"])


if __name__ == "__main__":
    unittest.main()
