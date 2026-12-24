"""Deploying and checking a transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md,
phase 4): the network checks' targets, the Proxmox card check, drift on the
gateway and the routers, the redeploy reminders and transit_routers.

    .venv/bin/python -m unittest discover -s tests -p test_transit_checks.py
"""

import pathlib
import unittest

from test_transit import configs, host, nc

ROOT = pathlib.Path(__file__).resolve().parent.parent


def inventory(mutate=None):
    return nc.network_config_inventory(configs(mutate))


# What the gateway and lab's router print when they match the fixtures.
GATEWAY_RULES = """0:	from all lookup local
1000:	from all iif tgw101 lookup 100
1001:	from all iif tgw102 lookup 100
1002:	from all iif tgw103 lookup 101
32766:	from all lookup main
32767:	from all lookup default
"""
GATEWAY_ROUTES = """unreachable default table 100
10.4.0.0/24 via 10.255.0.10 dev tgw103 table 100 onlink
unreachable default table 101
blackhole 10.5.0.128/25 table 101
10.1.0.0/24 via 10.255.0.2 dev tgw101 table 101 onlink
10.5.0.0/24 via 10.255.0.6 dev tgw102 table 101 onlink
default via 192.168.1.1 dev ens18 proto static
10.255.0.0/30 dev tgw101 proto kernel scope link src 10.255.0.1
local 10.255.0.1 dev tgw101 table local proto kernel scope host src 10.255.0.1
"""
LAB_ROUTES = """default via 192.168.1.1 dev ens18 proto static
10.1.0.0/24 dev ens19 proto kernel scope link src 10.1.0.1
10.4.0.0/24 via 10.255.0.1 dev ens21 proto static
10.5.0.0/24 via 10.255.0.1 dev ens21 proto static
10.255.0.0/30 dev ens21 proto kernel scope link src 10.255.0.2
"""
LAB_FORWARD = """chain forward-allow {
  iifname "ens19" oifname "ens21" ip saddr 10.1.0.20 ip daddr 10.4.0.12 tcp dport 4222 accept comment "transit: web to shared.nats tcp/4222"
  iifname "ens19" ip daddr { 10.0.0.0/8 } counter drop comment "LAN may not reach private networks"
  iifname "ens21" counter drop comment "Nothing else from the transit gateway"
}"""


class Targets(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def test_reachable_through_the_gateway(self):
        targets = nc.reachable_targets(self.inv["hosts"]["lab.web"], self.inv)
        self.assertIn({"name": "shared.nats through transit gateway transit (web to shared.nats tcp/4222)",
                       "host": "10.4.0.12", "port": 4222}, targets)

    def test_ssh_across_the_gateway_is_blocked(self):
        targets = nc.blocked_targets(self.inv["hosts"]["lab.web"], self.inv)
        self.assertIn({"name": "shared.nats tcp 22 through the transit gateway (SSH, which no rule from this "
                               "host allows)", "host": "10.4.0.12", "port": 22}, targets)
        self.assertFalse(any(t["host"] == "10.4.0.12" and t["port"] == 4222 for t in targets))

    def test_other_hosts_cant_use_anothers_rule(self):
        def m(c):
            c["lab"]["hosts"].append({"name": "other", "type": "webserver", "vm_id": 121, "ip": "10.1.0.21"})
        inv = inventory(m)
        targets = nc.blocked_targets(inv["hosts"]["lab.other"], inv)
        self.assertIn({"name": "shared.nats tcp 4222 through the transit gateway (a port only other hosts' rules "
                               "allow)", "host": "10.4.0.12", "port": 4222}, targets)
        self.assertFalse(any("transit" in t["name"] for t in nc.reachable_targets(inv["hosts"]["lab.other"], inv)))

    def test_gateway_has_no_targets(self):
        self.assertEqual(nc.blocked_targets(self.inv["hosts"]["transit.tgw"], self.inv), [])
        self.assertEqual(nc.reachable_targets(self.inv["hosts"]["transit.tgw"], self.inv), [])


class ProxmoxCards(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def check(self, host_id, config):
        vm = self.inv["hosts"][host_id]
        return nc.network_verify_proxmox(self.inv, [host_id], [{"vmid": vm["vm_id"], "status": "running",
                                                                "config": config}]).get(host_id, [])

    def test_router_card_tag(self):
        good = {"net0": "virtio=AA,bridge=vmbr0", "net1": "virtio=AB,bridge=vmbr1", "net2": "virtio=AC,bridge=vmbr4",
                "net3": "virtio=AD,bridge=vmbr20,tag=101"}
        self.assertEqual(self.check("lab.router", good), [])
        self.assertEqual(self.check("lab.router", {**good, "net3": "virtio=AD,bridge=vmbr20,tag=102"}),
                         ["net3 has vlan 102, not 101."])
        self.assertEqual(self.check("lab.router", {**good, "net3": "virtio=AD,bridge=vmbr20"}),
                         ["net3 has vlan none, not 101."])

    def test_gateway_trunk(self):
        good = {"net0": "virtio=AA,bridge=vmbr0", "net1": "virtio=AB,bridge=vmbr20,trunks=101;102;103"}
        self.assertEqual(self.check("transit.tgw", good), [])
        self.assertEqual(self.check("transit.tgw", {**good, "net1": "virtio=AB,bridge=vmbr20,trunks=101;102"}),
                         ["net1 carries vlans 101, 102, not 101, 102, 103."])

    def test_leftover_card(self):
        inv = inventory(lambda c: c["transit"]["network"]["attachments"].pop(1))
        vm = inv["hosts"]["build.router"]
        problems = nc.network_verify_proxmox(inv, ["build.router"], [{"vmid": vm["vm_id"], "status": "running", "config": {
            "net0": "virtio=AA,bridge=vmbr0", "net1": "virtio=AB,bridge=vmbr8", "net3": "virtio=AD,bridge=vmbr20,tag=102"}}])
        self.assertEqual(problems["build.router"], ["net3 is still there, though the VM no longer needs it; redeploy it."])


class Drift(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()
        self.tgw = self.inv["hosts"]["transit.tgw"]
        self.lab = self.inv["hosts"]["lab.router"]

    def test_gateway_matches(self):
        self.assertEqual(nc.transit_drift_problems(self.tgw, GATEWAY_RULES, GATEWAY_ROUTES), [])

    def test_gateway_missing_rule_and_route(self):
        rules = GATEWAY_RULES.replace("1001:	from all iif tgw102 lookup 100\n", "")
        routes = GATEWAY_ROUTES.replace("blackhole 10.5.0.128/25 table 101\n", "")
        self.assertEqual(nc.transit_drift_problems(self.tgw, rules, routes), [
            "no rule sends tgw102's traffic to table 100; redeploy transit.tgw.",
            "route table services has no route to 10.5.0.128/25; redeploy transit.tgw."])

    def test_gateway_leftovers(self):
        rules = GATEWAY_RULES + "1003:	from all iif tgw104 lookup 101\n"
        routes = GATEWAY_ROUTES + "10.9.0.0/24 via 10.255.0.14 dev tgw104 table 100 onlink\n"
        self.assertEqual(nc.transit_drift_problems(self.tgw, rules, routes), [
            "a rule still sends tgw104's traffic to table 101, which nothing asks for; redeploy transit.tgw.",
            "route table spokes still has a route to 10.9.0.0/24, which nothing asks for; redeploy transit.tgw."])

    def test_table_numbers_are_whole_words(self):
        routes = GATEWAY_ROUTES + "10.9.0.0/24 dev tgw101 table 1000\n"
        self.assertEqual(nc.transit_drift_problems(self.tgw, GATEWAY_RULES, routes), [])

    def test_router_matches(self):
        self.assertEqual(nc.transit_drift_problems(self.lab, "", LAB_ROUTES, LAB_FORWARD), [])

    def test_router_missing_and_leftover_rules(self):
        forward = LAB_FORWARD.replace('"transit: web to shared.nats tcp/4222"',
                                      '"transit: web to shared.postgres tcp/5432"')
        self.assertEqual(nc.transit_drift_problems(self.lab, "", LAB_ROUTES, forward), [
            'the forward rules lack "transit: web to shared.nats tcp/4222"; redeploy lab.router.',
            'the forward rules still have "transit: web to shared.postgres tcp/5432", which nothing asks for; '
            'redeploy lab.router.'])

    def test_router_routes(self):
        routes = LAB_ROUTES.replace("10.5.0.0/24 via 10.255.0.1 dev ens21 proto static\n", "")
        self.assertEqual(nc.transit_drift_problems(self.lab, "", routes, LAB_FORWARD),
                         ["no route sends 10.5.0.0/24 to the transit gateway; redeploy lab.router."])

    def test_detached_router_with_leftovers(self):
        inv = inventory(lambda c: (c.pop("transit"), host(c, "lab", "web").update(reach=[], uses=[])))
        problems = nc.transit_drift_problems(inv["hosts"]["lab.router"], "", LAB_ROUTES, LAB_FORWARD)
        self.assertIn('the forward rules still have "transit: web to shared.nats tcp/4222", which nothing asks '
                      'for; redeploy lab.router.', problems)
        self.assertIn("10.4.0.0/24 is still routed to a transit gateway; redeploy lab.router.", problems)

    def test_other_hosts(self):
        self.assertEqual(nc.transit_drift_problems(self.inv["hosts"]["lab.web"], "x", "y", "z"), [])
        self.assertEqual(nc.transit_drift_problems(self.inv["hosts"]["home.webserver"], "", "", ""), [])


class Reminders(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def test_gateway(self):
        self.assertEqual(nc.transit_reminders(self.inv, ["transit.tgw"]), [
            "transit.tgw routes for lab.router, build.router, shared.router. A route table change needs nothing "
            "more; if an attachment was added or removed, redeploy its network's router (or run deploy-network "
            "-e network=transit -e transit_routers=true)."])

    def test_gateway_with_its_routers(self):
        self.assertEqual(nc.transit_reminders(self.inv, ["transit.tgw", "lab.router", "build.router",
                                                         "shared.router"]), [])

    def test_source_and_target(self):
        self.assertEqual(nc.transit_reminders(self.inv, ["lab.web"]), [
            "lab.web's reach: entries across transit gateway transit are also on shared.router. If they "
            "changed, redeploy shared.router, lab.router."])
        self.assertEqual(nc.transit_reminders(self.inv, ["shared.nats"]), [
            "shared.nats is reached across transit gateway transit from lab.router. If its address changed, "
            "redeploy lab.router, shared.router."])
        self.assertEqual(nc.transit_reminders(self.inv, ["lab.web", "lab.router", "shared.router"]), [])

    def test_nothing_else(self):
        self.assertEqual(nc.transit_reminders(self.inv, ["home.webserver", "build.runner", "nope"]), [])


class Batches(unittest.TestCase):
    def test_gateway_alone(self):
        plan = nc.network_config_deploy_batches(inventory(), "transit", 3)
        self.assertEqual(plan["order"], ["transit.tgw"])

    def test_with_routers(self):
        plan = nc.network_config_deploy_batches(inventory(), "transit", 2, None, True)
        self.assertEqual(plan["levels"], [["transit.tgw"], ["lab.router", "build.router", "shared.router"]])
        self.assertEqual(plan["batches"], [["transit.tgw"], ["lab.router", "build.router"], ["shared.router"]])
        plan = nc.network_config_deploy_batches(inventory(), "transit", 1, None, True)
        self.assertEqual(plan["order"], ["transit.tgw", "lab.router", "build.router", "shared.router"])

    def test_only_for_a_transit_network(self):
        plain = nc.network_config_deploy_batches(inventory(), "lab", 3)
        self.assertEqual(nc.network_config_deploy_batches(inventory(), "lab", 3, None, True), plain)


class ProxmoxBridge(unittest.TestCase):
    """The transit bridge before a deploy (network_config_proxmox_errors)."""

    def check(self, iface):
        c = configs()
        ifaces = [{"iface": "vmbr0", "type": "bridge", "bridge_ports": "eno1", "cidr": "192.168.1.2/24"}] + (
            [iface] if iface else [])
        errors = nc.network_config_proxmox_errors(c, [{"vmid": 110, "name": "nixos-template"}], ifaces, 110, "com")
        return [e for e in errors if "vmbr20" in e]

    def test_may_be_absent(self):
        self.assertEqual(self.check(None), [])

    def test_vlan_aware(self):
        self.assertEqual(self.check({"iface": "vmbr20", "type": "bridge", "bridge_vlan_aware": 1}), [])

    def test_not_vlan_aware(self):
        self.assertEqual(self.check({"iface": "vmbr20", "type": "bridge"}), [
            "network transit: vmbr20 exists but is not an isolated, VLAN-aware bridge (type bridge, ports '', "
            "address '', VLAN-aware no)."])


class Playbooks(unittest.TestCase):
    def test_deploy_network_passes_transit_routers(self):
        self.assertIn("transit_routers | default(false) | bool", (ROOT / "playbooks" / "deploy-network.yaml").read_text())

    def test_destroy_guards(self):
        for name in ("destroy-network.yaml", "destroy-host.yaml"):
            self.assertIn("Refuse a transit", (ROOT / "playbooks" / name).read_text())


if __name__ == "__main__":
    unittest.main()
