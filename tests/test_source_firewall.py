"""Ports open only to some sources (docs/plans/NEW-ROLES-DEVELOPMENT.md, F2):
plugins/filter/source_firewall.py and roles/nixos_base's
source-firewall.nix.j2.

    .venv/bin/python -m unittest discover -s tests -p test_source_firewall.py
    NIXLAB_TEST_NIX=1 ...   # also evaluates the rendered file with Nix
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import jinja2

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import source_firewall as sf  # noqa: E402

RULES = [
    {"name": "etcd", "ports": ["2379-2380"], "sources": ["10.1.0.31", "10.1.0.32"]},
    {"name": "flannel", "proto": "udp", "port": 8472, "sources": ["10.1.0.32", "10.1.0.31", "10.1.0.31/32"]},
    {"name": "kubelet", "ports": [10250, 10251], "sources": ["10.1.0.0/28"]},
]


def render(rules):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / "roles" / "nixos_base" / "templates")),
                             trim_blocks=True, lstrip_blocks=False, keep_trailing_newline=True)
    env.filters["source_firewall_lines"] = sf.source_firewall_lines
    return env.get_template("source-firewall.nix.j2").render(nixos_base_source_firewall=rules)


class Lines(unittest.TestCase):
    def test_one_accept_per_source_and_port(self):
        self.assertEqual(sf.source_firewall_lines(RULES), [
            "iptables -A nixos-fw -p tcp -s 10.1.0.31 --dport 2379:2380 -m comment --comment nixlab-etcd -j nixos-fw-accept",
            "iptables -A nixos-fw -p tcp -s 10.1.0.32 --dport 2379:2380 -m comment --comment nixlab-etcd -j nixos-fw-accept",
            # Sorted, and the same address written twice is one source.
            "iptables -A nixos-fw -p udp -s 10.1.0.31 --dport 8472 -m comment --comment nixlab-flannel -j nixos-fw-accept",
            "iptables -A nixos-fw -p udp -s 10.1.0.32 --dport 8472 -m comment --comment nixlab-flannel -j nixos-fw-accept",
            "iptables -A nixos-fw -p tcp -s 10.1.0.0/28 --dport 10250 -m comment --comment nixlab-kubelet -j nixos-fw-accept",
            "iptables -A nixos-fw -p tcp -s 10.1.0.0/28 --dport 10251 -m comment --comment nixlab-kubelet -j nixos-fw-accept",
        ])

    def test_no_sources_opens_nothing(self):
        self.assertEqual(sf.source_firewall_lines([{"name": "etcd", "port": 2379, "sources": []}]), [])

    def test_refused(self):
        cases = [
            ("not a list", "must be a list of rules"),
            ([{"name": "Bad Name", "port": 1, "sources": []}], "must be lowercase letters"),
            ([{"name": "a", "port": 1, "sources": []}, {"name": "a", "port": 2, "sources": []}], "listed twice"),
            ([{"name": "a", "proto": "icmp", "port": 1, "sources": []}], "proto must be tcp or udp"),
            ([{"name": "a", "sources": []}], "needs port, or ports"),
            ([{"name": "a", "port": 1, "ports": [2], "sources": []}], "port or ports, not both"),
            ([{"name": "a", "port": 70000, "sources": []}], "from 1 to 65535"),
            ([{"name": "a", "port": True, "sources": []}], "from 1 to 65535"),
            ([{"name": "a", "ports": ["9-3"], "sources": []}], "from a lower port to a higher one"),
            ([{"name": "a", "port": 1, "sources": ["10.1.0.1/24"]}], "host bits zero"),
            ([{"name": "a", "port": 1, "sources": ["web"]}], "IPv4 address or a subnet"),
            ([{"name": "a", "port": 1, "sources": "10.1.0.1"}], "sources must be a list"),
            ([{"name": "a", "port": 1, "sources": [], "from": []}], "unknown key from"),
        ]
        for rules, text in cases:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    sf.source_firewall_lines(rules)
                self.assertIn(text, str(caught.exception))


class Template(unittest.TestCase):
    def test_empty_without_rules(self):
        text = render([])
        self.assertIn("{ }", text)
        self.assertNotIn("extraCommands", text)

    def test_rules(self):
        text = render(RULES)
        self.assertIn("networking.firewall.extraCommands = ''", text)
        for line in sf.source_firewall_lines(RULES):
            self.assertIn(f"    {line}\n", text)
        self.assertIn("!config.networking.nftables.enable", text)

    @unittest.skipUnless(os.environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
    def test_evaluates(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp)
            (cfg / "source-firewall.nix").write_text(render(RULES))
            (cfg / "configuration.nix").write_text(
                '{ imports = [ ./source-firewall.nix ]; networking.firewall.allowedTCPPorts = [ 6443 ];'
                ' fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
                ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "25.05"; }\n')
            expr = ('let f = builtins.getFlake "path:/repo"; c = (f.inputs.nixpkgs.lib.nixosSystem { system = "x86_64-linux"; '
                    'modules = [ /cfg/configuration.nix ]; }).config; in { '
                    'fw = c.networking.firewall.extraCommands; ports = c.networking.firewall.allowedTCPPorts; '
                    'drv = c.system.build.toplevel.drvPath; }')
            result = subprocess.run(
                ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{cfg}:/cfg:ro", "nixos-lab:nix",
                 "nix", "--extra-experimental-features", "nix-command flakes", "eval", "--json", "--impure",
                 "--expr", expr], capture_output=True, text=True, timeout=1200)
            self.assertEqual(result.returncode, 0, result.stderr[-3000:])
            got = json.loads(result.stdout)
            self.assertIn("--dport 2379:2380 -m comment --comment nixlab-etcd -j nixos-fw-accept", got["fw"])
            self.assertEqual(got["ports"], [6443])


if __name__ == "__main__":
    unittest.main()
