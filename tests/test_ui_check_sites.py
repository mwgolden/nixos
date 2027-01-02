"""Tests for the proxy's sites check (ui/server/check_sites.py;
docs/plans/SCHEDULED-CHECKS.md, E2).

    .venv/bin/python -m unittest tests.test_ui_check_sites
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from ui.server.check_sites import pki_root_file, proxy_sites  # noqa: E402
from ui.server.networks import load_filter  # noqa: E402


def route(name, host, port, external):
    return {"name": name, "fqdn": f"{name}.lab.home.arpa", "host": host, "port": port, "external": external}


def inventory():
    openbao = {"provider": "openbao", "instance": "home.openbao"}
    internal = {"provider": "proxy-internal", "instance": ""}
    return {
        "hosts": {"lab.proxy": {"name": "proxy", "ip": "10.1.1.10"}, "home.proxy": {"name": "proxy", "ip": "192.168.1.20"},
                  "shared.web-proxy": {"name": "web-proxy", "ip": "10.5.0.3"}},
        "networks": {
            "lab": {"type": "isolated", "proxy": "proxy", "proxy_id": "lab.proxy", "router_wan_ip": "192.168.1.13",
                    "security": {"pki": openbao},
                    "proxy_routes": [route("git", "gitea", 3000, True), route("api", "web", 8080, False)]},
            "home": {"type": "home", "proxy": "proxy", "proxy_id": "home.proxy", "security": {"pki": openbao},
                     "proxy_routes": [{"name": "grafana", "fqdn": "grafana.home.arpa", "host": "monitoring", "port": 3000,
                                       "external": False}]},
            "shared": {"type": "isolated", "proxy": "web-proxy", "proxy_id": "shared.web-proxy", "router_wan_ip": "",
                       "security": {"pki": internal},
                       "proxy_routes": [{"name": "docs", "fqdn": "docs.shared.home.arpa", "host": "web", "port": 80,
                                         "external": True}]},
            "quiet": {"type": "isolated", "proxy_routes": []},
        },
    }


class Sites(unittest.TestCase):
    def test_where_each_is_asked(self):
        sites = {s["fqdn"]: s for s in proxy_sites(inventory())}
        self.assertEqual(list(sites), ["grafana.home.arpa", "api.lab.home.arpa", "git.lab.home.arpa", "docs.shared.home.arpa"])
        git = sites["git.lab.home.arpa"]
        self.assertEqual((git["address"], git["url"], git["proxy"], git["host"], git["root"]),
                         ("192.168.1.13", "https://git.lab.home.arpa/", "lab.proxy", "lab.gitea",
                          "secrets/home/openbao-pki-root.crt"))
        # Internal on an isolated network: not from here.
        self.assertIsNone(sites["api.lab.home.arpa"]["address"])
        self.assertIn("internal route", sites["api.lab.home.arpa"]["why"])
        # Home: the proxy itself, internal or not.
        self.assertEqual(sites["grafana.home.arpa"]["address"], "192.168.1.20")
        # The proxy's own CA; no WAN address in the file.
        docs = sites["docs.shared.home.arpa"]
        self.assertEqual(docs["root"], "secrets/shared/web-proxy-ca.crt")
        self.assertIsNone(docs["address"])
        self.assertIn("no WAN address", docs["why"])

    def test_the_root_file_is_the_plugins(self):
        self.assertEqual(pki_root_file("home.openbao"), load_filter(ROOT, "pki").pki_root_file("home.openbao"))


if __name__ == "__main__":
    unittest.main()
