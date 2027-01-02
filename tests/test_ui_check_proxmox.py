"""Tests for the Proxmox state check's comparison (ui/server/check_proxmox.py;
docs/plans/SCHEDULED-CHECKS.md, C1.1).

    .venv/bin/python -m unittest tests.test_ui_check_proxmox
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server.check_proxmox import findings  # noqa: E402


def host(network, name, vm_id, template=None):
    return {"id": f"{network}.{name}", "name": name, "vm_id": vm_id, "network": {"name": network},
            **({"template": template} if template else {})}


INVENTORY = {"hosts": {h["id"]: h for h in (host("lab", "router", 113), host("lab", "db", 112),
                                             host("lab", "web", 111, template="nixos-2611"), host("home", "gitea", 130))}}


def vm(vmid, name, status="running", tags="nixlab;net-lab;tpl-nixos-2605", template=False):
    return {"vmid": vmid, "name": name, "status": status, "tags": tags, "template": template}


def ids(items):
    return [i["id"] for i in items]


class FindingsTest(unittest.TestCase):
    def test_all_well(self):
        vms = [vm(113, "router"), vm(112, "db"), vm(111, "web", tags="nixlab;net-lab;tpl-nixos-2611"),
               vm(130, "gitea", tags="nixlab;net-home")]
        items, state = findings(INVENTORY, vms, default_template="nixos-2605")
        self.assertEqual(items, [])
        self.assertEqual(state, {"seen": ["home.gitea", "lab.db", "lab.router", "lab.web"]})

    def test_stopped(self):
        items, _ = findings(INVENTORY, [vm(112, "db", status="stopped")], default_template="nixos-2605")
        self.assertEqual(ids(items), ["stopped:lab.db"])
        self.assertEqual((items[0]["severity"], items[0]["subject"], items[0]["link"]),
                         ("warn", "lab.db", "#/networks/lab/host/db"))
        self.assertIn("stopped", items[0]["text"])

    def test_gone_only_when_seen_before(self):
        # Never deployed: not a finding.
        items, state = findings(INVENTORY, [], default_template="nixos-2605")
        self.assertEqual(items, [])
        # Seen, then gone: reported, and again on the next run.
        items, state = findings(INVENTORY, [], previous={"seen": ["lab.db"]})
        self.assertEqual(ids(items), ["gone:lab.db"])
        self.assertEqual(items[0]["severity"], "bad")
        items, state = findings(INVENTORY, [], previous=state)
        self.assertEqual(ids(items), ["gone:lab.db"])
        # Deployed again: gone from the list.
        items, state = findings(INVENTORY, [vm(112, "db")], previous=state, default_template="nixos-2605")
        self.assertEqual(items, [])
        # Its entry taken out: forgotten.
        fewer = {"hosts": {k: v for k, v in INVENTORY["hosts"].items() if k != "lab.db"}}
        _, state = findings(fewer, [], previous={"seen": ["lab.db"]})
        self.assertEqual(state, {"seen": []})

    def test_a_vm_with_another_name_is_not_the_host(self):
        items, _ = findings(INVENTORY, [vm(112, "something-else")], previous={"seen": ["lab.db"]})
        self.assertEqual(ids(items), ["gone:lab.db", "unnamed:112"])

    def test_unnamed_vms(self):
        vms = [vm(150, "left-over"), vm(101, "nixlab", tags="nixlab"), vm(9001, "nixos-2611", template=True),
               vm(160, "by-hand", tags="")]
        items, _ = findings(INVENTORY, vms, ui_vm_id=101)
        self.assertEqual(ids(items), ["unnamed:150"])
        self.assertEqual((items[0]["subject"], items[0]["link"]), ("proxmox", "#/networks/lab"))
        self.assertIn("for lab", items[0]["text"])

    def test_moves_pending(self):
        vms = [vm(112, "db", tags="nixlab;net-shared;tpl-nixos-2605"), vm(111, "web", tags="nixlab;net-lab;tpl-nixos-2605")]
        items, _ = findings(INVENTORY, vms, default_template="nixos-2605")
        self.assertEqual(ids(items), ["move:lab.db", "template:lab.web"])
        self.assertIn("network shared", items[0]["text"])
        self.assertIn("runs nixos-2605, and its file asks for nixos-2611", items[1]["text"])
        # Not adopted (no tpl- tag): nothing to say about its template.
        items, _ = findings(INVENTORY, [vm(111, "web", tags="nixlab;net-lab")], default_template="nixos-2605")
        self.assertEqual(items, [])


class ServerTest(unittest.TestCase):
    """The check as the server registers it, against the server tests'
    fixture networks and FakeProxmox (C1.2)."""

    def setUp(self):
        import shutil
        from fastapi.testclient import TestClient
        from tests.test_ui_server import BASE, PORT, FakeProxmox, log_in, make_accounts, make_repo
        from ui.server.access import local_hosts
        from ui.server.app import create_app

        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        self.accounts = make_accounts(self.repo)
        self.proxmox = FakeProxmox()
        app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=self.repo / "web",
                         proxmox=self.proxmox, run_checks=False)
        self.client = TestClient(app, base_url=BASE)
        self.assertEqual(log_in(self.client, self.accounts).status_code, 200)

    def run_check(self):
        import time
        from tests.test_ui_server import ORIGIN
        response = self.client.post("/api/checks/proxmox/run", headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        for _ in range(300):
            mine = next(c for c in self.client.get("/api/checks").json()["checks"] if c["name"] == "proxmox")
            if mine["ran_at"] and not mine["running"]:
                return mine
            time.sleep(0.01)
        self.fail("the check didn't run")

    def test_it_reads_proxmox_afresh_and_finds_the_stopped_router(self):
        mine = self.run_check()
        self.assertIsNone(mine["error"])
        self.assertIn(True, self.proxmox.calls)  # refresh=True: the pages' copy is renewed too
        self.assertIn("stopped:lab.router", ids(mine["items"]))
        self.assertNotIn("unnamed:112", ids(mine["items"]))  # no nixlab tag

    def test_proxmox_down_is_its_error(self):
        self.proxmox.available = False
        mine = self.run_check()
        self.assertEqual(mine["error"], "Couldn't read Proxmox: down")


if __name__ == "__main__":
    unittest.main()
