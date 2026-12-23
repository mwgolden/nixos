"""Tests for the code's defaults (proxmox/defaults.yaml) and the site
files' schemas (proxmox/schema/), docs/plans/completed/NIXOS-TEMPLATES.md 3.1.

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
# proxmox/vars.yaml as it was before story F5.6, for site-settings-init.
OLD_VARS_FILE = ROOT / "tests" / "fixtures" / "old-vars.yaml"
OLD_VARS = yaml.safe_load(OLD_VARS_FILE.read_text())


def todays_values(loaded):
    """What the old vars.yaml called each value, from loaded settings: the
    site files must give what it gave."""
    import nixos_templates
    values, build = loaded["values"], loaded["values"]["template_build"]
    template = nixos_templates.nixlab_template(loaded)
    return dict(loaded["names"], template_vm_id=template["vm_id"], template_vm_name=template["vm_name"],
                template_memory_mb=values["memory_mb"], template_cores=values["cores"], vm_cpu_type=values["cpu_type"],
                template_disk_size_gb=values["disk_size_gb"], template_disk_storage=values["disk_storage"],
                template_cloudinit_storage=values["cloudinit_storage"], network_bridge=values["home_bridge"],
                template_ip=build["address"], network_prefix_length=build["prefix_length"],
                network_gateway=build["gateway"], network_nameserver=build["nameserver"])

# The old proxmox/vars.yaml's key for each default that replaces one (3.1's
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
        old = OLD_VARS
        for key, old_key in FROM_VARS.items():
            self.assertEqual(DEFAULTS[key], old[old_key], f"{key} (was {old_key})")
        self.assertEqual(DEFAULTS["template_build"]["prefix_length"], old["network_prefix_length"])


if __name__ == "__main__":
    unittest.main()


import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402

sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixlab_settings as ns  # noqa: E402

SITE = {"api_host": "pve.example", "node": "pve1",
        "template_build": {"address": "10.0.0.10", "gateway": "10.0.0.1"}}
REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"
TEMPLATES_DATA = {"default": "nixos-2605", "templates": {"nixos-2605": {
    "release": "26.05", "vm_id": 110, "vm_name": "nixos-template",
    "nixpkgs": {"branch": "nixos-26.05", "rev": REV, "narHash": "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk=",
                "date": "2026-09-18"}}}}


class Loader(unittest.TestCase):
    """plugins/filter/nixlab_settings.py (F3.2)."""

    def setUp(self):
        self.code = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.code)
        (self.code / "proxmox" / "schema").mkdir(parents=True)
        shutil.copy(ROOT / "proxmox" / "defaults.yaml", self.code / "proxmox" / "defaults.yaml")
        shutil.copy(SCHEMA_DIR / "site-proxmox.json", self.code / "proxmox" / "schema" / "site-proxmox.json")
        self.site_dir = self.code / "networks"
        (self.site_dir / "site").mkdir(parents=True)

    def write(self, data, name="proxmox.yaml"):
        (self.site_dir / "site" / name).write_text(yaml.safe_dump(data))

    def load(self):
        return ns.load(str(self.code), str(self.site_dir))

    def test_templates_file_required_with_the_site_file(self):
        self.write(SITE)
        errors = self.load()["errors"]
        self.assertTrue(any("site/templates.yaml is missing" in e for e in errors), errors)
        self.write({"default": "nope", "templates": {}}, "templates.yaml")
        self.assertTrue(any("default must name one of its templates" in e for e in self.load()["errors"]))

    def test_scratch_ids_default_and_must_be_clear(self):
        # F6.2: no template on a scratch ID, the two scratch IDs differ, and
        # templates don't share IDs or VM names (docs/plans/completed/NIXOS-TEMPLATES.md, 3.7, 3.11).
        self.write(SITE)
        self.write(TEMPLATES_DATA, "templates.yaml")
        loaded = self.load()
        self.assertEqual(loaded["errors"], [])
        self.assertEqual(ns.scratch_vm_ids(loaded), {"template_build_vm_id": 998, "template_check_vm_id": 999})
        self.write(dict(SITE, template_check_vm_id=998))
        self.assertTrue(any("template_build_vm_id and template_check_vm_id are both 998" in e
                            for e in self.load()["errors"]))
        self.write(dict(SITE, template_build_vm_id=110))
        self.assertTrue(any("nixos-2605's vm_id 110 is the scratch ID template_build_vm_id" in e
                            for e in self.load()["errors"]))
        self.write(SITE)
        pin = dict(TEMPLATES_DATA["templates"]["nixos-2605"]["nixpkgs"], branch="nixos-26.11")
        second = {"release": "26.11", "vm_id": 110, "vm_name": "nixos-template", "nixpkgs": pin}
        self.write({"default": "nixos-2605", "templates": dict(TEMPLATES_DATA["templates"], **{"nixos-2611": second})},
                   "templates.yaml")
        errors = " ".join(self.load()["errors"])
        self.assertIn("have the same vm_id 110", errors)
        self.assertIn("have the same VM name nixos-template", errors)

    def test_layers_merge_key_by_key_with_sources(self):
        self.write(TEMPLATES_DATA, "templates.yaml")
        self.write(dict(SITE, cores=4))
        got = self.load()
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["values"]["cores"], 4)
        self.assertEqual(got["sources"]["cores"], "site")
        self.assertEqual(got["values"]["memory_mb"], 4096)
        self.assertEqual(got["sources"]["memory_mb"], "default")
        # One level down: the site's address and gateway, the default prefix.
        self.assertEqual(got["values"]["template_build"],
                         {"prefix_length": 24, "address": "10.0.0.10", "gateway": "10.0.0.1",
                          "nameserver": "10.0.0.1"})  # the DNS server defaults to the gateway
        self.assertEqual(got["sources"]["template_build.prefix_length"], "default")
        self.assertEqual(got["sources"]["template_build.address"], "site")

    def test_missing_required_key_names_the_file(self):
        self.write(TEMPLATES_DATA, "templates.yaml")
        self.write({"api_host": "pve.example", "template_build": {"address": "10.0.0.10"}})
        errors = self.load()["errors"]
        self.assertTrue(any(e.startswith("site/proxmox.yaml: node is required") for e in errors), errors)
        self.assertTrue(any("site/proxmox.yaml: template_build.gateway is required" in e for e in errors), errors)

    def test_unknown_key_refused(self):
        self.write(TEMPLATES_DATA, "templates.yaml")
        self.write(dict(SITE, proxmox_node="x"))
        self.assertTrue(any("site/proxmox.yaml: proxmox_node isn't a known setting" in e for e in self.load()["errors"]))

    def test_wrong_values(self):
        self.write(TEMPLATES_DATA, "templates.yaml")
        self.write(dict(SITE, cores="2", cpu_type="kvm64", template_build={"address": "10.0.0.300", "gateway": "10.0.0.1"}))
        errors = " ".join(self.load()["errors"])
        for words in ("cores should be a whole number", "cpu_type should be one of", "'10.0.0.300' isn't an IPv4"):
            self.assertIn(words, errors)

    def test_not_a_mapping_and_bad_yaml(self):
        (self.site_dir / "site" / "proxmox.yaml").write_text("- a list\n")
        self.assertTrue(any("must be a mapping" in e for e in self.load()["errors"]))
        (self.site_dir / "site" / "proxmox.yaml").write_text("a: [unclosed\n")
        self.assertTrue(any("isn't valid YAML" in e for e in self.load()["errors"]))

    def test_names_and_values_from_the_site_files(self):
        self.write(SITE)
        self.write(TEMPLATES_DATA, "templates.yaml")
        got = self.load()
        self.assertEqual(got["names"], {"proxmox_api_host": "pve.example", "proxmox_api_user": "ansible@pve",
                                        "proxmox_api_token_id": "automation", "proxmox_validate_certs": False,
                                        "proxmox_node": "pve1", "iso_storage": "local", "isolated_bridge": "vmbr1",
                                        "install_disk": "/dev/sda"})
        old = todays_values(got)
        self.assertEqual((old["template_vm_id"], old["template_vm_name"]), (110, "nixos-template"))
        self.assertEqual((old["template_ip"], old["network_prefix_length"], old["network_gateway"]),
                         ("10.0.0.10", 24, "10.0.0.1"))
        # The nameserver defaults to the gateway.
        self.assertEqual(old["network_nameserver"], "10.0.0.1")
        self.assertEqual(old["vm_cpu_type"], "x86-64-v2-AES")
        self.assertTrue(got["files"]["templates"].endswith("site/templates.yaml"))

    def test_vm_name_defaults_to_the_template_name(self):
        self.write(SITE)
        t = yaml.safe_load(yaml.safe_dump(TEMPLATES_DATA))
        del t["templates"]["nixos-2605"]["vm_name"]
        self.write(t, "templates.yaml")
        self.assertEqual(todays_values(self.load())["template_vm_name"], "nixos-2605")

    def test_no_site_files_no_fallback(self):
        """A vars.yaml in the code is never read any more (F5.6)."""
        shutil.copy(OLD_VARS_FILE, self.code / "proxmox" / "vars.yaml")
        errors = self.load()["errors"]
        self.assertEqual(len(errors), 1)
        self.assertIn("site/proxmox.yaml is missing", errors[0])
        self.assertIn("install-home-core.sh", errors[0])
        self.assertIn("scripts/site-settings-init --from", errors[0])

    def test_real_files_give_what_vars_yaml_gave(self):
        """This checkout's networks/site/ gives exactly what the old
        proxmox/vars.yaml gave the playbooks."""
        got = ns.load(str(ROOT), str(ROOT / "networks"))
        self.assertEqual(got["errors"], [])
        self.assertEqual({k: todays_values(got)[k] for k in OLD_VARS}, OLD_VARS)


class SchemaSubset(unittest.TestCase):
    def test_templates_schema(self):
        schema = TEMPLATES_SCHEMA = json.loads((SCHEMA_DIR / "site-templates.json").read_text())
        self.assertEqual(ns.schema_problems(TEMPLATES_SCHEMA, TEMPLATES_DATA, "t:"), [])
        bad = yaml.safe_load(yaml.safe_dump(TEMPLATES_DATA))
        bad["templates"]["Nixos.26"] = bad["templates"].pop("nixos-2605")
        bad["templates"]["Nixos.26"]["release"] = "26.04"
        del bad["templates"]["Nixos.26"]["nixpkgs"]["narHash"]
        problems = " ".join(ns.schema_problems(schema, bad, "t:"))
        for words in ("the name 'Nixos.26' isn't in the right form", "release '26.04' isn't in the right form",
                      "nixpkgs.narHash is required"):
            self.assertIn(words, problems)


class SiteFolderIsNotANetwork(unittest.TestCase):
    """Only top-level *.yaml files are network files (F4.1)."""

    def test_playbooks_find_only_top_level_files(self):
        tasks = yaml.safe_load((ROOT / "roles" / "network_config" / "tasks" / "main.yml").read_text())
        find = next(t for t in tasks if t.get("name") == "Find the network files")["ansible.builtin.find"]
        self.assertNotIn("recurse", find)  # ansible.builtin.find doesn't recurse by default
        self.assertEqual(find["patterns"], "*.yaml")

    def test_ui_lists_only_top_level_files(self):
        sys.path.insert(0, str(ROOT))
        from ui.server.networks import Networks
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        shutil.copytree(ROOT / "tests" / "fixtures" / "networks", root / "networks")
        (root / "networks" / "site").mkdir(exist_ok=True)
        (root / "networks" / "site" / "proxmox.yaml").write_text("api_host: x\n")
        (root / "networks" / "site" / "templates.yaml").write_text("default: x\n")
        (root / "proxmox").mkdir()
        (root / "plugins").symlink_to(ROOT / "plugins")
        names = Networks(root).names()
        self.assertEqual(names, sorted(p.stem for p in (ROOT / "tests" / "fixtures" / "networks").glob("*.yaml")))
        self.assertNotIn("proxmox", names)
        self.assertNotIn("templates", names)


sys.path.insert(0, str(ROOT / "scripts"))
import site_settings_init as ssi  # noqa: E402


class SiteSettingsInit(unittest.TestCase):
    """scripts/site-settings-init (F4.3)."""

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.out = []

    def run_init(self):
        return ssi.write(str(ROOT), str(self.folder), out=self.out.append, vars_path=str(OLD_VARS_FILE))

    def test_writes_only_what_differs_from_the_defaults(self):
        old = OLD_VARS
        site = ssi.site_proxmox(old, DEFAULTS)
        self.assertEqual(site, {"api_host": old["proxmox_api_host"], "node": old["proxmox_node"],
                                "template_build": {"address": old["template_ip"], "gateway": old["network_gateway"]}})

    def test_a_changed_default_is_kept(self):
        old = dict(OLD_VARS)
        old.update(template_cores=4, network_nameserver="192.168.1.53")
        site = ssi.site_proxmox(old, DEFAULTS)
        self.assertEqual(site["cores"], 4)
        self.assertEqual(site["template_build"]["nameserver"], "192.168.1.53")

    def test_template_from_flake_lock(self):
        old = OLD_VARS
        lock = json.loads((ROOT / "flake.lock").read_text())
        data = ssi.site_templates(old, lock)
        self.assertEqual(data["default"], "nixos-2605")
        t = data["templates"]["nixos-2605"]
        self.assertEqual((t["release"], t["vm_id"], t["vm_name"]), ("26.05", old["template_vm_id"], old["template_vm_name"]))
        self.assertEqual(t["nixpkgs"]["rev"], lock["nodes"]["nixpkgs"]["locked"]["rev"])
        self.assertEqual(t["nixpkgs"]["date"], "2026-09-18")  # the commit's UTC date (phase 0)

    def test_the_files_give_todays_values(self):
        self.assertEqual(self.run_init(), 0, self.out)
        got = ns.load(str(ROOT), str(self.folder))
        self.assertEqual(got["errors"], [])
        self.assertTrue(got["files"]["site"].endswith("site/proxmox.yaml"))
        self.assertEqual({k: todays_values(got)[k] for k in OLD_VARS}, OLD_VARS)

    def test_from_the_command_line(self):
        import subprocess
        got = subprocess.run([sys.executable, str(ROOT / "scripts" / "site_settings_init.py"), "--from",
                              str(OLD_VARS_FILE), str(self.folder)], capture_output=True, text=True)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual((self.folder / "site" / "proxmox.yaml").read_text(),
                         (ROOT / "networks" / "site" / "proxmox.yaml").read_text())
        got = subprocess.run([sys.executable, str(ROOT / "scripts" / "site_settings_init.py"), str(self.folder)],
                             capture_output=True, text=True)
        self.assertEqual(got.returncode, 2)
        self.assertIn("pass --from", got.stderr)

    def test_running_twice_changes_nothing(self):
        self.run_init()
        before = {p.name: p.read_text() for p in (self.folder / "site").iterdir()}
        self.assertEqual(self.run_init(), 0)
        self.assertEqual({p.name: p.read_text() for p in (self.folder / "site").iterdir()}, before)
        self.assertTrue(any("unchanged" in line for line in self.out))

    def test_never_overwrites_a_file_that_differs(self):
        (self.folder / "site").mkdir()
        (self.folder / "site" / "proxmox.yaml").write_text("api_host: mine\n")
        self.assertEqual(self.run_init(), 1)
        self.assertEqual((self.folder / "site" / "proxmox.yaml").read_text(), "api_host: mine\n")
        self.assertTrue(any("left alone" in line for line in self.out))

    def test_never_commits(self):
        text = (ROOT / "scripts" / "site_settings_init.py").read_text()
        self.assertNotIn("subprocess", text)


class InstallerEnv(unittest.TestCase):
    """The installer's address from the settings (F4.5)."""

    def test_exports_todays_address(self):
        loaded = ns.load(str(ROOT), str(ROOT / "networks"))
        old = OLD_VARS
        self.assertEqual(ns.installer_env(loaded),
                         f"export NIXOS_INSTALLER_ADDRESS={old['template_ip']}\n"
                         f"export NIXOS_INSTALLER_PREFIX_LENGTH={old['network_prefix_length']}\n"
                         f"export NIXOS_INSTALLER_GATEWAY={old['network_gateway']}\n"
                         f"export NIXOS_INSTALLER_NAMESERVER={old['network_nameserver']}\n")

    def test_command_line(self):
        import subprocess
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        ssi.write(str(ROOT), str(folder), out=lambda line: None, vars_path=str(OLD_VARS_FILE))
        text = (folder / "site" / "proxmox.yaml").read_text().replace("192.168.1.10", "192.168.1.77")
        (folder / "site" / "proxmox.yaml").write_text(text)
        got = subprocess.run([sys.executable, str(ROOT / "plugins" / "filter" / "nixlab_settings.py"),
                              "installer-env", str(folder)], capture_output=True, text=True)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertIn("export NIXOS_INSTALLER_ADDRESS=192.168.1.77\n", got.stdout)
        (folder / "site" / "proxmox.yaml").write_text("api_host: x\n")
        got = subprocess.run([sys.executable, str(ROOT / "plugins" / "filter" / "nixlab_settings.py"),
                              "installer-env", str(folder)], capture_output=True, text=True)
        self.assertEqual((got.returncode, got.stdout), (1, ""))
        self.assertIn("node is required", got.stderr)

    def test_site_dir_found_as_the_playbooks_do(self):
        code = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, code)
        self.assertEqual(ns.site_dir(str(code), {}), str(code / "networks"))
        self.assertEqual(ns.site_dir(str(code), {"NIXLAB_NETWORKS_DIR": "other"}), str(code / "other"))
        (code / "releases").mkdir()
        (code / "releases" / "selected").symlink_to(code)
        self.assertEqual(ns.site_dir(str(code), {"NIXLAB_NETWORKS_DIR": "other"}), str(code / "releases" / "selected"))

    def test_installer_has_no_address_of_its_own(self):
        text = (ROOT / "installer" / "configuration.nix").read_text()
        self.assertNotIn("192.168.", text)
        for name in ("NIXOS_INSTALLER_ADDRESS", "NIXOS_INSTALLER_PREFIX_LENGTH", "NIXOS_INSTALLER_GATEWAY",
                     "NIXOS_INSTALLER_NAMESERVER"):
            self.assertIn(f'builtins.getEnv "{name}"', text)
            self.assertIn(f"-e {name}", (ROOT / "bootstrap.sh").read_text())
        self.assertIn("installer-env", (ROOT / "bootstrap.sh").read_text())
