"""Tests for from: on expose: entries (docs/plans/EXPOSE-FROM.md):
validation, the inventory's from, client networks, the router's
configuration and the diagrams.

    .venv/bin/python -m unittest discover -s tests
"""

import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from test_derived import host
from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc
from test_transit_router import ANSIBLE_PLAYBOOK, render

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROLE = ROOT / "roles" / "router"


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



def two_limited(configs):
    """postgres with a limited TCP forward, a limited UDP one and one for anyone."""
    host(configs, "lab", "postgres")["expose"] = [
        {"port": 5432, "from": ["home.gitea", "192.168.1.64/28"]},
        {"name": "dns", "proto": "udp", "port": 53, "wan_port": 5353, "from": ["192.168.1.50"]},
        {"name": "metrics", "port": 9187}]


class Filter(unittest.TestCase):
    def test_allows(self):
        self.assertTrue(nc.expose_from_allows([], "192.168.1.2"))
        self.assertTrue(nc.expose_from_allows(["192.168.1.0/28"], "192.168.1.2"))
        self.assertFalse(nc.expose_from_allows(["192.168.1.14/32"], "192.168.1.2"))
        self.assertFalse(nc.expose_from_allows(["192.168.1.14/32"], ""))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class RouterVars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = pathlib.Path(tempfile.mkdtemp())
        cls.plain = render(inventory(), "lab.router", cls.dir)
        cls.limited = render(inventory(two_limited), "lab.router", cls.dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def test_from_in_vars(self):
        self.assertIn('from = [ "192.168.1.14/32" "192.168.1.64/28" ];', self.limited)
        self.assertIn('from = [ "192.168.1.50/32" ];', self.limited)
        self.assertIn("from = [ ];", self.limited)

    def test_anyone(self):
        self.assertIn("from = [ ];", self.plain)
        self.assertNotIn('from = [ "', self.plain)


class RouterConfiguration(unittest.TestCase):
    def setUp(self):
        self.text = (ROLE / "files" / "configuration.nix").read_text()

    def test_drop_before_dnat(self):
        self.assertIn('"expose-from" = {', self.text)
        self.assertIn("type filter hook prerouting priority dstnat - 10; policy accept;", self.text)
        self.assertIn('ct state new counter drop comment "expose from: ${forward.name}"', self.text)

    def test_no_table_without_limits(self):
        self.assertIn("networking.nftables.tables = lib.optionalAttrs (limitedForwards != [ ])", self.text)

    def test_deploy_checks_the_rules(self):
        tasks = (ROLE / "tasks" / "configure.yml").read_text()
        self.assertIn("nft list table inet expose-from", tasks)
        self.assertIn("""('"expose from: ' ~ item.name ~ '"')""", tasks)


NIX_BUILD = r"""
set -e
for d in "$@"; do
  nix --extra-experimental-features "nix-command flakes" build --impure --no-link --print-out-paths --expr "
    let f = builtins.getFlake \"path:/repo\"; pkgs = f.inputs.nixpkgs.legacyPackages.x86_64-linux;
        c = (f.inputs.nixpkgs.lib.nixosSystem { system = \"x86_64-linux\";
              modules = [ /cfg/$d/configuration.nix ]; }).config;
    in pkgs.writeText \"nftables-start\" (toString c.systemd.services.nftables.serviceConfig.ExecStart)" \
    > /cfg/$d.start
  cat "$(sed 's/.* //' "$(cat /cfg/$d.start)")" > /cfg/$d.rules
done
"""


@unittest.skipUnless(os.environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to build with Nix")
@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class RouterRuleset(unittest.TestCase):
    """The router's nftables ruleset, built (and so checked with nft -c) in
    the nixos-lab:nix container: with no limited forward it is the same as
    main's configuration.nix gives, and with two it has their drops."""

    def test_rulesets(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        old = subprocess.run(["git", "show", "main:roles/router/files/configuration.nix"], cwd=ROOT,
                             capture_output=True, text=True)
        variants = {"new-plain": (None, None), "new-limited": (two_limited, None)}
        if old.returncode == 0:
            variants["old-plain"] = (None, old.stdout)
        for name, (mutate, configuration) in variants.items():
            d = tmp / name
            d.mkdir()
            render(inventory(mutate), "lab.router", d)
            (d / "configuration.nix").write_text(configuration or (ROLE / "files" / "configuration.nix").read_text())
            (d / "common.nix").write_text("{ ... }: { }\n")
            (d / "network.nix").write_text('{ ... }: { networking.hostName = "router"; }\n')
            (d / "hardware-configuration.nix").write_text(
                '{ ... }: { fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
                ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "25.05"; }\n')
        (tmp / "build.sh").write_text(NIX_BUILD)
        image = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", "nixos-lab:nix"],
                               capture_output=True, text=True).stdout.strip().removeprefix("sha256:")[:12]
        result = subprocess.run(
            ["docker", "run", "--rm", "-v", f"nixos-lab-nix-{image}:/nix", "-v", f"{ROOT}:/repo:ro",
             "-v", f"{tmp}:/cfg", "nixos-lab:nix", "sh", "/cfg/build.sh", *variants],
            capture_output=True, text=True, timeout=1800)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        plain = (tmp / "new-plain.rules").read_text()
        limited = (tmp / "new-limited.rules").read_text()
        self.assertNotIn("expose-from", plain)
        if "old-plain" in variants:
            self.assertEqual(plain, (tmp / "old-plain.rules").read_text())
        self.assertIn("table inet expose-from", limited)
        self.assertIn('iifname "ens18" tcp dport 5432 ip saddr != { 192.168.1.14/32, 192.168.1.64/28 } '
                      'ct state new counter drop comment "expose from: postgres"', limited)
        self.assertIn('iifname "ens18" udp dport 5353 ip saddr != { 192.168.1.50/32 } '
                      'ct state new counter drop comment "expose from: postgres-dns"', limited)
        self.assertNotIn("postgres-metrics", limited.split("table inet expose-from")[1].split("table ")[0])


if __name__ == "__main__":
    unittest.main()
