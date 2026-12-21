"""What builds and checks record on a template's VM, and the states read
from it (docs/plans/NIXOS-TEMPLATES.md, 3.11; F10).

    .venv/bin/python -m unittest discover -s tests -p test_template_states.py
"""

import pathlib
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixos_templates as nt  # noqa: E402

REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"
TEMPLATE = {"name": "nixos-2605", "release": "26.05", "vm_id": 110,
            "nixpkgs": {"branch": "nixos-26.05", "rev": REV, "narHash": "sha256-x", "date": "2026-09-18"}}
ISO = "nixos-installer-nixos-2605-7sff6fc9glcw.iso"


class Records(unittest.TestCase):
    """F10.1."""

    def test_tags(self):
        self.assertEqual(nt.template_vm_tags("nixos-2611"), ["nixlab-template", "tpl-nixos-2611"])

    def test_build_then_check_then_rebuild(self):
        notes = nt.record_template_build("Someone's note", TEMPLATE, "2026-12-21", "20261221-101500-template-build-abc123", ISO)
        self.assertIn("Someone's note", notes)
        found = nt.recorded_template(notes)
        self.assertEqual((found["name"], found["release"], found["rev"], found["built"], found["iso"]),
                         ("nixos-2605", "26.05", REV, "2026-12-21", ISO))
        self.assertEqual(found["checked"], "")
        notes = nt.record_template_check(notes, "2026-12-21", None)
        found = nt.recorded_template(notes)
        self.assertEqual((found["checked"], found["checked_run"]), ("2026-12-21", "terminal"))
        # A rebuild drops the check, which was of the previous build.
        notes = nt.record_template_build(notes, dict(TEMPLATE, nixpkgs=dict(TEMPLATE["nixpkgs"], rev="d" * 40)),
                                         "2026-12-22", None, ISO)
        found = nt.recorded_template(notes)
        self.assertEqual((found["rev"], found["built"], found["run"], found["checked"]), ("d" * 40, "2026-12-22", "terminal", ""))
        self.assertEqual(notes.count("nixlab-template:"), 1)
        self.assertIn("Someone's note", notes)

    def test_nothing_recorded(self):
        self.assertEqual(set(nt.recorded_template(None).values()), {""})


def vm(vm_id=110, template=True, tags="nixlab-template;tpl-nixos-2605", notes=""):
    out = {"vmid": vm_id, "name": "nixos-template", "config": {"tags": tags, "description": notes}}
    if template:
        out["template"] = 1
    return out


BUILT = nt.record_template_build("", TEMPLATE, "2026-12-21", "r1", ISO)
CHECKED = nt.record_template_check(BUILT, "2026-12-21", "r2")


class States(unittest.TestCase):
    """F10.2: one test per state."""

    def state(self, vms, template=TEMPLATE, in_use=False):
        return nt.template_state(template, vms, in_use)

    def test_declared(self):
        found = self.state([vm(vm_id=200)])
        self.assertEqual((found["state"], found["usable"], found["vm"]), ("declared", False, None))
        self.assertIn("./bootstrap.sh --template nixos-2605", found["message"])

    def test_failed_build(self):
        self.assertEqual(self.state([vm(template=False)])["state"], "failed")

    def test_someone_elses_vm(self):
        found = self.state([vm(template=False, tags="backup")])
        self.assertEqual(found["state"], "foreign")
        self.assertIn("never touched", found["message"])

    def test_unrecorded_template(self):
        # VM 110 today: a template from before records.
        found = self.state([vm(tags="")])
        self.assertEqual((found["state"], found["usable"]), ("unrecorded", False))
        self.assertIn("-e adopt=true", found["message"])

    def test_built(self):
        self.assertEqual(self.state([vm(notes=BUILT)])["state"], "built")

    def test_checked_and_in_use(self):
        found = self.state([vm(notes=CHECKED)], in_use=True)
        self.assertEqual((found["state"], found["usable"], found["in_use"]), ("checked", True, True))

    def test_stale(self):
        newer = dict(TEMPLATE, nixpkgs=dict(TEMPLATE["nixpkgs"], rev="d" * 40))
        found = self.state([vm(notes=CHECKED)], template=newer)
        self.assertEqual((found["state"], found["usable"]), ("stale", True))
        # An older build that was never checked isn't usable.
        self.assertEqual(self.state([vm(notes=BUILT)], template=newer)["state"], "built")

    def test_template_flag_in_config_or_listing(self):
        listed = vm(notes=CHECKED)
        listed.pop("template")
        listed["config"]["template"] = 1
        self.assertEqual(self.state([listed])["state"], "checked")


def tasks(path):
    plays = yaml.safe_load((ROOT / path).read_text())
    return [t for p in plays for t in p.get("tasks") or []]


class Wiring(unittest.TestCase):
    def test_create_template_tags_the_vm(self):
        found = {t.get("name"): t for t in tasks("proxmox/scripts/create-template.yaml")}
        tag = found["Tag the VM as template {{ nixlab_tpl.name }}"]["ansible.builtin.uri"]
        self.assertEqual(tag["body"]["tags"], "{{ nixlab_tpl.name | template_vm_tags | join(';') }}")
        names = list(found)
        self.assertLess(names.index("Create NixOS VM"), names.index("Tag the VM as template {{ nixlab_tpl.name }}"))

    def test_install_nix_checks_the_pin_and_records_before_converting(self):
        names = [t.get("name") for t in tasks("proxmox/scripts/install-nix.yaml")]
        order = [names.index(n) for n in ("Require the pinned release and revision",
                                          "Record the build in the template VM's notes", "Convert VM to template")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
