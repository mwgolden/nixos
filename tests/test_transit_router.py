"""A spoke router's side of a transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md,
phase 3): router-vars.nix rendered by Ansible from the transit fixtures,
for routers with rules out, rules in, and no attachment at all.

    .venv/bin/python -m unittest discover -s tests -p test_transit_router.py
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

from test_transit import configs, nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROLE = ROOT / "roles" / "router"
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"


def render(inv, host_id, directory):
    """router-vars.nix for one router of inv, as the deploy writes it."""
    play = directory / "play.yaml"
    play.write_text(yaml.safe_dump([{
        "hosts": "localhost", "gather_facts": False,
        "tasks": [
            {"ansible.builtin.include_vars": {"file": str(ROLE / "defaults" / "main.yml")}},
            {"ansible.builtin.template": {"src": str(ROLE / "templates" / "router-vars.nix.j2"),
                                          "dest": str(directory / "router-vars.nix")}},
        ],
    }]))
    extra = {"vm": inv["hosts"][host_id], "router_vpn_peers": []}
    (directory / "extra.json").write_text(json.dumps(extra))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
    env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
    result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(play), "-e", f"@{directory / 'extra.json'}"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout[-3000:]
    return (directory / "router-vars.nix").read_text()


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class Vars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = pathlib.Path(tempfile.mkdtemp())
        inv = nc.network_config_inventory(configs())
        cls.lab = render(inv, "lab.router", cls.dir)
        cls.shared = render(inv, "shared.router", cls.dir)
        detached = nc.network_config_inventory(configs(lambda c: c.pop("transit")))
        cls.alone = render(detached, "lab.router", cls.dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def section(self, text, name):
        start = text.index(f"  {name} = ")
        return text[start:text.index("\n  ];", start) if text[start:].startswith(f"  {name} = [") else
                    text.index("\n  };", start)]

    def test_link(self):
        transit = self.section(self.lab, "transit")
        for wanted in ("enable = true;", 'gateway = "transit";', 'address = "10.255.0.2";', "prefixLength = 30;",
                       'peer = "10.255.0.1";', '{ address = "10.5.0.0"; prefixLength = 24; }',
                       '{ address = "10.4.0.0"; prefixLength = 24; }'):
            self.assertIn(wanted, transit)

    def test_rules_out(self):
        rules = self.section(self.lab, "transitRulesOut")
        for wanted in ('name = "web to shared.nats tcp/4222";', 'zone = "lan";', 'srcAddress = "10.1.0.20";',
                       'dstAddress = "10.4.0.12";', 'proto = "tcp";', "port = 4222;"):
            self.assertIn(wanted, rules)
        self.assertNotIn("name =", self.section(self.lab, "transitRulesIn"))

    def test_rules_in(self):
        rules = self.section(self.shared, "transitRulesIn")
        for wanted in ('name = "lab.web to nats tcp/4222";', 'zone = "lan";', 'srcAddress = "10.1.0.20";',
                       'dstAddress = "10.4.0.12";', "port = 4222;"):
            self.assertIn(wanted, rules)
        self.assertNotIn("name =", self.section(self.shared, "transitRulesOut"))

    def test_dns_records(self):
        self.assertIn('{ names = [ "nats.shared.home.arpa" ]; ip = "10.4.0.12"; }',
                      self.section(self.lab, "transitHostRecords"))

    def test_not_attached(self):
        self.assertIn("enable = false;", self.section(self.alone, "transit"))
        self.assertNotIn("peer =", self.section(self.alone, "transit"))
        for name in ("transitRulesOut", "transitRulesIn", "transitHostRecords"):
            self.assertNotIn("=", self.section(self.alone, name).split("[", 1)[1])


class Configuration(unittest.TestCase):
    def setUp(self):
        self.text = (ROLE / "files" / "configuration.nix").read_text()

    def test_transit_rules_before_the_drops(self):
        rules = self.text[self.text.index("extraForwardRules"):]
        self.assertLess(rules.index("transitRuleOutLines + transitRuleInLines"),
                        rules.index("LAN may not reach private networks"))
        self.assertLess(rules.index("DMZ may not reach private networks"),
                        rules.index("Nothing else from the transit gateway"))

    def test_not_nated(self):
        nat = self.text[self.text.index("networking.nat = {"):self.text.index("networking.firewall = {")]
        self.assertNotIn("transit", nat)

    def test_deploy_checks_both_comments(self):
        tasks = (ROLE / "tasks" / "configure.yml").read_text()
        self.assertIn("'transit: '", tasks)
        self.assertIn("'transit in: '", tasks)
        self.assertIn('comment "transit: ${rule.name}"', self.text)
        self.assertIn('comment "transit in: ${rule.name}"', self.text)


if __name__ == "__main__":
    unittest.main()
