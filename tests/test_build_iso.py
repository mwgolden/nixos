"""scripts/build-iso and bootstrap.sh --template, with a stub nix
(docs/plans/completed/NIXOS-TEMPLATES.md, F5.3).

    .venv/bin/python -m unittest tests.test_build_iso
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixos_templates as nt  # noqa: E402

REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"
HASH = "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk="
ADDRESS = {"NIXOS_INSTALLER_ADDRESS": "192.168.1.10", "NIXOS_INSTALLER_PREFIX_LENGTH": "24",
           "NIXOS_INSTALLER_GATEWAY": "192.168.1.1", "NIXOS_INSTALLER_NAMESERVER": "192.168.1.1"}


class BuildIso(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.work = self.dir / "repo"
        (self.work / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "build-iso", self.work / "scripts" / "build-iso")
        out = self.dir / "store" / "abcdefghijkl-iso"
        (out / "iso").mkdir(parents=True)
        (out / "iso" / "nixos.iso").write_text("iso")
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        self.log = self.dir / "nix.log"
        (bin_dir / "nix").write_text(f'#!/bin/sh\necho "$@" >> {self.log}\necho {out}\n')
        (bin_dir / "nix").chmod(0o755)
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}",
                        NIXOS_INSTALLER_AUTHORIZED_KEY="ssh-ed25519 AAAA test", **ADDRESS)

    def run_build(self, **env):
        return subprocess.run(["scripts/build-iso"], cwd=self.work, env=dict(self.env, **env),
                              capture_output=True, text=True)

    def test_from_flake_lock_without_a_template(self):
        got = self.run_build()
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(got.stdout.strip().splitlines()[-1], "nixos-installer-abcdefghijkl.iso")
        self.assertNotIn("--override-input", self.log.read_text())

    def test_a_templates_pin_overrides_nixpkgs_with_its_hash(self):
        got = self.run_build(NIXLAB_TEMPLATE_REV=REV, NIXLAB_TEMPLATE_NARHASH=HASH)
        self.assertEqual(got.returncode, 0, got.stderr)
        args = self.log.read_text()
        self.assertIn(f"--override-input nixpkgs github:NixOS/nixpkgs/{REV}"
                      f"?narHash=sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk%3D --no-write-lock-file", args)

    def test_named_after_its_template_with_a_record(self):
        # F11.1: nixos-installer-<template>-<store hash>.iso and its .json.
        got = self.run_build(NIXLAB_TEMPLATE_REV=REV, NIXLAB_TEMPLATE_NARHASH=HASH, NIXLAB_TEMPLATE_NAME="nixos-2605",
                             NIXLAB_TEMPLATE_RELEASE="26.05", NIXLAB_CODE_COMMIT="c0ffee", NIXLAB_UI_RUN="run-1")
        self.assertEqual(got.returncode, 0, got.stderr)
        name = got.stdout.strip().splitlines()[-1]
        self.assertEqual(name, "nixos-installer-nixos-2605-abcdefghijkl.iso")
        import json
        record = json.loads((self.work / "build" / f"{name}.json").read_text())
        self.assertEqual({k: record[k] for k in ("template", "release", "rev", "narHash", "code_commit", "run", "size")},
                         {"template": "nixos-2605", "release": "26.05", "rev": REV, "narHash": HASH,
                          "code_commit": "c0ffee", "run": "run-1", "size": 3})
        self.assertRegex(record["built"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(sorted(p.name for p in (self.work / "build").iterdir()), [name, f"{name}.json"])

    def test_no_record_without_a_template(self):
        got = self.run_build()
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual([p.name for p in (self.work / "build").iterdir()], ["nixos-installer-abcdefghijkl.iso"])

    def test_a_rev_needs_its_hash(self):
        got = self.run_build(NIXLAB_TEMPLATE_REV=REV)
        self.assertEqual(got.returncode, 1)
        self.assertIn("without NIXLAB_TEMPLATE_NARHASH", got.stderr)
        self.assertFalse(self.log.exists())

    def test_the_address_is_required(self):
        got = self.run_build(NIXOS_INSTALLER_GATEWAY="")
        self.assertEqual(got.returncode, 1)
        self.assertIn("NIXOS_INSTALLER_GATEWAY is not set", got.stderr)


class TemplateEnv(unittest.TestCase):
    def test_exports(self):
        t = {"name": "nixos-2605", "release": "26.05", "vm_id": 110, "nixpkgs": {"rev": REV, "narHash": HASH}}
        self.assertEqual(nt.template_env(t), "export NIXLAB_TEMPLATE_NAME=nixos-2605\n"
                                             "export NIXLAB_TEMPLATE_RELEASE=26.05\n"
                                             "export NIXLAB_TEMPLATE_VM_ID=110\n"
                                             f"export NIXLAB_TEMPLATE_REV={REV}\n"
                                             f"export NIXLAB_TEMPLATE_NARHASH={HASH}\n")

    def test_command_line_today(self):
        got = subprocess.run([sys.executable, str(ROOT / "plugins" / "filter" / "nixos_templates.py"), "template-env"],
                             cwd=ROOT, capture_output=True, text=True, env=dict(os.environ, NIXLAB_NETWORKS_DIR=""))
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertIn("export NIXLAB_TEMPLATE_VM_ID=", got.stdout)
        got = subprocess.run([sys.executable, str(ROOT / "plugins" / "filter" / "nixos_templates.py"),
                              "template-env", "nope"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual((got.returncode, got.stdout), (1, ""))
        self.assertIn("There is no template 'nope'", got.stderr)

    def test_bootstrap_passes_the_template_on(self):
        text = (ROOT / "bootstrap.sh").read_text()
        self.assertIn("--template)", text)
        self.assertIn("nixos_templates.py template-env", text)
        self.assertIn("-e NIXLAB_TEMPLATE_REV -e NIXLAB_TEMPLATE_NARHASH", text)
        self.assertIn('\\"template\\": \\"$NIXLAB_TEMPLATE_NAME\\"', text)


if __name__ == "__main__":
    unittest.main()
