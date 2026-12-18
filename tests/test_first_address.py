"""The template's first-boot address (proxmox/template/first-address.py),
against the network-config Proxmox 8.1 writes to a clone's cloud-init drive
(tests/fixtures/cloudinit/network-config.yaml, from phase 0 of
docs/plans/TEMPLATE-IP.md).

    .venv/bin/python -m unittest tests.test_first_address
"""

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURE = (ROOT / "tests" / "fixtures" / "cloudinit" / "network-config.yaml").read_text()
MAC = "bc:24:11:fc:2b:cd"

_spec = importlib.util.spec_from_file_location(
    "first_address", ROOT / "proxmox" / "template" / "first-address.py")
fa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fa)


def config(card_mac=MAC, subnets=None, nameserver=True):
    """A version 1 network-config with one card, in Proxmox's layout."""
    subnets = subnets if subnets is not None else [
        "      - type: static\n        address: '10.1.0.14'\n"
        "        netmask: '255.255.255.0'\n        gateway: '10.1.0.1'\n"]
    text = ("version: 1\nconfig:\n    - type: physical\n      name: eth0\n"
            f"      mac_address: '{card_mac}'\n      subnets:\n" + "".join(subnets))
    if nameserver:
        text += ("    - type: nameserver\n      address:\n      - '10.1.0.1'\n"
                 "      search:\n      - 'lab.home.arpa'\n")
    return text


class Parse(unittest.TestCase):
    def test_proxmox_fixture(self):
        self.assertEqual(fa.parse(FIXTURE, MAC), {
            "ip": "192.168.1.240", "prefix_length": 24, "gateway": "192.168.1.1",
            "nameservers": ["192.168.1.1"], "search": ["home.arpa"]})

    def test_mac_in_any_case(self):
        self.assertEqual(fa.parse(FIXTURE, MAC.upper() + "\n")["ip"], "192.168.1.240")

    def test_another_cards_mac(self):
        self.assertIsNone(fa.parse(FIXTURE, "bc:24:11:00:00:01"))

    def test_no_nameserver(self):
        cfg = fa.parse(config(nameserver=False), MAC)
        self.assertEqual((cfg["ip"], cfg["nameservers"], cfg["search"]), ("10.1.0.14", [], []))

    def test_address_with_prefix(self):
        cfg = fa.parse(config(subnets=["      - type: static\n        address: '10.1.0.14/16'\n"]), MAC)
        self.assertEqual((cfg["ip"], cfg["prefix_length"], cfg["gateway"]), ("10.1.0.14", 16, ""))

    def test_dhcp_only(self):
        # What Proxmox writes when ipconfig0 asks for DHCP: nothing to set.
        self.assertIsNone(fa.parse(config(subnets=["      - type: dhcp4\n"]), MAC))

    def test_no_subnets(self):
        self.assertIsNone(fa.parse(config(subnets=[]), MAC))

    def test_ipv6_static_skipped(self):
        cfg = fa.parse(config(subnets=[
            "      - type: static\n        address: 'fd00::14/64'\n",
            "      - type: static\n        address: '10.1.0.14'\n        netmask: '255.255.255.0'\n"]), MAC)
        self.assertEqual(cfg["ip"], "10.1.0.14")

    def test_other_version(self):
        self.assertIsNone(fa.parse(FIXTURE.replace("version: 1", "version: 2"), MAC))

    def test_empty(self):
        self.assertIsNone(fa.parse("", MAC))

    def test_subnet_dns_merged_without_repeats(self):
        cfg = fa.parse(config(subnets=[
            "      - type: static\n        address: '10.1.0.14'\n        netmask: '255.255.255.0'\n"
            "        dns_nameservers: ['10.1.0.1', '9.9.9.9']\n"]), MAC)
        self.assertEqual(cfg["nameservers"], ["10.1.0.1", "9.9.9.9"])


class Apply(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(fa.commands(fa.parse(FIXTURE, MAC)), [
            ["ip", "link", "set", "ens18", "up"],
            ["ip", "-4", "addr", "replace", "192.168.1.240/24", "dev", "ens18"],
            ["ip", "-4", "route", "replace", "default", "via", "192.168.1.1", "dev", "ens18"]])

    def test_no_gateway_no_route(self):
        cfg = fa.parse(config(subnets=["      - type: static\n        address: '10.1.0.14/24'\n"]), MAC)
        self.assertEqual(len(fa.commands(cfg)), 2)

    def test_resolv_conf(self):
        self.assertEqual(fa.resolv_conf(fa.parse(FIXTURE, MAC)),
                         "nameserver 192.168.1.1\nsearch home.arpa\n")

    def test_resolv_conf_empty(self):
        self.assertEqual(fa.resolv_conf(fa.parse(config(nameserver=False), MAC)), "")


if __name__ == "__main__":
    unittest.main()
