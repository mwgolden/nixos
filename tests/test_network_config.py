"""Tests for plugins/filter/network_config.py.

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
network_config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(network_config)

TEMPLATE_VM_ID = 110
TEMPLATE_IP = "192.168.1.10"


def load_networks(folder=FIXTURES):
    return [{"file": p.stem, "config": yaml.safe_load(p.read_text())}
            for p in sorted(folder.glob("*.yaml"))]


def load_repo_networks():
    return load_networks(ROOT / "networks")


def errors(files):
    return network_config.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)


class RepoNetworks(unittest.TestCase):
    def test_repo_networks_are_valid(self):
        self.assertEqual(errors(load_repo_networks()), [])


def second_lab(lab):
    """A copy of the lab fixture as network lab2, with its own bridge,
    subnet, VM IDs and addresses but the same host names."""
    text = yaml.safe_dump(lab)
    for a, b in (("name: lab", "name: lab2"), ("vmbr1", "vmbr6"), ("10.1.0.", "10.6.0."),
                 ("192.168.1.13", "192.168.1.63"), ("vm_id: 11", "vm_id: 61")):
        text = text.replace(a, b)
    return yaml.safe_load(text)


def with_example(files, path):
    """files plus the example. An example named for another network (such
    as home-core.yaml, network home) replaces that network instead: it's a
    starting point for it, not an extra network."""
    config = yaml.safe_load(path.read_text())
    name = config["network"]["name"]
    if name == path.stem:
        return files + [{"file": name, "config": config}], False
    return [f for f in files if f["file"] != name] + [{"file": name, "config": config}], True


class Examples(unittest.TestCase):
    def test_examples_are_valid_next_to_the_fixtures(self):
        for path in sorted((ROOT / "networks" / "examples").glob("*.yaml")):
            with self.subTest(example=path.name):
                files, _ = with_example(load_networks(), path)
                self.assertEqual(errors(files), [])

    def test_example_folders_are_valid_together(self):
        """A folder in examples/ is networks that go together, such as two
        networks and the transit gateway between them (test-transit)."""
        for folder in sorted(p for p in (ROOT / "networks" / "examples").iterdir() if p.is_dir()):
            with self.subTest(example=folder.name):
                files = load_networks()
                for path in sorted(folder.glob("*.yaml")):
                    files, _ = with_example(files, path)
                self.assertEqual(errors(files), [])
                found = network_config.network_config_warnings(files, TEMPLATE_VM_ID, TEMPLATE_IP)
                names = {yaml.safe_load(p.read_text())["network"]["name"] for p in folder.glob("*.yaml")}
                self.assertEqual([w for w in found if any(f"(network {n})" in w for n in names)], [])

    def test_examples_are_valid_next_to_your_networks(self):
        """Your own network files are not committed; this checks the
        examples against them only when there are some."""
        repo = load_repo_networks()
        if not repo:
            self.skipTest("no network files in networks/")
        for path in sorted((ROOT / "networks" / "examples").glob("*.yaml")):
            with self.subTest(example=path.name):
                files, replaces = with_example(repo, path)
                if replaces:
                    self.skipTest(f"{path.name} replaces a network: its addresses and VM IDs are placeholders")
                self.assertEqual(errors(files), [])


class Mutations(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.by_name = {f["file"]: f["config"] for f in self.files}

    def host(self, network, name):
        return next(h for h in self.by_name[network]["hosts"] if h["name"] == name)

    def assertError(self, fragment):
        found = errors(self.files)
        self.assertTrue(any(fragment in e for e in found),
                        f"no error containing {fragment!r} in {found}")

    def test_duplicate_vm_id_across_networks(self):
        self.host("lab", "postgres")["vm_id"] = 111
        self.assertError("vm_id 111 is already used by host webserver")

    def test_template_vm_id(self):
        self.host("home", "webserver")["vm_id"] = 110
        self.assertError("is the template's ID")

    def test_same_name_in_two_networks_is_valid(self):
        # Host names are scoped to their network: this is home.gitea and lab.gitea.
        self.host("lab", "postgres")["name"] = "gitea"
        self.assertEqual(errors(self.files), [])

    def test_duplicate_name_in_one_network(self):
        self.host("lab", "postgres")["name"] = "router"
        self.assertError("host name router is already used by host router (network lab)")

    def test_two_networks_each_with_a_router(self):
        self.files.append({"file": "lab2", "config": second_lab(self.by_name["lab"])})
        self.assertEqual(errors(self.files), [])

    def test_vm_id_still_unique_with_same_names(self):
        lab2 = second_lab(self.by_name["lab"])
        lab2["hosts"][0]["vm_id"] = 113
        self.files.append({"file": "lab2", "config": lab2})
        self.assertError("vm_id 113 is already used by host router (network lab)")

    def test_address_still_unique_with_same_names(self):
        lab2 = second_lab(self.by_name["lab"])
        lab2["hosts"][0]["wan_ip"] = "192.168.1.13"
        self.files.append({"file": "lab2", "config": lab2})
        self.assertError("address 192.168.1.13 is already used")

    def test_duplicate_address_router_wan(self):
        self.host("home", "webserver")["ip"] = "192.168.1.13"
        self.assertError("address 192.168.1.13 is already used")

    def test_ip_outside_cidr(self):
        self.host("lab", "postgres")["ip"] = "10.2.0.12"
        self.assertError("is not a usable address in lab's 10.1.0.0/24")

    def test_ip_in_dhcp_range(self):
        self.host("lab", "postgres")["ip"] = "10.1.0.150"
        self.assertError("inside lab's DHCP range")

    def test_template_ip(self):
        self.host("home", "gitea")["ip"] = "192.168.1.10"
        self.assertError("is the template build's address")

    def test_gateway_ip(self):
        self.host("home", "gitea")["ip"] = "192.168.1.1"
        self.assertError("is home's gateway")

    def test_broadcast_ip(self):
        self.host("home", "gitea")["ip"] = "192.168.1.255"
        self.assertError("is not a usable address")

    def test_reserved_ip(self):
        self.by_name["home"]["network"]["reserved"] = ["192.168.1.14"]
        self.assertError("is reserved in network home")

    def test_router_ip_must_be_gateway(self):
        self.host("lab", "router")["ip"] = "10.1.0.2"
        self.assertError("a router's ip must be its network's gateway")

    def test_router_wan_ip_on_upstream(self):
        self.host("lab", "router")["wan_ip"] = "10.1.0.13"
        self.assertError("wan_ip 10.1.0.13 is not a usable address in home's")

    def test_isolated_needs_one_router(self):
        self.by_name["lab"]["hosts"] = [h for h in self.by_name["lab"]["hosts"] if h["type"] != "router"]
        self.assertError("needs exactly one host of type router")

    def test_home_cannot_have_router(self):
        router = copy.deepcopy(self.host("lab", "router"))
        router.update(name="router2", vm_id=199, ip="192.168.1.1")
        self.by_name["home"]["hosts"].append(router)
        self.assertError("a home network can't have a router host")

    def test_upstream_must_exist(self):
        self.by_name["lab"]["network"]["upstream"] = "nowhere"
        self.assertError("upstream 'nowhere' is not a network")

    def test_shared_bridge(self):
        self.by_name["lab"]["network"]["bridge"] = "vmbr0"
        self.assertError("bridge vmbr0 is already used")

    def test_overlapping_cidr(self):
        self.by_name["lab"]["network"]["cidr"] = "192.168.0.0/16"
        self.assertError("overlaps 192.168.1.0/24")

    def test_name_must_match_file(self):
        self.by_name["lab"]["network"]["name"] = "other"
        self.assertError("network.name must be 'lab'")

    def test_unknown_host_key(self):
        self.host("lab", "postgres")["sockets"] = 2
        self.assertError("unknown setting sockets")

    def test_unknown_type(self):
        self.host("home", "webserver")["type"] = "minio"
        self.assertError("type must be one of")

    def test_data_disk_required(self):
        del self.host("home", "gitea")["data_disk"]
        self.assertError("a gitea host needs a data_disk")

    def test_nats_data_disk_required(self):
        self.by_name["home"]["hosts"].append(
            {"name": "nats", "type": "nats", "vm_id": 118, "ip": "192.168.1.18"})
        self.assertError("a nats host needs a data_disk")

    def test_openbao_data_disk_required(self):
        self.by_name["home"]["hosts"].append(
            {"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20"})
        self.assertError("a openbao host needs a data_disk")

    def test_monitoring_data_disk_required(self):
        self.by_name["home"]["hosts"].append(
            {"name": "monitoring", "type": "monitoring", "vm_id": 121, "ip": "192.168.1.21"})
        self.assertError("a monitoring host needs a data_disk")

    def test_monitoring_type(self):
        self.by_name["home"]["hosts"].append(
            {"name": "monitoring", "type": "monitoring", "vm_id": 121, "ip": "192.168.1.21",
             "data_disk": {"size_gb": 20, "storage": "local-lvm"}})
        self.assertEqual(errors(self.files), [])

    def test_openbao_type(self):
        self.by_name["home"]["hosts"].append(
            {"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
             "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
        self.assertEqual(errors(self.files), [])

    def test_workstation_type(self):
        self.by_name["home"]["hosts"].append(
            {"name": "ws", "type": "workstation", "vm_id": 120, "ip": "192.168.1.20"})
        self.assertEqual(errors(self.files), [])

    # A gitea_runner registers with a gitea host on its own network.

    def runner(self, settings=None):
        host = {"name": "runner", "type": "gitea_runner", "vm_id": 120, "ip": "192.168.1.20"}
        if settings is not None:
            host["settings"] = settings
        return host

    def test_gitea_runner_type(self):
        self.by_name["home"]["hosts"].append(self.runner())
        self.assertEqual(errors(self.files), [])

    def test_gitea_runner_names_its_gitea(self):
        self.by_name["home"]["hosts"].append(self.runner({"gitea": "gitea"}))
        self.assertEqual(errors(self.files), [])

    def test_gitea_runner_without_a_gitea(self):
        self.by_name["home"]["hosts"] = [h for h in self.by_name["home"]["hosts"] if h["type"] != "gitea"]
        self.by_name["home"]["hosts"].append(self.runner())
        self.assertError("needs a gitea host on its network to register with. There is none.")

    def test_gitea_runner_names_a_gitea_elsewhere(self):
        # lab has no gitea; home's doesn't count.
        self.by_name["home"]["hosts"].append(self.runner({"gitea": "postgres"}))
        self.assertError("settings.gitea is 'postgres', which is not a gitea host on this network")

    def test_gitea_runner_with_two_giteas(self):
        self.by_name["home"]["hosts"].append(
            {"name": "gitea2", "type": "gitea", "vm_id": 121, "ip": "192.168.1.21",
             "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
        self.by_name["home"]["hosts"].append(self.runner())
        self.assertError("There are 2 (gitea, gitea2); name one in settings.gitea.")

    # A network's openbao host keeps the network's secrets (see
    # network_secrets_store), so there can be only one, and the network's
    # name has to work as the KV mount holding them.

    def openbao(self, name="openbao", vm_id=120, ip="192.168.1.20", settings=None):
        host = {"name": name, "type": "openbao", "vm_id": vm_id, "ip": ip,
                "data_disk": {"size_gb": 10, "storage": "local-lvm"}}
        if settings is not None:
            host["settings"] = settings
        return host

    def test_two_openbao_hosts(self):
        self.by_name["home"]["hosts"].append(self.openbao())
        self.by_name["home"]["hosts"].append(self.openbao("openbao2", 121, "192.168.1.21"))
        self.assertError("a network can have only one openbao host, not 2 (openbao, openbao2)")

    def test_openbao_network_name_must_be_a_mount_path(self):
        for reserved in ("sys", "auth", "identity", "cubbyhole"):
            with self.subTest(name=reserved):
                files = copy.deepcopy(self.files)
                home = next(f for f in files if f["file"] == "home")
                home["file"] = reserved
                home["config"]["network"]["name"] = reserved
                home["config"]["hosts"].append(self.openbao())
                found = errors(files)
                self.assertTrue(any(f"can't be named '{reserved}'" in e for e in found), found)

    def test_openbao_kv_mounts_may_not_hold_the_network_name(self):
        self.by_name["home"]["hosts"].append(self.openbao(settings={"kv_mounts": ["secret", "home"]}))
        self.assertError("settings.kv_mounts lists 'home', the network's own mount")

    def test_openbao_own_mounts_are_fine(self):
        self.by_name["home"]["hosts"].append(self.openbao(settings={"kv_mounts": ["secret", "apps"]}))
        self.assertEqual(errors(self.files), [])

    def test_router_port_forwards_replaced(self):
        self.host("lab", "router")["settings"]["port_forwards"] = []
        self.assertError("settings.port_forwards has been replaced by expose:")

    def test_expose_ssh(self):
        self.host("lab", "postgres")["expose"] = [{"port": 22}]
        self.assertError("TCP 22 on the router can't be forwarded")

    def test_expose_ssh_with_other_wan_port_is_fine(self):
        self.host("lab", "postgres")["expose"].append({"name": "ssh", "port": 22, "wan_port": 2222})
        self.assertEqual(errors(self.files), [])

    def test_expose_udp_22_is_fine(self):
        self.host("lab", "postgres")["expose"].append({"name": "x", "proto": "udp", "port": 22})
        self.assertEqual(errors(self.files), [])

    def test_expose_duplicate_wan_port(self):
        self.host("lab", "postgres")["expose"].append({"name": "again", "port": 6432, "wan_port": 5432})
        self.assertError("tcp/5432 is already forwarded to postgres")

    def test_expose_duplicate_name(self):
        self.host("lab", "postgres")["expose"].append({"port": 6432})
        self.assertError("forward name 'postgres' is already used")

    def test_expose_on_home_network(self):
        self.host("home", "webserver")["expose"] = [{"port": 80}]
        self.assertError("expose is only used on isolated networks")

    def test_expose_on_router(self):
        self.host("lab", "router")["expose"] = [{"port": 80}]
        self.assertError("a router can't expose ports")

    def test_expose_bad_port_and_key(self):
        self.host("lab", "postgres")["expose"] = [{"port": 70000, "lan_ip": "10.1.0.12"}]
        self.assertError("port must be from 1 to 65535")
        self.assertError("unknown setting lan_ip")

    def test_expose_bad_proto(self):
        self.host("lab", "postgres")["expose"][0]["proto"] = "icmp"
        self.assertError("proto must be tcp or udp")

    def test_bad_domain(self):
        self.by_name["lab"]["network"]["domain"] = "Lab_Net"
        self.assertError("domain must be a DNS name")

    def test_duplicate_domain(self):
        self.by_name["lab"]["network"]["domain"] = "home.home.arpa"
        self.assertError("domain home.home.arpa is already used")

    def test_allowed_networks_names_and_subnets(self):
        self.host("lab", "postgres")["settings"]["allowed_networks"] = ["home", "10.9.0.0/16"]
        self.assertEqual(errors(self.files), [])

    def test_allowed_networks_unknown(self):
        self.host("lab", "postgres")["settings"]["allowed_networks"] = ["office", "10.9.0.1/16"]
        self.assertError("'office' is neither a network")
        self.assertError("'10.9.0.1/16' is neither a network")

    def test_isolated_needs_dhcp(self):
        del self.by_name["lab"]["network"]["dhcp"]
        self.assertError("an isolated network needs a dhcp block")

    def test_dhcp_outside_cidr(self):
        self.by_name["lab"]["network"]["dhcp"]["end"] = "10.1.1.10"
        self.assertError("must be inside 10.1.0.0/24")


VMS = [{"vmid": 110, "name": "nixos-template"}, {"vmid": 111, "name": "webserver"},
       {"vmid": 112, "name": "postgres"}, {"vmid": 113, "name": "router"},
       {"vmid": 200, "name": "unrelated"}]
IFACES = [{"iface": "vmbr0", "type": "bridge", "bridge_ports": "eno1", "cidr": "192.168.1.5/24"},
          {"iface": "vmbr1", "type": "bridge", "bridge_ports": None, "cidr": None}]


class Proxmox(unittest.TestCase):
    def setUp(self):
        self.configs = {f["file"]: f["config"] for f in load_networks()}

    def check(self, vms=VMS, ifaces=IFACES):
        return network_config.network_config_proxmox_errors(self.configs, vms, ifaces, 110, "com")

    def test_matching_state_is_valid(self):
        self.assertEqual(self.check(), [])

    def test_missing_template(self):
        self.assertIn("The template, VM 110, does not exist", self.check(vms=VMS[1:])[0])

    def test_id_with_other_name(self):
        vms = VMS + [{"vmid": 114, "name": "something-else"}]
        self.assertIn("VM 114 exists but is named 'something-else'", self.check(vms=vms)[0])

    def test_name_under_other_id(self):
        vms = VMS + [{"vmid": 214, "name": "gitea"}]
        self.assertIn("already exists as VM 214", self.check(vms=vms)[0])

    def test_same_name_tagged_for_another_network(self):
        # lab2's gitea, say: same name, other network, other VM ID.
        vms = VMS + [{"vmid": 214, "name": "gitea", "tags": "nixlab;net-lab2;type-gitea"}]
        self.assertEqual(self.check(vms=vms), [])

    def test_same_name_tagged_for_this_network(self):
        vms = VMS + [{"vmid": 214, "name": "gitea", "tags": "nixlab;net-home;type-gitea"}]
        self.assertIn("host home.gitea: a VM with this name already exists as VM 214", self.check(vms=vms)[0])

    def test_missing_home_bridge(self):
        self.assertIn("bridge vmbr0 does not exist", self.check(ifaces=IFACES[1:])[0])

    def test_isolated_bridge_may_be_absent(self):
        self.assertEqual(self.check(ifaces=IFACES[:1]), [])

    def test_isolated_bridge_with_port(self):
        ifaces = [IFACES[0], dict(IFACES[1], bridge_ports="eno2")]
        self.assertIn("is not an isolated bridge", self.check(ifaces=ifaces)[0])

    def test_summary(self):
        self.assertEqual(network_config.network_config_summary(self.configs, VMS),
                         ["home: 1 of 3 hosts exist, to create: gitea, garage",
                          "lab: 2 of 2 hosts exist"])


if __name__ == "__main__":
    unittest.main()
