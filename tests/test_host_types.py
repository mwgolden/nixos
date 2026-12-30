"""Every host type has what the project expects of one, wherever that is
(docs/plans/completed/APP-SETTINGS.md, phase 7; .claude/skills/host-types). A new
type that misses a file or a list fails here, whether or not the skill was
used to add it.

    .venv/bin/python -m unittest discover -s tests
"""

import json
import pathlib
import re
import unittest

import yaml

from test_network_config import network_config as nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROLES = ROOT / "roles"
TYPES = nc.HOST_TYPES


def env_keys(path):
    return {m.group(1) for m in re.finditer(r"(?m)^([A-Z][A-Z0-9_]*)=", path.read_text())}


class Role(unittest.TestCase):
    def test_files(self):
        for kind in TYPES:
            role = ROLES / kind
            for rel in ("README.md", "defaults/main.yml", "files/configuration.nix", "tasks/prepare.yml",
                        "tasks/configure.yml", "tasks/verify.yml", "tasks/ports.yml"):
                with self.subTest(type=kind, file=rel):
                    self.assertTrue((role / rel).is_file(), f"roles/{kind}/{rel} is missing")

    def test_schema(self):
        for kind in TYPES:
            with self.subTest(type=kind):
                path = ROOT / "networks" / "schema" / f"{kind}.json"
                self.assertTrue(path.is_file(), f"networks/schema/{kind}.json is missing")
                schema = json.loads(path.read_text())
                self.assertIs(schema.get("additionalProperties"), False,
                              f"networks/schema/{kind}.json must set additionalProperties: false")
                for name, prop in schema.get("properties", {}).items():
                    self.assertTrue(prop.get("description"), f"{kind}.{name} needs a description: the UI shows it")

    def test_secrets(self):
        """secrets.yaml (what a deploy makes) and env.example (the same keys, for writing by hand) go together."""
        for kind in TYPES:
            made = ROLES / kind / "secrets.yaml"
            example = ROLES / kind / "env.example"
            if not made.is_file():
                continue
            with self.subTest(type=kind):
                self.assertTrue(example.is_file(), f"roles/{kind}/secrets.yaml needs an env.example")
                self.assertEqual(set(yaml.safe_load(made.read_text()) or {}), env_keys(example))

    def test_data_disk(self):
        """A type that must have a data disk has its path in DATA_DISK_MOUNTS,
        where nixos_base mounts it (data-disk.nix), and its service requires
        that mount. The role doesn't mount it (docs/plans/completed/DATA-DISK.md)."""
        for kind in nc.DATA_DISK_TYPES:
            with self.subTest(type=kind):
                path = nc.DATA_DISK_MOUNTS[kind]
                nix = "".join(p.read_text() for p in sorted((ROLES / kind).rglob("*.nix*")))
                family = ROLES / f"{kind.split('_')[0]}_common"
                if family.is_dir():
                    nix += "".join(p.read_text() for p in sorted(family.rglob("*.nix*")))
                self.assertNotIn("QEMU_HARDDISK", nix)
                unit = path.strip("/").replace("-", "\\x2d").replace("/", "-") + ".mount"
                self.assertTrue(unit in nix or "RequiresMountsFor" in nix, f"{kind} doesn't require {unit}")


class Lists(unittest.TestCase):
    """Places that name host types by hand."""

    def test_destroy_host_knows_the_types_with_secrets(self):
        text = (ROOT / "playbooks" / "destroy-host.yaml").read_text()
        listed = set(re.findall(r"'([a-z0-9_]+)'", re.search(r"selectattr\('type', 'in', \[([^\]]*)\]\)", text).group(1)))
        self.assertEqual(listed, {k for k in TYPES if (ROLES / k / "env.example").is_file()})

    def test_secrets_page_names_the_types_with_secrets(self):
        text = (ROOT / "ui" / "web" / "src" / "Secrets.tsx").read_text()
        named = set(re.search(r"Hosts of types with secrets \(([^)]*)\)", text).group(1).replace(" ", "").split(","))
        self.assertEqual(named, {k for k in TYPES if (ROLES / k / "secrets.yaml").is_file()})

    def test_docs_name_every_type(self):
        roles_readme = (ROLES / "README.md").read_text()
        readme = (ROOT / "README.md").read_text()
        networks = (ROOT / "networks" / "README.md").read_text()
        type_row = next(line for line in networks.splitlines() if line.startswith("| `type` |") and "kind of VM" in line)
        for kind in TYPES:
            with self.subTest(type=kind):
                self.assertIn(f"`{kind}`", roles_readme.split("\n", 6)[4] + roles_readme)
                self.assertIn(f"roles/{kind}/README.md", readme)
                self.assertIn(f"`{kind}`", type_row)

    def test_secrets_readme_has_a_row_per_type_with_secrets(self):
        text = (ROOT / "secrets" / "README.md").read_text()
        for kind in TYPES:
            if (ROLES / kind / "env.example").is_file() and kind != "workstation":
                with self.subTest(type=kind):
                    self.assertRegex(text, rf"(?m)^\| {kind} \|")

    def test_data_disk_row(self):
        networks = (ROOT / "networks" / "README.md").read_text()
        row = next(line for line in networks.splitlines() if line.startswith("| `data_disk` |"))
        for kind in nc.DATA_DISK_TYPES:
            with self.subTest(type=kind):
                self.assertIn(kind, row)


class AppSettings(unittest.TestCase):
    """A type that takes application settings says how, fully (docs/plans/completed/APP-SETTINGS.md)."""

    def specs(self):
        return {k: nc.app_settings_spec(k) for k in TYPES if nc.app_settings_spec(k)}

    def test_spec(self):
        for kind, spec in self.specs().items():
            with self.subTest(type=kind):
                self.assertRegex(spec["option"], r"^[A-Za-z0-9_.-]+$")
                self.assertIn(spec["depth"], (1, 2, "any"))
                self.assertTrue(spec.get("docs", "").startswith("https://"))
                self.assertTrue(spec["reserved"], "list the keys the role sets")
                for r in spec["reserved"]:
                    self.assertIsInstance(r["path"], list)
                    if "use" in r:
                        prop = r["use"].split(".", 1)[1]
                        self.assertIn(prop, nc.settings_schema(kind)["properties"], f"{r['use']} isn't a setting of {kind}")

    def test_catalogue_or_why_not(self):
        for kind, spec in self.specs().items():
            with self.subTest(type=kind):
                self.assertTrue(spec["catalogue"] or spec.get("no_catalogue"),
                                f"roles/{kind} needs app-settings-keys.<release>.json (scripts/app-settings-keys) "
                                "or no_catalogue: <why> in app-settings.yml")

    def test_a_catalogue_for_the_default_template(self):
        # Every catalogue type has one for the release the site's default
        # template is on, so hosts there aren't checked against another's.
        from site_fixture import TEMPLATES
        release = TEMPLATES["templates"][TEMPLATES["default"]]["release"]
        for kind, spec in self.specs().items():
            if spec["catalogue"]:
                with self.subTest(type=kind):
                    self.assertIn(release, nc.app_settings_catalogues(kind))

    def test_health_check(self):
        """The switch gets a health check, so a deploy whose settings break the service is rolled back."""
        for kind in self.specs():
            with self.subTest(type=kind):
                tasks = yaml.safe_load((ROLES / kind / "tasks" / "configure.yml").read_text())
                switch = [t for t in tasks if (t.get("ansible.builtin.include_role") or {}).get("tasks_from") == "switch"]
                self.assertEqual(len(switch), 1)
                # A URL, possibly with Jinja choosing http or https.
                self.assertRegex((switch[0].get("vars") or {}).get("nixos_base_app_settings_health", ""),
                                 r"^(https?|tcp|\{\{.*\}\})://")

    def test_never_on_the_router_or_openbao(self):
        for kind in ("router", "openbao"):
            self.assertFalse((ROLES / kind / "app-settings.yml").exists())


if __name__ == "__main__":
    unittest.main()
