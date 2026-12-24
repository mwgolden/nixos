"""Diagrams with a transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md, phase 5):
the transit network's own, the attached networks' transit nodes and
edges, the home network's view of the gateway, and the index.

    .venv/bin/python -m unittest discover -s tests -p test_transit_diagram.py
"""

import importlib.util
import pathlib
import re
import unittest

from test_transit import configs, host, nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("network_diagram", ROOT / "plugins" / "filter" / "network_diagram.py")
nd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nd)


def inventory(mutate=None):
    return nc.network_config_inventory(configs(mutate))


def model(inv, network, deployed=None):
    m = nd.network_diagram_model(inv, network, sorted(inv["hosts"]) if deployed is None else deployed)
    return m, {n["id"]: n for n in m["nodes"]}


class TransitNetwork(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()
        self.model, self.nodes = model(self.inv, "transit")

    def test_nodes(self):
        self.assertEqual(self.model["type"], "transit")
        self.assertEqual([g["id"] for g in self.model["groups"]], ["transit"])
        self.assertEqual(self.nodes["h_tgw"]["group"], "transit")
        self.assertEqual(self.nodes["h_tgw"]["type"], "transit_gateway")
        lab = self.nodes["att_lab"]
        self.assertEqual({k: lab[k] for k in ("kind", "network", "vlan", "route_table", "router", "peer")},
                         {"kind": "attachment", "network": "lab", "vlan": 101, "route_table": "spokes",
                          "router": "lab.router", "peer": "10.255.0.2"})
        self.assertEqual(self.nodes["up"]["network"], "home")

    def test_route_tables_on_the_model(self):
        self.assertEqual([t["name"] for t in self.model["route_tables"]], ["spokes", "services"])

    def test_edges(self):
        edges = {(e["from"], e["to"], e["kind"]): e["lines"] for e in self.model["edges"]}
        self.assertEqual(edges[("up", "h_tgw", "link")], ["ens18 management 192.168.1.30"])
        self.assertEqual(edges[("h_tgw", "att_lab", "link")], ["tgw101 vlan 101 10.255.0.1"])
        self.assertEqual(edges[("att_lab", "att_shared", "flow")], ["table spokes: 10.4.0.0/24"])
        self.assertEqual(edges[("att_shared", "att_build", "blocked")], ["table services blackholes 10.5.0.128/25"])
        self.assertNotIn(("att_lab", "att_build", "flow"), edges)

    def test_every_edge_end_is_drawn(self):
        ids = set(self.nodes) | {g["id"] for g in self.model["groups"]}
        for e in self.model["edges"]:
            self.assertIn(e["from"], ids)
            self.assertIn(e["to"], ids)

    def test_attachment_not_deployed(self):
        _, nodes = model(self.inv, "transit", [h for h in self.inv["hosts"] if h != "build.router"])
        self.assertTrue(nodes["att_build"]["pending"])
        self.assertIn("not deployed", nodes["att_build"]["lines"])
        self.assertFalse(nodes["att_lab"]["pending"])

    def test_no_attachments(self):
        def m(c):
            c["transit"]["network"]["attachments"] = []
            for name in ("lab", "build", "shared"):
                for h in c[name]["hosts"]:
                    h.pop("reach", None), h.pop("uses", None)
        _, nodes = model(inventory(m), "transit")
        self.assertEqual(nodes["transit_empty"]["kind"], "empty")

    def test_markdown(self):
        text = nd.network_diagram(self.inv, "transit", sorted(self.inv["hosts"]))
        self.assertIn("Transit network 10.255.0.0/24 on vmbr20, routed by tgw, managed on home at 192.168.1.30. "
                      "3 attachments, 2 route tables.", text)
        self.assertIn("| lab | 101 | 10.255.0.0/30 | tgw101 10.255.0.1 | lab.router 10.255.0.2 | spokes |", text)
        self.assertIn("## Route table services", text)
        self.assertIn("| 10.5.0.128/25 | blackhole | static |", text)
        self.assertIn("| lab.web 10.1.0.20 | shared.nats 10.4.0.12 | tcp 4222 |", text)
        self.assertIn("| tgw | transit_gateway | 130 | management |", text)


class Spokes(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def test_lab(self):
        m, nodes = model(self.inv, "lab")
        t = nodes["transit"]
        self.assertEqual({k: t[k] for k in ("kind", "network", "vlan", "route_table")},
                         {"kind": "transit", "network": "transit", "vlan": 101, "route_table": "spokes"})
        nats = nodes["tr_shared_nats"]
        self.assertEqual({k: nats[k] for k in ("kind", "network", "host", "ip")},
                         {"kind": "transit_host", "network": "shared", "host": "shared.nats", "ip": "10.4.0.12"})
        edges = {(e["from"], e["to"], e["kind"]): e["lines"] for e in m["edges"]}
        self.assertEqual(edges[("h_router", "transit", "link")], ["ens21 vlan 101 10.255.0.2"])
        self.assertEqual(edges[("h_web", "tr_shared_nats", "flow")], ["reach tcp 4222 through transit"])
        self.assertIn(("h_web", "tr_shared_nats", "uses"), edges)
        router = nodes["h_router"]
        self.assertIn({"name": "ens21", "role": "transit", "ip": "10.255.0.2", "bridge": "vmbr20", "vlan": 101},
                      router["interfaces"])
        self.assertIn("TRANSIT 10.255.0.2", router["lines"])

    def test_shared_sees_the_source(self):
        m, nodes = model(self.inv, "shared")
        self.assertEqual(nodes["tr_lab_web"]["host"], "lab.web")
        self.assertIn(("tr_lab_web", "h_nats", "flow"), {(e["from"], e["to"], e["kind"]) for e in m["edges"]})

    def test_build_has_no_transit_hosts(self):
        _, nodes = model(self.inv, "build")
        self.assertIn("transit", nodes)
        self.assertFalse(any(n["kind"] == "transit_host" for n in nodes.values()))

    def test_unattached_unchanged(self):
        inv = inventory(lambda c: (c.pop("transit"), host(c, "lab", "web").update(reach=[], uses=[])))
        m, nodes = model(inv, "lab")
        self.assertNotIn("transit", nodes)
        self.assertNotIn("ens21", [i["name"] for i in nodes["h_router"]["interfaces"]])

    def test_markdown(self):
        text = nd.network_diagram(self.inv, "lab", sorted(self.inv["hosts"]))
        self.assertIn("Attached to transit gateway transit (vlan 101, route table spokes)", text)
        self.assertIn("| web 10.1.0.20 | shared.nats 10.4.0.12 | tcp 4222 | out |", text)
        self.assertIn("| web | shared.nats | tcp 4222 | — | reach: through the transit gateway |", text)
        text = nd.network_diagram(self.inv, "shared", sorted(self.inv["hosts"]))
        self.assertIn("| lab.web 10.1.0.20 | nats 10.4.0.12 | tcp 4222 | in |", text)

    def test_mermaid_ids(self):
        # Node ids are safe Mermaid identifiers.
        for network in ("lab", "shared", "transit", "home"):
            chart = nd.network_diagram(self.inv, network, sorted(self.inv["hosts"]))
            for line in chart.split("```mermaid\n", 1)[1].split("```", 1)[0].splitlines()[1:]:
                start = line.strip().split("[", 1)[0].split(" ", 1)[0]
                self.assertRegex(start, r"^[A-Za-z_][A-Za-z0-9_]*$|^end$|^subgraph$|^classDef$|^class$", line)


class Home(unittest.TestCase):
    def test_gateway_on_home(self):
        inv = inventory()
        m, nodes = model(inv, "home")
        ref = nodes["r_transit"]
        self.assertEqual((ref["kind"], ref["network"], ref["host"], ref["ip"]),
                         ("router_ref", "transit", "transit.tgw", "192.168.1.30"))
        self.assertIn(("gw", "r_transit", "link"), {(e["from"], e["to"], e["kind"]) for e in m["edges"]})


class Targets(unittest.TestCase):
    def test_related_networks_are_redrawn(self):
        inv = inventory()
        self.assertEqual(nd.network_diagram_targets(inv, ["lab"]), ["lab", "home", "transit"])
        self.assertEqual(nd.network_diagram_targets(inv, ["transit"]), ["transit", "home", "lab", "build", "shared"])

    def test_index(self):
        inv = inventory()
        text = nd.network_diagram_index(inv, list(inv["networks"]), sorted(inv["hosts"]))
        self.assertIn("| [transit](transit.md) | transit | 10.255.0.0/24 | vmbr20 | 192.168.1.30 |", text)
        self.assertIn('n_transit <-->|"vlan 101, table spokes"| n_lab', text)
        self.assertIn('n_home -.-|"tgw management 192.168.1.30"| n_transit', text)


if __name__ == "__main__":
    unittest.main()
