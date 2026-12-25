"""Tests for Spark hosts in network files (docs/plans/SPARK.md, story 1.1):
the spark_master, spark_worker and spark_driver types, their cluster, and
the rules only Spark has. The rules every cluster shares are in
test_clusters.py.

    .venv/bin/python -m unittest discover -s tests
"""

import unittest

from test_dmz import DMZ
from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 40, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}
        self.app_settings = {"files": {}}

    def add(self, name, kind, vm_id, ip, network="lab", **extra):
        entry = {"name": name, "type": kind, "vm_id": vm_id, "ip": ip, **extra}
        if kind == "spark_worker":
            entry.setdefault("data_disk", dict(DISK))
        self.configs[network]["hosts"].append(entry)
        return entry

    def host(self, name, network="lab"):
        return next(h for h in self.configs[network]["hosts"] if h["name"] == name)

    def cluster(self, master=None, worker=None, driver=None):
        self.add("spark", "spark_master", 940, "10.1.0.40", **({"settings": master} if master else {}))
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={"cluster": "spark", **(worker or {})})
        self.add("batch", "spark_driver", 942, "10.1.0.42", settings={"cluster": "spark", **(driver or {})})

    def values(self, host, values, network="lab"):
        self.app_settings["files"].setdefault(network, {})[host] = values

    def errors(self):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP, app_settings=self.app_settings)

    def warnings(self):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP, app_settings=self.app_settings)

    def assertError(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")

    def assertWarning(self, text):
        found = self.warnings()
        self.assertTrue(any(text in w for w in found), f"no warning with {text!r} in {found}")

    def assertNoWarning(self, text):
        found = self.warnings()
        self.assertFalse(any(text in w for w in found), f"a warning with {text!r} in {found}")


class Registration(unittest.TestCase):
    def test_types(self):
        for kind in ("spark_master", "spark_worker", "spark_driver"):
            self.assertIn(kind, nc.HOST_TYPES)
        self.assertEqual([k for k in nc.DATA_DISK_TYPES if k.startswith("spark")], ["spark_worker"])
        # The master owns the cluster's secret; the others only read it.
        self.assertEqual([k for k in nc.SECRET_TYPES if k.startswith("spark")], ["spark_master"])

    def test_schema_defaults_match_the_validator(self):
        for kind, defaults in nc.SPARK_DEFAULTS.items():
            props = nc.settings_schema(kind)["properties"]
            for key, value in defaults.items():
                if isinstance(value, dict):
                    for sub, subvalue in value.items():
                        self.assertEqual(props[key]["properties"][sub]["default"], subvalue, f"{kind}.{key}.{sub}")
                else:
                    self.assertEqual(props[key]["default"], value, f"{kind}.{key}")
        self.assertEqual(nc.settings_schema("spark_master")["properties"]["version"]["enum"], list(nc.SPARK_VERSIONS))


class Validation(Base):
    def test_a_cluster(self):
        self.cluster()
        self.assertEqual(self.errors(), [])

    def test_a_worker_needs_a_master(self):
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={"cluster": "nope"})
        self.assertError("settings.cluster is 'nope', which isn't a host on network lab")

    def test_a_worker_names_a_master_not_another_type(self):
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={})
        self.assertError("settings.cluster must name the first node of the cluster it attaches to: "
                         "a host of type spark_master")

    def test_a_cluster_is_on_one_network(self):
        self.add("spark", "spark_master", 940, "192.168.1.40", network="home")
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={"cluster": "home.spark"})
        self.assertError("a cluster is on one network")

    def test_cluster_wide_settings_are_the_masters(self):
        self.cluster(worker={"version": "3.5"})
        found = self.errors() + self.warnings()
        self.assertTrue(any("version" in m for m in found), found)

    def test_only_standalone(self):
        self.cluster(master={"manager": "yarn"})
        found = self.errors() + self.warnings()
        self.assertTrue(any("manager" in m for m in found), found)

    def test_a_worker_shares_the_masters_zone(self):
        self.configs["lab"]["network"]["dmz"] = dict(DMZ)
        self.cluster()
        self.host("spark-w1").update(zone="dmz", ip="10.1.1.41")
        self.assertError("it is in zone dmz, but its cluster's first node, spark, is in lan")

    def test_a_classic_driver_shares_the_masters_zone(self):
        self.configs["lab"]["network"]["dmz"] = dict(DMZ)
        self.cluster()
        self.host("batch").update(zone="dmz", ip="10.1.1.42")
        self.assertError("it is in zone dmz, but its cluster's first node, spark, is in lan")

    def test_a_connect_driver_may_be_elsewhere(self):
        # Phase 2's Connect drivers are reached on one port, and nothing
        # connects back to them.
        self.assertFalse(nc._spark_same_zone({"type": "spark_driver", "settings": {"connect": {"port": 15002}}}))
        self.assertTrue(nc._spark_same_zone({"type": "spark_driver", "settings": {}}))
        self.assertTrue(nc._spark_same_zone({"type": "spark_worker", "settings": {}}))

    def test_edges_to_the_master(self):
        self.cluster()
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"], e["port"]) for e in nc.host_relations(inv) if e["source"] == "cluster"}
        self.assertIn(("lab.spark-w1", "lab.spark", 7077), edges)
        self.assertIn(("lab.batch", "lab.spark", 7077), edges)
        order = nc.network_config_deploy_order(inv, "lab")
        self.assertLess(order.index("lab.spark"), order.index("lab.spark-w1"))

    def test_the_master_ports_its_edges(self):
        self.cluster(master={"port": 7177})
        inv = nc.network_config_inventory(self.configs)
        self.assertIn(("lab.spark-w1", "lab.spark", 7177),
                      {(e["from"], e["to"], e["port"]) for e in nc.host_relations(inv) if e["source"] == "cluster"})

    def test_readers_of_the_masters_secret(self):
        self.cluster()
        inv = nc.network_config_inventory(self.configs)
        self.assertEqual(nc.host_secrets_readers(inv, "lab.spark"), ["lab.batch", "lab.spark-w1"])


class Ports(Base):
    def test_ranges(self):
        self.assertEqual(nc.spark_port_ranges({"type": "spark_driver", "settings": {"max_apps": 8}}),
                         [("driver_port", 7100, 7107), ("block_manager_port", 7200, 7207), ("ui_port", 4040, 4047)])
        self.assertEqual(nc.spark_port_ranges({"type": "spark_worker", "settings": {"shuffle_service": {"enabled": True}}}),
                         [("port", 7078, 7078), ("ui_port", 8081, 8081), ("block_manager_port", 7079, 7082),
                          ("shuffle_service.port", 7337, 7337)])
        self.assertEqual(nc.spark_port_ranges({"type": "spark_master", "settings": {"driver": {"max_apps": 2}}}),
                         [("port", 7077, 7077), ("ui_port", 8080, 8080), ("driver.driver_port", 7100, 7101),
                          ("driver.block_manager_port", 7200, 7201), ("driver.ui_port", 4040, 4041)])

    def test_a_workers_ranges_dont_meet(self):
        # 7079 to 7082 for executors runs into the worker's own port.
        self.cluster(worker={"port": 7080})
        self.assertError("settings.block_manager_port (7079-7082) overlaps settings.port (7080)")

    def test_a_drivers_ranges_dont_meet(self):
        self.cluster(driver={"block_manager_port": 7150, "max_apps": 64})
        self.assertError("settings.block_manager_port (7150-7213) overlaps settings.driver_port (7100-7163)")

    def test_the_masters_driver_block_shares_its_ports(self):
        self.cluster(master={"ui_port": 4041, "driver": {}})
        self.assertError("settings.driver.ui_port (4040-4043) overlaps settings.ui_port (4041)")

    def test_ports_end_by_65535(self):
        self.cluster(driver={"ui_port": 65534, "max_apps": 4})
        self.assertError("settings.ui_port: its ports run past 65535")


class Worker(Base):
    def test_memory_is_a_size(self):
        self.cluster(worker={"memory": "28 GB"})
        self.assertError("settings.memory must be a size like 28g or 512m, not '28 GB'")

    def test_memory_fits_the_vm(self):
        self.cluster(worker={"memory": "8g"})
        self.host("spark-w1")["memory_mb"] = 8192
        self.assertWarning("settings.memory is 8g, but the VM has 8192 MB")
        self.host("spark-w1")["memory_mb"] = 16384
        self.assertNoWarning("settings.memory is 8g")


class Warnings(Base):
    def test_no_worker(self):
        self.add("spark", "spark_master", 940, "10.1.0.40")
        self.assertWarning("its Spark cluster has no worker")

    def test_one_driver_needs_no_share(self):
        self.cluster()
        self.assertNoWarning("drivers, and the first application")

    def test_several_drivers_share_the_cores(self):
        self.cluster(master={"driver": {}})
        self.assertWarning("its Spark cluster has 2 drivers, and the first application to start takes every core")
        self.assertWarning("spark.cores.max in each driver's (batch, spark)")

    def test_default_cores_on_the_master(self):
        self.cluster(master={"driver": {}})
        self.values("spark", {"spark.deploy.defaultCores": 2})
        self.assertNoWarning("drivers, and the first application")

    def test_a_cap_on_each_driver(self):
        self.cluster(master={"driver": {}})
        self.values("spark", {"spark.cores.max": 2})
        self.assertWarning("each driver's (batch)")
        self.values("batch", {"spark.cores.max": 4})
        self.assertNoWarning("drivers, and the first application")


if __name__ == "__main__":
    unittest.main()
