"""Tests for k3s hosts in network files (docs/plans/K3S.md, story 1.1):
the k3s_server and k3s_agent types, their cluster, and the rules only
k3s has. The rules every cluster shares are in test_clusters.py.

    .venv/bin/python -m unittest discover -s tests
"""

import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 40, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def add(self, network, name, kind, vm_id, ip, **extra):
        entry = {"name": name, "type": kind, "vm_id": vm_id, "ip": ip, "data_disk": dict(DISK), **extra}
        self.configs[network]["hosts"].append(entry)
        return entry

    def cluster(self, network="lab", server_settings=None, **server):
        prefix = {"lab": "10.1.0.", "home": "192.168.1."}[network]
        self.add(network, "k3s-1", "k3s_server", 930, prefix + "30", **({"settings": server_settings}
                                                                        if server_settings else {}), **server)
        self.add(network, "k3s-a1", "k3s_agent", 931, prefix + "31", settings={"cluster": "k3s-1"})

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")

    def assertWarning(self, text):
        found = self.warnings()
        self.assertTrue(any(text in w for w in found), f"no warning with {text!r} in {found}")


class Validation(Base):
    def test_a_server_and_an_agent(self):
        self.cluster()
        self.assertEqual(self.errors(), [])

    def test_a_lone_server(self):
        self.add("home", "k3s-1", "k3s_server", 930, "192.168.1.30")
        self.assertEqual(self.errors(), [])

    def test_ranges_are_subnets(self):
        self.cluster(server_settings={"cluster_cidr": "10.42.0.1/16"})
        self.assertError("settings.cluster_cidr must be a subnet like 10.42.0.0/16")

    def test_ranges_clash_with_no_network(self):
        # lab's LAN is 10.1.0.0/24.
        self.cluster(server_settings={"cluster_cidr": "10.1.0.0/16"})
        self.assertError("settings.cluster_cidr 10.1.0.0/16 overlaps 10.1.0.0/24 of network lab")

    def test_ranges_clash_with_another_network(self):
        # A cluster on lab can't use home's addresses either.
        self.cluster(server_settings={"service_cidr": "192.168.0.0/16"})
        self.assertError("settings.service_cidr 192.168.0.0/16 overlaps 192.168.1.0/24 of network home")

    def test_ranges_dont_overlap_each_other(self):
        self.cluster(server_settings={"cluster_cidr": "10.42.0.0/16", "service_cidr": "10.42.128.0/17"})
        self.assertError("settings.service_cidr 10.42.128.0/17 overlaps settings.cluster_cidr 10.42.0.0/16")

    def test_something_runs_pods(self):
        self.add("lab", "k3s-1", "k3s_server", 930, "10.1.0.30", settings={"workloads": False})
        self.assertError("every server has workloads: false and the cluster has no agents")

    def test_a_server_without_workloads_and_an_agent(self):
        self.cluster(server_settings={"workloads": False})
        self.assertEqual(self.errors(), [])

    def test_an_agent_names_its_cluster(self):
        self.add("lab", "k3s-1", "k3s_server", 930, "10.1.0.30")
        self.add("lab", "k3s-a1", "k3s_agent", 931, "10.1.0.31")
        self.assertError("settings.cluster must name the first node of the cluster it attaches to")

    def test_an_agent_names_a_server(self):
        self.add("lab", "k3s-a1", "k3s_agent", 931, "10.1.0.31", settings={"cluster": "postgres"})
        self.assertError("settings.cluster is 'postgres', a postgres host; it must name a host of type k3s_server")

    def test_two_servers(self):
        """etcd needs a majority, so a second server alone makes things worse."""
        self.add("lab", "k3s-1", "k3s_server", 930, "10.1.0.30")
        self.add("lab", "k3s-2", "k3s_server", 932, "10.1.0.32", settings={"join": "k3s-1"})
        self.assertError("two voting nodes (k3s-1, k3s-2)")

    def test_three_servers(self):
        self.add("lab", "k3s-1", "k3s_server", 930, "10.1.0.30")
        self.add("lab", "k3s-2", "k3s_server", 932, "10.1.0.32", settings={"join": "k3s-1"})
        self.add("lab", "k3s-3", "k3s_server", 933, "10.1.0.33", settings={"join": "k3s-1"})
        self.assertEqual(self.errors(), [])

    def test_a_joining_server_keeps_cluster_wide_settings_off(self):
        self.add("lab", "k3s-1", "k3s_server", 930, "10.1.0.30")
        self.add("lab", "k3s-2", "k3s_server", 932, "10.1.0.32", settings={"join": "k3s-1", "service_cidr": "10.44.0.0/16"})
        self.add("lab", "k3s-3", "k3s_server", 933, "10.1.0.33", settings={"join": "k3s-1"})
        self.assertError("settings.service_cidr is set for the whole cluster on its first node, k3s-1")

    def test_api_exposed_without_from(self):
        self.cluster(expose=[{"port": 6443}])
        self.assertEqual(self.errors(), [])
        self.assertWarning("port 6443, the Kubernetes API, is forwarded without from:")

    def test_api_exposed_with_from(self):
        self.cluster(expose=[{"port": 6443, "from": ["192.168.1.50"]}])
        self.assertFalse([w for w in self.warnings() if "Kubernetes API" in w])

    def test_too_little_memory(self):
        self.cluster(memory_mb=1024)
        self.assertWarning("memory_mb is 1024; a k3s node needs at least 2048")


class Inventory(Base):
    def test_the_agent_uses_the_api(self):
        self.cluster(server_settings={"api_port": 7443})
        inv = nc.network_config_inventory(self.configs)
        edges = [e for e in nc.host_relations(inv) if e["source"] == "cluster"]
        self.assertEqual([(e["from"], e["to"], e["port"], e["why"]) for e in edges],
                         [("lab.k3s-a1", "lab.k3s-1", 7443, "its k3s cluster's API")])
        self.assertEqual(nc.host_cluster(inv, "lab.k3s-a1")["nodes"], ["lab.k3s-1", "lab.k3s-a1"])

    def test_the_server_has_secrets_and_the_agent_reads_them(self):
        self.assertIn("k3s_server", nc.SECRET_TYPES)
        self.assertNotIn("k3s_agent", nc.SECRET_TYPES)
        self.assertEqual({"k3s_server", "k3s_agent"} - set(nc.DATA_DISK_TYPES), set())


if __name__ == "__main__":
    unittest.main()
