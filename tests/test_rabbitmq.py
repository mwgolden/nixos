"""Tests for rabbitmq hosts in network files (docs/plans/completed/RABBITMQ.md,
story 1.1): the type, its schema, and the rules of a single node.

    .venv/bin/python -m unittest discover -s tests
"""

import base64
import hashlib
import json
import pathlib
import sys
import unittest

import jinja2

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
import rabbitmq as rabbitmq_filter  # noqa: E402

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



class Node(Base):
    def node(self, hid="lab.mq-1"):
        return rabbitmq_filter.rabbitmq_node(nc.network_config_inventory(self.configs), hid)

    def test_plain(self):
        self.add()
        node = self.node()
        self.assertEqual((node["node_name"], node["port"], node["tls_port"], node["tls"]),
                         ("rabbit@10.1.0.50", 5672, 0, False))
        self.assertEqual(node["open_ports"], [5672, 15672, 15692])
        self.assertEqual(node["listen_ports"], [4369, 5672, 15672, 15692, 25672])
        self.assertEqual(node["health"], "http://10.1.0.50:15692/metrics")

    def test_tls(self):
        self.pki()
        self.add(settings={"port": 0, "prometheus": {"enabled": False}})
        node = self.node()
        self.assertEqual((node["port"], node["tls_port"], node["tls"], node["open_ports"]),
                         (0, 5671, True, [5671, 15672]))
        self.assertEqual(node["health"], "tcp://10.1.0.50:5671")


class Definitions(unittest.TestCase):
    def test_a_hash_rabbitmq_checks(self):
        hashed = base64.b64decode(rabbitmq_filter.rabbitmq_password_hash("s3cret-pass", "app"))
        salt, digest = hashed[:4], hashed[4:]
        self.assertEqual(digest, hashlib.sha256(salt + b"s3cret-pass").digest())
        # The same password, the same hash: the file only changes with it.
        self.assertEqual(rabbitmq_filter.rabbitmq_password_hash("s3cret-pass", "app"),
                         rabbitmq_filter.rabbitmq_password_hash("s3cret-pass", "app"))
        self.assertNotEqual(rabbitmq_filter.rabbitmq_password_hash("s3cret-pass", "app"),
                            rabbitmq_filter.rabbitmq_password_hash("s3cret-pass", "admin"))

    def test_the_file(self):
        text = rabbitmq_filter.rabbitmq_definitions([
            {"name": "admin", "password": "a" * 16, "tags": ["administrator"]},
            {"name": "app", "password": "b" * 16, "tags": []}])
        self.assertNotIn("a" * 16, text)
        d = json.loads(text)
        self.assertEqual([u["name"] for u in d["users"]], ["admin", "app"])
        self.assertEqual({u["hashing_algorithm"] for u in d["users"]}, {"rabbit_password_hashing_sha256"})
        self.assertEqual(d["vhosts"], [{"name": "/"}])
        self.assertEqual({(p["user"], p["vhost"], p["read"]) for p in d["permissions"]},
                         {("admin", "/", ".*"), ("app", "/", ".*")})


class Template(Base):
    def render(self, hid="lab.mq-1"):
        node = rabbitmq_filter.rabbitmq_node(nc.network_config_inventory(self.configs), hid)
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "rabbitmq" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        env.filters["to_json"] = json.dumps
        return env.get_template("rabbitmq.nix.j2").render(
            rabbitmq=node, rabbitmq_cookie_file="/etc/nixlab/rabbitmq/erlang-cookie",
            rabbitmq_definitions_file="/etc/nixlab/rabbitmq/definitions.json", nixos_base_tls_dir="/etc/nixlab/tls")

    def test_plain(self):
        self.add()
        text = self.render()
        for line in ('RABBITMQ_NODENAME = "rabbit@10.1.0.50";', 'listenAddress = "10.1.0.50";',
                     '"load_definitions" = "${credentials}/definitions.json";',
                     'enable = true;', 'plugins = [ "rabbitmq_prometheus" ];',
                     "networking.firewall.allowedTCPPorts = [ 5672 15672 15692 ];",
                     '"definitions.json:/etc/nixlab/rabbitmq/definitions.json"'):
            self.assertIn(line, text)
        self.assertNotIn("listeners.ssl", text)
        # The cookie is copied from its root-only file, never written into Nix.
        self.assertIn("install -o rabbitmq -g rabbitmq -m 0400 ${cookieFile}", text)
        self.assertNotIn("unsafeCookie", text)

    def test_tls(self):
        self.pki()
        self.add(settings={"port": 0})
        text = self.render()
        for line in ('"listeners.tcp" = "none";', '"listeners.ssl.default" = "10.1.0.50:5671";',
                     '"management.ssl.port" = "15672";', 'plugins = [ "rabbitmq_prometheus" "rabbitmq_management" ];',
                     '"key.pem:/etc/nixlab/tls/key.pem"'):
            self.assertIn(line, text)
        self.assertIn("enable = false;", text)



class Cluster(Base):
    """2.1: nodes that join a first node."""

    def three(self):
        self.add()
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})
        self.add(name="mq-3", vm_id=953, ip="10.1.0.53", settings={"join": "mq-1"})

    def node(self, hid):
        return rabbitmq_filter.rabbitmq_node(nc.network_config_inventory(self.configs), hid)

    def test_three_nodes(self):
        self.three()
        self.assertEqual(self.errors(), [])
        self.assertNoWarning("two voting nodes")
        node = self.node("lab.mq-2")
        self.assertEqual((node["first"], node["first_name"]), (False, "mq-1"))
        self.assertEqual(node["cluster_nodes"], ["rabbit@10.1.0.50", "rabbit@10.1.0.52", "rabbit@10.1.0.53"])
        self.assertEqual(node["firewall"], [
            {"name": "rabbitmq-epmd", "port": 4369, "sources": ["10.1.0.50", "10.1.0.53"]},
            {"name": "rabbitmq-dist", "port": 25672, "sources": ["10.1.0.50", "10.1.0.53"]}])
        self.assertTrue(self.node("lab.mq-1")["first"])

    def test_a_single_node_opens_nothing(self):
        self.add()
        node = self.node("lab.mq-1")
        self.assertEqual((node["firewall"], node["cluster_nodes"], node["first"]), ([], ["rabbit@10.1.0.50"], True))

    def test_two_nodes_warn(self):
        self.add()
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})
        self.assertEqual(self.errors(), [])
        self.assertWarning("its cluster has two voting nodes (mq-1, mq-2)")

    def test_join_names_a_first_node(self):
        self.three()
        self.configs["lab"]["hosts"][-1]["settings"]["join"] = "mq-2"
        self.assertError("settings.join is 'mq-2', which itself joins mq-1")

    def test_join_names_a_rabbitmq_host(self):
        self.add(settings={"join": "postgres"})
        self.assertError("settings.join is 'postgres', a postgres host; it must name a host of type rabbitmq")

    def test_edges_to_the_first_node(self):
        self.three()
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"]) for e in nc.host_relations(inv) if e["source"] == "cluster"}
        self.assertEqual(edges, {("lab.mq-2", "lab.mq-1"), ("lab.mq-3", "lab.mq-1")})
        self.assertEqual(nc.host_secrets_readers(inv, "lab.mq-1"), ["lab.mq-2", "lab.mq-3"])

    def test_peer_discovery(self):
        self.three()
        text = Template.render(self, "lab.mq-3")
        self.assertIn('"cluster_formation.peer_discovery_backend" = "classic_config";', text)
        self.assertIn('"cluster_formation.classic_config.nodes.2" = "rabbit@10.1.0.52";', text)
        self.setUp()
        self.add()
        self.assertNotIn("cluster_formation", Template.render(self))


class Rolling(Base):
    """2.2: a cluster's nodes deploy one at a time, each waiting until the
    cluster can do without it, and feature flags go on after a move."""

    def tasks(self, name):
        import yaml
        return yaml.safe_load((pathlib.Path(ROOT) / "roles" / "rabbitmq" / "tasks" / name).read_text())

    def test_one_after_another(self):
        Cluster.three(self)
        inv = nc.network_config_inventory(self.configs)
        relations = nc.host_relations(inv)
        rolling = [(e["from"], e["to"], e["order"]) for e in relations if e["source"] == "rolling"]
        self.assertEqual(rolling, [("lab.mq-2", "lab.mq-1", True), ("lab.mq-3", "lab.mq-2", True)])
        order = nc.network_config_deploy_order(inv, "lab", relations)
        self.assertLess(order.index("lab.mq-1"), order.index("lab.mq-2"))
        self.assertLess(order.index("lab.mq-2"), order.index("lab.mq-3"))

    def test_the_wait(self):
        tasks = self.tasks("safe-to-restart.yml")
        wait = next(t for t in tasks if "block" in t)
        # Nothing to wait for alone, or before RabbitMQ runs.
        self.assertEqual(wait["when"], ["rabbitmq.cluster_nodes | length > 1",
                                        "rabbitmq_restart_active.stdout == 'active'"])
        steps = wait["block"]
        self.assertIn("cluster_status", steps[0]["ansible.builtin.command"]["cmd"])
        self.assertIn("disk_nodes", steps[0]["until"])
        self.assertEqual(steps[2]["ansible.builtin.command"]["cmd"],
                         "rabbitmq-queues -q check_if_node_is_quorum_critical")
        for step in steps:
            if "until" in step:
                self.assertEqual((step["retries"], step["delay"], step["failed_when"]), (60, 5, False))
        for check in (steps[1], steps[3]):
            self.assertIn("-e force=true", check["ansible.builtin.assert"]["fail_msg"])

    def test_feature_flags_after_the_cluster_check(self):
        names = [t.get("name") for t in self.tasks("configure.yml")]
        check = names.index("Require this node in the file's cluster")
        note = names.index("Note whether the cluster's nodes all run one version")
        enable = names.index("Enable the stable feature flags that are off")
        self.assertLess(check, note)
        self.assertLess(note, enable)
        self.assertLess(enable, names.index("Import the definitions"))
        step = self.tasks("configure.yml")[enable]
        self.assertIn("rabbitmq_one_version | bool", step["when"])
        self.assertEqual(step["block"][0]["ansible.builtin.command"]["cmd"], "rabbitmqctl -q enable_feature_flag all")


class Removal(Base):
    """2.3: destroy-host takes a joining node out of its cluster first."""

    def tasks(self):
        return Rolling.tasks(self, "before-destroy.yml")

    def steps(self):
        return next(t for t in self.tasks() if "block" in t)

    def test_the_order(self):
        names = [t["name"] for t in self.steps()["block"]]
        order = [next(i for i, n in enumerate(names) if n.startswith(prefix))
                 for prefix in ("Refuse to leave a cluster of two", "Look for", "Remove {{ vm.name }}'s replicas from the quorum",
                                "Remove {{ vm.name }}'s replicas from the streams", "Stop RabbitMQ", "Have the first node forget")]
        self.assertEqual(order, sorted(order))

    def test_where_each_runs(self):
        cmds = {t["ansible.builtin.command"]["cmd"].split(" {{")[0]: t.get("delegate_to")
                for t in self.steps()["block"] if "ansible.builtin.command" in t}
        first = "{{ rabbitmq_destroy_cluster.first }}"
        self.assertEqual(cmds, {"rabbitmqctl -q cluster_status --formatter json": first,
                                "rabbitmq-queues -q shrink": first, "rabbitmq-streams -q shrink": first,
                                "rabbitmqctl -q stop_app": "{{ vm.id }}",
                                "rabbitmqctl -q forget_cluster_node": first})
        stop = next(t for t in self.steps()["block"] if t["name"].startswith("Stop RabbitMQ"))
        # A VM that's off is stopped already.
        self.assertTrue(stop["ignore_unreachable"])
        self.assertFalse(stop["failed_when"])

    def test_not_the_first_node(self):
        self.assertEqual(self.steps()["when"], "rabbitmq_destroy_cluster.first != vm.id")
        note = self.tasks()[0]["ansible.builtin.set_fact"]["rabbitmq_destroy_cluster"]
        self.assertIn("or {'first': vm.id, 'nodes': [vm.id]}", note)

    def test_two_nodes_left_only_forced(self):
        refuse = self.steps()["block"][0]
        self.assertEqual(refuse["ansible.builtin.assert"]["that"], ["rabbitmq_destroy_cluster.nodes | length != 3"])
        self.assertEqual(refuse["when"], "not (force | default(false) | bool)")
        self.assertIn("-e force=true", refuse["ansible.builtin.assert"]["fail_msg"])

    def test_the_cluster(self):
        Cluster.three(self)
        inv = nc.network_config_inventory(self.configs)
        self.assertEqual(nc.host_cluster(inv, "lab.mq-3")["nodes"], ["lab.mq-1", "lab.mq-2", "lab.mq-3"])
        self.setUp()
        self.add()
        # A node alone is its own first node: nothing to take out.
        alone = nc.host_cluster(nc.network_config_inventory(self.configs), "lab.mq-1")
        self.assertEqual((alone["first"], alone["nodes"]), ("lab.mq-1", ["lab.mq-1"]))


class Users(Base):
    """3.1: declared vhosts and users, on the first node."""

    USERS = [{"name": "orders", "vhost": "shop", "configure": "^orders\\.", "write": "^orders\\.", "read": "^orders\\."},
             {"name": "reports", "vhost": "shop", "configure": "", "write": "", "read": ".*", "tags": ["monitoring"]},
             {"name": "jobs"}]

    def first(self, **settings):
        return self.add(settings={"vhosts": ["shop"], "users": [dict(u) for u in self.USERS], **settings})

    def test_valid(self):
        self.first()
        self.assertEqual(self.errors(), [])

    def test_the_cluster_gets_them_from_its_first_node(self):
        self.first()
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})
        self.add(name="mq-3", vm_id=953, ip="10.1.0.53", settings={"join": "mq-1"})
        node = Cluster.node(self, "lab.mq-3")
        self.assertEqual(node["vhosts"], ["shop"])
        self.assertEqual(node["users"][1], {"name": "reports", "vhost": "shop", "configure": "", "write": "",
                                            "read": ".*", "tags": ["monitoring"]})
        # Defaults: /, everything, no tags.
        self.assertEqual(node["users"][2], {"name": "jobs", "vhost": "/", "configure": ".*", "write": ".*",
                                            "read": ".*", "tags": []})

    def test_only_on_the_first_node(self):
        self.add()
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1", "users": [{"name": "x"}]})
        self.assertError("users")
        self.assertError("mq-2")

    def test_a_vhost_not_listed(self):
        self.add(settings={"users": [{"name": "orders", "vhost": "shop"}]})
        self.assertError("settings.users orders: vhost 'shop' isn't / or one of settings.vhosts")

    def test_vhost_names(self):
        self.add(settings={"vhosts": ["/"]})
        self.assertError("settings.vhosts lists /")
        self.setUp()
        self.add(settings={"vhosts": ["a b"]})
        self.assertError("settings.vhosts: 'a b' must be")
        self.setUp()
        self.add(settings={"vhosts": ["shop", "shop"]})
        self.assertError("settings.vhosts lists shop twice")

    def test_user_names(self):
        for users, text in (([{"name": "guest"}], "guest is RabbitMQ's own default user"),
                            ([{"name": "a b"}], "settings.users[0].name must be"),
                            ([{"name": "x"}, {"name": "x"}], "settings.users lists x twice"),
                            ([{"name": "a-b"}, {"name": "a_b"}], "a-b and a_b would share the password "
                                                                  "RABBITMQ_USER_A_B_PASSWORD"),
                            ([{"name": "x", "password": "no"}], "settings.users[0] has 'password'")):
            self.setUp()
            self.add(settings={"users": users})
            self.assertError(text)

    def test_permissions_and_tags(self):
        self.add(settings={"users": [{"name": "x", "read": "("}]})
        self.assertError("settings.users x.read '(' isn't a regular expression")
        self.setUp()
        self.add(settings={"users": [{"name": "x", "tags": ["root"]}]})
        self.assertError("settings.users x.tags must be a list of management, policymaker, monitoring, administrator")
        self.setUp()
        self.add(settings={"users": [{"name": "x", "tags": ["administrator"]}]})
        self.assertEqual(self.errors(), [])
        self.assertWarning("settings.users x is an administrator")

    def test_the_definitions(self):
        users = rabbitmq_filter.rabbitmq_declared(
            [{"name": "orders", "vhost": "shop", "configure": "^o", "write": "^o", "read": "^o", "tags": []}],
            {"orders": "c" * 16})
        text = rabbitmq_filter.rabbitmq_definitions(
            [{"name": "admin", "password": "a" * 16, "tags": ["administrator"]},
             {"name": "app", "password": "b" * 16, "tags": []}] + users, ["shop", "empty"])
        self.assertNotIn("c" * 16, text)
        d = json.loads(text)
        self.assertEqual(d["vhosts"], [{"name": "/"}, {"name": "shop"}, {"name": "empty"}])
        self.assertEqual({(p["user"], p["vhost"], p["configure"], p["read"]) for p in d["permissions"]},
                         {("admin", "/", ".*", ".*"), ("app", "/", ".*", ".*"), ("orders", "shop", "^o", "^o")})

    def test_the_spec(self):
        sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
        import host_secrets as hs
        self.assertEqual(hs.host_secrets_key("RABBITMQ_USER", "a-b"), nc._rabbitmq_secret_key("a-b"))

    def test_the_deploy(self):
        import yaml
        tasks = yaml.safe_load((pathlib.Path(ROOT) / "roles" / "rabbitmq" / "tasks" / "prepare.yml").read_text())
        read = next(t for t in tasks if t.get("name") == "Read the declared users' passwords")
        rv = read["vars"]
        self.assertEqual(rv["host_secrets_name"], "{{ rabbitmq.first_name }}-users")
        # Only the first node makes them; the others read them.
        self.assertIn("if rabbitmq.first else {}", rv["host_secrets_spec"])
        configure = yaml.safe_load((pathlib.Path(ROOT) / "roles" / "rabbitmq" / "tasks" / "configure.yml").read_text())
        names = [t.get("name") for t in configure]
        refuse = configure[names.index("Refuse to remove a vhost with queues")]
        self.assertIn("rabbitmq_drop_vhosts", refuse["ansible.builtin.assert"]["that"][0])
        self.assertLess(names.index("Refuse to remove a vhost with queues"),
                        names.index("Remove the vhosts the network file doesn't give it"))
        keep = configure[names.index("Note the users the network file doesn't give it")]
        self.assertIn("rabbitmq.users | map(attribute='name')", keep["ansible.builtin.set_fact"]["rabbitmq_users_extra"])


class Plugins(Base):
    """3.2: plugins, on the first node, each with its listeners."""

    def node(self, hid="lab.mq-1"):
        return Cluster.node(self, hid)

    def test_ports_without_a_pki(self):
        self.add(settings={"plugins": ["mqtt", "stream", "shovel"]})
        self.assertEqual(self.errors(), [])
        node = self.node()
        self.assertEqual(node["plugins"], [{"name": "mqtt", "plugin": "rabbitmq_mqtt", "port": 1883, "tls_port": 0},
                                           {"name": "stream", "plugin": "rabbitmq_stream", "port": 5552, "tls_port": 0},
                                           {"name": "shovel", "plugin": "rabbitmq_shovel", "port": 0, "tls_port": 0}])
        self.assertEqual(node["rabbit_plugins"], ["rabbitmq_mqtt", "rabbitmq_stream", "rabbitmq_shovel",
                                                  "rabbitmq_stream_management", "rabbitmq_shovel_management"])
        self.assertEqual(node["open_ports"], [5672, 15672, 15692, 1883, 5552])
        self.assertIn(1883, node["listen_ports"])

    def test_tls_with_a_pki(self):
        self.pki()
        self.add(settings={"plugins": ["mqtt", "web_mqtt"], "mqtt": {"port": 0}})
        self.assertEqual(self.errors(), [])
        self.assertEqual([(p["port"], p["tls_port"]) for p in self.node()["plugins"]], [(0, 8883), (15675, 15676)])

    def test_the_cluster_runs_its_first_nodes(self):
        self.add(settings={"plugins": ["stomp"]})
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1", "stomp": {"port": 61700}})
        self.add(name="mq-3", vm_id=953, ip="10.1.0.53", settings={"join": "mq-1"})
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.node("lab.mq-2")["plugins"][0]["port"], 61700)
        self.assertEqual(self.node("lab.mq-3")["plugins"][0]["port"], 61613)

    def test_only_on_the_first_node(self):
        self.add()
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1", "plugins": ["mqtt"]})
        self.assertError("plugins")

    def test_names(self):
        for plugins, text in ((["amqp1_0"], "settings.plugins: 'amqp1_0' isn't one the role runs"),
                              (["mqtt", "mqtt"], "settings.plugins lists mqtt twice"),
                              (["web_mqtt"], "lists web_mqtt but not mqtt"),
                              (["stomp", "web_stomp"], None)):
            self.setUp()
            self.add(settings={"plugins": plugins})
            if text:
                self.assertError(text)
            else:
                self.assertEqual(self.errors(), [])

    def test_blocks(self):
        self.add(settings={"mqtt": {"port": 1884}})
        self.assertWarning("settings.mqtt is set, but its cluster's plugins don't list mqtt")
        self.setUp()
        self.add(settings={"plugins": ["shovel"], "shovel": {"port": 1}})
        self.assertError("settings.shovel: the shovel plugin has no listeners to set")
        self.setUp()
        self.add(settings={"plugins": ["mqtt"], "mqtt": {"port": 0, "tls_port": 0}})
        self.assertError("settings.mqtt turns off both its listeners")
        self.setUp()
        self.add(settings={"plugins": ["mqtt"], "mqtt": {"port": 15672}})
        self.assertError("15672")

    def test_plain_mqtt_forwarded(self):
        self.add(settings={"plugins": ["mqtt"]}, expose=[{"port": 1883, "from": ["192.168.1.114"]}])
        self.assertWarning("port 1883, mqtt without TLS, is forwarded out of the network")
        self.assertWarning("Forward mqtt.tls_port instead")

    def test_template(self):
        self.pki()
        self.add(settings={"plugins": ["mqtt", "stream", "web_mqtt"], "web_mqtt": {"port": 0}})
        text = Template.render(self)
        self.assertIn('"rabbitmq_mqtt" "rabbitmq_stream" "rabbitmq_web_mqtt" "rabbitmq_stream_management" ];', text)
        self.assertIn('"mqtt.listeners.tcp.default" = "10.1.0.50:1883";', text)
        self.assertIn('"mqtt.listeners.ssl.default" = "10.1.0.50:8883";', text)
        self.assertIn('"mqtt.allow_anonymous" = "false";', text)
        self.assertIn('"stream.advertised_tls_host" = "mq-1.lab.home.arpa";', text)
        self.assertIn('"web_mqtt.tcp.listener" = "none";', text)
        self.assertIn('"web_mqtt.ssl.port" = "15676";', text)
        self.assertIn('"web_mqtt.ssl.certfile" = "${credentials}/fullchain.pem";', text)
        self.assertIn("allowedTCPPorts = [ 5672 5671 15672 15692 1883 8883 5552 5551 15676 ]", text)

    def test_a_proxy_route_to_web_mqtt_over_tls(self):
        self.pki()
        self.add(settings={"plugins": ["mqtt", "web_mqtt"]}, proxy=[{"name": "ws", "port": 15676}])
        inv = nc.network_config_inventory(self.configs)
        route = next(r for r in inv["networks"]["lab"]["proxy_routes"] if r["name"] == "ws")
        self.assertTrue(route["backend_tls"])


class Ldap(Base):
    """3.3: LDAP logins against a host that offers ldap."""

    def ldap_host(self):
        self.configs["lab"]["hosts"].append({"name": "users", "type": "ldap", "vm_id": 960, "ip": "10.1.0.60"})

    def test_the_node(self):
        self.ldap_host()
        self.add(settings={"vhosts": ["shop"], "auth": "ldap",
                           "ldap": {"host": "users", "vhost": "shop", "management_group": "mq-admins"}})
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})
        self.add(name="mq-3", vm_id=953, ip="10.1.0.53", settings={"join": "mq-1"})
        self.assertEqual(self.errors(), [])
        ldap = Cluster.node(self, "lab.mq-3")["ldap"]
        base = ldap["user_dn_pattern"].split("ou=people,")[1]
        self.assertEqual(ldap["address"], "10.1.0.60")
        self.assertEqual(ldap["user_dn_pattern"], "uid=${username},ou=people," + base)
        self.assertEqual((ldap["group_dn"], ldap["vhost"], ldap["management_dn"]),
                         (f"cn=rabbitmq,ou=groups,{base}", "shop", f"cn=mq-admins,ou=groups,{base}"))
        self.assertIn("rabbitmq_auth_backend_ldap", Cluster.node(self, "lab.mq-3")["rabbit_plugins"])
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"]) for e in nc.host_relations(inv) if e["source"] == "service"}
        self.assertIn(("lab.mq-1", "lab.users"), edges)

    def test_the_template(self):
        self.ldap_host()
        self.add(settings={"auth": "ldap", "ldap": {"host": "users"}})
        text = Template.render(self)
        self.assertIn('"auth_backends.1" = "internal";', text)
        self.assertIn('"auth_backends.2" = "ldap";', text)
        self.assertIn('"auth_ldap.user_dn_pattern" = "uid=\\${username},ou=people,', text)
        self.assertIn('"auth_ldap.other_bind" = "as_user";', text)
        self.assertIn('"auth_ldap.queries.vhost_access" = "{\'and\', [{equals, \\"\\${vhost}\\", \\"/\\"}, '
                      '{in_group, \\"cn=rabbitmq,ou=groups,', text)
        self.assertNotIn("auth_ldap.queries.tags", text)
        self.setUp()
        self.add()
        self.assertNotIn("auth_ldap", Template.render(self))

    def test_rules(self):
        for settings, text in (({"auth": "ldap"}, "auth is ldap, so settings.ldap.host must name"),
                               ({"auth": "kerberos"}, "settings.auth must be internal or ldap"),
                               ({"auth": "ldap", "ldap": {"host": "users", "group": "a b"}},
                                "settings.ldap.group must be a group's name"),
                               ({"auth": "ldap", "ldap": {"host": "users", "vhost": "shop"}},
                                "settings.ldap.vhost 'shop' isn't / or one of settings.vhosts"),
                               ({"auth": "ldap", "ldap": {"host": "users", "bind": "x"}}, "settings.ldap has 'bind'"),
                               ({"auth": "ldap", "ldap": {"host": "mq-1"}}, "doesn't offer ldap")):
            self.setUp()
            self.ldap_host()
            self.add(settings=settings)
            self.assertError(text)
        self.setUp()
        self.ldap_host()
        self.add(settings={"ldap": {"host": "users"}})
        self.assertWarning("settings.ldap is set, but auth isn't ldap")

    def test_only_on_the_first_node(self):
        self.ldap_host()
        self.add()
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1", "auth": "ldap",
                                                                    "ldap": {"host": "users"}})
        self.assertError("auth")


class Contract(Base):
    """3.4: what a rabbitmq host offers (roles/rabbitmq/offers.yml)."""

    def cluster(self, **first):
        self.add(settings=first)
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})

    def endpoint(self, hid="lab.mq-2", service="amqp", user=None):
        return nc.service_endpoint(nc.network_config_inventory(self.configs), hid, service, user=user)

    def test_offers(self):
        self.assertEqual(sorted(nc.type_offers("rabbitmq")), ["amqp", "mqtt", "stomp"])

    def test_plain_without_a_pki(self):
        self.cluster()
        e = self.endpoint()
        self.assertEqual((e["address"], e["port"], e["tls"]), ("10.1.0.52", 5672, "none"))
        # The app login, in the first node's secrets.
        self.assertEqual(e["login"], {"kind": "secrets", "path": "mq-1", "user_key": "RABBITMQ_USER", "user": "",
                                      "password_key": "RABBITMQ_PASSWORD"})

    def test_tls_port_with_a_pki(self):
        self.pki()
        self.cluster(tls_port=5681)
        self.assertEqual((self.endpoint("lab.mq-1")["port"], self.endpoint("lab.mq-1")["tls"]), (5681, "pki"))
        self.assertEqual((self.endpoint()["port"], self.endpoint()["tls"]), (5671, "pki"))

    def test_tls_port_off(self):
        self.pki()
        self.add(settings={"tls_port": 0})
        e = self.endpoint("lab.mq-1")
        self.assertEqual((e["port"], e["tls"]), (5672, "none"))

    def test_a_declared_user(self):
        self.cluster(users=[{"name": "shop-app", "vhost": "shop"}], vhosts=["shop"])
        e = self.endpoint(user="shop-app")
        self.assertEqual(e["login"], {"kind": "secrets", "path": "mq-1-users", "user_key": "", "user": "shop-app",
                                      "password_key": "RABBITMQ_USER_SHOP_APP_PASSWORD"})
        self.assertEqual(e["login"]["password_key"], nc._rabbitmq_secret_key("shop-app"))

    def test_plugins(self):
        self.pki()
        self.cluster(plugins=["mqtt"], mqtt={"tls_port": 8884})
        e = self.endpoint("lab.mq-1", "mqtt")
        self.assertEqual((e["port"], e["tls"]), (8884, "pki"))
        # Each node's own listeners; mq-2 has the default.
        self.assertEqual(self.endpoint("lab.mq-2", "mqtt")["port"], 8883)
        inv = nc.network_config_inventory(self.configs)
        self.assertTrue(nc.host_offers(inv["hosts"]["lab.mq-1"], "mqtt"))
        self.assertFalse(nc.host_offers(inv["hosts"]["lab.mq-1"], "stomp"))
        find = lambda n: inv["hosts"].get(f"lab.{n}")
        self.assertTrue(nc.host_offers(inv["hosts"]["lab.mq-2"], "mqtt", find))


class VhostsWithQueues(unittest.TestCase):
    """3.1, fixed in 3.5: an empty vhost's listing is "[" and "]" on two lines."""

    def test_parsed(self):
        results = [{"item": "empty", "stdout": "[\n]"}, {"item": "blank", "stdout": ""},
                   {"item": "full", "stdout": '[\n{"name":"jobs"}\n]'}]
        self.assertEqual(rabbitmq_filter.rabbitmq_with_queues(results), ["full"])


class ContractConsumers(Base):
    """3.4: a consumer naming a RabbitMQ host, as a Jupyter kernel does."""

    def hub(self, **conn):
        self.configs["lab"]["hosts"].append({
            "name": "jupyter", "type": "jupyter", "vm_id": 970, "ip": "10.1.0.70",
            "data_disk": {"size_gb": 10, "storage": "local-lvm"},
            "settings": {"kernels": [{"name": "data", "packages": ["pika"], "connections": [conn]}]}})

    def test_a_node_of_a_cluster(self):
        self.add(settings={"users": [{"name": "nb"}]})
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})
        self.hub(host="mq-2", user="nb")
        self.assertEqual(self.errors(), [])
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"]) for e in nc.host_relations(inv) if e["source"] == "service"}
        self.assertIn(("lab.jupyter", "lab.mq-2"), edges)

    def test_a_user_that_isnt_declared(self):
        self.add()
        self.hub(host="mq-1", user="nobody")
        self.assertError("user 'nobody' isn't one of mq-1's settings.users")

    def test_a_plugin_that_is_off(self):
        self.add(settings={"plugins": ["stomp"]})
        self.add(name="mq-2", vm_id=952, ip="10.1.0.52", settings={"join": "mq-1"})
        self.hub(host="mq-2", service="mqtt")
        self.assertError("doesn't offer mqtt unless settings.plugins (its cluster's first node's) lists mqtt")

    def test_no_helper_for_stomp(self):
        self.add(settings={"plugins": ["stomp"]})
        self.hub(host="mq-1", service="stomp")
        self.assertError("kernels have no helper for stomp yet")


class ProxyRoute(Base):
    """The management UI on HTTPS behind the network's proxy (found live in
    1.5): the route's backend is TLS, checked against the node's name."""

    def routes(self):
        inv = nc.network_config_inventory(self.configs)
        return inv["networks"]["lab"]["proxy_routes"]

    def proxy(self):
        if not any(h["type"] == "proxy" for h in self.configs["lab"]["hosts"]):
            self.configs["lab"]["hosts"].append({"name": "proxy2", "type": "proxy", "vm_id": 951, "ip": "10.1.0.51"})

    def test_plain_without_a_pki(self):
        self.proxy()
        self.add(proxy=[{"name": "rabbit", "port": 15672}])
        route = next(r for r in self.routes() if r["name"] == "rabbit")
        self.assertFalse(route["backend_tls"])

    def test_tls_with_one(self):
        self.pki()
        self.proxy()
        self.add(proxy=[{"name": "rabbit", "port": 15672}])
        route = next(r for r in self.routes() if r["name"] == "rabbit")
        self.assertEqual((route["backend_tls"], route["backend_name"]), (True, "mq-1.lab.home.arpa"))
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "proxy" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        text = env.get_template("proxy.nix.j2").render(proxy_pki=True, proxy_routes=self.routes(),
                                                       proxy_internal_sources=["10.1.0.0/24"],
                                                       nixos_base_tls_dir="/etc/nixlab/tls",
                                                       nixos_base_pki={"instance": "home.openbao"})
        self.assertIn("reverse_proxy https://10.1.0.50:15672 {", text)
        self.assertIn("tls_server_name mq-1.lab.home.arpa", text)
        # Other routes stay plain.
        self.assertTrue(any(f"reverse_proxy {r['backend_ip']}:{r['port']}" in text
                            for r in self.routes() if not r["backend_tls"]) or len(self.routes()) == 1)


if __name__ == "__main__":
    unittest.main()
