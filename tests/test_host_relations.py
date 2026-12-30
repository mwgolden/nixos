"""Tests for host_relations and the deploy order it gives, in
plugins/filter/network_config.py (docs/plans/completed/HOST-DEPENDENCIES.md).

    .venv/bin/python -m unittest discover -s tests
"""

import copy
import importlib.util
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
spec = importlib.util.spec_from_file_location(
    "network_config", ROOT / "plugins" / "filter" / "network_config.py")
nc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nc)

BASE = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}


def configs():
    return copy.deepcopy(BASE)


def add(cfg, network, host):
    cfg[network]["hosts"].append(host)
    return host


def edges(cfg, source=None):
    """(from, to, port) of each edge, of one source when given."""
    return [(e["from"], e["to"], e["port"]) for e in nc.host_relations(nc.network_config_inventory(cfg))
            if source is None or e["source"] == source]


def with_proxy(cfg):
    """lab with a proxy serving gitea's web interface."""
    add(cfg, "lab", {"name": "proxy", "type": "proxy", "vm_id": 130, "ip": "10.1.0.30"})
    add(cfg, "lab", {"name": "gitea", "type": "gitea", "vm_id": 131, "ip": "10.1.0.31",
                     "proxy": [{"name": "git", "port": 3000}]})
    return cfg


class Sources(unittest.TestCase):
    def test_router(self):
        self.assertEqual(edges(configs(), "router"), [("lab.postgres", "lab.router", None)])

    def test_no_router_on_a_home_network(self):
        self.assertFalse([e for e in edges(configs(), "router") if e[0].startswith("home.")])

    def test_secrets_only_for_types_that_read_them(self):
        cfg = configs()
        add(cfg, "lab", {"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "10.1.0.20"})
        add(cfg, "lab", {"name": "web", "type": "webserver", "vm_id": 121, "ip": "10.1.0.21"})
        self.assertEqual(edges(cfg, "secrets"), [("lab.postgres", "lab.openbao", None)])

    def test_no_secrets_edge_with_files(self):
        cfg = configs()
        add(cfg, "lab", {"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "10.1.0.20"})
        cfg["lab"]["network"]["security"] = {"secrets": {"provider": "files"}}
        self.assertEqual(edges(cfg, "secrets"), [])

    def test_pki_from_every_host_but_the_authority(self):
        cfg = configs()
        add(cfg, "home", {"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20"})
        cfg["lab"]["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}
        self.assertEqual(edges(cfg, "pki"), [("lab.router", "home.openbao", None),
                                             ("lab.postgres", "home.openbao", None)])

    def test_runner_to_its_only_gitea(self):
        cfg = configs()
        add(cfg, "home", {"name": "runner", "type": "gitea_runner", "vm_id": 120, "ip": "192.168.1.20"})
        self.assertEqual(edges(cfg, "runner"), [("home.runner", "home.gitea", 3000)])

    def test_runner_to_the_gitea_it_names(self):
        cfg = configs()
        add(cfg, "home", {"name": "gitea2", "type": "gitea", "vm_id": 121, "ip": "192.168.1.21",
                          "settings": {"http_port": 3001}})
        add(cfg, "home", {"name": "runner", "type": "gitea_runner", "vm_id": 120, "ip": "192.168.1.20",
                          "settings": {"gitea": "gitea2"}})
        self.assertEqual(edges(cfg, "runner"), [("home.runner", "home.gitea2", 3001)])

    def test_runner_without_a_gitea_has_no_edge(self):
        # Two giteas and none named: validation reports it.
        cfg = configs()
        add(cfg, "home", {"name": "gitea2", "type": "gitea", "vm_id": 121, "ip": "192.168.1.21"})
        add(cfg, "home", {"name": "runner", "type": "gitea_runner", "vm_id": 120, "ip": "192.168.1.20"})
        self.assertEqual(edges(cfg, "runner"), [])

    def test_runner_to_the_proxy_its_jobs_clone_through(self):
        cfg = with_proxy(configs())
        add(cfg, "lab", {"name": "runner", "type": "gitea_runner", "vm_id": 132, "ip": "10.1.0.32"})
        self.assertEqual(edges(cfg, "runner"), [("lab.runner", "lab.gitea", 3000), ("lab.runner", "lab.proxy", 443)])

    def test_proxy_to_each_route(self):
        self.assertEqual(edges(with_proxy(configs()), "proxy"), [("lab.proxy", "lab.gitea", 3000)])

    def test_monitoring_targets(self):
        cfg = configs()
        add(cfg, "lab", {"name": "mon", "type": "monitoring", "vm_id": 120, "ip": "10.1.0.20",
                         "settings": {"scrape": [{"job": "pg", "targets": [
                             "10.1.0.12:9187",                      # an address
                             "postgres:9100",                       # a bare name here
                             "postgres.lab.home.arpa:9100",         # a full name (the same edge)
                             "gitea.home.arpa:9100",                # another network's host
                             "10.1.0.120:9100",                     # no host has it
                             "10.1.0.1:9100"]}]}})                  # the router
        self.assertEqual(edges(cfg, "monitoring"), [("lab.mon", "lab.postgres", 9187),
                                                    ("lab.mon", "lab.postgres", 9100),
                                                    ("lab.mon", "home.gitea", 9100),
                                                    ("lab.mon", "lab.router", 9100)])

    def test_no_partial_matches(self):
        cfg = configs()
        add(cfg, "lab", {"name": "mon", "type": "monitoring", "vm_id": 120, "ip": "10.1.0.20",
                         "settings": {"scrape": [{"job": "x", "targets": ["10.1.0.121:9100", "postgres2:9100"]}]}})
        self.assertEqual(edges(cfg, "monitoring"), [])

    def test_reach_is_not_an_edge(self):
        cfg = configs()
        cfg["lab"]["hosts"][1]["reach"] = [{"host": "home.gitea", "port": 3000}]
        self.assertFalse([e for e in edges(cfg) if e[1] == "home.gitea"])

    def test_fields(self):
        cfg = configs()
        add(cfg, "home", {"name": "runner", "type": "gitea_runner", "vm_id": 120, "ip": "192.168.1.20"})
        e = next(e for e in nc.host_relations(nc.network_config_inventory(cfg)) if e["source"] == "runner")
        self.assertEqual(e, {"from": "home.runner", "to": "home.gitea", "port": 3000, "proto": "tcp",
                             "source": "runner", "why": "registers and fetches jobs",
                             "where": "networks/home.yaml: host runner, settings.gitea", "order": True})

    def test_proxy_and_monitoring_dont_order(self):
        cfg = with_proxy(configs())
        for e in nc.host_relations(nc.network_config_inventory(cfg)):
            self.assertEqual(e["order"], e["source"] in ("router", "secrets", "pki", "runner"))


class DeployOrder(unittest.TestCase):
    def order(self, cfg, network, relations=None):
        return nc.network_config_deploy_order(nc.network_config_inventory(cfg), network, relations)

    def test_fixtures_unchanged(self):
        self.assertEqual(self.order(configs(), "lab"), ["lab.router", "lab.postgres"])
        self.assertEqual(self.order(configs(), "home"), ["home.webserver", "home.gitea", "home.garage"])

    def test_proxy_backends_keep_file_order(self):
        # A proxy only forwards to its backends; it can go first.
        self.assertEqual(self.order(with_proxy(configs()), "lab"),
                         ["lab.router", "lab.postgres", "lab.proxy", "lab.gitea"])

    def test_runner_waits_for_its_proxy(self):
        cfg = with_proxy(configs())
        cfg["lab"]["hosts"].insert(1, {"name": "runner", "type": "gitea_runner", "vm_id": 132, "ip": "10.1.0.32"})
        self.assertEqual(self.order(cfg, "lab"), ["lab.router", "lab.postgres", "lab.proxy", "lab.gitea", "lab.runner"])

    def test_other_networks_dont_order(self):
        cfg = configs()
        add(cfg, "home", {"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20"})
        cfg["lab"]["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}
        self.assertEqual(self.order(cfg, "lab"), ["lab.router", "lab.postgres"])

    def test_given_relations(self):
        # A later phase's uses: edges, given directly.
        rel = [{"from": "home.webserver", "to": "home.garage", "order": True}]
        self.assertEqual(self.order(configs(), "home", rel), ["home.gitea", "home.garage", "home.webserver"])

    def test_cycle_falls_back_to_file_order(self):
        rel = [{"from": "home.webserver", "to": "home.garage", "order": True},
               {"from": "home.garage", "to": "home.webserver", "order": True}]
        self.assertEqual(self.order(configs(), "home", rel), ["home.gitea", "home.webserver", "home.garage"])


class SecretTypes(unittest.TestCase):
    def test_matches_the_roles(self):
        # The types whose prepare.yml reads secrets, but openbao, which
        # makes its own, and gitea_runner and k3s_agent, which read their
        # gitea's and first server's (docs/plans/completed/HOST-SECRETS-SHARING.md).
        readers = {p.parent.parent.name for p in (ROOT / "roles").glob("*/tasks/prepare.yml")
                   if "host_secrets" in p.read_text()}
        self.assertEqual(set(nc.SECRET_TYPES), readers - {"openbao", "gitea_runner", "k3s_agent"})


if __name__ == "__main__":
    unittest.main()
