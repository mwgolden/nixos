"""Pinning on the VM (docs/plans/NIXOS-TEMPLATES.md, 3.4; feature F9):
the nixpkgs.json record, the fetch expression, common.nix with and without
the record, and switch.yml passing a store path.

    .venv/bin/python -m unittest discover -s tests -p test_pin.py
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixos_templates as nt  # noqa: E402

REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"
NAR = "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk="
TEMPLATE = {"name": "nixos-2605", "release": "26.05", "vm_id": 110,
            "nixpkgs": {"branch": "nixos-26.05", "rev": REV, "narHash": NAR, "date": "2026-09-18"}}


class Record(unittest.TestCase):
    def test_record(self):
        self.assertEqual(nt.nixpkgs_record(TEMPLATE), {"template": "nixos-2605", "release": "26.05", "rev": REV,
                                                       "narHash": NAR, "date": "2026-09-18"})

    def test_incomplete_pin(self):
        with self.assertRaises(nt.TemplateError):
            nt.nixpkgs_record(dict(TEMPLATE, nixpkgs={"rev": REV}))

    def test_fetch_expression(self):
        expr = nt.nixpkgs_fetch_expr(nt.nixpkgs_record(TEMPLATE))
        self.assertEqual(expr, f'builtins.fetchTarball {{ url = "https://github.com/NixOS/nixpkgs/archive/{REV}.tar.gz"; '
                               f'sha256 = "{NAR}"; }}')
        for bad in ({"rev": "x" * 40, "narHash": NAR}, {"rev": REV, "narHash": 'sha256-"; }'}):
            with self.subTest(bad=bad), self.assertRaises(nt.TemplateError):
                nt.nixpkgs_fetch_expr(bad)


import yaml  # noqa: E402


class CommonNix(unittest.TestCase):
    """F9.1: common.nix pins only when nixpkgs.json exists."""

    def setUp(self):
        text = (ROOT / "modules" / "common.nix").read_text()
        self.code = "\n".join(line.split("#")[0] for line in text.splitlines())

    def test_reads_the_file_only_if_it_exists(self):
        self.assertIn("pin = if builtins.pathExists ./nixpkgs.json then lib.importJSON ./nixpkgs.json else null;",
                      self.code)

    def test_every_pinning_option_is_conditional(self):
        for option in ("nix.nixPath", "nix.channel.enable", "system.nixos.revision", "system.nixos.versionSuffix"):
            with self.subTest(option=option):
                line = next(l for l in self.code.splitlines() if l.strip().startswith(option + " ="))
                self.assertIn("lib.mkIf (pin != null)", line)

    def test_the_same_fetch_as_the_deploy(self):
        self.assertIn('url = "https://github.com/NixOS/nixpkgs/archive/${pin.rev}.tar.gz";', self.code)
        self.assertIn("sha256 = pin.narHash;", self.code)
        self.assertIn('"nixpkgs=${pinnedSource}"', self.code)
        self.assertIn("nix.channel.enable = lib.mkIf (pin != null) false;", self.code)

    def test_revision_and_version_suffix_from_the_file(self):
        # Phase 0: a channel build at cf9d2fb reports .20260918.cf9d2fb.
        self.assertIn("system.nixos.revision = lib.mkIf (pin != null) pin.rev;", self.code)
        self.assertIn('".${lib.replaceStrings [ "-" ] [ "" ] pin.date}.${builtins.substring 0 7 pin.rev}"',
                      self.code)


class Switch(unittest.TestCase):
    """F9.3: the build and the switch get the fetched store path."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "switch.yml").read_text())
        self.by_name = {t.get("name"): t for t in self.tasks}

    def test_fetch_checks_the_hash_and_prints_a_store_path(self):
        fetch = self.by_name["Fetch and check the pinned nixpkgs"]["ansible.builtin.command"]["argv"]
        self.assertEqual(fetch[:5], ["nix-instantiate", "--eval", "--read-write-mode", "--json", "--expr"])
        self.assertIn("nixpkgs_fetch_expr", fetch[5])

    def test_build_and_switch_use_the_store_path_never_a_url(self):
        args = self.by_name["Note how to build"]["ansible.builtin.set_fact"]["nixos_base_nixpkgs_args"]
        self.assertIn("nixos_base_pin_fetch.stdout | from_json", args)
        self.assertNotIn("http", args)
        commands = [t for t in self.tasks if "nixos-rebuild" in yaml.safe_dump(t)]
        for block in [self.by_name["Switch to NixOS configuration and move the VM"]["block"]]:
            commands += [t for t in block if "nixos-rebuild" in yaml.safe_dump(t)]
        self.assertGreaterEqual(len(commands), 4)
        for task in commands:
            if task.get("block"):
                continue
            argv = task["ansible.builtin.command"]["argv"]
            self.assertIn("nixos_base_nixpkgs_args", argv, task["name"])

    def test_gc_root(self):
        root = self.by_name["Keep the pinned nixpkgs from garbage collection"]["ansible.builtin.file"]
        self.assertEqual(root["dest"], "/nix/var/nix/gcroots/nixlab-nixpkgs")

    def test_fetch_comes_before_the_build(self):
        names = [t.get("name") for t in self.tasks]
        self.assertLess(names.index("Fetch and check the pinned nixpkgs"), names.index("Build NixOS configuration"))


class FirstDeploy(unittest.TestCase):
    """F9.2: only a new clone's first deploy writes nixpkgs.json."""

    def test_written_only_for_pin_and_before_common_nix(self):
        tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "main.yml").read_text())
        names = [t.get("name") for t in tasks]
        pin = tasks[names.index("Pin the new VM to its template's nixpkgs")]
        self.assertIn("== 'pin'", pin["when"])
        self.assertEqual(pin["ansible.builtin.copy"]["dest"], "/etc/nixos/nixpkgs.json")
        self.assertIn("nixpkgs_record", pin["ansible.builtin.copy"]["content"])
        self.assertLess(names.index("Pin the new VM to its template's nixpkgs"),
                        names.index("Install common NixOS configuration"))


if __name__ == "__main__":
    unittest.main()
