"""Tests for the transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md): the route
model in plugins/filter/transit.py, validation of transit networks and of
reach:/uses: across them, and the inventory they give.

    .venv/bin/python -m unittest discover -s tests
"""

import copy
import importlib.util
import pathlib
import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "transit"

spec = importlib.util.spec_from_file_location("transit", ROOT / "plugins" / "filter" / "transit.py")
transit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transit)


def configs(mutate=None):
    """The transit fixtures as {name: config}, after mutate(configs)."""
    result = {f["file"]: f["config"] for f in load_networks(FIXTURES)}
    if mutate:
        mutate(result)
    return result


def files(c):
    return [{"file": name, "config": config} for name, config in sorted(c.items())]


def host(c, network, name):
    return next(h for h in c[network]["hosts"] if h["name"] == name)


def table(c, name):
    return next(t for t in c["transit"]["network"]["route_tables"] if t["name"] == name)


def attachment(c, network):
    return next(a for a in c["transit"]["network"]["attachments"] if a["network"] == network)


class RouteModel(unittest.TestCase):
    def setUp(self):
        self.c = configs()
        self.tr = self.c["transit"]

    def test_propagated_routes(self):
        routes = transit.transit_effective_routes(self.tr, self.c)
        self.assertEqual(routes["spokes"], [{"cidr": "10.4.0.0/24", "target": "shared", "source": "propagated",
                                              "origin": "shared lan"}])

    def test_most_specific_first(self):
        routes = transit.transit_effective_routes(self.tr, self.c)["services"]
        self.assertEqual([r["cidr"] for r in routes], ["10.5.0.128/25", "10.1.0.0/24", "10.5.0.0/24"])

    def test_dmz_propagates_only_when_asked(self):
        attachment(self.c, "lab")["propagate"] = ["lan", "dmz"]
        routes = transit.transit_effective_routes(self.tr, self.c)["services"]
        self.assertIn({"cidr": "10.1.1.0/24", "target": "lab", "source": "propagated", "origin": "lab dmz"}, routes)

    def test_static_replaces_propagated_with_the_same_prefix(self):
        table(self.c, "services")["routes"].append({"cidr": "10.1.0.0/24", "blackhole": True})
        routes = transit.transit_effective_routes(self.tr, self.c)["services"]
        self.assertEqual([r for r in routes if r["cidr"] == "10.1.0.0/24"],
                         [{"cidr": "10.1.0.0/24", "target": "blackhole", "source": "static", "origin": "static"}])

    def test_lookup(self):
        look = transit.transit_lookup(self.tr, self.c, "lab", "10.4.0.12")
        self.assertEqual((look["table"], look["result"], look["route"]["cidr"]), ("spokes", "shared", "10.4.0.0/24"))
        self.assertEqual(transit.transit_lookup(self.tr, self.c, "lab", "10.5.0.20")["result"], "no route")
        self.assertEqual(transit.transit_lookup(self.tr, self.c, "shared", "10.5.0.150")["result"], "blackhole")
        self.assertEqual(transit.transit_lookup(self.tr, self.c, "shared", "10.5.0.20")["result"], "build")
        self.assertEqual(transit.transit_lookup(self.tr, self.c, "home", "10.4.0.12"),
                         {"table": "", "route": None, "result": "no route"})

    def test_path_both_ways(self):
        self.assertTrue(transit.transit_path(self.tr, self.c, "lab", "10.1.0.20", "shared", "10.4.0.12")["ok"])

    def test_path_with_no_route_there(self):
        path = transit.transit_path(self.tr, self.c, "lab", "10.1.0.20", "build", "10.5.0.20")
        self.assertFalse(path["ok"])
        self.assertIn("route table spokes (used by lab) has no route to 10.5.0.20", path["problem"])

    def test_path_with_no_route_back(self):
        path = transit.transit_path(self.tr, self.c, "build", "10.5.0.150", "shared", "10.4.0.12")
        self.assertFalse(path["ok"])
        self.assertIn("services (used by shared) blackholes 10.5.0.150", path["problem"])
        self.assertIn("can't get back", path["problem"])

    def test_kernel_tables(self):
        self.assertEqual(transit.transit_kernel_tables(self.tr), {"spokes": 100, "services": 101})


class Validation(unittest.TestCase):
    def errors(self, mutate=None):
        return nc.network_config_errors(files(configs(mutate)), TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self, mutate=None):
        return nc.network_config_warnings(files(configs(mutate)), TEMPLATE_VM_ID, TEMPLATE_IP)

    def assertError(self, mutate, *parts):
        errors = self.errors(mutate)
        self.assertTrue(any(all(p in e for p in parts) for e in errors), f"no error with {parts} in {errors}")

    def test_fixtures_are_valid(self):
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.warnings(), [])

    def test_repo_networks_still_valid(self):
        self.assertEqual(nc.network_config_errors(load_networks(ROOT / "networks"), TEMPLATE_VM_ID, TEMPLATE_IP), [])

    # The transit network itself

    def test_transit_network_has_no_gateway_or_dhcp(self):
        def m(c):
            c["transit"]["network"]["gateway"] = "10.255.0.1"
            c["transit"]["network"]["dhcp"] = {"start": "10.255.0.100", "end": "10.255.0.110"}
        errors = self.errors(m)
        self.assertTrue(any("unknown setting network.gateway: a transit network has none" in e for e in errors), errors)
        self.assertTrue(any("unknown setting network.dhcp" in e for e in errors), errors)

    def test_transit_network_needs_upstream(self):
        self.assertError(lambda c: c["transit"]["network"].pop("upstream"), "a transit network needs upstream")

    def test_transit_network_upstream_must_be_home(self):
        self.assertError(lambda c: c["transit"]["network"].update(upstream="lab"), "upstream 'lab' must be a home network")

    def test_only_the_gateway_on_a_transit_network(self):
        self.assertError(lambda c: c["transit"]["hosts"].append({"name": "web", "type": "webserver", "vm_id": 131,
                                                                  "ip": "192.168.1.31"}),
                         "exactly one host, of type transit_gateway")

    def test_gateway_only_on_a_transit_network(self):
        self.assertError(lambda c: c["build"]["hosts"].append({"name": "tgw", "type": "transit_gateway",
                                                                "vm_id": 504, "ip": "10.5.0.30"}),
                         "only goes in a network of type transit")

    def test_gateway_ip_is_on_the_upstream(self):
        self.assertError(lambda c: host(c, "transit", "tgw").update(ip="10.255.0.20"),
                         "not a usable address in home's 192.168.1.0/24")

    def test_gateway_takes_no_data_disks(self):
        self.assertError(lambda c: host(c, "transit", "tgw").update(data_disks=[{"size_gb": 10, "storage": "local-lvm"}]),
                         "data_disks isn't used on a transit_gateway")

    def test_gateway_takes_no_reach(self):
        self.assertError(lambda c: host(c, "transit", "tgw").update(reach=[{"host": "shared.nats", "port": 4222}]),
                         "reach isn't used on a transit_gateway")

    def test_attachments_only_on_a_transit_network(self):
        self.assertError(lambda c: c["lab"]["network"].update(attachments=[]),
                         "network.attachments is only for a network of type transit")

    def test_transit_cidr_is_unique(self):
        self.assertError(lambda c: c["transit"]["network"].update(cidr="10.4.0.0/24"), "overlaps 10.4.0.0/24")

    # Attachments

    def test_attach_only_isolated_networks(self):
        self.assertError(lambda c: c["transit"]["network"]["attachments"].append(
            {"network": "home", "vlan": 104, "link": "10.255.0.12/30", "route_table": "spokes"}),
            "attachment home: only isolated networks attach")

    def test_attach_an_existing_network(self):
        self.assertError(lambda c: attachment(c, "lab").update(network="nowhere"),
                         "network must be a network in networks/, not 'nowhere'")

    def test_attach_once(self):
        self.assertError(lambda c: c["transit"]["network"]["attachments"].append(
            {"network": "lab", "vlan": 104, "link": "10.255.0.12/30", "route_table": "spokes"}),
            "lab is attached twice")

    def test_attach_to_one_gateway(self):
        def m(c):
            other = copy.deepcopy(c["transit"])
            other["network"].update(name="transit2", bridge="vmbr21", cidr="10.254.0.0/24")
            other["network"]["attachments"] = [{"network": "lab", "vlan": 101, "link": "10.254.0.0/30",
                                                "route_table": "spokes"}]
            other["hosts"][0].update(vm_id=131, ip="192.168.1.31")
            c["transit2"] = other
        self.assertError(m, "lab is already attached to transit")

    def test_vlans(self):
        self.assertError(lambda c: attachment(c, "build").update(vlan=101), "vlan 101 is already lab's")
        self.assertError(lambda c: attachment(c, "build").update(vlan=4095), "vlan must be a whole number from 2 to 4094")
        self.assertError(lambda c: attachment(c, "build").update(vlan="102"), "vlan must be a whole number")

    def test_links(self):
        self.assertError(lambda c: attachment(c, "build").update(link="10.255.0.4/29"), "link must be a /30")
        self.assertError(lambda c: attachment(c, "build").update(link="10.254.0.4/30"), "isn't inside 10.255.0.0/24")
        self.assertError(lambda c: attachment(c, "build").update(link="10.255.0.0/30"), "overlaps lab's")

    def test_route_table_must_exist(self):
        self.assertError(lambda c: attachment(c, "build").update(route_table="nope"),
                         "route_table must name one of the route_tables (spokes, services), not 'nope'")

    def test_propagate(self):
        self.assertError(lambda c: attachment(c, "build").update(propagate=["dmz"]), "build has no dmz: block")
        self.assertError(lambda c: attachment(c, "build").update(propagate=["vpn"]), "propagate must be a list of lan and dmz")
        self.assertEqual(self.errors(lambda c: attachment(c, "lab").update(propagate=["lan", "dmz"])), [])

    # Route tables

    def test_propagations_name_attachments(self):
        self.assertError(lambda c: table(c, "spokes")["propagations"].append("home"),
                         "propagations names home, which isn't attached here")

    def test_static_route_to_an_attachment(self):
        self.assertEqual(self.errors(lambda c: table(c, "spokes").setdefault("routes", []).append(
            {"cidr": "10.5.0.0/25", "attachment": "build"})), [])

    def test_static_route_outside_the_attachment(self):
        self.assertError(lambda c: table(c, "spokes").setdefault("routes", []).append(
            {"cidr": "10.1.0.0/24", "attachment": "build"}), "must be inside build's subnets (10.5.0.0/24)")

    def test_no_default_route(self):
        self.assertError(lambda c: table(c, "spokes").setdefault("routes", []).append(
            {"cidr": "0.0.0.0/0", "attachment": "shared"}), "such as a default route, aren't supported")
        self.assertError(lambda c: table(c, "spokes").setdefault("routes", []).append(
            {"cidr": "0.0.0.0/0", "blackhole": True}), "a blackhole must be inside an attached network's subnets")

    def test_attachment_or_blackhole(self):
        self.assertError(lambda c: table(c, "services")["routes"][0].update(attachment="build"),
                         "give either attachment")
        self.assertError(lambda c: table(c, "services")["routes"][0].pop("blackhole"), "give either attachment")

    def test_two_routes_to_one_prefix(self):
        self.assertError(lambda c: table(c, "services")["routes"].append({"cidr": "10.5.0.128/25", "attachment": "build"}),
                         "the table has two routes to 10.5.0.128/25")

    def test_table_names(self):
        self.assertError(lambda c: c["transit"]["network"]["route_tables"].append({"name": "spokes"}),
                         "two route tables have this name")

    def test_unassociated_table_is_a_warning(self):
        def m(c):
            c["transit"]["network"]["route_tables"].append({"name": "spare", "propagations": ["lab"]})
        self.assertEqual(self.errors(m), [])
        self.assertTrue(any("route table spare: no attachment is associated" in w for w in self.warnings(m)))

    # reach: and uses: across the gateway

    def test_reach_needs_a_shared_gateway(self):
        def m(c):
            c["transit"]["network"]["attachments"] = [a for a in c["transit"]["network"]["attachments"]
                                                      if a["network"] != "shared"]
            table(c, "spokes")["propagations"] = []
            c["transit"]["network"]["route_tables"] = [table(c, "spokes")]
        self.assertError(m, "reach entry shared.nats:4222", "or on a network attached to the same transit gateway")

    def test_reach_without_a_route_there(self):
        self.assertError(lambda c: host(c, "lab", "web")["reach"].append({"host": "build.runner", "port": 80}),
                         "reach entry build.runner:80", "route table spokes (used by lab) has no route to 10.5.0.20")

    def test_reach_without_a_route_back(self):
        self.assertError(lambda c: host(c, "build", "scratch").update(reach=[{"host": "shared.nats", "port": 4222}]),
                         "reach entry shared.nats:4222", "blackholes 10.5.0.150")

    def test_reach_a_dmz_host_that_isnt_propagated(self):
        def m(c):
            table(c, "services")["routes"] = []
            host(c, "shared", "nats")["reach"] = [{"host": "lab.proxy", "port": 443}]
        self.assertError(m, "reach entry lab.proxy:443", "has no route to 10.1.1.10")
        def m2(c):
            m(c)
            attachment(c, "lab")["propagate"] = ["lan", "dmz"]
        self.assertEqual(self.errors(m2), [])

    def test_reach_not_a_router_or_openbao(self):
        self.assertError(lambda c: host(c, "lab", "web")["reach"].append({"host": "shared.router", "port": 53}),
                         "shared.router is a router")
        def m(c):
            c["shared"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 404, "ip": "10.4.0.14",
                                         "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
            host(c, "lab", "web")["reach"].append({"host": "shared.openbao", "port": 8200})
        self.assertError(m, "shared.openbao is an OpenBao")

    def test_reach_warns_about_unknown_ports(self):
        warnings = self.warnings(lambda c: host(c, "lab", "web")["reach"].append({"host": "shared.nats", "port": 9999}))
        self.assertTrue(any("shared.nats isn't known to listen on tcp 9999" in w for w in warnings), warnings)

    def test_upstream_reach_unchanged(self):
        self.assertEqual(self.errors(lambda c: host(c, "lab", "web")["reach"].append({"host": "home.gitea", "port": 3000})), [])

    def test_use_without_reach_blocks_the_deploy(self):
        def m(c):
            host(c, "lab", "web")["reach"] = []
        warnings = self.warnings(m)
        self.assertTrue(any("uses shared.nats (tcp 4222) through transit gateway transit, which lab.router drops"
                            in w and "redeploy lab.router and shared.router" in w for w in warnings), warnings)

    def test_use_without_a_route(self):
        self.assertError(lambda c: host(c, "lab", "web")["uses"].append({"host": "build.runner", "port": 80}),
                         "uses entry build.runner:80", "has no route to 10.5.0.20")

    def test_use_of_a_sibling_without_a_gateway_is_still_refused(self):
        def m(c):
            del c["transit"]
            host(c, "lab", "web")["reach"] = []
        self.assertError(m, "uses entry shared.nats:4222", "Isolated networks don't reach each other otherwise")


class Inventory(unittest.TestCase):
    def setUp(self):
        self.inv = nc.network_config_inventory(configs())
        self.nets = self.inv["networks"]

    def test_transit_network(self):
        net = self.nets["transit"]
        self.assertEqual((net["gateway"], net["nameserver"], net["transit_gateway_id"]), ("", "", "transit.tgw"))
        self.assertEqual(net["attachments"][0], {
            "network": "lab", "router_id": "lab.router", "vlan": 101, "link": "10.255.0.0/30", "prefix_length": 30,
            "interface": "tgw101", "address": "10.255.0.1", "peer": "10.255.0.2", "route_table": "spokes",
            "kernel_table": 100, "subnets": ["10.1.0.0/24", "10.1.1.0/24"]})
        services = net["route_tables"][1]
        self.assertEqual((services["name"], services["kernel_table"], services["associations"], services["propagations"]),
                         ("services", 101, ["shared"], ["lab", "build"]))
        self.assertEqual(services["routes"][0]["target"], "blackhole")

    def test_spoke_link(self):
        self.assertEqual(self.nets["lab"]["transit"], {
            "gateway": "transit", "gateway_id": "transit.tgw", "bridge": "vmbr20", "vlan": 101,
            "link": "10.255.0.0/30", "prefix_length": 30, "address": "10.255.0.2", "peer": "10.255.0.1",
            "route_table": "spokes", "routes": ["10.5.0.0/24", "10.4.0.0/24"]})
        self.assertEqual(self.nets["shared"]["transit"]["routes"], ["10.1.0.0/24", "10.1.1.0/24", "10.5.0.0/24"])
        self.assertEqual(self.nets["home"]["transit"], {})

    def test_rules(self):
        self.assertEqual(self.nets["lab"]["transit_rules_out"], [{
            "name": "web to shared.nats tcp/4222", "src_host": "web", "src_ip": "10.1.0.20", "src_zone": "lan",
            "dst_host": "shared.nats", "dst_network": "shared", "dst_ip": "10.4.0.12", "dst_zone": "lan",
            "proto": "tcp", "port": 4222}])
        self.assertEqual(self.nets["shared"]["transit_rules_in"], [{
            "name": "lab.web to nats tcp/4222", "src_host": "lab.web", "src_network": "lab", "src_ip": "10.1.0.20",
            "dst_host": "nats", "dst_ip": "10.4.0.12", "dst_zone": "lan", "proto": "tcp", "port": 4222}])
        self.assertEqual(self.nets["lab"]["upstream_rules"], [])
        self.assertEqual(self.nets["lab"]["transit_dns_records"], [{"names": ["nats.shared.home.arpa"], "ip": "10.4.0.12"}])

    def test_upstream_rules_alongside(self):
        inv = nc.network_config_inventory(configs(
            lambda c: host(c, "lab", "web")["reach"].append({"host": "home.gitea", "port": 3000})))
        self.assertEqual([r["dst_host"] for r in inv["networks"]["lab"]["upstream_rules"]], ["home.gitea"])
        self.assertEqual([r["dst_host"] for r in inv["networks"]["lab"]["transit_rules_out"]], ["shared.nats"])

    def test_cards(self):
        hosts = self.inv["hosts"]
        self.assertEqual(hosts["lab.router"]["nics"], [
            {"interface": "net1", "bridge": "vmbr1"}, {"interface": "net2", "bridge": "vmbr4"},
            {"interface": "net3", "bridge": "vmbr20", "tag": 101}])
        self.assertEqual(hosts["shared.router"]["nics"][-1], {"interface": "net3", "bridge": "vmbr20", "tag": 103})
        self.assertEqual(hosts["transit.tgw"]["nics"], [{"interface": "net1", "bridge": "vmbr20",
                                                         "trunks": [101, 102, 103]}])
        self.assertEqual(hosts["home.webserver"]["nics"], [])

    def test_gateway_attach(self):
        attach = self.inv["hosts"]["transit.tgw"]["attach"]
        self.assertEqual((attach["network"], attach["bridge"], attach["ip"], attach["gateway"], attach["via_router"]),
                         ("home", "vmbr0", "192.168.1.30", "192.168.1.1", ""))

    def test_use_opened_by_transit(self):
        self.assertEqual(self.inv["hosts"]["lab.web"]["uses"][0]["opened"], "transit")
        self.assertEqual(self.inv["hosts"]["lab.web"]["deploy_blocked"], [])

    def test_client_networks(self):
        inv = nc.network_config_inventory(configs(
            lambda c: host(c, "lab", "web")["reach"].append({"host": "shared.postgres", "port": 5432})))
        self.assertEqual(nc.host_client_networks(inv["hosts"]["shared.postgres"], inv),
                         ["10.4.0.0/24", "10.1.0.20/32"])

    def test_blocked_targets_skip_the_transit_network(self):
        targets = nc.blocked_targets(self.inv["hosts"]["lab.web"], self.inv)
        self.assertFalse(any(t["host"] == "" for t in targets), targets)
        self.assertIn({"name": "shared's gateway", "host": "10.4.0.1", "port": 53}, targets)


if __name__ == "__main__":
    unittest.main()
