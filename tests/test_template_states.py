"""What builds and checks record on a template's VM, and the states read
from it (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11; F10).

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


class BuildGuard(unittest.TestCase):
    """F10.6: what create-template.yaml does with a VM at the template's ID."""

    def test_refusals(self):
        found = {t.get("name"): t for t in tasks("proxmox/scripts/create-template.yaml")}
        foreign = found["Refuse a VM that isn't a template build"]
        self.assertIn("existing_state in ['foreign', 'unrecorded']", foreign["when"])
        force = found["Refuse to replace an existing template without --force"]
        self.assertIn("existing_state != 'failed'", force["when"])  # a failed build is replaced
        names = list(found)
        self.assertLess(names.index("Refuse a VM that isn't a template build"), names.index("Destroy existing VM"))


class CleanPlan(unittest.TestCase):
    """F11.6: what a clean-up keeps and removes."""

    def iso(self, name, rev=REV, built="2026-12-01T00:00:00Z", mtime=0, record=True):
        return {"name": name, "mtime": mtime,
                "record": {"rev": rev, "narHash": "sha256-x", "built": built} if record else None}

    def test_keeps_the_newest_current_and_the_one_built_from(self):
        tpl2611 = dict(TEMPLATE, name="nixos-2611", vm_id=9011,
                       nixpkgs=dict(TEMPLATE["nixpkgs"], rev="e" * 40))
        local = [self.iso("nixos-installer-nixos-2605-old.iso", built="2026-11-01T00:00:00Z"),
                 self.iso("nixos-installer-nixos-2605-new.iso", built="2026-12-20T00:00:00Z"),
                 self.iso("nixos-installer-nixos-2605-stale.iso", rev="b" * 40),
                 self.iso("nixos-installer-7sff6fc9glcw.iso", record=False),
                 self.iso("nixos-installer-nixos-2611-a.iso", rev="e" * 40),
                 {"name": "something-else.iso", "mtime": 0, "record": None}]
        vms = [vm(notes=nt.record_template_build("", TEMPLATE, "2026-11-01", "r", "nixos-installer-nixos-2605-old.iso"))]
        proxmox = ["nixos-installer-nixos-2605-old.iso", "nixos-installer-7sff6fc9glcw.iso", "debian.iso",
                   "nixos-installer-gone.iso"]
        plan = nt.iso_clean_plan(local, proxmox, [TEMPLATE, tpl2611], vms)
        self.assertEqual(sorted(plan["keep"]), ["nixos-installer-nixos-2605-new.iso", "nixos-installer-nixos-2605-old.iso",
                                                "nixos-installer-nixos-2611-a.iso"])
        self.assertEqual(plan["remove_local"], ["nixos-installer-7sff6fc9glcw.iso", "nixos-installer-nixos-2605-stale.iso"])
        self.assertEqual(plan["remove_proxmox"], ["nixos-installer-7sff6fc9glcw.iso", "nixos-installer-gone.iso"])

    def test_never_touches_other_files(self):
        plan = nt.iso_clean_plan([{"name": "notes.txt", "mtime": 0, "record": None}], ["debian-12.iso"], [TEMPLATE], [])
        self.assertEqual((plan["remove_local"], plan["remove_proxmox"]), ([], []))

    def test_newest_by_built_then_mtime(self):
        local = [self.iso("nixos-installer-a.iso", built="", mtime=5), self.iso("nixos-installer-b.iso", built="", mtime=9)]
        self.assertEqual(list(nt.iso_clean_plan(local, [], [TEMPLATE], [])["keep"]), ["nixos-installer-b.iso"])


class IsoStates(unittest.TestCase):
    """F17.2: each ISO's state on the Templates page."""

    TPL2611 = dict(TEMPLATE, name="nixos-2611", release="26.11", vm_id=9011,
                   nixpkgs=dict(TEMPLATE["nixpkgs"], rev="e" * 40, narHash="sha256-e"))

    def iso(self, name, rev=REV, narhash="sha256-x", template="nixos-2605", mtime=0, record=True):
        return {"name": name, "mtime": mtime, "size": 1400 * 2**20,
                "record": {"template": template, "rev": rev, "narHash": narhash, "built": "2026-12-01T00:00:00Z",
                           "size": 1400 * 2**20} if record else None}

    def states(self, local, proxmox=(), vms=()):
        return {i["name"]: i for i in nt.iso_states(local, None if proxmox is None else list(proxmox),
                                                    [TEMPLATE, self.TPL2611], list(vms))}

    def test_current_stale_and_unknown(self):
        got = self.states([self.iso("nixos-installer-nixos-2605-a.iso"),
                           self.iso("nixos-installer-nixos-2605-old.iso", rev="b" * 40),
                           self.iso("nixos-installer-nixos-2611-a.iso", rev="e" * 40, narhash="sha256-e",
                                    template="nixos-2611"),
                           self.iso("nixos-installer-nixos-2611-b.iso", template="nixos-2611"),  # 2605's pin
                           self.iso("nixos-installer-7sff6fc9glcw.iso", record=False),
                           self.iso("nixos-installer-nixos-2511-a.iso", rev="c" * 40, template="nixos-2511"),
                           {"name": "notes.iso", "mtime": 0, "record": None}])
        self.assertEqual({n: (i["template"], i["state"]) for n, i in got.items()}, {
            "nixos-installer-nixos-2605-a.iso": ("nixos-2605", "current"),
            "nixos-installer-nixos-2605-old.iso": ("nixos-2605", "stale"),
            "nixos-installer-nixos-2611-a.iso": ("nixos-2611", "current"),
            "nixos-installer-nixos-2611-b.iso": ("nixos-2611", "stale"),
            "nixos-installer-7sff6fc9glcw.iso": ("", "unknown"),
            "nixos-installer-nixos-2511-a.iso": ("nixos-2511", "stale")})  # no longer declared

    def test_a_record_without_a_template_takes_its_pins(self):
        got = self.states([self.iso("nixos-installer-x.iso", template=None)])
        self.assertEqual((got["nixos-installer-x.iso"]["template"], got["nixos-installer-x.iso"]["state"]),
                         ("nixos-2605", "current"))

    def test_a_name_without_a_record_still_names_its_template(self):
        got = self.states([self.iso("nixos-installer-nixos-2611-zz.iso", record=False)])
        self.assertEqual(got["nixos-installer-nixos-2611-zz.iso"]["template"], "nixos-2611")
        self.assertEqual(got["nixos-installer-nixos-2611-zz.iso"]["state"], "unknown")

    def test_uploaded(self):
        local = [self.iso("nixos-installer-nixos-2605-a.iso"), self.iso("nixos-installer-nixos-2605-b.iso")]
        got = self.states(local, ["nixos-installer-nixos-2605-a.iso", "nixos-installer-gone.iso", "debian.iso"])
        self.assertTrue(got["nixos-installer-nixos-2605-a.iso"]["uploaded"])
        self.assertFalse(got["nixos-installer-nixos-2605-b.iso"]["uploaded"])
        only_there = got["nixos-installer-gone.iso"]
        self.assertEqual((only_there["local"], only_there["uploaded"], only_there["state"]), (False, True, "unknown"))
        self.assertNotIn("debian.iso", got)
        # Proxmox not read: not known.
        self.assertIsNone(self.states(local, None)["nixos-installer-nixos-2605-a.iso"]["uploaded"])

    def test_built_from_and_kept(self):
        local = [self.iso("nixos-installer-nixos-2605-old.iso", rev="b" * 40),
                 self.iso("nixos-installer-nixos-2605-new.iso"), self.iso("nixos-installer-nixos-2605-older.iso")]
        local[1]["record"]["built"] = "2026-12-20T00:00:00Z"
        vms = [vm(notes=nt.record_template_build("", TEMPLATE, "2026-11-01", "r", "nixos-installer-nixos-2605-old.iso"))]
        got = self.states(local, vms=vms)
        self.assertEqual(got["nixos-installer-nixos-2605-old.iso"]["built_from"], ["nixos-2605"])
        self.assertIn("built from it", got["nixos-installer-nixos-2605-old.iso"]["kept"])
        self.assertIn("newest", got["nixos-installer-nixos-2605-new.iso"]["kept"])
        self.assertIsNone(got["nixos-installer-nixos-2605-older.iso"]["kept"])

    def test_order(self):
        local = [self.iso("nixos-installer-a.iso", mtime=1), self.iso("nixos-installer-b.iso", mtime=5)]
        names = [i["name"] for i in nt.iso_states(local, ["nixos-installer-0.iso"], [TEMPLATE], [])]
        self.assertEqual(names, ["nixos-installer-b.iso", "nixos-installer-a.iso", "nixos-installer-0.iso"])


class IsoDeletePlan(unittest.TestCase):
    """F17.2: Delete removes one ISO, never the one a template was built from."""

    LOCAL = [{"name": "nixos-installer-nixos-2605-a.iso", "mtime": 0, "record": None},
             {"name": "nixos-installer-nixos-2605-b.iso", "mtime": 0, "record": None}]

    def test_from_both_places(self):
        plan = nt.iso_delete_plan(self.LOCAL, ["nixos-installer-nixos-2605-a.iso"], [TEMPLATE], [],
                                  "nixos-installer-nixos-2605-a.iso")
        self.assertEqual(plan, {"remove_local": ["nixos-installer-nixos-2605-a.iso"],
                                "remove_proxmox": ["nixos-installer-nixos-2605-a.iso"], "refused": ""})

    def test_only_in_proxmox(self):
        plan = nt.iso_delete_plan(self.LOCAL, ["nixos-installer-gone.iso"], [TEMPLATE], [], "nixos-installer-gone.iso")
        self.assertEqual((plan["remove_local"], plan["remove_proxmox"]), ([], ["nixos-installer-gone.iso"]))

    def test_refuses_the_one_a_template_was_built_from(self):
        vms = [vm(notes=nt.record_template_build("", TEMPLATE, "2026-11-01", "r", "nixos-installer-nixos-2605-b.iso"))]
        plan = nt.iso_delete_plan(self.LOCAL, [], [TEMPLATE], vms, "nixos-installer-nixos-2605-b.iso")
        self.assertIn("template nixos-2605 was built from", plan["refused"])
        self.assertEqual((plan["remove_local"], plan["remove_proxmox"]), ([], []))

    def test_refuses_what_isnt_there_or_isnt_an_installer(self):
        self.assertIn("There is no", nt.iso_delete_plan(self.LOCAL, [], [TEMPLATE], [], "nixos-installer-z.iso")["refused"])
        for bad in ("debian.iso", "", None, "nixos-installer-a/b.iso"):
            with self.subTest(bad=bad):
                plan = nt.iso_delete_plan(self.LOCAL, ["debian.iso"], [TEMPLATE], [], bad)
                self.assertIn("isn't an installer ISO", plan["refused"])
                self.assertEqual((plan["remove_local"], plan["remove_proxmox"]), ([], []))

    def test_the_playbook_refuses_before_removing(self):
        plays = yaml.safe_load((ROOT / "proxmox" / "clean-isos.yaml").read_text())
        tasks = [t.get("name") for t in plays[1]["tasks"]]
        self.assertLess(tasks.index("Refuse what can't be removed"), tasks.index("Remove ISOs from build/"))
        plan = next(t for t in plays[1]["tasks"] if t.get("name") == "Work out what to keep")
        self.assertIn("iso_delete_plan(clean_proxmox_isos, clean_templates, clean_vms.proxmox_vms, iso_remove)",
                      plan["ansible.builtin.set_fact"]["clean_plan"])
        self.assertEqual(plays[0]["vars"]["nixlab_lock"], "iso")


class CheckTemplate(unittest.TestCase):
    """F10.3: playbooks/check-template.yaml's shape; the checks themselves
    are proven on a throwaway template."""

    def setUp(self):
        self.plays = yaml.safe_load((ROOT / "playbooks" / "check-template.yaml").read_text())

    def test_takes_the_template_lock_first(self):
        self.assertEqual(self.plays[0]["vars"]["nixlab_lock"], "template")

    def test_clone_and_checks_are_caught_so_clean_up_always_runs(self):
        clone, check, clean = self.plays[1], self.plays[2], self.plays[3]
        for play in (clone, check):
            blocks = [t for t in play["tasks"] if "block" in t and "rescue" in t]
            self.assertTrue(blocks, play["name"])
        self.assertEqual(clean["hosts"], "localhost")
        names = [t.get("name") for t in clean["tasks"]]
        self.assertLess(names.index("Destroy the check VM"), names.index("Report the check"))
        self.assertLess(names.index("Record the check in template {{ nixlab_tpl.name }}'s notes"),
                        names.index("Report the check"))

    def test_builds_against_the_fetched_store_path(self):
        block = next(t for t in self.plays[2]["tasks"] if "block" in t)["block"]
        build = next(t for t in block if t.get("name") == "Build the configuration against the pin")
        self.assertEqual(build["ansible.builtin.command"]["argv"][:3], ["nixos-rebuild", "build", "-I"])
        self.assertIn("check_pin.stdout | from_json", build["ansible.builtin.command"]["argv"][3])
        self.assertFalse(any("switch" in str(t) for t in block if "nixos-rebuild" in str(t)))

    def test_bootstrap_checks_after_building(self):
        plays = yaml.safe_load((ROOT / "proxmox" / "bootstrap.yaml").read_text())
        self.assertEqual(plays[-1]["ansible.builtin.import_playbook"], "../playbooks/check-template.yaml")


if __name__ == "__main__":
    unittest.main()
