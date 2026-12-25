"""Proxy route names across networks (docs/plans/NEW-ROLES-DEVELOPMENT.md,
F7): a router answers DNS for the route names of a proxy its network
reaches, as it does for the proxy's own name.

    .venv/bin/python -m unittest discover -s tests -p test_route_names.py
"""

import copy
import unittest

import yaml

from test_network_config import ROOT, load_networks, network_config as nc

EXAMPLE = ROOT / "networks" / "examples" / "test-transit"


def configs():
    loaded = {f["file"]: f["config"] for f in load_networks()}
    for path in sorted(EXAMPLE.glob("*.yaml")):
        config = yaml.safe_load(path.read_text())
        loaded[config["network"]["name"]] = config
    return copy.deepcopy(loaded)


def records(configs, network, kind):
    return nc.network_config_inventory(configs)["networks"][network][kind]


def host(configs, network, name):
    return next(h for h in configs[network]["hosts"] if h["name"] == name)


class Transit(unittest.TestCase):
    def test_external_routes_of_a_reached_proxy(self):
        c = configs()
        host(c, "test", "test-web")["proxy"] = [{"name": "web", "port": 80, "external": True},
                                                {"name": "admin", "port": 8080}]
        self.assertEqual(records(c, "test2", "transit_dns_records"),
                         [{"names": ["test-proxy.test.home.arpa", "web.test.home.arpa"], "ip": "10.9.0.10"}])

    def test_internal_routes_stay_unnamed(self):
        """Internal routes take only the proxy's own network: no name for them elsewhere."""
        self.assertEqual(records(configs(), "test2", "transit_dns_records"),
                         [{"names": ["test-proxy.test.home.arpa"], "ip": "10.9.0.10"}])

    def test_only_a_proxys(self):
        c = configs()
        host(c, "test2", "test2-web")["reach"] = [{"host": "test.test-web", "port": 80}]
        host(c, "test2", "test2-web")["uses"] = [{"host": "test.test-web", "port": 80, "why": "x"}]
        host(c, "test", "test-web")["proxy"] = [{"name": "web", "port": 80, "external": True}]
        self.assertEqual(records(c, "test2", "transit_dns_records"),
                         [{"names": ["test-web.test.home.arpa"], "ip": "10.9.0.11"}])


class Upstream(unittest.TestCase):
    def test_every_route_of_a_reached_home_proxy(self):
        # Routes on home are <route>.<its domain>, home.home.arpa: what its proxy serves.
        c = {f["file"]: f["config"] for f in load_networks()}
        c["home"]["hosts"].append({"name": "proxy", "type": "proxy", "vm_id": 950, "ip": "192.168.1.50"})
        host(c, "home", "gitea")["proxy"] = [{"name": "git", "port": 3000}]
        pg = host(c, "lab", "postgres")
        pg["reach"] = [{"host": "home.proxy", "port": 443}]
        self.assertEqual(records(c, "lab", "upstream_dns_records"),
                         [{"names": ["proxy.home.arpa", "git.home.home.arpa"], "ip": "192.168.1.50"}])


class KnownPorts(unittest.TestCase):
    def test_a_webserver_and_a_proxy(self):
        self.assertIn(80, nc._known_ports({"type": "webserver", "settings": {}}, []))
        self.assertTrue({443, 80} <= nc._known_ports({"type": "proxy", "settings": {}}, []))


if __name__ == "__main__":
    unittest.main()
