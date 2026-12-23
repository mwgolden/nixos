"""Tests for the web app's template page (ui/server/template.py), the
linked-clone check in ui/server/proxmox.py, and template-build runs.

    .venv/bin/python -m unittest discover -s tests

Proxmox is faked, and nothing here runs the real bootstrap.sh: the
temporary repositories have a fake one that only prints check lines.
"""

import json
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
    from ui.server.access import ADMIN_ACTIONS, local_hosts, step_up_needed
    from ui.server.app import create_app
    from ui.server.locks import Locks
    from ui.server.networks import Networks
    from ui.server.proxmox import Proxmox
    from ui.server.runs import RunError, Runs
    from ui.server.template import Template
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

def ask_again(test):
    """Sessions whose login code doesn't count (access.LOGIN_STEPS_UP off),
    for the tests of asking again."""
    patcher = unittest.mock.patch("ui.server.access.LOGIN_STEPS_UP", False)
    patcher.start()
    test.addCleanup(patcher.stop)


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

    def __init__(self, vms, configs, storage_type="lvmthin"):
        self.vms, self.configs, self.calls = vms, configs, []
        self.snapshots = {}
        self.storage_type = storage_type
        self.iso_files = []  # in the node's ISO storage

    def storage(self, name):
        api = self

        class Storage:
            def get(self):
                return {"storage": name, "type": api.storage_type}

        return Storage()

    def nodes(self, node):
        api = self

        class Config:
            def __init__(self, vmid):
                self.vmid = vmid

            def get(self):
                api.calls.append(("config", self.vmid))
                return api.configs[self.vmid]

        class Snapshot:
            def __init__(self, vmid):
                self.vmid = vmid

            def get(self):
                api.calls.append(("snapshot", self.vmid))
                return api.snapshots.get(self.vmid, []) + [{"name": "current"}]

        class Vm:
            def __init__(self, vmid):
                self.config = Config(vmid)
                self.snapshot = Snapshot(vmid)

        class Qemu:
            def __call__(self, vmid):
                return Vm(vmid)

            def get(self):
                api.calls.append(("list",))
                return api.vms

        class Content:
            def __init__(self, storage):
                self.storage = storage

            def get(self, content=None):
                api.calls.append(("content", self.storage, content))
                if isinstance(api.iso_files, Exception):
                    raise api.iso_files
                return [{"volid": f"{self.storage}:iso/{f}", "content": "iso"} for f in api.iso_files]

        class NodeStorage:
            def __init__(self, storage):
                self.content = Content(storage)

        class Node:
            qemu = Qemu()

            def storage(self, name):
                return NodeStorage(name)

        return Node()


def make_proxmox(repo, vms, storage_type="lvmthin", configs=None):
    api = FakeApi(vms, configs or CONFIGS, storage_type)
    (repo / "proxmox").mkdir(exist_ok=True)
    (repo / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET=s\n")
    return Proxmox(repo, SETTINGS, client=lambda settings, secret: api), api


ALL = [{"vmid": 110, "name": "nixos-template", "template": 1}, {"vmid": 301, "name": "router"},
       {"vmid": 302, "name": "web"}, {"vmid": 303, "name": "other"}]
# 304 runs the template (tpl- tag), on LVM-thin: its disk is named like any
# other. 305 is the project's too, but runs another template.
TAGGED = ALL + [{"vmid": 304, "name": "ws", "tags": "nixlab;net-lab;tpl-nixos-2605;type-workstation"},
                {"vmid": 305, "name": "db", "tags": "nixlab;net-lab;tpl-nixos-2611;type-postgres"}]
CONFIGS[305] = {"scsi0": "local-lvm:vm-305-disk-0,size=20G"}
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
        # The template's own config is read only for its disk's storage.
        self.assertEqual(api.calls.count(("config", 110)), 1)

    def test_hosts_running_the_template_count(self):
        # F12.3: only VMs tagged tpl-<name>, or on its base disk.
        proxmox, _ = make_proxmox(self.repo, TAGGED)
        result = proxmox.linked_clones(110, "nixos-2605")
        self.assertEqual([(c["vmid"], c["base_disk"]) for c in result["clones"]], [(301, True), (304, False)])
        self.assertIn("it runs nixos-2605", result["clones"][1]["why"])
        self.assertEqual(result["storage_type"], "lvmthin")
        self.assertEqual([c["vmid"] for c in proxmox.linked_clones(110)["clones"]], [301])

    def test_template_builds_and_check_vms_never_count(self):
        # F10.6: tagged nixlab-template (a build, even a failed one) or
        # nixlab-template-check are never linked clones.
        vms = TAGGED + [{"vmid": 998, "name": "build", "tags": "nixlab-template;tpl-nixos-2605"},
                        {"vmid": 999, "name": "check", "tags": "nixlab;nixlab-template-check"}]
        CONFIGS[998] = CONFIGS[999] = {"scsi0": "local-lvm:base-110-disk-0/vm-999-disk-0"}
        proxmox, _ = make_proxmox(self.repo, vms)
        self.assertEqual([c["vmid"] for c in proxmox.linked_clones(110, "nixos-2605")["clones"]], [301, 304])

    def test_reads_fresh(self):
        proxmox, api = make_proxmox(self.repo, ALL)
        proxmox.vms()
        proxmox.linked_clones(110)
        self.assertEqual(api.calls.count(("list",)), 2)


class Guard(TemplateTestCase):
    def template(self, vms, storage_type="zfspool"):
        proxmox, self.api = make_proxmox(self.repo, vms, storage_type)
        return Template(self.repo, SETTINGS, proxmox, Locks(self.repo))

    def test_no_vm_110(self):
        self.assertIsNone(self.template([{"vmid": 302, "name": "web"}]).guard(force=False))

    def test_exists_without_force(self):
        self.assertIn("already exists", self.template(ALL).guard(force=False))

    def test_base_disk_clones_block_a_rebuild_on_zfs(self):
        problem = self.template(TAGGED).guard(force=True)
        self.assertIn("can't be rebuilt while VMs use its base disk", problem)
        self.assertIn("on zfspool storage: router (301)", problem)
        self.assertNotIn("ws (304)", problem)  # runs it, but on its own disk there

    def test_lvm_thin_allows_a_rebuild_with_clones(self):
        # F12.3: linked clones on LVM-thin don't need their template.
        self.assertIsNone(self.template(TAGGED, storage_type="lvmthin").guard(force=True))

    def test_rebuild_without_clones(self):
        vms = [v for v in ALL if v["vmid"] != 301]
        self.assertIsNone(self.template(vms).guard(force=True))

    def test_hosts_on_their_own_disks_dont_block(self):
        vms = [v for v in TAGGED if v["vmid"] != 301]
        self.assertIsNone(self.template(vms).guard(force=True))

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
        [card] = status["templates"]
        self.assertEqual((card["name"], card["vm"]["vmid"]), ("nixos-2605", 110))
        self.assertEqual(card["state"]["state"], "unrecorded")  # a template with no build record
        self.assertEqual([i["name"] for i in status["isos"]], ["nixos-installer-abc.iso"])
        self.assertEqual(status["prerequisites"],
                         {"ok": False, "items": [{"ok": True, "text": "docker"}, {"ok": False, "text": "nix thing"}]})
        self.assertIsNone(status["busy"])

    def test_missing_vm(self):
        status = self.template([{"vmid": 302, "name": "web"}]).status()
        self.assertEqual(status["templates"][0]["state"]["state"], "declared")
        self.assertIsNone(status["templates"][0]["vm"])
        self.assertFalse(status["prerequisites"]["ok"])  # no bootstrap.sh here


TWO = {"templates": {"default": "nixos-2605", "templates": {
    "nixos-2611": {"release": "26.11", "vm_id": 9011, "nixpkgs": {"rev": "b" * 40, "date": "2026-12-20"}},
    "nixos-2605": {"release": "26.05", "vm_id": 110, "vm_name": "nixos-template",
                   "nixpkgs": {"rev": "a" * 40, "date": "2026-12-01"}}}},
    "values": {}}


class TwoTemplates(Settings):
    """Settings whose loaded templates are nixos-2605 (VM 110) and
    nixos-2611 (VM 9011), as LiveSettings.loaded gives them."""
    loaded = TWO


TWO_SETTINGS = TwoTemplates(SETTINGS)
BUILT = "nixlab-template: {} release={} rev={} built=2026-12-21T10:00 run=terminal iso=x.iso"
CHECKED = "nixlab-template-checked: 2026-12-21T11:00 run=terminal"
NETWORK_FILES = {
    "lab": {"network": {"name": "lab"}, "hosts": [{"name": "ws", "vm_id": 304}, {"name": "web", "vm_id": 302},
                                                 {"name": "db", "vm_id": 305, "template": "nixos-2611"},
                                                 {"name": "new", "vm_id": 306, "template": "nixos-2611"}]},
}


class Cards(TemplateTestCase):
    """F15.1: one card per declared template."""

    def template(self, vms, configs=None):
        proxmox, self.api = make_proxmox(self.repo, vms, configs={**CONFIGS, **(configs or {})})
        return Template(self.repo, TWO_SETTINGS, proxmox, Locks(self.repo), network_configs=lambda: NETWORK_FILES)

    def status(self, vms, configs=None):
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            return self.template(vms, configs).status()

    def test_one_card_per_template_by_release(self):
        status = self.status(TAGGED, {110: {**CONFIGS[110], "description": BUILT.format("nixos-2605", "26.05", "a" * 40)
                                           + "\n" + CHECKED}})
        self.assertEqual([c["name"] for c in status["templates"]], ["nixos-2605", "nixos-2611"])
        self.assertEqual(status["default"], "nixos-2605")
        old, new = status["templates"]
        self.assertTrue(old["default"])
        self.assertEqual((old["vm_id"], old["vm_name"], old["release"]), (110, "nixos-template", "26.05"))
        self.assertEqual(old["state"]["state"], "checked")
        self.assertTrue(old["state"]["usable"])
        self.assertEqual(new["state"]["state"], "declared")  # no VM 9011
        self.assertIsNone(new["vm"])
        self.assertEqual(new["nixpkgs"]["date"], "2026-12-20")
        self.assertEqual(new["vm_name"], "nixos-2611")

    def test_isos_on_each_card(self):
        # F17.2: build/'s ISOs and Proxmox's, with states, on their template's card.
        build = self.repo / "build"
        build.mkdir()
        for name, rev in (("nixos-installer-nixos-2605-a.iso", "a" * 40), ("nixos-installer-nixos-2605-old.iso", "9" * 40),
                          ("nixos-installer-nixos-2611-b.iso", "b" * 40)):
            (build / name).write_bytes(b"x" * 2**20)
            (build / f"{name}.json").write_text(json.dumps({"template": name.split("-")[2] + "-" + name.split("-")[3],
                                                            "rev": rev, "built": "2026-12-21T10:00:00Z"}))
        (build / "nixos-installer-7sff6fc9glcw.iso").write_bytes(b"x")
        template = self.template(TAGGED, {110: {**CONFIGS[110], "description": BUILT.format("nixos-2605", "26.05", "a" * 40)
                                                .replace("iso=x.iso", "iso=nixos-installer-nixos-2605-a.iso")}})
        self.api.iso_files = ["nixos-installer-nixos-2605-a.iso", "nixos-installer-gone.iso"]
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            status = template.status()
        old, new = status["templates"]
        self.assertEqual({i["name"]: (i["state"], i["uploaded"]) for i in old["isos"]}, {
            "nixos-installer-nixos-2605-a.iso": ("current", True),
            "nixos-installer-nixos-2605-old.iso": ("stale", False)})
        built_from = next(i for i in old["isos"] if i["name"] == "nixos-installer-nixos-2605-a.iso")
        self.assertEqual((built_from["built_from"], built_from["size_mb"], built_from["built"]),
                         (["nixos-2605"], 1, "2026-12-21T10:00:00Z"))
        self.assertEqual([(i["name"], i["state"]) for i in new["isos"]], [("nixos-installer-nixos-2611-b.iso", "current")])
        # Every ISO, those on no card too.
        self.assertEqual({i["name"] for i in status["isos"]} - {i["name"] for i in old["isos"] + new["isos"]},
                         {"nixos-installer-7sff6fc9glcw.iso", "nixos-installer-gone.iso"})
        self.assertIsNone(status["iso_error"])
        self.assertIn(("content", "local", "iso"), self.api.calls)
        self.assertIsNone(status["iso_busy"])
        self.assertEqual(status["space"][0]["what"], "build/")

    def test_isos_when_proxmox_storage_cant_be_read(self):
        template = self.template(TAGGED)
        self.api.iso_files = RuntimeError("timed out")  # no 's': the fake's token, which messages hide
        (self.repo / "build").mkdir()
        (self.repo / "build" / "nixos-installer-nixos-2605-a.iso").write_bytes(b"x")
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            status = template.status()
        self.assertIn("Couldn't read Proxmox's ISO storage: timed out", status["iso_error"])
        self.assertIsNone(status["isos"][0]["uploaded"])

    def test_free_space(self):
        template = self.template(TAGGED)
        template.nix_store = self.repo  # a folder that exists, standing in for /nix
        usage = unittest.mock.Mock(free=9 * 2**30)
        with unittest.mock.patch("shutil.disk_usage", return_value=usage):
            space = template.space()
        self.assertEqual([(s["what"], s["free_gb"], s["min_gb"], s["ok"]) for s in space],
                         [("build/", 9.0, 10, False), ("the Nix store", 9.0, 8, True)])
        template.nix_store = self.repo / "no-nix"
        self.assertEqual([s["what"] for s in template.space()], ["build/"])

    def test_build_settings_and_rebuild_to_apply(self):
        # F15.7: cores set in the file, 2 on the VM: the card says to rebuild.
        import copy

        class Edited(Settings):
            loaded = copy.deepcopy(TWO)

        Edited.loaded["templates"]["templates"]["nixos-2605"]["cores"] = 4
        Edited.loaded["values"] = {"cores": 2, "memory_mb": 4096}
        Edited.loaded["sources"] = {"cores": "default", "memory_mb": "site"}
        proxmox, _ = make_proxmox(self.repo, ALL, configs={**CONFIGS, 110: {**CONFIGS[110], "cores": 2}})
        template = Template(self.repo, Edited(SETTINGS), proxmox, Locks(self.repo), network_configs=lambda: {})
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            old = template.status()["templates"][0]
        self.assertEqual(old["build"]["cores"], {"value": 4, "own": True, "inherited": 2, "from": "default"})
        self.assertEqual(old["build"]["memory_mb"], {"value": 4096, "own": False, "inherited": 4096, "from": "site"})
        self.assertEqual(old["drift"], [{"key": "cores", "file": 4, "vm": 2}])

    def test_hosts_on_and_asking(self):
        status = self.status(TAGGED)
        old, new = status["templates"]
        # From the tpl- tags.
        self.assertEqual(old["hosts_on"], [{"vmid": 304, "name": "ws", "network": "lab", "asks": "nixos-2605"}])
        self.assertEqual(new["hosts_on"], [{"vmid": 305, "name": "db", "network": "lab", "asks": "nixos-2611"}])
        # From the files: the default, and a host's own template:.
        asking = lambda name: sorted((h["id"], h["deployed"], h["runs"]) for h in status["hosts"] if h["template"] == name)
        self.assertEqual(asking("nixos-2605"), [("lab.web", True, None), ("lab.ws", True, "nixos-2605")])
        self.assertEqual(asking("nixos-2611"), [("lab.db", True, "nixos-2611"), ("lab.new", False, None)])

    def test_move_pending_shows_as_asking_for_another(self):
        vms = [dict(v, tags=v["tags"].replace("tpl-nixos-2611", "tpl-nixos-2605")) if v["vmid"] == 305 else v
               for v in TAGGED]
        status = self.status(vms)
        old, _ = status["templates"]
        self.assertIn({"vmid": 305, "name": "db", "network": "lab", "asks": "nixos-2611"}, old["hosts_on"])
        db = next(h for h in status["hosts"] if h["id"] == "lab.db")
        self.assertEqual((db["template"], db["deployed"], db["runs"]), ("nixos-2611", True, "nixos-2605"))

    def test_hosts_with_their_templates_and_where_they_come_from(self):
        files = {"lab": NETWORK_FILES["lab"],
                 "dmz": {"network": {"name": "dmz", "template": "nixos-2611"},
                         "hosts": [{"name": "proxy", "vm_id": 320}]}}
        vms = TAGGED + [{"vmid": 306, "name": "someone-else"}]  # 306's ID, not its name: not deployed
        proxmox, self.api = make_proxmox(self.repo, vms, configs=CONFIGS)
        template = Template(self.repo, TWO_SETTINGS, proxmox, Locks(self.repo), network_configs=lambda: files)
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            status = template.status()
        got = {h["id"]: (h["template"], h["source"], h["release"], h["deployed"], h["runs"]) for h in status["hosts"]}
        self.assertEqual(got, {
            "lab.ws": ("nixos-2605", "default", "26.05", True, "nixos-2605"),  # adopted
            "lab.web": ("nixos-2605", "default", "26.05", True, None),  # deployed, not adopted
            "lab.db": ("nixos-2611", "host", "26.11", True, "nixos-2611"),
            "lab.new": ("nixos-2611", "host", "26.11", False, None),
            "dmz.proxy": ("nixos-2611", "network", "26.11", False, None),
        })
        self.assertEqual(status["default_hosts"], {"total": 2, "deployed": 2, "undeployed": 0, "unknown": 0})
        self.assertEqual({h["skip_release_check"] for h in status["hosts"]}, {False})

    def test_hosts_without_proxmox_are_unknown(self):
        (self.repo / "proxmox").mkdir(exist_ok=True)
        template = self.template(ALL)
        (self.repo / "proxmox" / ".env").unlink()
        with unittest.mock.patch.dict("os.environ", {}, clear=True), \
                unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            status = template.status()
        self.assertEqual({h["deployed"] for h in status["hosts"]}, {None})
        self.assertEqual(status["default_hosts"], {"total": 2, "deployed": 0, "undeployed": 0, "unknown": 2})

    def test_not_adopted_and_undeclared(self):
        vms = TAGGED + [{"vmid": 307, "name": "old", "tags": "nixlab;net-home;type-webserver"},
                        {"vmid": 308, "name": "gone", "tags": "nixlab;net-home;tpl-nixos-2511"},
                        {"vmid": 999, "name": "check", "tags": "nixlab;nixlab-template-check;tpl-nixos-2605"},
                        {"vmid": 400, "name": "theirs", "tags": "other"}]
        status = self.status(vms)
        self.assertEqual(status["not_adopted"], [{"vmid": 307, "name": "old", "network": "home"}])
        self.assertEqual(status["undeclared"], [{"name": "nixos-2511", "hosts": [{"vmid": 308, "name": "gone"}]}])
        self.assertNotIn(999, [h["vmid"] for c in status["templates"] for h in c["hosts_on"]])

    def test_template_vm_states(self):
        vms = ALL + [{"vmid": 9011, "name": "nixos-2611", "tags": "nixlab-template;tpl-nixos-2611"}]
        status = self.status(vms, {9011: {"scsi0": "local-lvm:vm-9011-disk-0"},
                                   110: {**CONFIGS[110], "description": BUILT.format("nixos-2605", "26.05", "c" * 40)}})
        old, new = status["templates"]
        self.assertEqual(old["state"]["state"], "built")  # an older pin, not checked
        self.assertEqual(new["state"]["state"], "failed")  # tagged, not a template

    def test_proxmox_unreadable(self):
        (self.repo / "proxmox").mkdir(exist_ok=True)
        template = self.template(ALL)
        (self.repo / "proxmox" / ".env").unlink()
        with unittest.mock.patch.dict("os.environ", {}, clear=True), \
                unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            status = template.status()
        self.assertFalse(status["proxmox"]["available"])
        self.assertEqual([c["state"] for c in status["templates"]], [None, None])
        # The files still say who asks.
        self.assertEqual(len([h for h in status["hosts"] if h["template"] == "nixos-2611"]), 2)

    def test_isos_by_template(self):
        build = self.repo / "build"
        build.mkdir()
        for name in ("nixos-installer-nixos-2611-abc.iso", "nixos-installer-nixos-2605-def.iso",
                     "nixos-installer-xyz.iso"):
            (build / name).write_bytes(b"x")
        isos = {i["name"]: i["template"] for i in self.status(ALL)["isos"]}
        self.assertEqual(isos, {"nixos-installer-nixos-2611-abc.iso": "nixos-2611",
                                "nixos-installer-nixos-2605-def.iso": "nixos-2605", "nixos-installer-xyz.iso": ""})

    def test_guards_by_name(self):
        vms = ALL + [{"vmid": 9011, "name": "nixos-2611", "tags": "nixlab-template;tpl-nixos-2611"}]
        template = self.template(vms)
        self.assertIn("no template 'nope'", template.guard("nope"))
        self.assertIsNone(template.guard("nixos-2611"))  # a failed build: building again replaces it
        self.assertIn("nothing to rebuild", self.template(ALL).guard("nixos-2611", rebuild=True))
        self.assertIn("already exists", template.guard("nixos-2605"))
        self.assertIsNone(template.guard("nixos-2605", rebuild=True))  # LVM-thin
        foreign = self.template(ALL + [{"vmid": 9011, "name": "someones"}])
        self.assertIn("never touched", foreign.guard("nixos-2611"))
        self.assertIn("never touched", foreign.guard("nixos-2611", rebuild=True))

    def test_check_guard(self):
        template = self.template(ALL + [{"vmid": 9011, "name": "nixos-2611", "tags": "nixlab-template"}])
        self.assertIsNone(template.check_guard("nixos-2605"))
        self.assertIn("isn't a template yet", template.check_guard("nixos-2611"))
        self.assertIn("no template 'nope'", template.check_guard("nope"))

    def test_declared(self):
        default, known = self.template(ALL).declared()
        self.assertEqual((default, sorted(known)), ("nixos-2605", ["nixos-2605", "nixos-2611"]))
        self.assertEqual(known["nixos-2611"]["vm_name"], "nixos-2611")


NOW = 1_800_000_000
DAY = 86400


class Snapshots(TemplateTestCase):
    """F15.4: the move snapshots on the project's VMs."""

    def template(self, vms):
        proxmox, self.api = make_proxmox(self.repo, vms)
        self.api.snapshots = {
            304: [{"name": "nixlab-pre-nixos-2611-202612010000", "snaptime": NOW - 20 * DAY,
                   "description": "nixlab: before moving ws from nixos-2605\n(26.05) to nixos-2611 (26.11),\ngeneration 13. "
                                  "Run 20261201-0000-abcd."},
                  {"name": "before-my-change", "snaptime": NOW - 30 * DAY}],  # someone else's
            305: [{"name": "nixlab-pre-nixos-2611-202612200000", "snaptime": NOW - 2 * DAY}],
            110: [{"name": "nixlab-pre-x-202601010000", "snaptime": NOW - 99 * DAY}],  # the template: never listed
        }
        return Template(self.repo, TWO_SETTINGS, proxmox, Locks(self.repo), network_configs=lambda: NETWORK_FILES)

    def test_listed_oldest_first_with_age(self):
        out = self.template(TAGGED).snapshots(now=NOW)
        self.assertEqual([(s["host"], s["age_days"], s["old"], s["network"], s["declared"]) for s in out["snapshots"]],
                         [("ws", 20.0, True, "lab", True), ("db", 2.0, False, "lab", True)])
        self.assertEqual(out["old_days"], 14)
        self.assertNotIn(("snapshot", 110), self.api.calls)
        self.assertNotIn(("snapshot", 301), self.api.calls)  # not the project's

    def test_the_move_from_its_description_or_name(self):
        out = self.template(TAGGED).snapshots(now=NOW)
        ws, db = out["snapshots"]
        self.assertEqual((ws["from"], ws["to"], ws["generation"]), ("nixos-2605", "nixos-2611", 13))
        self.assertEqual((db["from"], db["to"], db["generation"]), (None, "nixos-2611", None))  # no description

    def test_a_host_on_its_channel(self):
        from ui.server.template import _snapshot_move
        self.assertEqual(_snapshot_move("x", "nixlab: before moving nixlab from its channel (26.05) to nixos-2605 (26.05), "
                                             "generation 12. Run r.")["from"], "its channel")

    def test_a_vm_not_in_the_files(self):
        vms = [dict(v, name="renamed") if v["vmid"] == 305 else v for v in TAGGED]
        out = self.template(vms).snapshots(now=NOW)
        self.assertEqual([(s["host"], s["declared"]) for s in out["snapshots"]], [("ws", True), ("renamed", False)])

    def test_rollback_guard(self):
        template = self.template(TAGGED)

        class Nets:
            def inventory(self):
                return {"hosts": {"lab.ws": {"vm_id": 304}, "lab.new": {"vm_id": 306}}}

        files = {"networks": Nets()}
        self.assertIsNone(template.rollback_guard(files, "lab", "ws", "nixlab-pre-nixos-2611-202612010000"))
        self.assertIn("no snapshot named", template.rollback_guard(files, "lab", "ws", "nixlab-pre-nope"))
        self.assertIn("isn't deployed", template.rollback_guard(files, "lab", "new", "nixlab-pre-nope"))
        self.assertIn("no host lab.db", template.rollback_guard(files, "lab", "db", "nixlab-pre-nope"))


class UpdatePlan(unittest.TestCase):
    """F15.5: Update all hosts on <template>, network by network, from the
    run's files and each VM's notes."""

    PIN = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"  # the fixture's nixos-2605

    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)

    def plan(self, notes, vms=None, name="nixos-2605"):
        vms = vms or [{"vmid": 113, "name": "router"}, {"vmid": 112, "name": "postgres"}]
        configs = {vmid: {"description": f"nixpkgs: template=nixos-2605 release=26.05 rev={rev}"}
                   for vmid, rev in notes.items()}
        proxmox, _ = make_proxmox(self.repo, vms, configs=configs)
        template = Template(self.repo, SETTINGS, proxmox, Locks(self.repo))
        files = {"networks": Networks(self.repo), "record": {"release": {"tag": "r1"}}}
        return template, files, template.update_plan(files, name)

    def test_order_and_what_is_current(self):
        _, _, plan = self.plan({113: "a" * 40, 112: self.PIN})
        lab = next(n for n in plan["networks"] if n["network"] == "lab")
        self.assertEqual((lab["hosts"], lab["current"]), (["router"], ["postgres"]))
        self.assertEqual(plan["release"], "r1")

    def test_both_behind_dependents_first(self):
        _, _, plan = self.plan({113: "a" * 40, 112: "channel:" + "b" * 40})
        lab = next(n for n in plan["networks"] if n["network"] == "lab")
        self.assertEqual(lab["hosts"], ["postgres", "router"])  # the router last

    def test_guard(self):
        template, files, _ = self.plan({113: self.PIN, 112: self.PIN})
        self.assertIn("on its pin already", template.update_guard(files, "lab", "nixos-2605"))
        template, files, _ = self.plan({113: "a" * 40, 112: self.PIN})
        self.assertIsNone(template.update_guard(files, "lab", "nixos-2605"))
        self.assertIn("no template 'nixos-9905'", template.update_guard(files, "lab", "nixos-9905"))


class MoveOrder(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)

    def test_dependents_first_the_router_last(self):
        proxmox, _ = make_proxmox(self.repo, [])
        template = Template(self.repo, SETTINGS, proxmox, Locks(self.repo))
        got = template.move_order({"networks": Networks(self.repo), "record": {"release": {"tag": "r1"}}})
        self.assertIsNone(got["error"])
        self.assertEqual(got["release"], "r1")
        self.assertEqual(got["order"]["lab"], ["lab.postgres", "lab.router"])
        self.assertEqual(set(got["order"]), {"home", "lab"})


class SnapshotArguments(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.runs = Runs(self.repo, Networks(self.repo), Locks(self.repo))

    def test_remove_one(self):
        self.assertEqual(self.runs.check("snapshot-remove", "lab", "router", snapshot="nixlab-pre-nixos-2611-202612010000"),
                         ("playbooks/remove-snapshots.yaml",
                          {"network": "lab", "host": "router", "snapshot": "nixlab-pre-nixos-2611-202612010000"}, []))
        for bad in (None, "before-my-change", "nixlab-pre-x;rm"):
            with self.assertRaises(RunError):
                self.runs.check("snapshot-remove", "lab", "router", snapshot=bad)

    def test_remove_old(self):
        self.assertEqual(self.runs.check("snapshot-remove-old", "lab", options={"older_than_days": 14}),
                         ("playbooks/remove-snapshots.yaml", {"network": "lab", "older_than_days": "14"}, []))
        with self.assertRaises(RunError):
            self.runs.check("snapshot-remove-old", "lab")
        with self.assertRaises(RunError):
            self.runs.check("snapshot-remove-old", "lab", options={"older_than_days": 0})

    def test_rollback(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("snapshot-rollback", "lab", "router", confirm="lab", snapshot="nixlab-pre-a-202612010000")
        self.assertIn("Type 'router'", str(caught.exception))
        self.assertEqual(self.runs.check("snapshot-rollback", "lab", "router", confirm="router",
                                         snapshot="nixlab-pre-a-202612010000"),
                         ("playbooks/move-template.yaml",
                          {"network": "lab", "host": "router", "rollback_snapshot": "nixlab-pre-a-202612010000"}, []))

    def test_update_all_on_a_template(self):
        runs = Runs(self.repo, Networks(self.repo), Locks(self.repo),
                    templates=lambda: ("nixos-2605", {"nixos-2605": {"name": "nixos-2605"}}))
        self.assertEqual(runs.check("template-update", "lab", confirm="nixos-2605", template="nixos-2605"),
                         ("playbooks/move-template.yaml", {"network": "lab", "host": "all", "nixos_update": "true",
                                                           "update_template": "nixos-2605"}, []))
        with self.assertRaises(RunError):
            runs.check("template-update", "lab", confirm="lab", template="nixos-2605")
        with self.assertRaises(RunError):
            runs.check("template-update", "lab", confirm="nixos-2611", template="nixos-2611")

    def test_other_runs_take_no_snapshot(self):
        with self.assertRaises(RunError):
            self.runs.check("deploy-host", "lab", "router", snapshot="nixlab-pre-a-202612010000")

    def test_admin_and_codes(self):
        from ui.server.access import ADMIN_ACTIONS, step_up_needed
        self.assertTrue({"snapshot-remove", "snapshot-remove-old", "snapshot-rollback", "template-update"} <= ADMIN_ACTIONS)
        self.assertTrue(step_up_needed("template-update", {}))
        self.assertTrue(step_up_needed("snapshot-rollback", {}))
        self.assertFalse(step_up_needed("snapshot-remove", {}))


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


class TemplateArguments(unittest.TestCase):
    """F15.1: runs for a named template."""

    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        known = {"nixos-2605": {"name": "nixos-2605", "vm_name": "nixos-template"},
                 "nixos-2611": {"name": "nixos-2611", "vm_name": "nixos-2611"}}
        self.runs = Runs(self.repo, Networks(self.repo), Locks(self.repo), templates=lambda: ("nixos-2605", known))

    def test_build_a_named_template(self):
        self.assertEqual(self.runs.check("template-build", template="nixos-2611"),
                         ("bootstrap.sh", {}, ["--template", "nixos-2611"]))
        self.assertEqual(self.runs.check("template-build"), ("bootstrap.sh", {}, []))

    def test_unknown_template(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("template-build", template="nixos-9905")
        self.assertIn("no template 'nixos-9905'", str(caught.exception))
        self.assertIn("Declared: nixos-2605, nixos-2611", str(caught.exception))

    def test_rebuild_types_the_template_name(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("template-build", template="nixos-2611", options={"rebuild": True}, confirm="nixos-2605")
        self.assertIn("Type 'nixos-2611'", str(caught.exception))
        self.assertEqual(self.runs.check("template-build", template="nixos-2611", options={"rebuild": True},
                                         confirm="nixos-2611"),
                         ("bootstrap.sh", {}, ["--template", "nixos-2611", "--rebuild"]))
        # The default, unnamed: its name.
        with self.assertRaises(RunError):
            self.runs.check("template-build", options={"force": True}, confirm="nixos-template")
        self.runs.check("template-build", options={"force": True}, confirm="nixos-2605")

    def test_force_and_rebuild_dont_go_together(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("template-build", template="nixos-2611", options={"force": True, "rebuild": True},
                            confirm="nixos-2611")
        self.assertIn("not both", str(caught.exception))

    def test_check_needs_a_template(self):
        with self.assertRaises(RunError):
            self.runs.check("template-check")
        self.assertEqual(self.runs.check("template-check", template="nixos-2611"),
                         ("playbooks/check-template.yaml", {"template": "nixos-2611"}, []))
        self.assertEqual(self.runs.check("template-check", template="nixos-2605", options={"adopt": True}),
                         ("playbooks/check-template.yaml", {"template": "nixos-2605", "adopt": "true"}, []))

    def test_other_runs_take_no_template(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("validate", template="nixos-2611")
        self.assertIn("isn't for a template", str(caught.exception))


class IsoRuns(unittest.TestCase):
    """F17.1: the ISO stages as runs, and a template built from an ISO."""

    PIN = {"rev": "1fbe61b5b2777efca71359c92e61e1a638760997", "narHash": "sha256-new="}
    ISO = "nixos-installer-nixos-2611-abc123.iso"

    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        known = {"nixos-2605": {"name": "nixos-2605", "nixpkgs": {"rev": "cf9d2fb", "narHash": "sha256-old="}},
                 "nixos-2611": {"name": "nixos-2611", "nixpkgs": self.PIN}}
        self.runs = Runs(self.repo, Networks(self.repo), Locks(self.repo), templates=lambda: ("nixos-2605", known))
        (self.repo / "build").mkdir()

    def iso(self, name=None, record=None):
        path = self.repo / "build" / (name or self.ISO)
        path.write_bytes(b"iso")
        if record is not None:
            pathlib.Path(f"{path}.json").write_text(json.dumps(record))
        return path.name

    def test_build_an_iso(self):
        self.assertEqual(self.runs.check("iso-build", template="nixos-2611"),
                         ("bootstrap.sh", {}, ["--template", "nixos-2611", "--iso-only"]))
        self.assertEqual(self.runs.check("iso-build"), ("bootstrap.sh", {}, ["--iso-only"]))
        with self.assertRaises(RunError):
            self.runs.check("iso-build", template="nixos-9905")
        self.assertEqual(self.runs.actions["iso-build"][3], "iso")

    def test_upload_an_iso(self):
        name = self.iso()
        self.assertEqual(self.runs.check("iso-upload", iso=name), ("bootstrap.sh", {}, ["--upload-only", f"build/{name}"]))
        self.assertEqual(self.runs.actions["iso-upload"][3], "iso-upload")

    def test_upload_names_an_iso_in_build(self):
        for bad in (None, "", "other.iso", "../x.iso", "nixos-installer-a/b.iso", "nixos-installer-..iso",
                    "nixos-installer-x.img"):
            with self.subTest(bad=bad), self.assertRaises(RunError) as caught:
                self.runs.check("iso-upload", iso=bad)
            self.assertIn("isn't an installer ISO", str(caught.exception))
        with self.assertRaises(RunError) as caught:
            self.runs.check("iso-upload", iso="nixos-installer-nixos-2611-missing.iso")
        self.assertEqual(caught.exception.status, 404)
        self.assertIn("no nixos-installer-nixos-2611-missing.iso in build/", str(caught.exception))

    def test_upload_takes_no_template(self):
        with self.assertRaises(RunError) as caught:
            self.runs.check("iso-upload", iso=self.iso(), template="nixos-2611")
        self.assertIn("isn't for a template", str(caught.exception))

    def test_template_from_an_iso_with_its_pin(self):
        name = self.iso(record={"template": "nixos-2611", **self.PIN})
        self.assertEqual(self.runs.check("template-build", template="nixos-2611", iso=name),
                         ("bootstrap.sh", {}, ["--template", "nixos-2611", "--from-iso", f"build/{name}"]))

    def test_template_from_an_iso_of_another_pin(self):
        name = self.iso(record={"template": "nixos-2611", **self.PIN})
        with self.assertRaises(RunError) as caught:
            self.runs.check("template-build", iso=name)  # the default, nixos-2605
        self.assertEqual(caught.exception.status, 409)
        self.assertIn("built from 1fbe61b (nixos-2611), but template nixos-2605 is pinned to cf9d2fb",
                      str(caught.exception))

    def test_template_from_an_iso_without_a_record(self):
        # --allow-unknown stays a terminal's (3.11).
        with self.assertRaises(RunError) as caught:
            self.runs.check("template-build", template="nixos-2611", iso=self.iso())
        self.assertIn("has no record", str(caught.exception))

    def test_template_from_an_iso_and_rebuild(self):
        name = self.iso(record=self.PIN)
        self.assertEqual(self.runs.check("template-build", template="nixos-2611", iso=name, options={"rebuild": True},
                                         confirm="nixos-2611")[2],
                         ["--template", "nixos-2611", "--from-iso", f"build/{name}", "--rebuild"])

    def test_other_runs_take_no_iso(self):
        for action, template in (("validate", None), ("iso-build", "nixos-2611"), ("template-check", "nixos-2611")):
            with self.subTest(action=action), self.assertRaises(RunError) as caught:
                self.runs.check(action, template=template, iso=self.iso())
            self.assertIn("isn't for an ISO", str(caught.exception))

    def test_clean_up(self):
        self.assertEqual(self.runs.check("iso-clean"), ("bootstrap.sh", {}, ["--clean"]))
        self.assertEqual(self.runs.actions["iso-clean"][3], "iso")

    def test_delete_one(self):
        # In build/ or only in Proxmox: the playbook finds it, and refuses what a template was built from.
        self.assertEqual(self.runs.check("iso-delete", iso="nixos-installer-gone.iso"),
                         ("proxmox/clean-isos.yaml", {"iso_remove": "nixos-installer-gone.iso"}, []))
        self.assertEqual(self.runs.actions["iso-delete"][3], "iso")
        for bad in (None, "debian.iso", "nixos-installer-a/../b.iso"):
            with self.subTest(bad=bad), self.assertRaises(RunError):
                self.runs.check("iso-delete", iso=bad)

    def test_roles(self):
        # Decision 16: operators build and upload ISOs; a template from one stays admin.
        self.assertNotIn("iso-build", ADMIN_ACTIONS)
        self.assertNotIn("iso-upload", ADMIN_ACTIONS)
        self.assertNotIn("iso-clean", ADMIN_ACTIONS)
        self.assertNotIn("iso-delete", ADMIN_ACTIONS)
        self.assertIn("template-build", ADMIN_ACTIONS)
        self.assertFalse(step_up_needed("iso-build", {}))
        self.assertFalse(step_up_needed("iso-upload", {}))

    def client(self, role):
        web = self.repo / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(self.repo)
        if role != "admin":
            accounts.add(role, "a long password here", role, SECRET)
        client = TestClient(create_app(accounts, local_hosts(PORT), root=self.repo, web_dist=web, runs=self.runs),
                            base_url=BASE)
        log_in(client, accounts, **({} if role == "admin" else {"name": role, "password": "a long password here"}))
        return client

    def test_through_the_api(self):
        name = self.iso(record=self.PIN)
        started = []
        with unittest.mock.patch.object(Runs, "start", lambda _self, action, *a, **kw: started.append((action, kw))
                                        or {"id": "x"}):
            operator = self.client("operator")
            self.assertEqual(operator.post("/api/runs", json={"action": "iso-build", "template": "nixos-2611"},
                                           headers=ORIGIN).status_code, 200)
            self.assertEqual(operator.post("/api/runs", json={"action": "iso-upload", "iso": name},
                                           headers=ORIGIN).status_code, 200)
            self.assertEqual(operator.post("/api/runs", json={"action": "template-build", "template": "nixos-2611",
                                                              "iso": name}, headers=ORIGIN).status_code, 403)
            viewer = self.client("viewer")
            self.assertEqual(viewer.post("/api/runs", json={"action": "iso-build"}, headers=ORIGIN).status_code, 403)
        self.assertEqual([(a, kw.get("iso"), kw.get("template")) for a, kw in started],
                         [("iso-build", None, "nixos-2611"), ("iso-upload", name, None)])


class BuildApi(unittest.TestCase):
    def setUp(self):
        ask_again(self)
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        proxmox, _ = make_proxmox(self.repo, ALL, "zfspool")
        locks = Locks(self.repo)
        template = Template(self.repo, SETTINGS, proxmox, locks)
        self.runs = Runs(self.repo, Networks(self.repo), locks, templates=template.declared)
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
        response = self.post(options={"force": True}, confirm="nixos-2605")
        self.assertEqual(response.status_code, 409)
        self.assertIn("use its base disk", response.json()["detail"])
        self.assertEqual(self.runs.list(), [])

    def test_refused_without_force(self):
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertIn("already exists", response.json()["detail"])

    def test_wrong_name(self):
        response = self.post(options={"force": True}, confirm="nope")
        self.assertEqual(response.status_code, 400)

    def test_rebuild_asks_for_a_code(self):
        response = self.client.post("/api/runs", json={"action": "template-build", "options": {"rebuild": True},
                                                       "confirm": "nixos-2605"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 403)

    def test_check_names_a_declared_template(self):
        response = self.client.post("/api/runs", json={"action": "template-check", "template": "nixos-9905"},
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 400)
        self.assertIn("no template 'nixos-9905'", response.json()["detail"])

    def test_check_refused_by_its_guard(self):
        with unittest.mock.patch.object(Template, "check_guard", return_value="VM 110 isn't a template yet"):
            response = self.client.post("/api/runs", json={"action": "template-check", "template": "nixos-2605"},
                                        headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.runs.list(), [])

    def test_templates_page(self):
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            response = self.client.get("/api/templates")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([c["name"] for c in response.json()["templates"]], ["nixos-2605"])


if __name__ == "__main__":
    unittest.main()
