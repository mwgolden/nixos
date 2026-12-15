"""Tests for reach: entries naming a host on the upstream network
(docs/plans/UPSTREAM-REACH.md): validation, the inventory they give, and
what uses it.

    .venv/bin/python -m unittest discover -s tests
"""

import copy
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

from test_derived import host
from test_dmz import add_dmz
from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"

WEB = {"name": "web", "type": "webserver", "vm_id": 117, "ip": "10.1.0.17"}


def add_reach(configs, *entries, on="web"):
    """lab with a webserver, given reach: entries (default: home.gitea on 3000)."""
    if not any(h["name"] == "web" for h in configs["lab"]["hosts"]):
        configs["lab"]["hosts"].append(copy.deepcopy(WEB))
    host(configs, "lab", on)["reach"] = list(entries) or [{"host": "home.gitea", "port": 3000}]


def configs_with(mutate=None):
    files = load_networks()
    configs = {f["file"]: f["config"] for f in files}
    if mutate:
        mutate(configs)
    return files, configs


def inventory(mutate=None):
    _, configs = configs_with(mutate)
    return nc.network_config_inventory(configs)


class Validation(unittest.TestCase):
    def setUp(self):
        self.files, self.configs = configs_with()

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def assertError(self, fragment):
        found = self.errors()
        self.assertTrue(any(fragment in e for e in found), f"no error containing {fragment!r} in {found}")

    def assertWarning(self, fragment):
        found = self.warnings()
        self.assertTrue(any(fragment in w for w in found), f"no warning containing {fragment!r} in {found}")

    def test_lan_host_reaches_upstream_host(self):
        add_reach(self.configs, {"host": "home.gitea", "port": 3000}, {"host": "home.gitea", "port": 22})
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.warnings(), [])

    def test_dmz_host_may_have_both_kinds(self):
        add_dmz(self.configs)
        host(self.configs, "lab", "proxy")["reach"] = [{"host": "postgres", "port": 5432},
                                                       {"host": "home.gitea", "port": 3000}]
        self.assertEqual(self.errors(), [])

    def test_bare_name_on_a_lan_host_explains_host_ids(self):
        add_reach(self.configs, {"host": "gitea", "port": 3000})
        self.assertError("a LAN host can only reach a host on the upstream network, named home.<host>.")

    def test_another_network(self):
        add_reach(self.configs, {"host": "lab2.gitea", "port": 3000})
        self.assertError("must name a host on this network's upstream, home, not on lab2")

    def test_unknown_host(self):
        add_reach(self.configs, {"host": "home.nope", "port": 3000})
        self.assertError("nope isn't a host of network home")

    def test_openbao_refused(self):
        self.configs["home"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                                              "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
        add_reach(self.configs, {"host": "home.openbao", "port": 8200})
        self.assertError("home.openbao is an OpenBao")

    def test_not_on_a_router(self):
        host(self.configs, "lab", "router")["reach"] = [{"host": "home.gitea", "port": 3000}]
        self.assertError("reach isn't used on a router")

    def test_not_on_a_home_network(self):
        host(self.configs, "home", "webserver")["reach"] = [{"host": "home.gitea", "port": 3000}]
        self.assertError("hosts on a home network reach each other already")

    def test_port_and_proto_checked(self):
        add_reach(self.configs, {"host": "home.gitea", "port": 0, "proto": "icmp"})
        self.assertError("port must be from 1 to 65535")
        self.assertError("proto must be tcp or udp")

    def test_warns_about_an_unknown_port(self):
        add_reach(self.configs, {"host": "home.gitea", "port": 5000})
        self.assertEqual(self.errors(), [])
        self.assertWarning("home.gitea isn't known to listen on tcp 5000")

    def test_gitea_serving_https_listens_on_443(self):
        add_reach(self.configs, {"host": "home.gitea", "port": 443})
        self.assertEqual(self.warnings(), [])
        host(self.configs, "home", "gitea")["settings"]["https"] = False
        self.assertWarning("isn't known to listen on tcp 443")

    def test_type_default_port_counts(self):
        host(self.configs, "home", "gitea")["settings"].pop("http_port")
        add_reach(self.configs, {"host": "home.gitea", "port": 3000})
        self.assertEqual(self.warnings(), [])

    def test_warns_when_the_router_doesnt_block_it(self):
        host(self.configs, "lab", "router")["settings"]["blocked_networks"] = ["10.0.0.0/8"]
        add_reach(self.configs)
        self.assertWarning("192.168.1.14 isn't in the router's blocked_networks")

    def test_default_blocked_networks_cover_it(self):
        del host(self.configs, "lab", "router")["settings"]["blocked_networks"]
        add_reach(self.configs)
        self.assertEqual(self.warnings(), [])


class Inventory(unittest.TestCase):
    def test_rules(self):
        inv = inventory(lambda c: add_reach(c, {"host": "home.gitea", "port": 3000},
                                            {"host": "home.gitea", "port": 3000},
                                            {"host": "home.gitea", "port": 22}))
        self.assertEqual(inv["networks"]["lab"]["upstream_rules"], [
            {"name": "web to home.gitea tcp/3000", "src_host": "web", "src_ip": "10.1.0.17", "src_zone": "lan",
             "dst_host": "home.gitea", "dst_ip": "192.168.1.14", "proto": "tcp", "port": 3000},
            {"name": "web to home.gitea tcp/22", "src_host": "web", "src_ip": "10.1.0.17", "src_zone": "lan",
             "dst_host": "home.gitea", "dst_ip": "192.168.1.14", "proto": "tcp", "port": 22}])

    def test_no_rules(self):
        inv = inventory()
        self.assertEqual(inv["networks"]["lab"]["upstream_rules"], [])
        self.assertEqual(inv["networks"]["home"]["upstream_rules"], [])
        self.assertEqual(inv["hosts"]["home.gitea"]["reached_from"], [])

    def test_dmz_rules_leave_out_upstream_targets(self):
        def mutate(c):
            add_dmz(c)
            host(c, "lab", "proxy")["reach"] = [{"host": "home.gitea", "port": 3000}]
        inv = inventory(mutate)
        self.assertNotIn("home.gitea", [r["dst_host"] for r in inv["networks"]["lab"]["dmz_rules"]])
        self.assertEqual([(r["src_host"], r["src_zone"]) for r in inv["networks"]["lab"]["upstream_rules"]],
                         [("proxy", "dmz")])

    def test_reached_from(self):
        inv = inventory(lambda c: add_reach(c, {"host": "home.gitea", "port": 3000},
                                            {"host": "home.gitea", "port": 22}))
        self.assertEqual(inv["hosts"]["home.gitea"]["reached_from"], [
            {"network": "lab", "router_id": "lab.router", "wan_ip": "192.168.1.13", "ports": ["tcp/3000", "tcp/22"]}])
        self.assertEqual(inv["hosts"]["home.webserver"]["reached_from"], [])

    def test_upstream_dns_records(self):
        def mutate(c):
            host(c, "home", "gitea")["aliases"] = ["git"]
            add_reach(c, {"host": "home.gitea", "port": 443}, {"host": "home.gitea", "port": 22},
                      {"host": "home.garage", "port": 3900})
        inv = inventory(mutate)
        self.assertEqual(inv["networks"]["lab"]["upstream_dns_records"], [
            {"names": ["gitea.home.arpa", "git.home.arpa"], "ip": "192.168.1.14"},
            {"names": ["garage.home.arpa"], "ip": "192.168.1.15"}])
        self.assertEqual(inventory()["networks"]["lab"]["upstream_dns_records"], [])


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class RouterVars(unittest.TestCase):
    """router-vars.nix as Ansible renders it with the role's defaults."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def render(self, mutate=None):
        inv = inventory(mutate)
        play = self.dir / "play.yaml"
        role = ROOT / "roles" / "router"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "vars": {"role_path": str(role)},
            "tasks": [
                {"ansible.builtin.include_vars": {"file": str(role / "defaults" / "main.yml")}},
                {"ansible.builtin.template": {"src": str(role / "templates" / "router-vars.nix.j2"),
                                              "dest": str(self.dir / "router-vars.nix")}},
            ],
        }]))
        (self.dir / "extra.json").write_text(json.dumps({"vm": inv["hosts"]["lab.router"], "nixlab": inv,
                                                          "router_vpn_peers": []}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(play), "-e", f"@{self.dir / 'extra.json'}"],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        return (self.dir / "router-vars.nix").read_text()

    def test_rules_and_records(self):
        def mutate(c):
            host(c, "home", "gitea")["aliases"] = ["git"]
            add_reach(c, {"host": "home.gitea", "port": 443})
        text = self.render(mutate)
        for wanted in ('name = "web to home.gitea tcp/443";', 'zone = "lan";', 'srcAddress = "10.1.0.17";',
                       'dstAddress = "192.168.1.14";', 'proto = "tcp";', "port = 443;",
                       '{ names = [ "gitea.home.arpa" "git.home.arpa" ]; ip = "192.168.1.14"; }'):
            self.assertIn(wanted, text)

    def test_none(self):
        text = " ".join(self.render().split())
        self.assertIn("upstreamRules = [ ];", text)
        self.assertIn("upstreamHostRecords = [ ];", text)


if __name__ == "__main__":
    unittest.main()
