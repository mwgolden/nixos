"""Tests for kafka hosts in network files (docs/plans/completed/KAFKA.md, story 1.1):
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
            if isinstance(value, dict):
                for sub, subvalue in value.items():
                    self.assertEqual(props[key]["properties"][sub]["default"], subvalue, f"{key}.{sub}")
            else:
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
                         [("port", 9092), ("internal_port", 9091), ("controller_port", 9093), ("prometheus.port", 9404)])
        self.assertEqual(nc.kafka_ports({"settings": {}, "expose": [{"port": 9095}]}),
                         [("port", 9092), ("external_port", 9095), ("internal_port", 9091), ("controller_port", 9093),
                          ("prometheus.port", 9404)])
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
        self.assertEqual((n["brokers"], n["open_ports"], n["firewall"], n["listen_ports"]),
                         (1, [9092, 9404], [], [9091, 9092, 9093, 9404]))
        # CONTROLLER, which opens before a new cluster has its quorum.
        self.assertEqual(n["health"], "tcp://10.1.0.55:9093")
        self.assertEqual((n["first"], n["first_name"], n["controller_ids"], n["broker_ids"]), (True, "kafka-1", [1], [1]))

    def test_exposed_with_a_pki(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}], settings={"node_id": 7, "heap": "2g"})
        n = self.node()
        wan = self.configs["lab"]["hosts"][0]["wan_ip"]
        self.assertEqual((n["protocol"], n["node_id"], n["heap"]), ("SASL_SSL", 7, "2g"))
        self.assertIn(("EXTERNAL", "10.1.0.55", 9095, f"{wan}:19095"),
                      [(l["name"], l["bind"], l["port"], l["advertised"]) for l in n["listeners"]])
        self.assertEqual(n["open_ports"], [9092, 9095, 9404])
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
                     '"listener.name.controller.plain.sasl.jaas.config" = controllerJaas;',
                     '"sasl.mechanism.controller.protocol" = "PLAIN";',
                     '"listener.name.client.scram-sha-512.sasl.jaas.config" = "${scram};";',
                     '"offsets.topic.replication.factor" = lib.mkDefault 1;', '"min.insync.replicas" = lib.mkDefault 1;',
                     'jvmOptions = [ "-Xms1g" "-Xmx1g"', 'Restart = "always";', '"secrets.properties:/etc/nixlab/kafka/secrets.properties"',
                     "networking.firewall.allowedTCPPorts = [ 9092 9404 ];"):
            self.assertIn(line, text)
        self.assertNotIn("ssl.keystore", text)
        # Passwords only as references the file config provider resolves.
        self.assertIn('secret = key: "\\${file:${secretsFile}:${key}}";', text)
        self.assertIn('password=\\"${secret "admin_password"}\\"', text)
        self.assertEqual(text.count("password="), 4)
        self.assertNotIn("listener.name.controller.scram", text)

    def test_tls(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}])
        text = self.render()
        for line in ('"ssl.keystore.type" = "PEM";', '"ssl.truststore.location" = "${credentials}/ca.pem";',
                     '"key.pem:/etc/nixlab/tls/key.pem"', '"ca.pem:/etc/nixos/nixlab-root.crt"',
                     '"CLIENT:SASL_SSL" "EXTERNAL:SASL_SSL"', "networking.firewall.allowedTCPPorts = [ 9092 9095 9404 ];"):
            self.assertIn(line, text)


class Cluster(Base):
    """2.1: nodes that join a first node."""

    def three(self, **second):
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings=dict({"join": "kafka-1", "node_id": 2}, **second))
        self.add(name="kafka-3", vm_id=957, ip="10.1.0.57", settings={"join": "kafka-1", "node_id": 3})

    def node(self, hid):
        return kafka_filter.kafka_node(nc.network_config_inventory(self.configs), hid)

    def test_three_nodes(self):
        self.three()
        self.assertEqual(self.errors(), [])
        n = self.node("lab.kafka-3")
        self.assertEqual(n["voters"], ["1@10.1.0.55:9093", "2@10.1.0.56:9093", "3@10.1.0.57:9093"])
        self.assertEqual((n["first"], n["first_name"], n["brokers"], n["controller_ids"], n["broker_ids"]),
                         (False, "kafka-1", 3, [1, 2, 3], [1, 2, 3]))
        self.assertEqual(n["cluster_id"], self.node("lab.kafka-1")["cluster_id"])
        self.assertEqual(n["voter_addresses"], ["10.1.0.55:9093", "10.1.0.56:9093", "10.1.0.57:9093"])
        # INTERNAL and CONTROLLER only for the cluster's other nodes.
        self.assertEqual(n["firewall"], [{"name": "kafka-internal", "port": 9091, "sources": ["10.1.0.55", "10.1.0.56"]},
                                         {"name": "kafka-controller", "port": 9093, "sources": ["10.1.0.55", "10.1.0.56"]}])
        self.assertEqual(n["open_ports"], [9092, 9404])
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"]) for e in nc.host_relations(inv) if e["source"] == "cluster"}
        self.assertEqual(edges, {("lab.kafka-2", "lab.kafka-1"), ("lab.kafka-3", "lab.kafka-1")})
        self.assertEqual(nc.host_secrets_readers(inv, "lab.kafka-1"), ["lab.kafka-2", "lab.kafka-3"])

    def test_replication_defaults_follow_the_brokers(self):
        self.three()
        text = Template.render(self, "lab.kafka-2")
        for line in ('"offsets.topic.replication.factor" = lib.mkDefault 3;', '"transaction.state.log.min.isr" = lib.mkDefault 2;',
                     '"min.insync.replicas" = lib.mkDefault 2;',
                     '"controller.quorum.voters" = [ "1@10.1.0.55:9093" "2@10.1.0.56:9093" "3@10.1.0.57:9093" ];'):
            self.assertIn(line, text)

    def test_node_ids(self):
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1"})
        self.assertError("settings.node_id is needed on a node that joins a cluster")
        self.setUp()
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1", "node_id": 1})
        self.assertError("settings.node_id 1 is also kafka-1's")

    def test_join_names_a_first_kafka_node(self):
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "postgres", "node_id": 2})
        self.assertTrue(any("kafka-2" in e and "join" in e for e in self.errors()), self.errors())

    def test_roles_in_a_cluster(self):
        self.add(settings={"roles": ["controller"]})
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1", "node_id": 2, "roles": ["controller"]})
        self.assertError("its Kafka cluster has no broker")
        self.setUp()
        self.add(settings={"roles": ["controller"]})
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1", "node_id": 2, "roles": ["broker"]})
        self.assertEqual(self.errors(), [])

    def test_two_controllers_warn(self):
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1", "node_id": 2})
        self.assertWarning("its cluster has two voting nodes")
        self.setUp()
        self.three()
        self.assertNoWarning("voting nodes")

    def test_separate_roles(self):
        self.add(settings={"roles": ["controller"]})
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1", "node_id": 2, "roles": ["broker"]})
        self.assertEqual(self.errors(), [])
        controller, broker = self.node("lab.kafka-1"), self.node("lab.kafka-2")
        self.assertEqual([l["name"] for l in controller["listeners"]], ["CONTROLLER"])
        self.assertEqual((controller["open_ports"], controller["health"]), ([9404], "tcp://10.1.0.55:9093"))
        self.assertEqual([l["name"] for l in broker["listeners"]], ["CLIENT", "INTERNAL"])
        self.assertEqual((broker["voters"], broker["health"], broker["broker_ids"]), (["1@10.1.0.55:9093"], "tcp://127.0.0.1:9092", [2]))
        text = Template.render(self, "lab.kafka-2")
        # A broker-only node connects to CONTROLLER, so it maps it too.
        self.assertIn('"listener.security.protocol.map" = [ "CLIENT:SASL_PLAINTEXT" "INTERNAL:SASL_PLAINTEXT" "CONTROLLER:SASL_PLAINTEXT" ];', text)
        self.assertIn('"listener.name.controller.plain.sasl.jaas.config" = controllerJaas;', text)
        text = Template.render(self, "lab.kafka-1")
        self.assertIn('"process.roles" = [ "controller" ];', text)
        self.assertNotIn("advertised.listeners", text)

    def test_plain_controller_logins_without_a_pki(self):
        self.three()
        self.assertWarning("log in to each other's CONTROLLER listener with the admin's password in clear")
        self.setUp()
        self.pki()
        self.three()
        self.assertNoWarning("CONTROLLER listener")

    def test_external_all_or_none(self):
        self.pki()
        self.three()
        self.configs["lab"]["hosts"][-3]["expose"] = [{"port": 9095, "wan_port": 19091, "from": ["192.168.1.114"]}]
        self.assertError("have an expose: of external_port, but kafka-2, kafka-3 don't")
        self.configs["lab"]["hosts"][-2]["expose"] = [{"port": 9095, "wan_port": 19092, "from": ["192.168.1.114"]}]
        self.configs["lab"]["hosts"][-1]["expose"] = [{"port": 9095, "wan_port": 19093, "from": ["192.168.1.114"]}]
        self.assertEqual(self.errors(), [])
        wan = self.configs["lab"]["hosts"][0]["wan_ip"]
        external = [next(l["advertised"] for l in self.node(f"lab.kafka-{i}")["listeners"] if l["name"] == "EXTERNAL")
                    for i in (1, 2, 3)]
        self.assertEqual(external, [f"{wan}:19091", f"{wan}:19092", f"{wan}:19093"])
        # One wan_port each: the router's own rules refuse a second forward of one.
        self.configs["lab"]["hosts"][-1]["expose"][0]["wan_port"] = 19092
        self.assertTrue(any("19092" in e for e in self.errors()), self.errors())

    def test_same_zone(self):
        self.configs["lab"]["network"]["dmz"] = {"bridge": "vmbr9", "cidr": "10.1.9.0/24", "gateway": "10.1.9.1"}
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.9.56", zone="dmz", settings={"join": "kafka-1", "node_id": 2})
        self.assertError("is in zone dmz, but its cluster's first node")


class Rolling(Base):
    """2.3: a cluster's nodes deploy one at a time, each waiting until the
    cluster can do without it; the feature level is raised on request."""

    def tasks(self, name):
        import yaml
        return yaml.safe_load((pathlib.Path(ROOT) / "roles" / "kafka" / "tasks" / name).read_text())

    def test_one_after_another(self):
        Cluster.three(self)
        inv = nc.network_config_inventory(self.configs)
        relations = nc.host_relations(inv)
        rolling = [(e["from"], e["to"]) for e in relations if e["source"] == "rolling"]
        self.assertEqual(rolling, [("lab.kafka-2", "lab.kafka-1"), ("lab.kafka-3", "lab.kafka-2")])
        order = nc.network_config_deploy_order(inv, "lab", relations)
        self.assertLess(order.index("lab.kafka-1"), order.index("lab.kafka-2"))
        self.assertLess(order.index("lab.kafka-2"), order.index("lab.kafka-3"))

    def test_the_wait(self):
        tasks = self.tasks("safe-to-restart.yml")
        blocks = [t for t in tasks if "block" in t]
        # Nothing to wait for alone, before Kafka runs, or before a quorum.
        self.assertEqual(blocks[0]["when"], ["(kafka.broker_ids + kafka.controller_ids) | unique | length > 1",
                                             "kafka_restart_active.stdout == 'active'"])
        self.assertIn("kafka_restart_status.rc | default(1) == 0", blocks[1]["when"])
        text = json.dumps(blocks[1]["block"])
        for fragment in ("describe", "--replication", "--under-replicated-partitions", "Isr: {{ kafka.node_id }}",
                         "-e force=true"):
            self.assertIn(fragment, text)

    def test_finalize_raises_only_metadata(self):
        tasks = self.tasks("configure.yml")
        raise_ = next(t for t in tasks if t.get("name") == "Raise the cluster's metadata version")
        self.assertIn("--metadata", raise_["ansible.builtin.command"]["argv"])
        self.assertNotIn("--release-version", json.dumps(tasks))
        self.assertIn("kafka_finalize_upgrade | default(false) | bool", raise_["when"])


class Removal(unittest.TestCase):
    """2.5: a broker's partitions move to the remaining brokers first."""

    DESCRIBE = """Topic: events\tTopicId: abc\tPartitionCount: 3\tReplicationFactor: 3\tConfigs: min.insync.replicas=2
\tTopic: events\tPartition: 0\tLeader: 1\tReplicas: 1,2,4\tIsr: 1,2,4\tElr: \tLastKnownElr: 
\tTopic: events\tPartition: 1\tLeader: 2\tReplicas: 2,3,1\tIsr: 2,3,1\tElr: \tLastKnownElr: 
\tTopic: events\tPartition: 2\tLeader: 4\tReplicas: 4,1,3\tIsr: 4,1,3\tElr: \tLastKnownElr: 
Topic: one\tTopicId: def\tPartitionCount: 1\tReplicationFactor: 1\tConfigs: 
\tTopic: one\tPartition: 0\tLeader: 4\tReplicas: 4\tIsr: 4\tElr: \tLastKnownElr: 
"""

    def test_topics(self):
        self.assertEqual(kafka_filter.kafka_topics(self.DESCRIBE), {"events": 3, "one": 1})

    def test_only_its_partitions_move(self):
        plan = kafka_filter.kafka_reassignment(self.DESCRIBE, 4, [1, 2, 3, 4])
        moves = {(p["topic"], p["partition"]): p["replicas"] for p in plan["partitions"]}
        self.assertEqual(set(moves), {("events", 0), ("events", 2), ("one", 0)})
        self.assertEqual(moves[("events", 0)], [1, 2, 3])
        self.assertEqual(moves[("events", 2)][1:], [1, 3])
        self.assertNotIn(4, sum(moves.values(), []))
        for replicas in moves.values():
            self.assertEqual(len(replicas), len(set(replicas)))

    def test_nothing_to_move(self):
        self.assertEqual(kafka_filter.kafka_reassignment(self.DESCRIBE, 5, [1, 2, 3, 4, 5])["partitions"], [])

    def test_too_few_brokers_left(self):
        with self.assertRaises(ValueError):
            kafka_filter.kafka_reassignment(self.DESCRIBE, 4, [1, 2, 4])


class Users(Base):
    """3.1: declared users and ACLs, on the first node."""

    LISTED = """Current ACLs for resource `ResourcePattern(resourceType=CLUSTER, name=kafka-cluster, patternType=LITERAL)`:
\t(principal=User:shop, host=*, operation=IDEMPOTENT_WRITE, permissionType=ALLOW)

Current ACLs for resource `ResourcePattern(resourceType=TOPIC, name=orders, patternType=LITERAL)`:
\t(principal=User:shop, host=*, operation=DESCRIBE, permissionType=ALLOW)
\t(principal=User:shop, host=*, operation=WRITE, permissionType=ALLOW)

Current ACLs for resource `ResourcePattern(resourceType=TOPIC, name=*, patternType=LITERAL)`:
\t(principal=User:app, host=*, operation=ALL, permissionType=ALLOW)

Current ACLs for resource `ResourcePattern(resourceType=GROUP, name=shop-, patternType=PREFIXED)`:
\t(principal=User:shop, host=*, operation=READ, permissionType=ALLOW)
"""
    ACLS = [{"user": "shop", "resource": "topic", "name": "orders", "operations": ["write", "describe"]},
            {"user": "shop", "resource": "group", "name": "shop-", "pattern": "prefixed", "operations": ["read"]},
            {"user": "shop", "resource": "cluster", "operations": ["idempotent_write"]}]

    def test_valid(self):
        self.add(settings={"users": ["shop", "report"], "acls": self.ACLS})
        self.assertEqual(self.errors(), [])
        n = kafka_filter.kafka_node(nc.network_config_inventory(self.configs), "lab.kafka-1")
        self.assertEqual((n["users"], n["acls_set"]), (["shop", "report"], True))
        self.assertEqual(n["acls"][2]["name"], "kafka-cluster")

    def test_rules(self):
        for settings, text in (({"users": ["admin"]}, "can't name admin"), ({"users": ["app"]}, "can't name app"),
                               ({"users": ["a b"]}, "must be 1 to 64 letters"),
                               ({"users": ["shop", "shop"]}, "names shop twice"),
                               ({"users": ["a-b", "a_b"]}, "would share the secret KAFKA_USER_A_B_PASSWORD"),
                               ({"users": ["shop"], "acls": [{"user": "nobody", "resource": "topic", "name": "t", "operations": ["read"]}]},
                                "isn't one of settings.users"),
                               ({"users": ["shop"], "acls": [{"user": "shop", "resource": "queue", "name": "t", "operations": ["read"]}]},
                                "resource must be one of"),
                               ({"users": ["shop"], "acls": [{"user": "shop", "resource": "group", "name": "g", "operations": ["write"]}]},
                                "write can't be used on a group"),
                               ({"users": ["shop"], "acls": [{"user": "shop", "resource": "topic", "operations": ["read"]}]},
                                "name must name the topic"),
                               ({"users": ["shop"], "acls": [{"user": "shop", "resource": "cluster", "name": "x", "operations": ["alter"]}]},
                                "the cluster resource has no name"),
                               ({"users": ["shop"], "acls": [{"user": "shop", "resource": "topic", "name": "t", "operations": ["read"],
                                                              "host": "1.2.3.4"}]}, "has host")):
            self.setUp()
            self.add(settings=settings)
            self.assertError(text)

    def test_only_on_the_first_node(self):
        self.add()
        self.add(name="kafka-2", vm_id=956, ip="10.1.0.56", settings={"join": "kafka-1", "node_id": 2, "users": ["x"]})
        self.assertError("settings.users is set for the whole cluster on its first node")

    def test_listed(self):
        listed = kafka_filter.kafka_acls_listed(self.LISTED)
        self.assertEqual(len(listed), 5)
        self.assertEqual(listed[0], {"resource": "CLUSTER", "name": "kafka-cluster", "pattern": "LITERAL", "principal": "User:shop",
                                     "host": "*", "operation": "IDEMPOTENT_WRITE", "permission": "ALLOW"})
        self.assertEqual(listed[-1]["pattern"], "PREFIXED")

    def test_changes(self):
        listed = kafka_filter.kafka_acls_listed(self.LISTED)
        acls = nc.kafka_acls({"acls": self.ACLS})
        changes = kafka_filter.kafka_acl_changes(listed, kafka_filter.kafka_acls_wanted(acls, "app", True))
        # The app user's allow-everything goes; the check's own come.
        self.assertEqual([(a["principal"], a["name"]) for a in changes["remove"]], [("User:app", "*")])
        self.assertEqual(sorted((a["resource"], a["name"], a["pattern"]) for a in changes["add"]),
                         [("GROUP", "nixlab-verify-", "PREFIXED"), ("TOPIC", "nixlab-verify", "LITERAL")])
        # Before acls is set, the app user may use everything.
        wanted = kafka_filter.kafka_acls_wanted([], "app", False)
        self.assertEqual(sorted(a["resource"] for a in wanted), ["GROUP", "TOPIC", "TRANSACTIONAL_ID"])
        self.assertEqual(kafka_filter.kafka_acl_changes(listed, kafka_filter.kafka_acls_wanted(acls, "app", True))["add"],
                         changes["add"])

    def test_the_app_user_in_acls(self):
        self.add(settings={"users": [], "acls": [{"user": "app", "resource": "topic", "name": "jobs", "operations": ["read"]}]})
        self.assertEqual(self.errors(), [])
        wanted = kafka_filter.kafka_acls_wanted(nc.kafka_acls({"acls": [{"user": "app", "resource": "topic", "name": "jobs",
                                                                        "operations": ["read"]}]}), "svc", True)
        self.assertIn(("User:svc", "jobs", "READ"), [(a["principal"], a["name"], a["operation"]) for a in wanted])

    def test_argv(self):
        listed = kafka_filter.kafka_acls_listed(self.LISTED)
        self.assertEqual(kafka_filter.kafka_acl_argv(listed[0], "add"),
                         ["--add", "--allow-principal", "User:shop", "--operation", "IdempotentWrite", "--cluster"])
        self.assertEqual(kafka_filter.kafka_acl_argv(listed[-1], "remove"),
                         ["--remove", "--allow-principal", "User:shop", "--operation", "Read", "--group", "shop-",
                          "--resource-pattern-type", "PREFIXED", "--force"])


class Topics(Base):
    """3.2: declared topics, on the first node."""

    DESCRIBE = ("Topic: events\tTopicId: X\tPartitionCount: 3\tReplicationFactor: 1\tConfigs: cleanup.policy=compact,delete,retention.ms=1000\n"
                "\tTopic: events\tPartition: 0\tLeader: 1\tReplicas: 1\tIsr: 1\n"
                "Topic: handmade\tTopicId: Y\tPartitionCount: 1\tReplicationFactor: 1\tConfigs: \n"
                "Topic: __consumer_offsets\tTopicId: Z\tPartitionCount: 50\tReplicationFactor: 1\tConfigs: segment.bytes=104857600\n"
                "Topic: nixlab-verify\tTopicId: W\tPartitionCount: 1\tReplicationFactor: 1\tConfigs: retention.ms=3600000\n")

    def test_defaults(self):
        self.add(settings={"topics": [{"name": "events", "partitions": 6, "config": {"retention.ms": 86400000}}, {"name": "jobs"}]})
        self.assertEqual(self.errors(), [])
        n = kafka_filter.kafka_node(nc.network_config_inventory(self.configs), "lab.kafka-1")
        self.assertEqual(n["topics"], [{"name": "events", "partitions": 6, "replication_factor": 1, "config": {"retention.ms": 86400000}},
                                       {"name": "jobs", "partitions": 1, "replication_factor": 1, "config": {}}])

    def test_rules(self):
        for topic, text in (({"name": "a b"}, "name must be 1 to 249"), ({"name": "__x"}, "is Kafka's own or the deploy's"),
                            ({"name": "nixlab-verify"}, "is Kafka's own or the deploy's"),
                            ({"name": "t", "partitions": 0}, "partitions must be a whole number"),
                            ({"name": "t", "replication_factor": 2}, "more than the cluster's 1 broker(s)"),
                            ({"name": "t", "config": {"Retention": 1}}, "isn't a topic config's name"),
                            ({"name": "t", "config": {"retention.ms": [1]}}, "must be a value"),
                            ({"name": "t", "config": {"retention.ms": "${file:/x:y}"}}, "config providers"),
                            ({"name": "t", "keys": 1}, "has keys")):
            self.setUp()
            self.add(settings={"topics": [topic]})
            self.assertError(text)
        self.setUp()
        self.add(settings={"topics": [{"name": "t"}, {"name": "t"}]})
        self.assertError("names t twice")

    def test_plan(self):
        state = kafka_filter.kafka_topic_state(self.DESCRIBE)
        self.assertEqual(state["events"], {"partitions": 3, "replication_factor": 1,
                                           "config": {"cleanup.policy": "compact,delete", "retention.ms": "1000"}})
        plan = kafka_filter.kafka_topic_plan(state, [
            {"name": "events", "partitions": 6, "replication_factor": 1, "config": {"cleanup.policy": "compact,delete", "retention.ms": 2000}},
            {"name": "jobs", "partitions": 2, "replication_factor": 1, "config": {"compression.type": "zstd"}}])
        self.assertEqual([t["name"] for t in plan["create"]], ["jobs"])
        self.assertEqual(plan["grow"], [{"name": "events", "partitions": 6}])
        self.assertEqual(plan["configure"], [{"name": "events", "config": {"retention.ms": 2000}}])
        # Kafka's own and the deploy's aren't the file's to list.
        self.assertEqual(plan["extra"], ["handmade"])
        plan = kafka_filter.kafka_topic_plan(state, [{"name": "events", "partitions": 2, "replication_factor": 3, "config": {}},
                                                      {"name": "handmade", "partitions": 1, "replication_factor": 1, "config": {}}])
        self.assertEqual((plan["shrink"], plan["replicas"], plan["grow"], plan["extra"]),
                         ([{"name": "events", "have": 3, "want": 2}], [{"name": "events", "have": 1, "want": 3}], [], []))

    def test_argv(self):
        self.assertEqual(kafka_filter.kafka_topic_create_argv({"name": "jobs", "partitions": 2, "replication_factor": 3,
                                                               "config": {"cleanup.policy": "compact,delete", "x.y": True}}),
                         ["--create", "--topic", "jobs", "--partitions", "2", "--replication-factor", "3",
                          "--config", "cleanup.policy=compact,delete", "--config", "x.y=true"])
        self.assertEqual(kafka_filter.kafka_topic_config_argv({"name": "jobs", "config": {"cleanup.policy": "compact,delete", "retention.ms": 5}}),
                         ["--alter", "--entity-type", "topics", "--entity-name", "jobs", "--add-config",
                          "cleanup.policy=[compact,delete],retention.ms=5"])


class Metrics(Base):
    """3.3: the Prometheus JMX exporter."""

    def test_on_by_default(self):
        self.add()
        text = Template.render(self)
        self.assertIn('"-javaagent:${pkgs.prometheus-jmx-javaagent}/lib/jmx_prometheus_javaagent-${pkgs.prometheus-jmx-javaagent.version}.jar=10.1.0.55:9404:${jmxRules}"', text)

    def test_off_and_port(self):
        self.add(settings={"prometheus": {"enabled": False}})
        self.assertNotIn("javaagent", Template.render(self))
        self.assertEqual(Node.node(self)["open_ports"], [9092])
        self.setUp()
        self.add(settings={"prometheus": {"port": 9092}})
        self.assertError("settings.prometheus.port is 9092, the same as settings.port")

    def test_rules(self):
        self.add()
        text = Template.render(self)
        self.assertIn('jmxRules = (pkgs.formats.yaml { }).generate "kafka-jmx-exporter.yml" {', text)
        self.assertIn('"pattern" = "kafka.(\\\\w+)<type=(.+), name=(.+)PerSec\\\\w*><>Count";', text)
        self.assertIn('"name" = "kafka_$1_$2_$3_total";', text)


class Contract(Base):
    """3.4: what a kafka host offers (roles/kafka/offers.yml)."""

    def endpoint(self, hid="lab.kafka-2", consumer=None, user=None):
        return nc.service_endpoint(nc.network_config_inventory(self.configs), hid, "kafka", consumer, user)

    def test_on_the_network(self):
        self.pki()
        Cluster.three(self)
        self.configs["lab"]["hosts"][-3]["settings"] = {"users": ["shop"]}
        e = self.endpoint(consumer="lab.postgres")
        self.assertEqual((e["address"], e["port"], e["tls"], e["via"]), ("10.1.0.56", 9092, "pki", "network"))
        self.assertEqual(e["login"], {"kind": "secrets", "path": "kafka-1", "user_key": "KAFKA_USER", "user": "",
                                      "password_key": "KAFKA_PASSWORD"})
        e = self.endpoint(user="shop")
        self.assertEqual((e["login"]["path"], e["login"]["password_key"]), ("kafka-1-users", "KAFKA_USER_SHOP_PASSWORD"))
        self.assertEqual(nc._only_service("kafka"), "kafka")

    def test_from_upstream_through_the_router(self):
        self.pki()
        self.add(expose=[{"port": 9095, "wan_port": 19095, "from": ["192.168.1.114"]}])
        wan = self.configs["lab"]["hosts"][0]["wan_ip"]
        e = self.endpoint("lab.kafka-1", consumer="home.gitea")
        self.assertEqual((e["address"], e["port"], e["via"]), (wan, 19095, "expose"))
        # Without an expose:, the upstream gets CLIENT, which it reaches with reach: or not at all.
        self.setUp()
        self.add()
        self.assertEqual(self.endpoint("lab.kafka-1", consumer="home.gitea")["via"], "network")

    def test_a_jupyter_kernel(self):
        self.add(settings={"users": ["nb"]})
        self.configs["lab"]["hosts"].append({
            "name": "jupyter", "type": "jupyter", "vm_id": 970, "ip": "10.1.0.70", "data_disk": dict(DISK),
            "settings": {"kernels": [{"name": "data", "packages": ["confluent-kafka"],
                                      "connections": [{"host": "kafka-1"}, {"host": "kafka-1", "user": "nb"}]}]}})
        self.assertEqual(self.errors(), [])
        self.configs["lab"]["hosts"][-1]["settings"]["kernels"][0]["connections"].append({"host": "kafka-1", "user": "nobody"})
        self.assertError("user 'nobody' isn't one of kafka-1's settings.users")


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
