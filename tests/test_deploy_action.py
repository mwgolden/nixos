"""The deploy decision table, template_deploy_action
(docs/plans/completed/NIXOS-TEMPLATES.md, 3.6; story F8.1). Every row.

    .venv/bin/python -m unittest discover -s tests -p test_deploy_action.py
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixos_templates as nt  # noqa: E402

REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"
LATER = "d" * 40
WANTED = {"name": "nixos-2605", "release": "26.05",
          "nixpkgs": {"branch": "nixos-26.05", "rev": REV, "narHash": "sha256-x", "date": "2026-09-18"}}
VERSION = "26.05.20260918.cf9d2fb (Yarara)"


def record(**kw):
    return dict({"template": "nixos-2605", "release": "26.05", "rev": REV, "narHash": "sha256-x",
                 "date": "2026-09-18"}, **kw)


def act(recorded, wanted=WANTED, version=VERSION, new_clone=False):
    return nt.template_deploy_action(recorded, wanted, version, new_clone)


class Table(unittest.TestCase):
    def test_same_release_and_revision(self):
        self.assertEqual(act(record()), {"action": "deploy", "reason": "", "message": ""})

    def test_same_pin_under_another_name_only_retags(self):
        found = act(record(template="nixos-2605-big"))
        self.assertEqual(found["action"], "retag")
        self.assertIn("now recorded as nixos-2605", found["message"])

    def test_older_revision_needs_nixos_update(self):
        found = act(record(rev="a" * 40, date="2026-08-01"))
        self.assertEqual((found["action"], found["reason"]), ("stop", "older"))
        self.assertIn("-e nixos_update=true", found["message"])
        self.assertIn("Nothing was changed", found["message"])

    def test_newer_revision_than_the_pin_never_goes_back(self):
        found = act(record(rev=LATER, date="2026-10-01"))
        self.assertEqual((found["action"], found["reason"]), ("stop", "newer"))
        self.assertIn("newer than nixos-2605's pin", found["message"])
        self.assertIn("update the template's pin, or choose another template", found["message"])

    def test_another_release_is_a_move(self):
        wanted = dict(WANTED, name="nixos-2611", release="26.11",
                      nixpkgs=dict(WANTED["nixpkgs"], branch="nixos-26.11", rev=LATER, date="2026-12-15"))
        found = act(record(), wanted=wanted)
        self.assertEqual((found["action"], found["reason"]), ("stop", "release"))
        self.assertIn("move-template.yaml", found["message"])

    def test_an_older_release_than_the_vm_runs(self):
        found = act(record(release="26.11", template="nixos-2611"))
        self.assertEqual((found["action"], found["reason"]), ("stop", "release"))
        self.assertIn("Releases only go forward", found["message"])

    def test_no_record_on_the_templates_release_adopts(self):
        found = act({}, version=VERSION)
        self.assertEqual(found["action"], "adopt")
        self.assertIn("left as it is", found["message"])
        self.assertEqual(act(None)["action"], "adopt")

    def test_no_record_on_another_release_stops(self):
        found = act({}, version="25.11.20250601.abcdef0 (Xantusia)")
        self.assertEqual((found["action"], found["reason"]), ("stop", "adopt"))
        self.assertIn("runs NixOS 25.11", found["message"])

    def test_no_record_and_no_release(self):
        self.assertEqual(act({}, version="")["reason"], "unknown")

    def test_a_new_clone_is_pinned(self):
        found = act({}, new_clone=True)
        self.assertEqual(found["action"], "pin")
        self.assertIn("cf9d2fb", found["message"])
        # A clone on another release than its template asks for is still refused.
        self.assertEqual(act({}, version="26.11.20261201.abcdef0 (Z)", new_clone=True)["reason"], "adopt")


if __name__ == "__main__":
    unittest.main()
