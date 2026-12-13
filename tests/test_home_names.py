"""Hosts on a home network are named <name>.home.arpa, with aliases
(roadmap S12.5): the checks, the inventory's names, and what certificates
and SSH host certificates are for.

    .venv/bin/python -m unittest tests.test_home_names

Uses the fixture network files, changed in memory.
"""

import copy
import pathlib
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import network_config as nc  # noqa: E402
import pki  # noqa: E402


def files(change=None):
    loaded = [{"file": p.stem, "config": yaml.safe_load(p.read_text())} for p in sorted(FIXTURES.glob("*.yaml"))]
    loaded = copy.deepcopy(loaded)
    if change:
        change({f["file"]: f["config"] for f in loaded})
    return loaded


def errors(change=None):
    return nc.network_config_errors(files(change), 110, "192.168.1.10")


def home_host(configs, name):
    return next(h for h in configs["home"]["hosts"] if h["name"] == name)


def inventory(change=None):
    return nc.network_config_inventory({f["file"]: f["config"] for f in files(change)})


class TestChecks(unittest.TestCase):
    def test_fixtures_are_valid(self):
        self.assertEqual(errors(), [])

    def test_aliases(self):
        self.assertEqual(errors(lambda c: home_host(c, "gitea").update(aliases=["git"])), [])
        for bad in (["Git"], "git", ["git", "git"], ["gitea"], [1]):
            found = errors(lambda c, bad=bad: home_host(c, "gitea").update(aliases=bad))
            self.assertTrue(any("aliases" in e for e in found), (bad, found))

    def test_aliases_only_on_home_networks(self):
        def change(c):
            c["lab"]["hosts"][1]["aliases"] = ["x"]
        self.assertTrue(any("aliases are only for hosts on a home network" in e for e in errors(change)))

    def test_names_unique_across_home(self):
        found = errors(lambda c: home_host(c, "gitea").update(aliases=["webserver"]))
        self.assertTrue(any("webserver.home.arpa is already the name of host webserver (network home)" in e
                            for e in found), found)

    def test_not_a_networks_domain_or_the_ui(self):
        found = errors(lambda c: home_host(c, "gitea").update(aliases=["lab"]))
        self.assertTrue(any("lab.home.arpa is already network lab's domain" in e for e in found), found)
        found = errors(lambda c: home_host(c, "gitea").update(aliases=["nixlab"]))
        self.assertTrue(any("nixlab.home.arpa is already the UI machine's name" in e for e in found), found)

        def rename(c):
            home_host(c, "gitea")["name"] = "lab"
        self.assertTrue(any("lab.home.arpa is already network lab's domain" in e for e in errors(rename)))


class TestNames(unittest.TestCase):
    def setUp(self):
        self.inv = inventory(lambda c: home_host(c, "gitea").update(aliases=["git"]))

    def test_inventory(self):
        gitea = self.inv["hosts"]["home.gitea"]
        self.assertEqual(gitea["names"], ["gitea.home.arpa", "git.home.arpa"])
        self.assertEqual(gitea["aliases"], ["git"])
        # dns_name stays the router-DNS name, which home doesn't have.
        self.assertEqual(gitea["dns_name"], "")
        router = self.inv["hosts"]["lab.router"]
        self.assertEqual(router["names"], ["router.lab.home.arpa"])

    def test_certificates(self):
        gitea = self.inv["hosts"]["home.gitea"]
        names = pki.tls_cert_names(gitea)
        self.assertEqual((names["common_name"], names["dns"]), ("gitea.home.arpa", ["gitea.home.arpa", "git.home.arpa"]))
        self.assertEqual(nc.ssh_host_principals(gitea), ["gitea", "gitea.home.arpa", "git.home.arpa", gitea["ip"]])


if __name__ == "__main__":
    unittest.main()
