"""Tests for the Proxmox storage check (ui/server/check_storage.py, and
Proxmox.storage in ui/server/proxmox.py; docs/plans/SCHEDULED-CHECKS.md, E5).

    .venv/bin/python -m unittest tests.test_ui_check_storage
"""

import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server.check_storage import snapshot_findings, storage_findings, used_names  # noqa: E402
from ui.server.proxmox import Proxmox  # noqa: E402

GB = 1024 ** 3


def row(name, used, total, kind="lvmthin", active=True, enabled=True):
    return {"storage": name, "type": kind, "used": int(used * GB), "total": int(total * GB), "active": active,
            "enabled": enabled}


class Findings(unittest.TestCase):
    def test_used_names(self):
        settings = {"disk_storage": "local-lvm", "cloudinit_storage": "local-lvm", "iso_storage": "local"}
        inventory = {"hosts": {"lab.db": {"data_disks": [{"storage": "tank"}]}, "lab.web": {}}}
        self.assertEqual(used_names(settings, inventory), ["local", "local-lvm", "tank"])
        self.assertEqual(used_names({}, None), [])

    def test_fullness(self):
        rows = [row("local-lvm", 85, 100), row("tank", 95, 100, kind="zfspool"), row("local", 10, 100, kind="dir")]
        items = storage_findings(rows, ["local", "local-lvm", "tank"])
        self.assertEqual([(i["id"], i["severity"]) for i in items],
                         [("storage-full:local-lvm", "warn"), ("storage-full:tank", "bad")])
        self.assertIn("85% full (85 GB of 100 GB)", items[0]["text"])
        self.assertIn("LVM-thin pool that fills stops every VM", items[0]["text"])
        self.assertNotIn("LVM-thin", items[1]["text"])

    def test_missing_and_inactive(self):
        items = storage_findings([row("local-lvm", 1, 100, active=False), row("other", 99, 100)],
                                 ["local-lvm", "tank"])
        self.assertEqual([(i["id"], i["severity"]) for i in items],
                         [("storage-inactive:local-lvm", "bad"), ("storage-missing:tank", "bad")])
        # Storages the project doesn't use aren't its business.
        self.assertNotIn("other", " ".join(i["text"] for i in items))

    def test_no_size_no_finding(self):
        self.assertEqual(storage_findings([row("nfs", 0, 0, kind="nfs")], ["nfs"]), [])


class Snapshots(unittest.TestCase):
    def view(self, snapshots, available=True, errors=()):
        return {"proxmox": {"available": available, "error": None if available else "Couldn't read Proxmox: down"},
                "snapshots": snapshots, "errors": list(errors), "old_days": 14}

    def snap(self, vmid, host, network, age, old):
        return {"vmid": vmid, "host": host, "network": network, "name": f"nixlab-pre-nixos-2611-20261201{vmid}00",
                "age_days": age, "old": old}

    def test_old_ones_only(self):
        items = snapshot_findings(self.view([self.snap(112, "db", "lab", 20.4, True), self.snap(111, "web", "lab", 2, False),
                                             self.snap(150, "stray", None, 30, True)]))
        self.assertEqual([(i["subject"], i["severity"]) for i in items], [("lab.db", "warn"), ("proxmox", "warn")])
        self.assertIn("for 20 days", items[0]["text"])
        self.assertEqual(items[0]["link"], "#/templates/snapshots")

    def test_read_errors_and_proxmox_down(self):
        items = snapshot_findings(self.view([], errors=["Couldn't read db (112)'s snapshots: timed out"]))
        self.assertEqual([i["severity"] for i in items], ["info"])
        with self.assertRaises(RuntimeError):
            snapshot_findings(self.view([], available=False))


class Reader(unittest.TestCase):
    SETTINGS = {"proxmox_api_host": "pve.example", "proxmox_api_user": "ansible@pve",
                "proxmox_api_token_id": "automation", "proxmox_node": "com"}

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "proxmox").mkdir()
        (self.repo / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET='s3cret'\n")
        self.refuse = False

    def client(self, settings, secret):
        test = self

        class Storage:
            def get(self):
                if test.refuse:
                    raise ConnectionError(f"refused for token {secret}")
                return [{"storage": "local-lvm", "type": "lvmthin", "used": 5, "total": 10, "active": 1, "enabled": 1},
                        {"storage": "local", "type": "dir", "used": 1, "total": 4, "active": 0},
                        {"type": "broken"}]

        class Node:
            storage = Storage()

        class Api:
            def nodes(self, node):
                return Node()

        return Api()

    def test_reads_the_rows(self):
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            rows = Proxmox(self.repo, self.SETTINGS, client=self.client).storage()
        self.assertEqual(rows, [
            {"storage": "local-lvm", "type": "lvmthin", "used": 5, "total": 10, "active": True, "enabled": True},
            {"storage": "local", "type": "dir", "used": 1, "total": 4, "active": False, "enabled": True}])

    def test_a_failure_hides_the_secret(self):
        self.refuse = True
        with unittest.mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(RuntimeError) as caught:
            Proxmox(self.repo, self.SETTINGS, client=self.client).storage()
        self.assertNotIn("s3cret", str(caught.exception))


class ServerTest(unittest.TestCase):
    """The check as the server registers it (C5.3)."""

    def test_check_now(self):
        import time
        from fastapi.testclient import TestClient
        from tests.test_ui_server import BASE, ORIGIN, PORT, FakeProxmox, log_in, make_accounts, make_repo
        from ui.server.access import local_hosts
        from ui.server.app import create_app

        class Proxmox(FakeProxmox):
            def storage(self):
                return [row("local-lvm", 95, 100), row("local", 1, 100, kind="dir")]

            def snapshots(self, vmid):
                return [{"name": "nixlab-pre-nixos-2611-202612010000", "snaptime": int(time.time()) - 20 * 86400}] \
                    if int(vmid) == 113 else []

        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo)
        (repo / "web").mkdir()
        (repo / "web" / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(repo)
        app = create_app(accounts, local_hosts(PORT), root=repo, web_dist=repo / "web", proxmox=Proxmox(), run_checks=False)
        client = TestClient(app, base_url=BASE)
        self.assertEqual(log_in(client, accounts).status_code, 200)
        self.assertEqual(client.post("/api/checks/storage/run", headers=ORIGIN).status_code, 200)
        for _ in range(300):
            mine = next(c for c in client.get("/api/checks").json()["checks"] if c["name"] == "storage")
            if mine["ran_at"] and not mine["running"]:
                break
            time.sleep(0.01)
        self.assertIsNone(mine["error"])
        found = {i["id"]: i for i in mine["items"]}
        self.assertEqual(found["storage-full:local-lvm"]["severity"], "bad")
        self.assertIn("snapshot:113:nixlab-pre-nixos-2611-202612010000", found)
        self.assertEqual(found["snapshot:113:nixlab-pre-nixos-2611-202612010000"]["subject"], "lab.router")


if __name__ == "__main__":
    unittest.main()
