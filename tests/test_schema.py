"""Tests for networks/schema/ and the settings check in
plugins/filter/network_config.py.

    .venv/bin/python -m unittest discover -s tests
"""

import json
import unittest

import yaml

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

SCHEMA_DIR = ROOT / "networks" / "schema"


def warnings(files):
    return nc.network_config_warnings(files, TEMPLATE_VM_ID, TEMPLATE_IP)


def errors(files):
    return nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)


def host(files, network, name):
    config = next(f["config"] for f in files if f["file"] == network)
    return next(h for h in config["hosts"] if h["name"] == name)


class SchemaFiles(unittest.TestCase):
    def test_one_per_host_type(self):
        self.assertEqual(sorted(p.stem for p in SCHEMA_DIR.glob("*.json")), sorted(nc.HOST_TYPES))

    def test_shape(self):
        for kind in nc.HOST_TYPES:
            schema = json.loads((SCHEMA_DIR / f"{kind}.json").read_text())
            self.assertEqual(schema["type"], "object", kind)
            self.assertIs(schema["additionalProperties"], False, kind)
            for key, prop in schema["properties"].items():
                self.assertIn("type", prop, f"{kind}.{key}")
                self.assertIn("description", prop, f"{kind}.{key}")

    def test_network_blocks(self):
        # The web UI's forms for blocks of network: (docs/plans/NETWORK-FEATURES-UI.md)
        # take the keys validation takes, and no others.
        dmz = nc.network_block_schema("dmz")
        self.assertEqual(set(dmz["properties"]), nc.DMZ_KEYS)
        self.assertEqual(set(dmz["properties"]["dhcp"]["properties"]), {"start", "end", "lease_time"})
        self.assertIs(dmz["additionalProperties"], False)
        for key, prop in dmz["properties"].items():
            self.assertIn("description", prop, f"dmz.{key}")
        self.assertIsNone(nc.network_block_schema("nothing"))

        security = nc.network_block_schema("security")
        props = security["properties"]
        self.assertEqual(set(props), nc.SECURITY_KEYS)
        self.assertEqual(props["strategy"]["enum"], list(nc.SECURITY_STRATEGIES))
        for key, keys, providers in (("administrative_identity", nc.ADMIN_IDENTITY_KEYS, nc.ADMIN_IDENTITY_PROVIDERS),
                                     ("secrets", nc.SECRETS_KEYS, nc.SECRETS_PROVIDERS),
                                     ("pki", nc.PKI_KEYS, nc.PKI_PROVIDERS)):
            self.assertEqual(set(props[key]["properties"]), keys, key)
            self.assertEqual(props[key]["properties"]["provider"]["enum"], list(providers), key)
            self.assertIs(props[key]["additionalProperties"], False, key)
        self.assertEqual(set(props["administrative_identity"]["properties"]["principals"]["properties"]),
                         set(nc.PRINCIPAL_USERS))
        self.assertIs(security["additionalProperties"], False)

    def test_vpn_keys(self):
        vpn = nc.settings_schema("router")["properties"]["vpn"]
        self.assertEqual(set(vpn["properties"]), nc.VPN_KEYS)
        peer = vpn["properties"]["peers"]["items"]
        self.assertEqual(set(peer["properties"]), nc.VPN_PEER_KEYS)
        self.assertEqual(vpn["properties"]["port"]["default"], nc.DEFAULT_VPN_PORT)
        for key, prop in [*vpn["properties"].items(), *peer["properties"].items()]:
            self.assertIn("description", prop, f"vpn.{key}")

    def test_form_keys(self):
        # The x- keys the web UI's forms read (ui/web/src/forms.tsx) must
        # point at things that exist.
        import re
        def walk(props, where):
            for key, prop in props.items():
                at = f"{where}.{key}"
                for other, value in (prop.get("x-visible-if") or {}).items():
                    self.assertIn(other, props, f"{at}: x-visible-if names {other}")
                    self.assertTrue(isinstance(value, bool) or value in (props[other].get("enum") or [value]), at)
                if "x-upstream" in prop:
                    self.assertIs(prop["x-upstream"], True, at)
                    self.assertIn("x-host-ref", prop, f"{at}: x-upstream widens an x-host-ref")
                if "x-host-ref" in prop:
                    ref = prop["x-host-ref"]
                    for kind in ref if isinstance(ref, list) else [ref]:
                        self.assertIn(kind, nc.HOST_TYPES, at)
                if prop.get("x-format") == "duration":
                    units = prop.get("x-units")
                    self.assertTrue(units, f"{at}: a duration needs x-units")
                    if prop.get("default"):
                        self.assertRegex(prop["default"], rf"^\d+({'|'.join(map(re.escape, units))})$", at)
                if "x-advanced" in prop:
                    self.assertIs(prop["x-advanced"], True, at)
                if "x-required" in prop:
                    self.assertIn(prop["x-required"], (True, "several"), at)
                    self.assertIn("x-host-ref", prop, f"{at}: x-required is for host references")
                if "x-suggest-from" in prop:
                    # Names from another list of names beside it, such as jupyter's local_users.
                    other = props.get(prop["x-suggest-from"])
                    self.assertIsNotNone(other, f"{at}: x-suggest-from names {prop['x-suggest-from']}")
                    self.assertEqual((other.get("items") or {}).get("type"), "string", f"{at}: x-suggest-from is a list of names")
                    self.assertEqual((prop.get("items") or {}).get("type"), "string", f"{at}: x-suggest-from is for lists of names")
                if "x-suggest" in prop:
                    self.assertIn(prop["x-suggest"], nc.FORM_SUGGESTIONS, at)
                    self.assertEqual((prop.get("items") or {}).get("type"), "string", f"{at}: x-suggest is for lists of names")
                walk(prop.get("properties") or {}, at)
                walk((prop.get("items") or {}).get("properties") or {}, f"{at}[]")
                for name, kind in ((prop.get("items") or {}).get("x-kinds") or {}).items():
                    walk(kind["properties"], f"{at}[{name}]")
        for kind in nc.HOST_TYPES:
            walk(nc.settings_schema(kind)["properties"], kind)

    def test_tool_kinds_match_the_deploy(self):
        """x-kinds on settings.tools (the web UI's tools form) has each kind
        workstation.py knows, with the keys it takes, the kind's own key
        first (docs/plans/GITHUB-TOOLS.md, decision 10)."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("ws_for_schema", ROOT / "plugins" / "filter" / "workstation.py")
        ws = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ws)
        kinds = nc.settings_schema("workstation")["properties"]["tools"]["items"]["x-kinds"]
        self.assertEqual(list(kinds), list(ws.KINDS))
        for name, kind in kinds.items():
            self.assertEqual(set(kind["properties"]), ws.TOOL_KEYS[name], name)
            self.assertEqual(next(iter(kind["properties"])), name, name)
            self.assertTrue(kind.get("label"), name)
            for key, prop in kind["properties"].items():
                self.assertIn("type", prop, f"{name}.{key}")
                self.assertIn("description", prop, f"{name}.{key}")

    def test_covers_every_role_default(self):
        # A setting added to a role's defaults must be added to its schema.
        for kind in nc.HOST_TYPES:
            defaults = yaml.safe_load((ROOT / "roles" / kind / "defaults" / "main.yml").read_text()) or {}
            keys = set(defaults.get(f"{kind}_settings_defaults") or {})
            schema = nc.settings_schema(kind)
            self.assertLessEqual(keys, set(schema["properties"]), kind)

    def test_defaults_match_their_schema(self):
        for kind in nc.HOST_TYPES:
            defaults = yaml.safe_load((ROOT / "roles" / kind / "defaults" / "main.yml").read_text()) or {}
            values = defaults.get(f"{kind}_settings_defaults") or {}
            self.assertEqual(nc.schema_problems(nc.settings_schema(kind), values, "settings"), [], kind)


class SettingsCheck(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()

    def test_fixtures_are_clean(self):
        self.assertEqual([w for w in warnings(self.files) if "settings" in w], [])

    def test_unknown_setting(self):
        host(self.files, "lab", "postgres")["settings"]["prot"] = 5433
        found = warnings(self.files)
        known = ", ".join(sorted(nc.settings_schema("postgres")["properties"]))
        self.assertIn("host postgres (network lab): settings.prot isn't a known setting, so it's ignored. "
                      f"Known: {known}.", found)
        self.assertEqual(errors(self.files), [])  # a warning: deploys still go ahead

    def test_wrong_type_and_range(self):
        settings = host(self.files, "lab", "postgres").setdefault("settings", {})
        settings.update(port="5432", version=15)
        found = [w for w in warnings(self.files) if "settings." in w]
        self.assertTrue(any("settings.port should be a whole number, not '5432'" in w for w in found), found)
        self.assertTrue(any("settings.version should be one of 16, 17, 18, not 15" in w for w in found), found)

    def test_nested(self):
        settings = host(self.files, "lab", "router")["settings"]
        settings["vpn"] = {"cidr": "10.201.0.0/24", "peers": [{"name": "laptop", "ip": "10.201.0.2", "key": "x"}]}
        # vpn is checked by the checker itself, as errors; not twice.
        self.assertFalse(any("settings.vpn" in w for w in warnings(self.files)))
        self.assertTrue(any("settings.vpn.peers" in e or "key" in e for e in errors(self.files)))

    def test_no_settings_is_fine(self):
        host(self.files, "lab", "postgres").pop("settings", None)
        self.assertFalse(any("settings" in w for w in warnings(self.files)))


class SchemaProblems(unittest.TestCase):
    SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
        "a": {"type": ["integer", "string"]},
        "b": {"type": "array", "items": {"type": "string"}},
        "c": {"type": "boolean"},
        "d": {"type": "integer", "minimum": 1, "maximum": 9},
    }}

    def test_cases(self):
        p = lambda v: nc.schema_problems(self.SCHEMA, v, "settings")
        self.assertEqual(p({"a": 1, "b": ["x"], "c": True, "d": 5}), [])
        self.assertEqual(p({"a": ""}), [])
        self.assertEqual(p({"a": True}), ["settings.a should be a whole number or text, not True."])
        self.assertEqual(p({"b": ["x", 2]}), ["settings.b[1] should be text, not 2."])
        self.assertEqual(p({"c": "yes"}), ["settings.c should be true or false, not 'yes'."])
        self.assertEqual(p({"d": 0}), ["settings.d should be at least 1, not 0."])
        self.assertEqual(p({"d": 10}), ["settings.d should be at most 9, not 10."])
        self.assertEqual(p({"x": 1}), ["settings.x isn't a known setting, so it's ignored. Known: a, b, c, d."])
        self.assertEqual(nc.schema_problems(self.SCHEMA, {"c": "no"}, "settings", skip={"c"}), [])


if __name__ == "__main__":
    unittest.main()
