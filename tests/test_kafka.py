"""Tests for kafka hosts in network files (docs/plans/KAFKA.md, story 1.1):
the type, its schema, the rules of a single node, and the cluster ID.

    .venv/bin/python -m unittest discover -s tests -p test_kafka.py
"""

import base64
import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 20, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def add(self, network="lab", name="kafka-1", vm_id=955, ip="10.1.0.55", **extra):
        entry = {"name": name, "type": "kafka", "vm_id": vm_id, "ip": ip, "data_disk": dict(DISK), **extra}
        self.configs[network]["hosts"].append(entry)
        return entry

    def pki(self):
        self.configs["home"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                                              "data_disk": dict(DISK), "settings": {"tls": "pki", "pki": True}})
        for network in ("home", "lab"):
            self.configs[network]["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}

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

    def assertNoWarning(self, text):
        found = self.warnings()
        self.assertFalse(any(text in w for w in found), f"a warning with {text!r} in {found}")


class Registration(unittest.TestCase):
    def test_lists(self):
        for names in (nc.HOST_TYPES, nc.DATA_DISK_TYPES, nc.SECRET_TYPES):
            self.assertIn("kafka", names)

    def test_schema_defaults_match(self):
        props = nc.settings_schema("kafka")["properties"]
        for key, value in nc.KAFKA_DEFAULTS.items():
            self.assertEqual(props[key]["default"], value, key)


class Validation(Base):
    def test_a_node(self):
        self.add()
        self.assertEqual(self.errors(), [])

    def test_needs_a_data_disk(self):
        self.add().pop("data_disk")
        self.assertError("data_disk")

    def test_roles(self):
        for roles, text in ((["broker"], "has no controller"), (["controller"], "has no broker"),
                            ([], "must list broker, controller or both"), (["broker", "broker"], "each once"),
                            (["zookeeper"], "must list broker, controller or both")):
            self.setUp()
            self.add(settings={"roles": roles})
            self.assertError(text)

    def test_node_id_and_heap(self):
        for settings, text in (({"node_id": -1}, "settings.node_id must be"), ({"node_id": "1"}, "settings.node_id must be"),
                               ({"heap": "1 GB"}, "settings.heap must be a size")):
            self.setUp()
            self.add(settings=settings)
            self.assertError(text)

    def test_ports(self):
        self.assertEqual(nc.kafka_ports({"settings": {}}),
                         [("port", 9092), ("internal_port", 9091), ("controller_port", 9093)])
        self.assertEqual(nc.kafka_ports({"settings": {}, "expose": [{"port": 9095}]}),
                         [("port", 9092), ("external_port", 9095), ("internal_port", 9091), ("controller_port", 9093)])
        self.add(settings={"internal_port": 9092})
        self.assertError("settings.internal_port is 9092, the same as settings.port")


class Expose(Base):
    def test_external_port(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}])
        self.assertEqual(self.errors(), [])
        self.assertNoWarning("forwarded without from:")

    def test_without_from(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095}])
        self.assertWarning("external_port 9095 is forwarded without from:")

    def test_other_listeners_refused(self):
        for port, what in ((9092, "port"), (9091, "internal_port"), (9093, "controller_port")):
            self.setUp()
            self.add(expose=[{"port": port, "wan_port": 19000 + port % 1000, "from": ["192.168.1.114"]}])
            self.assertError(f"forwards settings.{what} ({port})")

    def test_plain_from_outside(self):
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}])
        self.assertWarning("the network has no OpenBao PKI, so its listeners are SASL_PLAINTEXT")
        self.setUp()
        self.add()
        self.assertNoWarning("SASL_PLAINTEXT")
        self.setUp()
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}])
        self.assertNoWarning("SASL_PLAINTEXT")


class ClusterId(unittest.TestCase):
    def test_stable_and_kafkas_form(self):
        a = nc.kafka_cluster_id("lab", "kafka-1")
        self.assertEqual(a, nc.kafka_cluster_id("lab", "kafka-1"))
        self.assertNotEqual(a, nc.kafka_cluster_id("lab", "kafka-2"))
        self.assertNotEqual(a, nc.kafka_cluster_id("home", "kafka-1"))
        self.assertRegex(a, r"^[A-Za-z0-9_][A-Za-z0-9_-]{21}$")
        self.assertEqual(len(base64.urlsafe_b64decode(a + "==")), 16)

    def test_never_starts_with_a_dash(self):
        for i in range(2000):
            self.assertFalse(nc.kafka_cluster_id("n", f"k{i}").startswith("-"))


if __name__ == "__main__":
    unittest.main()
