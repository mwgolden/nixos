"""Pinning on the VM (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4; feature F9):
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
        # The pin's tasks are in pin.yml, which switch.yml includes first.
        tasks = ROOT / "roles" / "nixos_base" / "tasks"
        self.tasks = yaml.safe_load((tasks / "pin.yml").read_text()) + yaml.safe_load((tasks / "switch.yml").read_text())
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


class BuildOnly(unittest.TestCase):
    """F14.1: a move's build-only deploy, and its switch to that build
    (docs/plans/completed/NIXOS-TEMPLATES.md, 4.3, steps 2 and 4)."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "switch.yml").read_text())
        self.names = [t.get("name") for t in self.tasks]
        self.by_name = {t.get("name"): t for t in self.tasks}
        self.defaults = yaml.safe_load((ROOT / "roles" / "nixos_base" / "defaults" / "main.yml").read_text())

    def test_off_by_default(self):
        self.assertIs(self.defaults["nixos_base_build_only"], False)
        self.assertEqual(self.defaults["nixos_base_switch_result"], "")

    def test_the_build_is_kept_as_a_gc_root(self):
        keep = self.by_name["Keep the built system for the move"]
        self.assertEqual(keep["when"], "nixos_base_build_only | bool")
        steps = {t["name"]: t for t in keep["block"]}
        self.assertEqual(steps["Read the built system's store path"]["ansible.builtin.command"]["argv"],
                         ["readlink", "-f", "/tmp/result"])
        root = steps["Keep the built system from garbage collection"]["ansible.builtin.file"]
        self.assertEqual((root["src"], root["dest"]),
                         ("{{ nixos_base_build_result }}", "/nix/var/nix/gcroots/nixlab-move"))

    def test_it_stops_after_the_build_and_before_any_switch(self):
        stop = self.by_name["Stop after the build"]
        self.assertEqual((stop["ansible.builtin.meta"], stop["when"]), ("end_host", "nixos_base_build_only | bool"))
        at = self.names.index("Stop after the build")
        self.assertLess(self.names.index("Build NixOS configuration"), at)
        self.assertLess(self.names.index("Keep the built system for the move"), at)
        for later in ("Switch to NixOS configuration", "Switch to the system the move built",
                      "Switch to NixOS configuration and move the VM",
                      "Check the service with its new application settings",
                      "Record what the VM runs"):
            self.assertGreater(self.names.index(later), at, later)
        for earlier in self.tasks[:at]:
            text = yaml.safe_dump(earlier)
            for command in ("'nixos-rebuild', 'switch'", "switch-to-configuration", "--set"):
                self.assertNotIn(command, text, earlier["name"])

    def test_switching_to_the_result_doesnt_build_again(self):
        self.assertIn("nixos_base_switch_result | length == 0", self.by_name["Build NixOS configuration"]["when"])
        self.assertIn("nixos_base_switch_result | length == 0", self.by_name["Switch to NixOS configuration"]["when"])
        block = self.by_name["Switch to the system the move built"]
        self.assertEqual(block["when"], "nixos_base_switch_result | length > 0")
        steps = {t["name"]: t for t in block["block"]}
        self.assertIn("nix-env -p /nix/var/nix/profiles/system --set \"$RESULT\"",
                      steps["Make the system the move built the system profile"]["ansible.builtin.shell"]["cmd"])
        self.assertEqual(steps["Switch to the system the move built"]["ansible.builtin.command"]["argv"],
                         ["{{ nixos_base_switch_result }}/bin/switch-to-configuration", "switch"])
        self.assertNotIn("nixos-rebuild", yaml.safe_dump(block))

    def test_a_move_never_changes_the_address(self):
        need = self.by_name["Require a move to keep {{ vm.name }}'s address"]
        self.assertEqual(need["ansible.builtin.assert"]["that"], "connect.ip == final.ip")
        self.assertLess(self.names.index("Require a move to keep {{ vm.name }}'s address"),
                        self.names.index("Build NixOS configuration"))

    def test_only_a_system_is_switched_to(self):
        import re
        steps = {t["name"]: t for t in self.by_name["Switch to the system the move built"]["block"]}
        pattern = steps["Require the system the move built"]["ansible.builtin.assert"]["that"][0]
        regex = re.search(r"match\('(.+)'\)", pattern).group(1)
        good = "/nix/store/" + "a" * 32 + "-nixos-system-test-web-26.11.20261220.1fbe61b"
        self.assertTrue(re.match(regex, good))
        for bad in ("/tmp/result", "/nix/store/" + "a" * 32 + "-bash-5.2", good + "/../../etc",
                    "/nix/store/" + "a" * 32 + "-nixos-system-x; rm -rf /"):
            self.assertFalse(re.match(regex, bad), bad)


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
