"""Tests for reach: entries naming a host on the upstream network
(docs/plans/completed/UPSTREAM-REACH.md): validation, the inventory they give, and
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

import importlib.util

import yaml

from test_derived import host
from test_dmz import add_dmz
from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"

spec = importlib.util.spec_from_file_location("network_diagram", ROOT / "plugins" / "filter" / "network_diagram.py")
nd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nd)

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
        # Not the reminders that a reach: has no matching uses:
        # (docs/plans/completed/HOST-DEPENDENCIES.md); tests/test_uses.py has those.
        return [w for w in nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)
                if "doesn't declare uses" not in w]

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
        self.assertError("a LAN host can only reach a host on another network, named <network>.<host>: on the upstream (home)")

    def test_another_network(self):
        add_reach(self.configs, {"host": "lab2.gitea", "port": 3000})
        self.assertError("must name a host on this network's upstream, home, or on a network attached to the same transit gateway, not on lab2")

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


def two_hosts(c):
    """web reaches home.gitea on 3000; postgres has no rule."""
    add_reach(c, {"host": "home.gitea", "port": 3000})


class Checks(unittest.TestCase):
    def setUp(self):
        self.inv = inventory(two_hosts)

    def test_reachable_with_a_rule(self):
        self.assertEqual(nc.reachable_targets(self.inv["hosts"]["lab.web"], self.inv), [
            {"name": "home.gitea (web to home.gitea tcp/3000)", "host": "192.168.1.14", "port": 3000}])

    def test_nothing_reachable_without_a_rule(self):
        self.assertEqual(nc.reachable_targets(self.inv["hosts"]["lab.postgres"], self.inv), [])

    def test_ssh_blocked_without_a_rule_for_it(self):
        blocked = nc.blocked_targets(self.inv["hosts"]["lab.web"], self.inv)
        self.assertIn({"name": "home.gitea tcp 22 (SSH, which no rule from this host allows)",
                       "host": "192.168.1.14", "port": 22}, blocked)
        self.assertNotIn(3000, [t["port"] for t in blocked if t["host"] == "192.168.1.14"])

    def test_ssh_not_blocked_when_a_rule_allows_it(self):
        inv = inventory(lambda c: add_reach(c, {"host": "home.gitea", "port": 22}))
        blocked = nc.blocked_targets(inv["hosts"]["lab.web"], inv)
        self.assertEqual([t for t in blocked if t["host"] == "192.168.1.14"], [])

    def test_other_hosts_are_blocked_from_the_rules_port(self):
        blocked = [t for t in nc.blocked_targets(self.inv["hosts"]["lab.postgres"], self.inv)
                   if t["host"] == "192.168.1.14"]
        self.assertEqual(blocked, [
            {"name": "home.gitea tcp 22 (SSH, which no rule from this host allows)", "host": "192.168.1.14", "port": 22},
            {"name": "home.gitea tcp 3000 (a port only other hosts' rules allow)", "host": "192.168.1.14",
             "port": 3000}])

    def test_routers_have_no_targets(self):
        self.assertEqual(nc.reachable_targets(self.inv["hosts"]["lab.router"], self.inv), [])

    def test_client_networks_of_a_reached_host(self):
        self.assertEqual(nc.host_client_networks(self.inv["hosts"]["home.gitea"], self.inv),
                         ["192.168.1.0/24", "192.168.1.13/32"])
        self.assertEqual(nc.host_client_networks(self.inv["hosts"]["home.webserver"], self.inv), ["192.168.1.0/24"])


class Diagram(unittest.TestCase):
    def setUp(self):
        self.inv = inventory(lambda c: add_reach(c, {"host": "home.gitea", "port": 3000},
                                                 {"host": "home.gitea", "port": 22}))
        self.deployed = ["home.gitea"]

    def test_upstream_host_node_and_edge(self):
        model = nd.network_diagram_model(self.inv, "lab", self.deployed)
        node = next(n for n in model["nodes"] if n["kind"] == "upstream_host")
        self.assertEqual(node, {"id": "up_h_gitea", "kind": "upstream_host", "group": None, "shape": "box",
                                "lines": ["home.gitea", "gitea, 192.168.1.14"], "pending": False,
                                "network": "home", "host": "home.gitea", "name": "gitea", "type": "gitea",
                                "deployed": True,
                                # The structured fields beside the lines (docs/plans/completed/NETWORK-MAP-LOOK.md 2.6).
                                "vm_id": 114, "ip": "192.168.1.14", "fqdn": "gitea.home.arpa", "zone": "lan",
                                "ports": [], "services": [],
                                "hardware": {"cpu": None, "cores": None, "memory_mb": None,
                                         "data_disks": [{"size_gb": 40, "mount": "/var/lib/gitea", "default": True,
                                                         "remove": False}],
                                             "swap": None, "template": None}})
        self.assertIn({"from": "h_web", "to": "up_h_gitea", "kind": "flow", "lines": ["reach tcp 3000, tcp 22"]},
                      model["edges"])
        self.assertNotIn("up_h_gitea", model["pending"])

    def test_home_shows_the_incoming_edge(self):
        model = nd.network_diagram_model(self.inv, "home", self.deployed)
        nodes = {n["id"]: n for n in model["nodes"]}
        self.assertEqual(nodes["h_gitea"]["reached_from"], ["lab"])
        self.assertNotIn("reached_from", nodes["h_webserver"])
        self.assertIn({"from": "r_lab", "to": "h_gitea", "kind": "flow", "lines": ["reach tcp 3000, tcp 22"]},
                      model["edges"])

    def test_markdown_tables(self):
        lab = nd.network_diagram(self.inv, "lab", self.deployed)
        self.assertIn("## Upstream rules", lab)
        self.assertIn("| web 10.1.0.17 | home.gitea 192.168.1.14 | tcp 3000 |", lab)
        self.assertIn('h_web -.->|"reach tcp 3000, tcp 22"| up_h_gitea', lab)
        home = nd.network_diagram(self.inv, "home", self.deployed)
        self.assertIn("## Reached from isolated networks", home)
        self.assertIn("| gitea | lab (router lab.router) | 192.168.1.13 | tcp 3000, tcp 22 |", home)

    def test_nothing_without_rules(self):
        inv = inventory()
        self.assertFalse(any(n["kind"] == "upstream_host" for n in nd.network_diagram_model(inv, "lab", [])["nodes"]))
        self.assertNotIn("Upstream rules", nd.network_diagram(inv, "lab", []))
        self.assertNotIn("Reached from", nd.network_diagram(inv, "home", []))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class Reminder(unittest.TestCase):
    """playbooks/tasks/upstream-reminder.yml, run on localhost."""

    def run_reminder(self, hosts, mutate=None):
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        (d / "play.yaml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [{"ansible.builtin.include_tasks": str(ROOT / "playbooks" / "tasks" / "upstream-reminder.yml")}],
        }]))
        (d / "extra.json").write_text(json.dumps({"nixlab": inventory(mutate), "upstream_reminder_hosts": hosts}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(d / "play.yaml"), "-e", f"@{d / 'extra.json'}"],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        return result.stdout

    def test_names_the_router(self):
        out = self.run_reminder(["home.gitea", "home.webserver"], two_hosts)
        self.assertIn("home.gitea is reached from network lab (tcp/3000). If its address changed, redeploy lab.router: "
                      "ansible-playbook playbooks/deploy-host.yaml -e network=lab -e host=router", out)

    def test_quiet_otherwise(self):
        out = self.run_reminder(["home.webserver"], two_hosts)
        self.assertIn("skipping", out)
        self.assertNotIn("is reached from", out)


if __name__ == "__main__":
    unittest.main()
