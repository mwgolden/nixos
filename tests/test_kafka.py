"""Tests for kafka hosts in network files (docs/plans/KAFKA.md, story 1.1):
the type, its schema, the rules of a single node, and the cluster ID.

    .venv/bin/python -m unittest discover -s tests -p test_kafka.py
"""

import base64
import json
import pathlib
import sys
import unittest

import jinja2

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
import kafka as kafka_filter  # noqa: E402
import pki as pki_filter  # noqa: E402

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


class Node(Base):
    """1.2: kafka_node, from the inventory."""

    def node(self, hid="lab.kafka-1"):
        return kafka_filter.kafka_node(nc.network_config_inventory(self.configs), hid)

    def test_plain(self):
        self.add()
        n = self.node()
        self.assertEqual((n["node_id"], n["roles"], n["protocol"], n["tls"]), (1, ["broker", "controller"], "SASL_PLAINTEXT", False))
        self.assertEqual([(l["name"], l["bind"], l["port"], l["advertised"]) for l in n["listeners"]],
                         [("CLIENT", "0.0.0.0", 9092, f"{n['name']}:9092"), ("INTERNAL", "10.1.0.55", 9091, "10.1.0.55:9091"),
                          ("CONTROLLER", "10.1.0.55", 9093, "")])
        self.assertEqual(n["name"], "kafka-1.lab.home.arpa")
        self.assertEqual(n["voters"], ["1@10.1.0.55:9093"])
        self.assertEqual(n["cluster_id"], nc.kafka_cluster_id("lab", "kafka-1"))
        self.assertEqual((n["brokers"], n["open_ports"], n["firewall"], n["listen_ports"]), (1, [9092], [], [9091, 9092, 9093]))
        self.assertEqual(n["health"], "tcp://127.0.0.1:9092")

    def test_exposed_with_a_pki(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}], settings={"node_id": 7, "heap": "2g"})
        n = self.node()
        wan = self.configs["lab"]["hosts"][0]["wan_ip"]
        self.assertEqual((n["protocol"], n["node_id"], n["heap"]), ("SASL_SSL", 7, "2g"))
        self.assertIn(("EXTERNAL", "10.1.0.55", 9095, f"{wan}:19095"),
                      [(l["name"], l["bind"], l["port"], l["advertised"]) for l in n["listeners"]])
        self.assertEqual(n["open_ports"], [9092, 9095])
        # The certificate has the router's address, which EXTERNAL advertises.
        vm = nc.network_config_inventory(self.configs)["hosts"]["lab.kafka-1"]
        self.assertIn(wan, pki_filter.tls_cert_names(vm)["ip"])

    def test_not_kafka(self):
        with self.assertRaises(ValueError):
            kafka_filter.kafka_node(nc.network_config_inventory(self.configs), "lab.postgres")


class Template(Base):
    """1.2: the rendered kafka.nix."""

    def render(self, hid="lab.kafka-1"):
        node = kafka_filter.kafka_node(nc.network_config_inventory(self.configs), hid)
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "kafka" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        env.filters["to_json"] = json.dumps
        return env.get_template("kafka.nix.j2").render(kafka=node, kafka_secrets_file="/etc/nixlab/kafka/secrets.properties",
                                                       nixos_base_tls_dir="/etc/nixlab/tls")

    def test_plain(self):
        self.add()
        text = self.render()
        for line in ('"process.roles" = [ "broker" "controller" ];', '"node.id" = 1;',
                     'listeners = [ "CLIENT://0.0.0.0:9092" "INTERNAL://10.1.0.55:9091" "CONTROLLER://10.1.0.55:9093" ];',
                     '"advertised.listeners" = [ "CLIENT://kafka-1.lab.home.arpa:9092" "INTERNAL://10.1.0.55:9091" ];',
                     '"listener.security.protocol.map" = [ "CLIENT:SASL_PLAINTEXT" "INTERNAL:SASL_PLAINTEXT" "CONTROLLER:SASL_PLAINTEXT" ];',
                     '"controller.quorum.voters" = [ "1@10.1.0.55:9093" ];',
                     '"listener.name.internal.scram-sha-512.sasl.jaas.config" = asAdmin;',
                     '"listener.name.client.scram-sha-512.sasl.jaas.config" = "${scram};";',
                     '"offsets.topic.replication.factor" = lib.mkDefault 1;', '"min.insync.replicas" = lib.mkDefault 1;',
                     'jvmOptions = [ "-Xms1g" "-Xmx1g" ];', '"secrets.properties:/etc/nixlab/kafka/secrets.properties"',
                     "networking.firewall.allowedTCPPorts = [ 9092 ];"):
            self.assertIn(line, text)
        self.assertNotIn("ssl.keystore", text)
        # Passwords only as references the file config provider resolves.
        self.assertIn('secret = key: "\\${file:${secretsFile}:${key}}";', text)
        self.assertIn('password=\\"${secret "admin_password"}\\"', text)
        self.assertEqual(text.count("password="), 3)

    def test_tls(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}])
        text = self.render()
        for line in ('"ssl.keystore.type" = "PEM";', '"ssl.truststore.location" = "${credentials}/ca.pem";',
                     '"key.pem:/etc/nixlab/tls/key.pem"', '"ca.pem:/etc/nixos/nixlab-root.crt"',
                     '"CLIENT:SASL_SSL" "EXTERNAL:SASL_SSL"', "networking.firewall.allowedTCPPorts = [ 9092 9095 ];"):
            self.assertIn(line, text)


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
