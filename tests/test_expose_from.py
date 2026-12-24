"""Tests for from: on expose: entries (docs/plans/EXPOSE-FROM.md):
validation, the inventory's from, client networks, the router's
configuration and the diagrams.

    .venv/bin/python -m unittest discover -s tests
"""

import unittest

from test_derived import host
from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc


def configs_with(mutate=None):
    files = load_networks()
    configs = {f["file"]: f["config"] for f in files}
    if mutate:
        mutate(configs)
    return files, configs


def limit(*sources, port=5432):
    """A mutation: postgres's expose: entry for port gets from: sources."""
    def mutate(configs):
        for e in host(configs, "lab", "postgres")["expose"]:
            if e["port"] == port:
                e["from"] = list(sources)
    return mutate


def inventory(mutate=None):
    _, configs = configs_with(mutate)
    return nc.network_config_inventory(configs)


class Validation(unittest.TestCase):
    def check(self, *sources, ui_ip=None):
        files, _ = configs_with(limit(*sources))
        errors = nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)
        warnings = [] if errors else [
            w for w in nc.network_config_warnings(files, TEMPLATE_VM_ID, TEMPLATE_IP, ui_ip=ui_ip)
            if "from" in w]
        return errors, warnings

    def assertError(self, fragment, *sources):
        errors, _ = self.check(*sources)
        self.assertTrue(any(fragment in e for e in errors), f"no error containing {fragment!r} in {errors}")

    def test_host_address_and_subnet(self):
        self.assertEqual(self.check("home.gitea", "192.168.1.50", "192.168.1.64/28"), ([], []))

    def test_without_from_nothing_changes(self):
        files, _ = configs_with()
        self.assertEqual(nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP), [])

    def test_empty_list(self):
        self.assertError("from must be a non-empty list")

    def test_not_a_list(self):
        files, configs = configs_with()
        host(configs, "lab", "postgres")["expose"][0]["from"] = "home.gitea"
        errors = nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)
        self.assertTrue(any("from must be a non-empty list" in e for e in errors), errors)

    def test_repeat(self):
        self.assertError("from lists 192.168.1.50 twice", "192.168.1.50", "192.168.1.50")

    def test_host_bits(self):
        self.assertError("has host bits set; did you mean 192.168.1.64/28", "192.168.1.70/28")

    def test_bad_subnet(self):
        self.assertError("isn't a subnet", "192.168.1.0/40")

    def test_bad_address(self):
        self.assertError("isn't a host ID", "192.168.1.300")

    def test_not_a_string(self):
        self.assertError("must be a host ID, an address or a subnet", 5)

    def test_host_on_another_network(self):
        self.assertError("must be on this network's upstream, home", "lab.postgres")

    def test_unknown_host(self):
        self.assertError("nobody isn't a host of network home", "home.nobody")

    def test_router(self):
        def mutate(configs):
            configs["home"]["hosts"].append({"name": "edge", "type": "router", "vm_id": 190,
                                             "ip": "192.168.1.90"})
        files, configs = configs_with(limit("home.edge"))
        mutate(configs)
        errors = nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)
        self.assertTrue(any("from host home.edge is a router" in e for e in errors), errors)

    def test_covers_wan_ip(self):
        self.assertError("covers the router's own WAN address 192.168.1.13", "192.168.1.0/24")
        self.assertError("covers the router's own WAN address", "192.168.1.13")

    def test_outside_upstream_is_a_warning(self):
        errors, warnings = self.check("10.200.0.0/24")
        self.assertEqual(errors, [])
        self.assertTrue(any("outside home's subnet 192.168.1.0/24" in w for w in warnings), warnings)

    def test_ui_machine_left_out(self):
        _, warnings = self.check("home.gitea", ui_ip="192.168.1.2")
        self.assertTrue(any("doesn't list the UI machine's address 192.168.1.2" in w for w in warnings), warnings)
        self.assertEqual(self.check("home.gitea", "192.168.1.2")[1], [])
        self.assertEqual(self.check("home.gitea")[1], [])


class Inventory(unittest.TestCase):
    def test_from_resolved_sorted_unique(self):
        inv = inventory(limit("192.168.1.64/28", "home.gitea", "192.168.1.14"))
        forward = next(f for f in inv["networks"]["lab"]["port_forwards"] if f["name"] == "postgres")
        self.assertEqual(forward["from"], ["192.168.1.14/32", "192.168.1.64/28"])
        self.assertEqual(inv["hosts"]["lab.postgres"]["expose"][0]["from"],
                         ["192.168.1.14/32", "192.168.1.64/28"])

    def test_anyone(self):
        inv = inventory()
        self.assertTrue(all(f["from"] == [] for f in inv["networks"]["lab"]["port_forwards"]))


class ClientNetworks(unittest.TestCase):
    def networks(self, mutate=None):
        inv = inventory(mutate)
        return nc.host_client_networks(inv["hosts"]["lab.postgres"], inv)

    def test_anyone_lets_in_the_upstream(self):
        self.assertIn("192.168.1.0/24", self.networks())

    def test_every_entry_limited(self):
        nets = self.networks(limit("home.gitea", "192.168.1.64/28"))
        self.assertNotIn("192.168.1.0/24", nets)
        self.assertIn("192.168.1.14/32", nets)
        self.assertIn("192.168.1.64/28", nets)

    def test_one_entry_unlimited(self):
        def mutate(configs):
            limit("home.gitea")(configs)
            host(configs, "lab", "postgres")["expose"].append({"name": "metrics", "port": 9187})
        nets = self.networks(mutate)
        self.assertIn("192.168.1.0/24", nets)
        self.assertNotIn("192.168.1.14/32", nets)


if __name__ == "__main__":
    unittest.main()
