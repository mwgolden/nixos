"""Tests for scripts/template-pin (docs/plans/completed/NIXOS-TEMPLATES.md, F5.2),
with stubs in place of git and nix.

    .venv/bin/python -m unittest tests.test_template_pin
"""

import io
import json
import pathlib
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixlab_settings  # noqa: E402
import template_pin as tp  # noqa: E402

LOCK = json.loads((ROOT / "flake.lock").read_text())["nodes"]["nixpkgs"]["locked"]
HEAD = "278fc0985ac9e8660f513971a9192699f0b63dd1"


class Stub:
    """Stands in for subprocess.run: git ls-remote and nix flake prefetch."""

    def __init__(self, nix_rc=0, git_out=f"{HEAD}\trefs/heads/nixos-26.11\n", fetched=None):
        self.calls, self.nix_rc, self.git_out, self.fetched = [], nix_rc, git_out, fetched

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        if argv[0] == "git":
            return type("R", (), {"returncode": 0, "stdout": self.git_out, "stderr": ""})()
        rev = argv[-1].rsplit("/", 1)[-1]
        out = json.dumps({"hash": LOCK["narHash"], "locked": {"rev": self.fetched or rev,
                                                              "lastModified": LOCK["lastModified"]}})
        return type("R", (), {"returncode": self.nix_rc, "stdout": out, "stderr": "boom"})()


ENV = {"TEMPLATE_PIN_NIX": "nix-stub"}


class Pin(unittest.TestCase):
    def test_a_given_rev_reproduces_flake_lock(self):
        stub = Stub()
        block = tp.pin("nixos-26.05", LOCK["rev"], run=stub, environ=ENV)
        self.assertEqual(block, {"branch": "nixos-26.05", "rev": LOCK["rev"], "narHash": LOCK["narHash"],
                                 "date": "2026-09-18"})
        self.assertEqual([c[0] for c in stub.calls], ["nix-stub"])  # no branch lookup
        self.assertIn(f"github:NixOS/nixpkgs/{LOCK['rev']}", stub.calls[0])

    def test_branch_head_by_default(self):
        stub = Stub()
        block = tp.pin("nixos-26.11", run=stub, environ=ENV)
        self.assertEqual(block["rev"], HEAD)
        self.assertEqual(stub.calls[0][:3], ["git", "ls-remote", tp.REPO])

    def test_output_parses_and_validates(self):
        out = io.StringIO()
        self.assertEqual(tp.main(["template-pin", "nixos-26.05", LOCK["rev"]], run=Stub(), environ=ENV, out=out), 0)
        block = yaml.safe_load(out.getvalue())
        templates = {"default": "t", "templates": {"t": {"release": "26.05", "vm_id": 9000, **block}}}
        schema = nixlab_settings._schema(str(ROOT), nixlab_settings.TEMPLATES_SCHEMA_FILE)
        self.assertEqual(nixlab_settings.schema_problems(schema, templates, "t:"), [])

    def test_refusals(self):
        for branch, rev in (("nixos-unstable", None), ("nixos-26.11-small", None), ("nixos-26.05", "cf9d2fb")):
            err = io.StringIO()
            self.assertEqual(tp.main(["template-pin", branch] + ([rev] if rev else []), run=Stub(), environ=ENV,
                                     err=err), 1, (branch, rev))
            self.assertIn("error:", err.getvalue())

    def test_failures_are_reported(self):
        err = io.StringIO()
        self.assertEqual(tp.main(["template-pin", "nixos-26.11"], run=Stub(nix_rc=1), environ=ENV, err=err), 1)
        self.assertIn("nix flake prefetch failed: boom", err.getvalue())
        err = io.StringIO()
        self.assertEqual(tp.main(["template-pin", "nixos-26.11"], run=Stub(git_out=""), environ=ENV, err=err), 1)
        self.assertIn("Couldn't read the head of nixos-26.11", err.getvalue())
        with self.assertRaises(tp.PinError):
            tp.pin("nixos-26.11", HEAD, run=Stub(fetched="0" * 40), environ=ENV)

    def test_which_nix(self):
        self.assertEqual(tp.nix_command({"TEMPLATE_PIN_NIX": "x"}), ["x"])
        self.assertEqual(tp.nix_command({"NIXLAB_NATIVE_NIX": "1"}), ["nix"])


if __name__ == "__main__":
    unittest.main()
