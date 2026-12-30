"""Tests for the inventory and placement functions in
plugins/filter/network_config.py.

    .venv/bin/python -m unittest discover -s tests
"""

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

TEMPLATE_IP, TEMPLATE_BRIDGE = "192.168.1.10", "vmbr0"


def inventory():
    configs = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}
    return nc.network_config_inventory(configs)


class Inventory(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def test_networks(self):
        lab = self.inv["networks"]["lab"]
        self.assertEqual((lab["router"], lab["router_wan_ip"], lab["prefix_length"]),
                         ("router", "192.168.1.13", 24))
        self.assertEqual(self.inv["networks"]["home"]["router"], "")

    def test_isolated_host_attaches_to_its_network(self):
        pg = self.inv["hosts"]["lab.postgres"]
        self.assertEqual(pg["attach"], {
            "network": "lab", "zone": "lan", "bridge": "vmbr1", "ip": "10.1.0.12", "prefix_length": 24,
            "gateway": "10.1.0.1", "nameserver": "10.1.0.1", "via_router": "lab.router"})
        self.assertEqual(pg["data_disk"], {"slot": "scsi1", "serial": "postgres-data", "size_gb": 20,
                                           "storage": "local-lvm", "mount": "/var/lib/postgresql",
                                           "service_path": "/var/lib/postgresql", "remove": False})
        self.assertEqual(pg["data_disks"], [pg["data_disk"]])
        self.assertEqual(pg["nics"], [])

    def test_router_attaches_upstream(self):
        r = self.inv["hosts"]["lab.router"]
        self.assertEqual(r["attach"]["bridge"], "vmbr0")
        self.assertEqual(r["attach"]["ip"], "192.168.1.13")
        self.assertEqual(r["attach"]["gateway"], "192.168.1.1")
        self.assertEqual(r["attach"]["via_router"], "")
        self.assertEqual(r["ip"], "10.1.0.1")
        self.assertEqual(r["nics"], [{"interface": "net1", "bridge": "vmbr1"}])

    def test_home_host(self):
        w = self.inv["hosts"]["home.webserver"]
        self.assertEqual((w["attach"]["ip"], w["attach"]["via_router"], w["data_disk"]),
                         ("192.168.1.11", "", {}))


class SameNames(unittest.TestCase):
    """Two isolated networks whose hosts have the same names."""

    def setUp(self):
        configs = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}
        text = yaml.safe_dump(configs["lab"])
        for a, b in (("name: lab", "name: lab2"), ("vmbr1", "vmbr6"), ("10.1.0.", "10.6.0."),
                     ("192.168.1.13", "192.168.1.63"), ("vm_id: 11", "vm_id: 61")):
            text = text.replace(a, b)
        configs["lab2"] = yaml.safe_load(text)
        self.inv = nc.network_config_inventory(configs)

    def test_each_host_has_its_own_entry(self):
        for hid in ("lab.router", "lab2.router", "lab.postgres", "lab2.postgres"):
            self.assertEqual(self.inv["hosts"][hid]["id"], hid)
        self.assertEqual(self.inv["hosts"]["lab.router"]["vm_id"], 113)
        self.assertEqual(self.inv["hosts"]["lab2.router"]["vm_id"], 613)
        self.assertEqual(self.inv["hosts"]["lab2.router"]["name"], "router")

    def test_each_network_goes_through_its_own_router(self):
        self.assertEqual(self.inv["hosts"]["lab.postgres"]["attach"]["via_router"], "lab.router")
        self.assertEqual(self.inv["hosts"]["lab2.postgres"]["attach"]["via_router"], "lab2.router")
        self.assertEqual((self.inv["networks"]["lab2"]["router"], self.inv["networks"]["lab2"]["router_id"]),
                         ("router", "lab2.router"))

    def test_deploy_order_per_network(self):
        self.assertEqual(nc.network_config_deploy_order(self.inv, "lab2"), ["lab2.router", "lab2.postgres"])

    def test_dns_names_use_each_domain(self):
        self.assertEqual(self.inv["hosts"]["lab2.postgres"]["dns_name"], "postgres.lab2.home.arpa")


class DeployOrder(unittest.TestCase):
    def test_router_first(self):
        inv = inventory()
        # lab.yaml lists the router first already; put it last to check.
        lab = [h for h in inv["hosts"].values() if h["network"]["name"] == "lab"]
        inv["hosts"] = {h["id"]: h for h in reversed(lab)}
        self.assertEqual(nc.network_config_deploy_order(inv, "lab"), ["lab.router", "lab.postgres"])

    def test_file_order(self):
        self.assertEqual(nc.network_config_deploy_order(inventory(), "home"),
                         ["home.webserver", "home.gitea", "home.garage"])

    def test_openbao_right_after_the_router(self):
        # The other hosts read their secrets from it, so it goes before
        # them wherever the file lists it.
        inv = inventory_with_openbao()
        self.assertEqual(nc.network_config_deploy_order(inv, "lab"),
                         ["lab.router", "lab.openbao", "lab.postgres"])
        self.assertEqual(nc.network_config_deploy_order(inv, "home"),
                         ["home.bao", "home.webserver", "home.gitea", "home.garage"])

    def test_gitea_runner_after_its_gitea(self):
        # It registers with the gitea host, so that goes first wherever the
        # file lists the runner. Hosts it doesn't need keep their places.
        configs = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}
        configs["home"]["hosts"].insert(0, {"name": "runner", "type": "gitea_runner",
                                            "vm_id": 120, "ip": "192.168.1.20"})
        self.assertEqual(nc.network_config_deploy_order(nc.network_config_inventory(configs), "home"),
                         ["home.webserver", "home.gitea", "home.runner", "home.garage"])


def inventory_with_openbao():
    """The fixtures with an openbao host last in lab (reached through its
    router, on a non-default port) and in home (reached directly)."""
    configs = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}
    configs["lab"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "10.1.0.20",
                                    "data_disk": {"size_gb": 10, "storage": "local-lvm"},
                                    "settings": {"port": 8300}})
    configs["home"]["hosts"].append({"name": "bao", "type": "openbao", "vm_id": 121, "ip": "192.168.1.21",
                                     "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
    return nc.network_config_inventory(configs)


class SecretsStore(unittest.TestCase):
    def test_no_openbao_host_means_files_only(self):
        self.assertEqual(nc.network_secrets_store(inventory(), "lab"), {})
        self.assertEqual(nc.network_secrets_store(inventory(), "home"), {})

    def test_isolated_network_goes_through_its_router(self):
        self.assertEqual(nc.network_secrets_store(inventory_with_openbao(), "lab"), {
            "host_id": "lab.openbao",
            "name": "openbao",
            "mount": "lab",
            "url": "http://10.1.0.20:8300",
            "via_router": "lab.router",
            "init_file": "secrets/lab/openbao-init.json",
            "deploy_token_file": "secrets/lab/openbao-deploy-token",
            "ca_file": "",
        })

    def test_home_network_is_reached_directly(self):
        store = nc.network_secrets_store(inventory_with_openbao(), "home")
        self.assertEqual((store["host_id"], store["url"], store["via_router"], store["init_file"]),
                         ("home.bao", "http://192.168.1.21:8200", "", "secrets/home/bao-init.json"))

    def test_each_network_has_its_own(self):
        inv = inventory_with_openbao()
        self.assertNotEqual(nc.network_secrets_store(inv, "lab"), nc.network_secrets_store(inv, "home"))


class RecordedAddress(unittest.TestCase):
    def test_round_trip_keeps_notes(self):
        notes = nc.record_address("My notes\nmore", "10.1.0.12", "vmbr1")
        self.assertEqual(notes, "My notes\nmore\nnixlab-address: 10.1.0.12 on vmbr1")
        self.assertEqual(nc.recorded_address(notes), {"ip": "10.1.0.12", "bridge": "vmbr1"})
        again = nc.record_address(notes, "192.168.1.12", "vmbr0")
        self.assertEqual(again, "My notes\nmore\nnixlab-address: 192.168.1.12 on vmbr0")

    def test_empty(self):
        self.assertEqual(nc.record_address(None, "1.2.3.4", "vmbr0"), "nixlab-address: 1.2.3.4 on vmbr0")
        self.assertEqual(nc.recorded_address(""), {})

    def test_dns_name_added_changed_and_removed(self):
        notes = nc.record_address("My notes", "10.1.0.12", "vmbr1", "postgres.lab.home.arpa")
        self.assertEqual(notes, "My notes\nnixlab-address: 10.1.0.12 on vmbr1\nnixlab-dns: postgres.lab.home.arpa")
        self.assertEqual(nc.recorded_dns_name(notes), "postgres.lab.home.arpa")
        renamed = nc.record_address(notes, "10.1.0.12", "vmbr1", "postgres.lab.internal")
        self.assertEqual(renamed, "My notes\nnixlab-address: 10.1.0.12 on vmbr1\nnixlab-dns: postgres.lab.internal")
        # Moved to a home network: no DNS name there.
        moved = nc.record_address(renamed + "\nlater note", "192.168.1.12", "vmbr0")
        self.assertEqual(moved, "My notes\nnixlab-address: 192.168.1.12 on vmbr0\nlater note")
        self.assertEqual(nc.recorded_dns_name(moved), "")

    def test_unchanged_notes_stay_identical(self):
        notes = nc.record_address("", "10.1.0.12", "vmbr1", "postgres.lab.home.arpa")
        self.assertEqual(nc.record_address(notes, "10.1.0.12", "vmbr1", "postgres.lab.home.arpa"), notes)

    def test_inventory_dns_names(self):
        hosts = inventory()["hosts"]
        self.assertEqual(hosts["lab.postgres"]["dns_name"], "postgres.lab.home.arpa")
        self.assertEqual(hosts["lab.router"]["dns_name"], "router.lab.home.arpa")
        self.assertEqual(hosts["home.gitea"]["dns_name"], "")


class Placement(unittest.TestCase):
    def setUp(self):
        self.inv = inventory()

    def places(self, name, net0, description="", new_clone=False):
        vm = next(h for h in self.inv["hosts"].values() if h["name"] == name)
        return [(c["ip"], c["bridge"], c["via_router"]) for c in nc.placement_candidates(
            vm, self.inv, net0, description, new_clone, TEMPLATE_IP, TEMPLATE_BRIDGE)]

    def test_new_clone_on_an_isolated_network(self):
        # It boots on its own bridge and address (cloud-init), reached
        # through the router; never on the template's address.
        self.assertEqual(self.places("postgres", "", new_clone=True),
                         [("10.1.0.12", "vmbr1", "lab.router")])

    def test_new_clone_on_home(self):
        self.assertEqual(self.places("gitea", "", new_clone=True),
                         [("192.168.1.14", "vmbr0", "")])

    def test_new_router_boots_on_its_wan_address(self):
        self.assertEqual(self.places("router", "", new_clone=True),
                         [("192.168.1.13", "vmbr0", "")])

    def test_new_clone_waits_for_its_first_boot(self):
        vm = self.inv["hosts"]["lab.postgres"]
        (c,) = nc.placement_candidates(vm, self.inv, "", "", True, TEMPLATE_IP, TEMPLATE_BRIDGE)
        self.assertEqual((c["delay"], c["timeout"]), (5, 300))

    def test_interrupted_first_deploy_found_at_its_own_address(self):
        # Cloned and started on its bridge, stopped before anything was
        # recorded in its notes.
        self.assertEqual(self.places("postgres", "virtio=AA,bridge=vmbr1"),
                         [("10.1.0.12", "vmbr1", "lab.router")])

    def test_settled_isolated_vm_without_record(self):
        # A VM deployed before addresses were recorded.
        self.assertEqual(self.places("postgres", "virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr1"),
                         [("10.1.0.12", "vmbr1", "lab.router")])

    def test_settled_home_vm(self):
        self.assertEqual(self.places("gitea", "virtio=AA,bridge=vmbr0"),
                         [("192.168.1.14", "vmbr0", ""), ("192.168.1.10", "vmbr0", "")])

    def test_entry_moved_to_another_network(self):
        # postgres was at 192.168.1.12 on home; its entry is now in lab.
        self.assertEqual(
            self.places("postgres", "virtio=AA,bridge=vmbr0", "nixlab-address: 192.168.1.12 on vmbr0"),
            [("192.168.1.12", "vmbr0", ""), ("192.168.1.10", "vmbr0", ""), ("10.1.0.12", "vmbr1", "lab.router")])

    def test_card_moved_but_address_did_not(self):
        self.assertEqual(
            self.places("postgres", "virtio=AA,bridge=vmbr1", "nixlab-address: 192.168.1.12 on vmbr0"),
            [("10.1.0.12", "vmbr1", "lab.router"), ("192.168.1.12", "vmbr0", "")])

    def test_router_found_on_wan(self):
        self.assertEqual(self.places("router", "virtio=AA,bridge=vmbr0", "nixlab-address: 192.168.1.13 on vmbr0"),
                         [("192.168.1.13", "vmbr0", ""), ("192.168.1.10", "vmbr0", "")])


class CloudInit(unittest.TestCase):
    """The cloud-init address a new clone boots on (roles/proxmox_vm)."""

    def setUp(self):
        self.inv = inventory()

    def wanted(self, hid):
        h = self.inv["hosts"][hid]
        # As roles/host_deploy passes it: the search domain only for a host
        # that boots on its isolated network.
        return nc.proxmox_cloudinit_wanted(h["attach"], h["network"]["domain"] if h["attach"]["via_router"] else "")

    def test_home_host(self):
        self.assertEqual(self.wanted("home.gitea"),
                         {"ipconfig0": "ip=192.168.1.14/24,gw=192.168.1.1", "nameserver": "192.168.1.1"})

    def test_router_on_its_wan(self):
        self.assertEqual(self.wanted("lab.router"),
                         {"ipconfig0": "ip=192.168.1.13/24,gw=192.168.1.1", "nameserver": "192.168.1.1"})

    def test_isolated_host(self):
        self.assertEqual(self.wanted("lab.postgres"),
                         {"ipconfig0": "ip=10.1.0.12/24,gw=10.1.0.1", "nameserver": "10.1.0.1",
                          "searchdomain": "lab.home.arpa"})

    def test_has_cloudinit(self):
        self.assertTrue(nc.proxmox_has_cloudinit({"ide0": "local-lvm:vm-901-cloudinit,media=cdrom,size=4M",
                                                  "ide2": "none,media=cdrom"}))
        self.assertFalse(nc.proxmox_has_cloudinit({"ide2": "none,media=cdrom",
                                                   "scsi0": "local-lvm:vm-102-disk-0,size=20G",
                                                   "description": "cloudinit"}))
        self.assertFalse(nc.proxmox_has_cloudinit(None))

    def test_changes(self):
        wanted = self.wanted("lab.postgres")
        self.assertEqual(nc.proxmox_cloudinit_changes({}, wanted), wanted)
        self.assertEqual(nc.proxmox_cloudinit_changes(dict(wanted), wanted), {})
        moved = dict(wanted, ipconfig0="ip=10.1.0.99/24,gw=10.1.0.1")
        self.assertEqual(nc.proxmox_cloudinit_changes(moved, wanted),
                         {"ipconfig0": "ip=10.1.0.12/24,gw=10.1.0.1"})


if __name__ == "__main__":
    unittest.main()
