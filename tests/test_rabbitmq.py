"""Tests for rabbitmq hosts in network files (docs/plans/RABBITMQ.md,
story 1.1): the type, its schema, and the rules of a single node.

    .venv/bin/python -m unittest discover -s tests
"""

import unittest

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

DISK = {"size_gb": 20, "storage": "local-lvm"}


class Base(unittest.TestCase):
    def setUp(self):
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}

    def add(self, network="lab", name="mq-1", vm_id=950, ip="10.1.0.50", **extra):
        entry = {"name": name, "type": "rabbitmq", "vm_id": vm_id, "ip": ip, "data_disk": dict(DISK), **extra}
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
            self.assertIn("rabbitmq", names)

    def test_schema_defaults_match(self):
        props = nc.settings_schema("rabbitmq")["properties"]
        for key, value in nc.RABBITMQ_DEFAULTS.items():
            if isinstance(value, dict):
                for sub, subvalue in value.items():
                    self.assertEqual(props[key]["properties"][sub]["default"], subvalue)
            else:
                self.assertEqual(props[key]["default"], value)


class Validation(Base):
    def test_a_node(self):
        self.add()
        self.assertEqual(self.errors(), [])

    def test_ports(self):
        self.assertEqual(nc.rabbitmq_ports({"settings": {}}, "self-signed"),
                         [("port", 5672), ("management.port", 15672), ("prometheus.port", 15692),
                          ("epmd", 4369), ("distribution", 25672)])
        self.assertIn(("tls_port", 5671), nc.rabbitmq_ports({"settings": {}}, "openbao"))
        self.assertNotIn("management.port", dict(nc.rabbitmq_ports({"settings": {"management": {"enabled": False}}}, "")))

    def test_no_listener(self):
        self.add(settings={"port": 0})
        self.assertError("settings.port is 0 and there's no TLS listener")

    def test_tls_only_with_a_pki(self):
        self.pki()
        self.add(settings={"port": 0})
        self.assertEqual(self.errors(), [])

    def test_ports_differ(self):
        self.add(settings={"management": {"port": 5672}})
        self.assertError("settings.management.port is 5672, the same as settings.port")
        self.setUp()
        self.add(settings={"prometheus": {"port": 4369}})
        self.assertError("settings.prometheus.port is 4369, the same as Erlang's epmd port")

    def test_plain_amqp_forwarded(self):
        self.add(expose=[{"port": 5672, "from": ["192.168.1.50"]}])
        self.assertWarning("port 5672, plain AMQP, is forwarded out of the network")

    def test_management_forwarded_without_from(self):
        self.add(expose=[{"port": 15672}])
        self.assertWarning("port 15672, the management UI, is forwarded without from:")
        self.setUp()
        self.add(expose=[{"port": 15672, "from": ["192.168.1.50"]}])
        self.assertNoWarning("the management UI, is forwarded")

    def test_plain_amqp_reached_from_another_network(self):
        self.add(network="home", ip="192.168.1.50")
        lab_host = next(h for h in self.configs["lab"]["hosts"] if h["type"] != "router")
        lab_host["reach"] = [{"host": "home.mq-1", "port": 5672}]
        self.assertWarning("reaches port 5672, plain AMQP, from another network")


if __name__ == "__main__":
    unittest.main()
