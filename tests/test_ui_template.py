"""Tests for the web app's template page (ui/server/template.py), the
linked-clone check in ui/server/proxmox.py, and template-build runs.

    .venv/bin/python -m unittest discover -s tests

Proxmox is faked, and nothing here runs the real bootstrap.sh: the
temporary repositories have a fake one that only prints check lines.
"""

import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from fastapi.testclient import TestClient
    from test_ui_server import BASE, ORIGIN, PORT, SECRET, log_in, make_accounts, make_repo
    from ui.server import totp
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.locks import Locks
    from ui.server.networks import Networks
    from ui.server.proxmox import Proxmox
    from ui.server.runs import RunError, Runs
    from ui.server.template import Template
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

class Settings(dict):
    """The UI's settings as LiveSettings gives them: the Proxmox names, and
    the default template."""

    def default_template(self):
        return {"name": "nixos-2605", "vm_id": 110, "vm_name": "nixos-template"}


SETTINGS = Settings({"proxmox_api_host": "pve.example", "proxmox_api_user": "ansible@pve",
                     "proxmox_api_token_id": "automation", "proxmox_node": "com"})

CONFIGS = {
    110: {"scsi0": "local-lvm:base-110-disk-0,size=20G", "template": 1},
    301: {"scsi0": "local-lvm:base-110-disk-0/vm-301-disk-0,size=20G", "scsi1": "local-lvm:vm-301-disk-1"},
    302: {"scsi0": "local-lvm:vm-302-disk-0,size=20G"},  # a full clone
    303: {"virtio0": "local-lvm:base-1100-disk-0/vm-303-disk-0"},  # another template's
}


class FakeApi:
    """Enough of proxmoxer: nodes(n).qemu.get() and nodes(n).qemu(id).config.get()."""

    def __init__(self, vms, configs):
        self.vms, self.configs, self.calls = vms, configs, []

    def nodes(self, node):
        api = self

        class Config:
            def __init__(self, vmid):
                self.vmid = vmid

            def get(self):
                api.calls.append(("config", self.vmid))
                return api.configs[self.vmid]

        class Vm:
            def __init__(self, vmid):
                self.config = Config(vmid)

        class Qemu:
            def __call__(self, vmid):
                return Vm(vmid)

            def get(self):
                api.calls.append(("list",))
                return api.vms

        class Node:
            qemu = Qemu()

        return Node()


def make_proxmox(repo, vms):
    api = FakeApi(vms, CONFIGS)
    (repo / "proxmox").mkdir(exist_ok=True)
    (repo / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET=s\n")
    return Proxmox(repo, SETTINGS, client=lambda settings, secret: api), api


ALL = [{"vmid": 110, "name": "nixos-template", "template": 1}, {"vmid": 301, "name": "router"},
       {"vmid": 302, "name": "web"}, {"vmid": 303, "name": "other"}]
# 304 is the project's, on LVM-thin: its disk is named like any other.
TAGGED = ALL + [{"vmid": 304, "name": "ws", "tags": "nixlab;net-lab;type-workstation"}]
CONFIGS[304] = {"scsi0": "local-lvm:vm-304-disk-0,size=20G"}


class TemplateTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "plugins").symlink_to(ROOT / "plugins")

    def template(self, vms):
        proxmox, self.api = make_proxmox(self.repo, vms)
        return Template(self.repo, SETTINGS, proxmox, Locks(self.repo))


class LinkedClones(TemplateTestCase):
    def test_finds_linked_clones_only(self):
        proxmox, api = make_proxmox(self.repo, ALL)
        result = proxmox.linked_clones(110)
        self.assertEqual([(c["vmid"], c["why"]) for c in result["clones"]], [(301, "its disk is on the template's")])
        self.assertNotIn(("config", 110), api.calls)

    def test_project_vms_count_on_lvm_thin(self):
        proxmox, _ = make_proxmox(self.repo, TAGGED)
        clones = proxmox.linked_clones(110)["clones"]
        self.assertEqual([c["vmid"] for c in clones], [301, 304])
        self.assertIn("possibly a linked clone", clones[1]["why"])

    def test_template_builds_and_check_vms_never_count(self):
        # F10.6: tagged nixlab-template (a build, even a failed one) or
        # nixlab-template-check are never linked clones.
        vms = TAGGED + [{"vmid": 998, "name": "build", "tags": "nixlab-template;tpl-nixos-2605"},
                        {"vmid": 999, "name": "check", "tags": "nixlab;nixlab-template-check"}]
        CONFIGS[998] = CONFIGS[999] = {"scsi0": "local-lvm:base-110-disk-0/vm-999-disk-0"}
        proxmox, _ = make_proxmox(self.repo, vms)
        self.assertEqual([c["vmid"] for c in proxmox.linked_clones(110)["clones"]], [301, 304])

    def test_reads_fresh(self):
        proxmox, api = make_proxmox(self.repo, ALL)
        proxmox.vms()
        proxmox.linked_clones(110)
        self.assertEqual(api.calls.count(("list",)), 2)


class Guard(TemplateTestCase):
    def test_no_vm_110(self):
        self.assertIsNone(self.template([{"vmid": 302, "name": "web"}]).guard(force=False))

    def test_exists_without_force(self):
        self.assertIn("already exists", self.template(ALL).guard(force=False))

    def test_linked_clones_block_a_rebuild(self):
        problem = self.template(ALL).guard(force=True)
        self.assertIn("may be linked clones", problem)
        self.assertIn("router (301)", problem)

    def test_rebuild_without_clones(self):
        vms = [v for v in ALL if v["vmid"] != 301]
        self.assertIsNone(self.template(vms).guard(force=True))

    def test_project_vms_block_a_rebuild(self):
        vms = [v for v in TAGGED if v["vmid"] != 301]
        self.assertIn("ws (304)", self.template(vms).guard(force=True))

    def test_proxmox_unreadable(self):
        template = self.template(ALL)
        (self.repo / "proxmox" / ".env").unlink()
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            self.assertIn("Can't check VM 110", template.guard(force=True))


class Status(TemplateTestCase):
    def test_status(self):
        (self.repo / "bootstrap.sh").write_text("#!/bin/sh\necho 'ok: docker'\necho 'missing: nix thing'\nexit 1\n")
        (self.repo / "bootstrap.sh").chmod(0o755)
        (self.repo / "build").mkdir()
        (self.repo / "build" / "nixos-installer-abc.iso").write_bytes(b"x" * 10)
        status = self.template(ALL).status()
        self.assertEqual(status["state"], "template")
        self.assertEqual([c["vmid"] for c in status["clones"]["clones"]], [301])
        self.assertEqual([i["name"] for i in status["isos"]], ["nixos-installer-abc.iso"])
        self.assertEqual(status["prerequisites"],
                         {"ok": False, "items": [{"ok": True, "text": "docker"}, {"ok": False, "text": "nix thing"}]})
        self.assertIsNone(status["busy"])

    def test_missing_vm(self):
        status = self.template([{"vmid": 302, "name": "web"}]).status()
        self.assertEqual(status["state"], "missing")
        self.assertEqual(status["clones"]["clones"], [])
        self.assertFalse(status["prerequisites"]["ok"])  # no bootstrap.sh here


class BuildArguments(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.runs = Runs(self.repo, Networks(self.repo), Locks(self.repo), template_name="nixos-template")

    def test_force_needs_the_name(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("template-build", options={"force": True}, confirm="110")
        self.assertIn("Type 'nixos-template'", str(caught.exception))
        playbook, extra, flags = self.runs.check("template-build", options={"force": True}, confirm="nixos-template")
        self.assertEqual((playbook, extra, flags), ("bootstrap.sh", {}, ["--force"]))

    def test_plain_build(self):
        self.assertEqual(self.runs.check("template-build"), ("bootstrap.sh", {}, []))


class BuildApi(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        proxmox, _ = make_proxmox(self.repo, ALL)
        locks = Locks(self.repo)
        self.runs = Runs(self.repo, Networks(self.repo), locks, template_name="nixos-template")
        template = Template(self.repo, SETTINGS, proxmox, locks)
        web = self.repo / "web"
        web.mkdir()
        (web / "index.html").write_text("<!doctype html>")
        app = create_app(make_accounts(self.repo), local_hosts(PORT), root=self.repo, web_dist=web, proxmox=proxmox,
                         runs=self.runs, template=template)
        self.client = TestClient(app, base_url=BASE)
        log_in(self.client, make_accounts(self.repo))

    def post(self, **body):
        # A rebuild asks again for a code; the login used this step's, so give the next one.
        code = totp.code_at(SECRET, totp.step_at() + 1)
        return self.client.post("/api/runs", json={"action": "template-build", "code": code, **body}, headers=ORIGIN)

    def test_refused_while_clones_exist(self):
        response = self.post(options={"force": True}, confirm="nixos-template")
        self.assertEqual(response.status_code, 409)
        self.assertIn("may be linked clones", response.json()["detail"])
        self.assertEqual(self.runs.list(), [])

    def test_refused_without_force(self):
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertIn("already exists", response.json()["detail"])

    def test_wrong_name(self):
        response = self.post(options={"force": True}, confirm="nope")
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
