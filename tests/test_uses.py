"""Tests for uses: (docs/plans/HOST-DEPENDENCIES.md, phase 2): validation,
unopened uses and the deploy level, the inventory and graph, client
networks and the diagrams.

    .venv/bin/python -m unittest discover -s tests
"""

import copy
import importlib.util
import unittest

from test_derived import host
from test_dmz import add_dmz
from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc, second_lab

spec = importlib.util.spec_from_file_location("network_diagram", ROOT / "plugins" / "filter" / "network_diagram.py")
nd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nd)

HOME2 = {"network": {"name": "home2", "type": "home", "bridge": "vmbr9", "cidr": "192.168.50.0/24",
                     "gateway": "192.168.50.1", "nameserver": "192.168.50.1", "reserved": []},
         "hosts": [{"name": "app", "type": "webserver", "vm_id": 150, "ip": "192.168.50.10"}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def add_network(self, config):
        config = copy.deepcopy(config)
        self.files.append({"file": config["network"]["name"], "config": config})
        self.configs[config["network"]["name"]] = config

    def add(self, network, entry):
        self.configs[network]["hosts"].append(entry)
        return entry

    def web(self, uses, network="lab", **extra):
        """A webserver on lab (or home) with these uses: entries."""
        if network == "lab":
            return self.add("lab", {"name": "web", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40",
                                    "uses": uses, **extra})
        return self.add(network, {"name": "web", "type": "webserver", "vm_id": 141, "ip": "192.168.1.41",
                                  "uses": uses, **extra})

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def inventory(self):
        return nc.network_config_inventory(self.configs)

    def assertError(self, fragment):
        found = self.errors()
        self.assertTrue(any(fragment in e for e in found), f"no error containing {fragment!r} in {found}")

    def unopened(self):
        return [w for w in self.warnings() if "stops until then" in w]


class Validation(Base):
    def test_valid(self):
        self.web([{"host": "postgres", "port": 5432, "why": "app database"}, {"host": "lab.postgres", "port": 9187}])
        self.assertEqual(self.errors(), [])

    def test_not_a_list(self):
        self.web({"host": "postgres"})
        self.assertError("uses must be a list")

    def test_entry_not_a_mapping(self):
        self.web(["postgres"])
        self.assertError("must be a mapping with host")

    def test_unknown_key(self):
        self.web([{"host": "postgres", "ports": 5432}])
        self.assertError("uses entry postgres: unknown setting ports")

    def test_host_missing(self):
        self.web([{"port": 5432}])
        self.assertError("host must be a host's name")

    def test_bad_port(self):
        self.web([{"host": "postgres", "port": 70000}])
        self.assertError("port must be from 1 to 65535")

    def test_bad_proto(self):
        self.web([{"host": "postgres", "proto": "icmp"}])
        self.assertError("proto must be tcp or udp")

    def test_why_must_be_text(self):
        self.web([{"host": "postgres", "why": ["x"]}])
        self.assertError("why must be text")

    def test_listed_twice(self):
        self.web([{"host": "postgres", "port": 5432}, {"host": "postgres", "port": 5432}])
        self.assertError("listed twice")

    def test_same_host_other_ports_is_fine(self):
        self.web([{"host": "postgres", "port": 5432}, {"host": "postgres", "port": 9187}, {"host": "postgres"}])
        self.assertEqual(self.errors(), [])

    def test_unknown_network(self):
        self.web([{"host": "nowhere.postgres"}])
        self.assertError("there is no network nowhere")

    def test_unknown_host(self):
        self.web([{"host": "mysql"}])
        self.assertError("mysql isn't a host of network lab")

    def test_unknown_host_elsewhere(self):
        self.web([{"host": "home.mysql"}])
        self.assertError("mysql isn't a host of network home")

    def test_itself(self):
        self.web([{"host": "web"}])
        self.assertError("a host can't use itself")

    def test_not_on_a_router(self):
        host(self.configs, "lab", "router")["uses"] = [{"host": "postgres"}]
        self.assertError("uses isn't used on a router")

    def test_sibling_isolated_networks(self):
        self.add_network(second_lab(self.configs["lab"]))
        self.web([{"host": "lab2.postgres", "port": 5432}])
        self.assertError("hosts on lab can't reach network lab2")

    def test_isolated_to_another_home_network(self):
        self.add_network(HOME2)
        self.web([{"host": "home2.app", "port": 80}])
        self.assertError("hosts on lab can't reach network home2")

    def test_unknown_port_warns(self):
        self.web([{"host": "postgres", "port": 1234}])
        self.assertEqual(self.errors(), [])
        self.assertTrue(any("isn't known to listen on tcp 1234" in w for w in self.warnings()))

    def test_known_port_doesnt_warn(self):
        self.web([{"host": "postgres", "port": 5432}])
        self.assertFalse([w for w in self.warnings() if "known to listen" in w])


class Unopened(Base):
    def test_same_lan_needs_nothing(self):
        self.web([{"host": "postgres", "port": 5432}])
        self.assertEqual(self.unopened(), [])

    def test_upstream_without_reach(self):
        self.web([{"host": "home.gitea", "port": 3000}])
        self.assertEqual(self.errors(), [])
        [w] = self.unopened()
        self.assertIn("host web (network lab): uses home.gitea (tcp 3000) on another network, which its router, "
                      "router, drops. Add {host: home.gitea, port: 3000} to its reach:", w)
        self.assertEqual(self.inventory()["hosts"]["lab.web"]["deploy_blocked"], [w])

    def test_upstream_with_reach(self):
        self.web([{"host": "home.gitea", "port": 3000}], reach=[{"host": "home.gitea", "port": 3000}])
        self.assertEqual(self.unopened(), [])
        [u] = self.inventory()["hosts"]["lab.web"]["uses"]
        self.assertEqual(u, {"host": "home.gitea", "port": 3000, "proto": "tcp", "why": "", "opened": "reach"})

    def test_reach_for_another_port_doesnt_count(self):
        self.web([{"host": "home.gitea", "port": 3000}], reach=[{"host": "home.gitea", "port": 22}])
        self.assertEqual(len(self.unopened()), 1)

    def test_reach_for_another_proto_doesnt_count(self):
        self.web([{"host": "home.gitea", "port": 3000, "proto": "udp"}], reach=[{"host": "home.gitea", "port": 3000}])
        [w] = self.unopened()
        self.assertIn("port: 3000, proto: udp}", w)

    def test_use_without_port_opened_by_any_reach(self):
        self.web([{"host": "home.gitea"}], reach=[{"host": "home.gitea", "port": 22}])
        self.assertEqual(self.unopened(), [])

    def test_use_without_port_unopened_says_port(self):
        self.web([{"host": "home.gitea"}])
        [w] = self.unopened()
        self.assertIn("(any tcp port)", w)
        self.assertIn("port: <port>}", w)

    def test_home_to_home(self):
        self.add_network(HOME2)
        self.web([{"host": "home2.app", "port": 80}], network="home")
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.unopened(), [])

    def test_home_to_isolated_with_expose(self):
        # The lab fixture's postgres exposes 5432.
        self.web([{"host": "lab.postgres", "port": 5432}], network="home")
        self.assertEqual(self.unopened(), [])
        self.assertEqual(self.inventory()["hosts"]["home.web"]["uses"][0]["opened"], "expose")

    def test_home_to_isolated_without_expose(self):
        self.web([{"host": "lab.postgres", "port": 9187}], network="home")
        [w] = self.unopened()
        self.assertIn("which lab's router, router, lets in only through a port forward. Add an expose: entry for "
                      "tcp 9187 to postgres in networks/lab.yaml", w)

    def test_home_to_isolated_router(self):
        self.web([{"host": "lab.router", "port": 22}], network="home")
        self.assertEqual(self.unopened(), [])

    def test_dmz_to_lan_without_reach(self):
        add_dmz(self.configs)
        self.add("lab", {"name": "app", "type": "webserver", "zone": "dmz", "vm_id": 141, "ip": "10.1.1.41",
                         "uses": [{"host": "postgres", "port": 5432}]})
        [w] = self.unopened()
        self.assertIn("from the DMZ, which its router, router, drops. Add {host: postgres, port: 5432}", w)

    def test_dmz_to_lan_with_reach(self):
        add_dmz(self.configs)
        self.add("lab", {"name": "app", "type": "webserver", "zone": "dmz", "vm_id": 141, "ip": "10.1.1.41",
                         "uses": [{"host": "postgres", "port": 5432}], "reach": [{"host": "postgres", "port": 5432}]})
        self.assertEqual(self.unopened(), [])

    def test_dmz_proxy_route_opens(self):
        add_dmz(self.configs)
        host(self.configs, "lab", "proxy")["uses"] = [{"host": "forge", "port": 3000}]
        self.assertEqual(self.unopened(), [])

    def test_lan_to_dmz(self):
        add_dmz(self.configs)
        self.web([{"host": "proxy", "port": 443}])
        self.assertEqual(self.unopened(), [])


class Graph(Base):
    def test_uses_edges(self):
        self.web([{"host": "postgres", "port": 5432, "why": "app database"}])
        [e] = [e for e in nc.host_relations(self.inventory()) if e["source"] == "uses"]
        self.assertEqual(e, {"from": "lab.web", "to": "lab.postgres", "port": 5432, "proto": "tcp",
                             "source": "uses", "why": "app database", "where": "networks/lab.yaml: host web, uses",
                             "order": True, "opened": "none needed", "blocked": ""})

    def test_deploy_order(self):
        # web is listed after postgres in the file anyway; put it first.
        self.configs["lab"]["hosts"].insert(1, {"name": "web", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40",
                                                "uses": [{"host": "postgres"}]})
        self.assertEqual(nc.network_config_deploy_order(self.inventory(), "lab"),
                         ["lab.router", "lab.postgres", "lab.web"])


class ClientNetworks(Base):
    def test_home_host_on_another_network(self):
        self.add_network(HOME2)
        self.add("home2", {"name": "db", "type": "postgres", "vm_id": 151, "ip": "192.168.50.11"})
        self.web([{"host": "home2.db", "port": 5432}], network="home")
        inv = self.inventory()
        self.assertEqual(nc.host_client_networks(inv["hosts"]["home2.db"], inv),
                         ["192.168.50.0/24", "192.168.1.41/32"])

    def test_home_host_to_exposed_isolated_host_is_covered(self):
        # home's subnet is already there: postgres exposes ports to it.
        self.web([{"host": "lab.postgres", "port": 5432}], network="home")
        inv = self.inventory()
        self.assertEqual(nc.host_client_networks(inv["hosts"]["lab.postgres"], inv), ["10.1.0.0/24", "192.168.1.0/24"])

    def test_isolated_host_arrives_as_its_router(self):
        self.add("home", {"name": "db", "type": "postgres", "vm_id": 151, "ip": "192.168.1.51"})
        self.web([{"host": "home.db", "port": 5432}], reach=[{"host": "home.db", "port": 5432}])
        inv = self.inventory()
        # As before uses: existed, from the upstream rule.
        self.assertEqual(nc.host_client_networks(inv["hosts"]["home.db"], inv), ["192.168.1.0/24", "192.168.1.13/32"])


class Diagram(Base):
    def test_edge_table_and_blocked_node(self):
        self.web([{"host": "postgres", "port": 5432, "why": "app database"}, {"host": "home.gitea", "port": 3000}])
        inv = self.inventory()
        model = nd.network_diagram_model(inv, "lab", nd.network_diagram_deployed(inv))
        uses = [e for e in model["edges"] if e["kind"] == "uses"]
        # home.gitea isn't drawn on lab's diagram: no upstream rule names it.
        self.assertEqual(uses, [{"from": "h_web", "to": "h_postgres", "kind": "uses",
                                 "lines": ["uses tcp 5432", "app database"]}])
        web = next(n for n in model["nodes"] if n.get("host") == "lab.web")
        self.assertEqual(len(web["deploy_blocked"]), 1)
        text = nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv))
        self.assertIn("h_web ==>|\"uses tcp 5432<br/>app database\"| h_postgres", text)
        self.assertIn("## Dependencies", text)
        self.assertIn("| web | postgres | tcp 5432 | app database | nothing needed |", text)
        self.assertIn("| web | home.gitea | tcp 3000 | — | nothing: deploys stop |", text)

    def test_edge_to_an_upstream_host(self):
        self.web([{"host": "home.gitea", "port": 3000}], reach=[{"host": "home.gitea", "port": 3000}])
        inv = self.inventory()
        model = nd.network_diagram_model(inv, "lab", nd.network_diagram_deployed(inv))
        self.assertIn({"from": "h_web", "to": "up_h_gitea", "kind": "uses", "lines": ["uses tcp 3000"]},
                      model["edges"])

    def test_not_opened_label(self):
        add_dmz(self.configs)
        self.add("lab", {"name": "app", "type": "webserver", "zone": "dmz", "vm_id": 141, "ip": "10.1.1.41",
                         "uses": [{"host": "postgres", "port": 5432}]})
        inv = self.inventory()
        model = nd.network_diagram_model(inv, "lab", nd.network_diagram_deployed(inv))
        self.assertIn({"from": "h_app", "to": "h_postgres", "kind": "uses", "lines": ["uses tcp 5432", "not opened"]},
                      model["edges"])

    def test_no_section_without_uses(self):
        inv = self.inventory()
        self.assertNotIn("## Dependencies", nd.network_diagram(inv, "lab", nd.network_diagram_deployed(inv)))


if __name__ == "__main__":
    unittest.main()
