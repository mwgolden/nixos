"""The web app's server with a transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md,
phase 6): the networks list, the diagrams and the route lookup.

    .venv/bin/python -m unittest discover -s tests -p test_ui_transit.py
"""

import pathlib
import shutil
import tempfile
import unittest

from test_ui_server import BASE, PORT, FakeProxmox, TestClient, create_app, local_hosts, log_in, make_accounts

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "transit"


class Transit(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        shutil.copytree(FIXTURES, self.repo / "networks")
        shutil.copytree(ROOT / "tests" / "fixtures" / "networks" / "site", self.repo / "networks" / "site")
        (self.repo / "proxmox").mkdir()
        (self.repo / "plugins").symlink_to(ROOT / "plugins")
        web = self.repo / "web"
        web.mkdir()
        (web / "index.html").write_text("<!doctype html><title>nixlab</title>")
        self.accounts = make_accounts(self.repo)
        app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=web, proxmox=FakeProxmox())
        self.client = TestClient(app, base_url=BASE)
        self.assertEqual(log_in(self.client, self.accounts).status_code, 200)

    def test_overview(self):
        data = self.client.get("/api/networks").json()
        self.assertTrue(data["valid"], data)
        by = {n["name"]: n for n in data["networks"]}
        self.assertEqual(by["transit"]["type"], "transit")
        self.assertEqual(by["transit"]["attachments"], ["lab", "build", "shared"])
        self.assertEqual(by["transit"]["route_tables"], ["spokes", "services"])
        self.assertEqual(by["lab"]["transit"], "transit")
        self.assertIsNone(by["home"]["transit"])
        self.assertEqual(by["lab"]["attachments"], [])

    def test_diagrams(self):
        transit = self.client.get("/api/networks/transit/diagram")
        self.assertEqual(transit.status_code, 200, transit.text)
        model = transit.json()["model"]
        self.assertEqual(model["type"], "transit")
        self.assertIn("attachment", {n["kind"] for n in model["nodes"]})
        self.assertEqual([t["name"] for t in model["route_tables"]], ["spokes", "services"])
        lab = self.client.get("/api/networks/lab/diagram").json()["model"]
        self.assertIn("transit_host", {n["kind"] for n in lab["nodes"]})

    def lookup(self, src, dst, network="transit"):
        return self.client.get(f"/api/networks/{network}/transit/lookup", params={"src": src, "dst": dst})

    def test_lookup_both_ways(self):
        data = self.lookup("lab.web", "shared.nats").json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["src"], {"host": "lab.web", "network": "lab", "ip": "10.1.0.20"})
        self.assertEqual(data["dst"], {"host": "shared.nats", "network": "shared", "ip": "10.4.0.12"})
        self.assertEqual((data["forward"]["table"], data["forward"]["result"]), ("spokes", "shared"))
        self.assertEqual((data["back"]["table"], data["back"]["result"]), ("services", "lab"))

    def test_lookup_no_route(self):
        data = self.lookup("lab.web", "build.runner").json()
        self.assertFalse(data["ok"])
        self.assertEqual(data["forward"]["result"], "no route")
        self.assertIn("has no route to 10.5.0.20", data["problem"])

    def test_lookup_by_address(self):
        data = self.lookup("shared.nats", "10.5.0.150").json()
        self.assertEqual(data["dst"], {"host": None, "network": "build", "ip": "10.5.0.150"})
        self.assertEqual(data["forward"]["result"], "blackhole")
        data = self.lookup("shared.nats", "8.8.8.8").json()
        self.assertFalse(data["ok"])
        self.assertIn("isn't in any network attached to transit", data["problem"])

    def test_lookup_refusals(self):
        self.assertEqual(self.lookup("home.webserver", "shared.nats").status_code, 400)
        self.assertEqual(self.lookup("nope", "shared.nats").status_code, 400)
        self.assertEqual(self.lookup("lab.web", "not-an-address").status_code, 400)
        self.assertEqual(self.lookup("lab.web", "shared.nats", network="lab").status_code, 404)

    def preview(self, *changes):
        response = self.client.post("/api/networks/transit/preview", json={"changes": list(changes)},
                                    headers={"Origin": BASE})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_route_table_edits(self):
        """The changes the route tables tab makes (ui/web/src/Transit.tsx), on the draft's preview."""
        tables = ["network", "route_tables"]
        data = self.preview(
            {"op": "append", "path": tables + [0, "propagations"], "value": "build"},
            {"op": "append", "path": tables + [0, "routes"], "value": {"cidr": "10.5.0.0/25", "attachment": "build"}},
            {"op": "append", "path": tables, "value": {"name": "spare", "propagations": []}},
            {"op": "set", "path": ["network", "attachments", 1, "route_table"], "value": "spare"},
        )
        self.assertTrue(data["valid"], data["errors"])
        net = data["data"]["network"]
        self.assertEqual(net["route_tables"][0], {"name": "spokes", "propagations": ["shared", "build"],
                                                  "routes": [{"cidr": "10.5.0.0/25", "attachment": "build"}]})
        self.assertEqual(net["attachments"][1]["route_table"], "spare")
        self.assertIn("# A transit gateway joining lab, build and shared.", data["text"])

    def test_route_table_edit_refused_by_the_checks(self):
        data = self.preview({"op": "delete", "path": ["network", "route_tables", 1, "propagations", 0]})
        self.assertFalse(data["valid"])
        self.assertTrue(any("route table services (used by shared) has no route to 10.1.0.20" in e
                            for e in data["errors"] + data["other_errors"]), data)

    def test_signed_out(self):
        self.client.cookies.clear()
        self.assertEqual(self.lookup("lab.web", "shared.nats").status_code, 401)


if __name__ == "__main__":
    unittest.main()


class TransitRouters(unittest.TestCase):
    """deploy-network's transit_routers option (ui/server/runs.py)."""

    def setUp(self):
        from ui.server.locks import Locks
        from ui.server.networks import Networks
        from ui.server.runs import RunError, Runs
        self.RunError = RunError
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        shutil.copytree(FIXTURES, self.repo / "networks")
        shutil.copytree(ROOT / "tests" / "fixtures" / "networks" / "site", self.repo / "networks" / "site")
        (self.repo / "plugins").symlink_to(ROOT / "plugins")
        self.runs = Runs(self.repo, Networks(self.repo), Locks(self.repo))

    def test_locks_the_attached_networks(self):
        _, extra, _ = self.runs.check("deploy-network", network="transit", options={"transit_routers": True})
        self.assertEqual(extra["transit_routers"], "true")
        self.assertEqual(extra["nixlab_lock_also"], "build,lab,shared")

    def test_off(self):
        _, extra, _ = self.runs.check("deploy-network", network="transit", options={"transit_routers": False})
        self.assertNotIn("nixlab_lock_also", extra)

    def test_only_on_a_transit_network(self):
        with self.assertRaisesRegex(self.RunError, "isn't a transit network with attachments"):
            self.runs.check("deploy-network", network="lab", options={"transit_routers": True})
