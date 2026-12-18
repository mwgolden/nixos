"""Tests for uses: (docs/plans/completed/HOST-DEPENDENCIES.md, phase 2): validation,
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
        self.assertIn("host web (network lab): uses home.gitea (tcp 3000) on another network, which lab.router "
                      "drops. Add {host: home.gitea, port: 3000} to its reach:, then redeploy lab.router.", w)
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
        self.assertIn("which lab.router lets in only through a port forward. Add an expose: entry for "
                      "tcp 9187 to postgres in networks/lab.yaml", w)

    def test_home_to_isolated_router(self):
        self.web([{"host": "lab.router", "port": 22}], network="home")
        self.assertEqual(self.unopened(), [])

    def test_dmz_to_lan_without_reach(self):
        add_dmz(self.configs)
        self.add("lab", {"name": "app", "type": "webserver", "zone": "dmz", "vm_id": 141, "ip": "10.1.1.41",
                         "uses": [{"host": "postgres", "port": 5432}]})
        [w] = self.unopened()
        self.assertIn("from the DMZ, which lab.router drops. Add {host: postgres, port: 5432}", w)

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


class Detection(Base):
    """host_relations_suggested, uses_ignore and their warnings (phase 3)."""

    def ws(self, environment, network="lab", **extra):
        """A workstation whose settings.environment holds the values."""
        ip = "10.1.0.40" if network == "lab" else "192.168.1.41"
        return self.add(network, {"name": "ws", "type": "workstation", "vm_id": 140, "ip": ip,
                                  "settings": {"environment": environment}, **extra})

    def findings(self, app=None):
        if app:
            for network, hosts in app.items():
                self.configs[network]["app_settings"] = hosts
        return nc.host_relations_suggested(self.inventory())

    def pairs(self, app=None):
        return [(f["from"], f["to"]) for f in self.findings(app)]

    def suggestions(self):
        return [w for w in self.warnings() if "doesn't declare uses" in w]

    def test_address_in_settings(self):
        self.ws({"PG": "jdbc:postgresql://10.1.0.12:5432/db"})
        [f] = self.findings()
        self.assertEqual(f, {"from": "lab.ws", "to": "lab.postgres", "key": "lab.ws->lab.postgres", "ignored": False,
                             "evidence": [{"where": "networks/lab.yaml: host ws", "key": "settings.environment.PG",
                                           "value": "jdbc:postgresql://10.1.0.12:5432/db", "port": 5432,
                                           "what": "postgres's address"}]})

    def test_address_in_application_settings(self):
        self.web([])
        self.assertEqual(self.findings({"lab": {"web": {"database": {"HOST": "10.1.0.12"}}}})[0]["evidence"],
                         [{"where": "app-settings/lab/web.yaml", "key": "database.HOST", "value": "10.1.0.12",
                           "port": None, "what": "postgres's address"}])

    def test_full_names_and_other_networks(self):
        self.ws({"A": "postgres.lab.home.arpa:5432", "B": "https://gitea.home.arpa/x"})
        self.assertEqual(self.pairs(), [("lab.ws", "lab.postgres"), ("lab.ws", "home.gitea")])

    def test_proxy_name_points_at_the_backend(self):
        add_dmz(self.configs)  # proxy route git.lab.home.arpa -> forge
        self.ws({"GIT": "https://git.lab.home.arpa/"})
        self.assertEqual(self.pairs(), [("lab.ws", "lab.forge")])
        self.assertEqual(self.findings()[0]["evidence"][0]["what"], "forge's proxy name")

    def test_bare_names_only_where_a_host_goes(self):
        self.ws({"A": "postgres", "B": "my-postgres:5432", "C": "postgres-old:5432", "D": "user@postgres-x"})
        self.assertEqual(self.pairs(), [])
        for value in ("postgres:5432", "jdbc:postgresql://postgres/db", "http://user@postgres:5432/"):
            with self.subTest(value=value):
                self.configs["lab"]["hosts"][-1]["settings"]["environment"] = {"A": value}
                self.assertEqual(self.pairs(), [("lab.ws", "lab.postgres")])

    def test_bare_names_only_on_its_own_network(self):
        self.ws({"A": "gitea:3000"})  # home's gitea is gitea.home.arpa from here
        self.assertEqual(self.pairs(), [])

    def test_no_partial_addresses(self):
        self.ws({"A": "10.1.0.120", "B": "10.1.0.12.5", "C": "110.1.0.12"})
        self.assertEqual(self.pairs(), [])

    def test_own_address_and_routers_skipped(self):
        self.ws({"SELF": "10.1.0.40:8080", "GW": "10.1.0.1"})
        self.assertEqual(self.pairs(), [])

    def test_covered_by_an_edge(self):
        self.ws({"PG": "10.1.0.12:5432"}, uses=[{"host": "postgres", "port": 5432}])
        self.assertEqual(self.pairs(), [])

    def test_covered_by_an_edge_the_other_way(self):
        # monitoring scrapes postgres; postgres naming monitoring is the same pair.
        self.add("lab", {"name": "mon", "type": "monitoring", "vm_id": 141, "ip": "10.1.0.41",
                         "settings": {"scrape": [{"job": "pg", "targets": ["10.1.0.12:9187"]}]}})
        self.configs["lab"]["app_settings"] = {}
        self.assertEqual([p for p in self.pairs() if "lab.mon" in p], [])

    def test_allowed_networks_client(self):
        self.ws({})
        host(self.configs, "lab", "postgres")["settings"]["allowed_networks"] = ["10.1.0.40/32", "home", "10.1.0.0/24"]
        [f] = self.findings()
        self.assertEqual((f["from"], f["to"], f["evidence"][0]["key"]),
                         ("lab.ws", "lab.postgres", "settings.allowed_networks[0]"))
        self.assertIn("networks/lab.yaml: host postgres lets ws in (settings.allowed_networks[0]: 10.1.0.40/32)",
                      self.suggestions()[0])

    def test_reach_without_uses(self):
        self.ws({}, reach=[{"host": "home.gitea", "port": 3000}])
        [f] = self.findings()
        self.assertEqual((f["from"], f["to"], f["evidence"][0]["value"]), ("lab.ws", "home.gitea", "home.gitea:3000"))
        self.assertIn("has reach: home.gitea:3000, but ws doesn't declare uses: home.gitea.", self.suggestions()[0])

    def test_reach_with_uses(self):
        self.ws({}, reach=[{"host": "home.gitea", "port": 3000}], uses=[{"host": "home.gitea", "port": 3000}])
        self.assertEqual(self.pairs(), [])

    def test_evidence_grouped_per_pair(self):
        self.ws({"A": "10.1.0.12:5432", "B": "postgres:5432"})
        [f] = self.findings()
        self.assertEqual(len(f["evidence"]), 2)
        [w] = self.suggestions()
        self.assertEqual(w, "host ws (network lab): networks/lab.yaml: host ws has settings.environment.A: "
                            "10.1.0.12:5432, which is postgres's address (and 1 more), but ws doesn't declare "
                            "uses: postgres. Declare it, or add {host: postgres} to its uses_ignore.")

    def test_findings_are_warnings(self):
        self.ws({"A": "10.1.0.12:5432"})
        self.assertEqual(self.errors(), [])
        self.assertEqual(len(self.suggestions()), 1)

    def test_ignore_a_pair(self):
        self.ws({"A": "10.1.0.12:5432", "B": "https://gitea.home.arpa/"},
                uses_ignore=[{"host": "postgres", "why": "only a default"}])
        self.assertEqual([(f["to"], f["ignored"]) for f in self.findings()],
                         [("lab.postgres", True), ("home.gitea", False)])
        [w] = self.suggestions()
        self.assertIn("uses: home.gitea", w)

    def test_ignore_all(self):
        self.ws({"A": "10.1.0.12:5432", "B": "https://gitea.home.arpa/"}, uses_ignore="all")
        self.assertTrue(all(f["ignored"] for f in self.findings()))
        self.assertEqual(self.suggestions(), [])
        self.assertTrue(self.inventory()["hosts"]["lab.ws"]["uses_ignore_all"])

    def test_stale_ignore(self):
        self.ws({}, uses_ignore=[{"host": "home.gitea"}])
        self.assertIn("host ws (network lab): uses_ignore entry home.gitea: nothing suggests ws uses it any more. "
                      "Remove the entry.", self.warnings())

    def test_ignore_validation(self):
        for value, fragment in (({"host": "postgres"}, "uses_ignore must be a list, or all"),
                                (["postgres"], "must be a mapping with host"),
                                ([{"host": "postgres", "reason": "x"}], "unknown setting reason"),
                                ([{"why": "x"}], "host must be a host's name"),
                                ([{"host": "postgres", "why": 1}], "why must be text"),
                                ([{"host": "postgres"}, {"host": "postgres"}], "listed twice"),
                                ([{"host": "mysql"}], "mysql isn't a host of network lab"),
                                ([{"host": "home.nope"}], "nope isn't a host of network home")):
            with self.subTest(value=value):
                self.setUp()
                self.ws({}, uses_ignore=value)
                self.assertError(fragment)

    def test_ignore_and_use_the_same_host(self):
        self.ws({}, uses=[{"host": "lab.postgres", "port": 5432}], uses_ignore=[{"host": "postgres"}])
        self.assertError("postgres is in uses too")


if __name__ == "__main__":
    unittest.main()
