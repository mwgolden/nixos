"""Tests for Spark hosts in network files (docs/plans/SPARK.md, story 1.1):
the spark_master, spark_worker and spark_driver types, their cluster, and
the rules only Spark has. The rules every cluster shares are in
test_clusters.py.

    .venv/bin/python -m unittest discover -s tests
"""

import pathlib
import sys
import unittest

import jinja2
import yaml

from test_dmz import DMZ
from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
import source_firewall  # noqa: E402
import spark as spark_filter  # noqa: E402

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
        # The master owns the cluster's secret; the others only read it,
        # and a driver host its Connect token.
        self.assertEqual([k for k in nc.SECRET_TYPES if k.startswith("spark")], ["spark_master", "spark_driver"])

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
        self.cluster(worker={"executor_port": 7300})
        self.assertError("settings.executor_port is set for the whole cluster on its first node, spark")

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
        # A worker's executors use its master's ports.
        self.assertEqual(nc.spark_port_ranges({"type": "spark_worker", "settings": {}},
                                              {"settings": {"shuffle_service": {"enabled": True}}}),
                         [("port", 7078, 7078), ("ui_port", 8081, 8081), ("max_executors", 7079, 7082),
                          ("shuffle_service.port", 7337, 7337)])
        self.assertEqual(nc.spark_port_ranges({"type": "spark_worker", "settings": {"max_executors": 2}},
                                              {"settings": {"executor_port": 7300}})[2], ("max_executors", 7300, 7301))
        self.assertEqual(nc.spark_port_ranges({"type": "spark_master", "settings": {"driver": {"max_apps": 2}}}),
                         [("port", 7077, 7077), ("ui_port", 8080, 8080), ("driver.driver_port", 7100, 7101),
                          ("driver.block_manager_port", 7200, 7201), ("driver.ui_port", 4040, 4041)])

    def test_a_workers_ranges_dont_meet(self):
        # 7079 to 7082 for executors runs into the worker's own port.
        self.cluster(worker={"port": 7080})
        self.assertError("its executors' ports (the master's executor_port, max_executors here) (7079-7082) "
                         "overlaps settings.port (7080)")

    def test_the_masters_shuffle_port_on_a_worker(self):
        self.cluster(master={"shuffle_service": {"enabled": True, "port": 8081}})
        self.assertError("the shuffle service's port (its master's shuffle_service.port) (8081) overlaps "
                         "settings.ui_port (8081)")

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
        self.assertWarning("its Spark cluster has 2 drivers (a Spark Connect server counts as one, and never ends), and the first application to start takes every core")
        self.assertWarning("spark.cores.max in each driver's (batch, spark)")

    def test_a_connect_server_counts(self):
        self.cluster(driver={"connect": {}})
        self.values("batch", {"spark.cores.max": 1})
        self.assertNoWarning("drivers (a Spark Connect server")
        self.add("etl", "spark_driver", 943, "10.1.0.43", settings={"cluster": "spark"})
        self.assertWarning("its Spark cluster has 3 drivers (a Spark Connect server counts as one")
        self.assertWarning("spark.cores.max in each driver's (etl)")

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


class ConnectCores(Base):
    """A Connect server never ends: uncapped, it starves the host's own
    applications, and the deploy's check job fails (rc 124)."""

    def connect_errors(self):
        return [e for e in self.errors() if "Spark Connect server" in e and "cores" in e]

    def test_a_connect_server_needs_a_cap(self):
        self.cluster(driver={"connect": {}})
        self.assertError("host batch (network lab): its Spark Connect server is an application that never ends, "
                         "and without a core cap it takes every core")
        self.assertError("Set spark.cores.max in batch's application settings")
        # The error says it all: no warning as well.
        self.assertNoWarning("drivers (a Spark Connect server")

    def test_a_cap_on_the_driver(self):
        self.cluster(driver={"connect": {}})
        self.values("batch", {"spark.cores.max": 2})
        self.assertEqual(self.connect_errors(), [])

    def test_default_cores_on_the_master(self):
        self.cluster(driver={"connect": {}})
        self.values("spark", {"spark.deploy.defaultCores": 2})
        self.assertEqual(self.connect_errors(), [])

    def test_a_cap_that_leaves_no_core(self):
        self.cluster(worker={"cores": 8}, driver={"connect": {}})
        self.values("batch", {"spark.cores.max": 8})
        self.assertError("its Spark Connect server may take 8 cores (spark.cores.max), but the cluster's workers "
                         "offer 8")
        self.values("batch", {"spark.cores.max": 6})
        self.assertEqual(self.connect_errors(), [])

    def test_the_vms_cores_when_the_worker_sets_none(self):
        self.cluster(driver={"connect": {}})
        self.host("spark-w1")["cores"] = 4
        self.values("spark", {"spark.deploy.defaultCores": 4})
        self.assertError("(spark.deploy.defaultCores), but the cluster's workers offer 4")

    def test_unknown_cores_take_the_cap(self):
        # A worker with neither settings.cores nor the VM's: the total isn't known.
        self.cluster(driver={"connect": {}})
        self.values("batch", {"spark.cores.max": 64})
        self.assertEqual(self.connect_errors(), [])

    def test_a_classic_driver_is_only_warned(self):
        self.cluster(master={"driver": {}})
        self.assertEqual(self.connect_errors(), [])




class Node(Base):
    """spark_node (plugins/filter/spark.py), from the network files alone."""

    def node(self, hid):
        return spark_filter.spark_node(nc.network_config_inventory(self.configs), hid)

    def test_master(self):
        self.cluster()
        node = self.node("lab.spark")
        self.assertEqual((node["kind"], node["master_url"], node["version"], node["package"], node["ui_port"]),
                         ("master", "spark://10.1.0.40:7077", "4.0", "spark_4_0", 8080))
        self.assertEqual(node["environment"], {"SPARK_MASTER_PORT": "7077", "SPARK_MASTER_WEBUI_PORT": "8080"})
        self.assertEqual(node["settings"]["spark.authenticate"], True)
        self.assertEqual(node["settings"]["spark.network.crypto.enabled"], True)
        self.assertEqual(node["settings"]["spark.master.rest.enabled"], False)
        self.assertNotIn("spark.ui.reverseProxy", node["settings"])
        self.assertEqual(node["open_ports"], [8080])
        # 7077 from the cluster's workers and drivers, and nothing else.
        self.assertEqual(node["firewall"], [{"name": "spark-master", "port": 7077, "sources": ["10.1.0.41", "10.1.0.42"]}])
        source_firewall.source_firewall_lines(node["firewall"])

    def test_the_cluster_follows_the_masters_version(self):
        self.cluster(master={"version": "3.5", "port": 7177})
        for hid in ("lab.spark", "lab.spark-w1", "lab.batch"):
            node = self.node(hid)
            self.assertEqual((node["package"], node["master_url"]), ("spark_3_5", "spark://10.1.0.40:7177"))

    def test_reverse_proxy_with_a_route(self):
        self.cluster()
        self.host("spark")["proxy"] = [{"name": "spark", "port": 8080}]
        self.configs["lab"]["hosts"].append({"name": "proxy", "type": "proxy", "vm_id": 949, "ip": "10.1.0.49"})
        for hid in ("lab.spark", "lab.spark-w1", "lab.batch"):
            settings = self.node(hid)["settings"]
            self.assertEqual(settings["spark.ui.reverseProxy"], True)
            self.assertEqual(settings["spark.ui.reverseProxyUrl"], "https://spark.lab.home.arpa")

    def test_a_masters_driver_block(self):
        self.cluster(master={"driver": {"max_apps": 2}})
        node = self.node("lab.spark")
        self.assertEqual(node["driver"], {"driver_port": 7100, "block_manager_port": 7200, "ui_port": 4040, "max_apps": 2})
        self.assertEqual(node["settings"]["spark.driver.host"], "10.1.0.40")
        self.assertEqual(node["settings"]["spark.driver.port"], 7100)
        # Executors' ports come from the driver: the cluster's, retried up to
        # the most executors a worker runs.
        self.assertEqual(node["settings"]["spark.blockManager.port"], 7079)
        self.assertEqual(node["settings"]["spark.port.maxRetries"], 4)
        self.assertEqual(node["open_port_ranges"], [{"from": 4040, "to": 4041}])
        self.assertIn({"name": "spark-driver", "ports": ["7100-7101", "7200-7201"], "sources": ["10.1.0.41"]},
                      node["firewall"])

    def test_worker(self):
        self.cluster(master={"executor_port": 7300, "shuffle_service": {"enabled": True}},
                     worker={"cores": 4, "memory": "6g", "max_executors": 2})
        node = self.node("lab.spark-w1")
        self.assertEqual(node["environment"], {"SPARK_WORKER_PORT": "7078", "SPARK_WORKER_WEBUI_PORT": "8081",
                                               "SPARK_WORKER_CORES": "4", "SPARK_WORKER_MEMORY": "6g"})
        self.assertEqual(node["settings"]["spark.local.dir"], "/var/lib/spark")
        self.assertEqual(node["settings"]["spark.shuffle.service.enabled"], True)
        self.assertEqual(node["firewall"], [
            {"name": "spark-worker", "port": 7078, "sources": ["10.1.0.40", "10.1.0.42"]},
            {"name": "spark-executors", "ports": ["7300-7301"], "sources": ["10.1.0.40", "10.1.0.42"]},
            {"name": "spark-shuffle", "port": 7337, "sources": ["10.1.0.40", "10.1.0.42"]},
        ])
        source_firewall.source_firewall_lines(node["firewall"])

    def test_driver(self):
        self.cluster(driver={"max_apps": 8})
        node = self.node("lab.batch")
        self.assertEqual(node["kind"], "driver")
        self.assertEqual(node["settings"]["spark.port.maxRetries"], 8)
        self.assertEqual(node["open_ports"], [])
        self.assertEqual(node["open_port_ranges"], [{"from": 4040, "to": 4047}])
        self.assertEqual(node["firewall"], [{"name": "spark-driver", "ports": ["7100-7107", "7200-7207"],
                                             "sources": ["10.1.0.41"]}])

    def test_listen_ports(self):
        self.cluster(master={"shuffle_service": {"enabled": True}}, worker={"max_executors": 2})
        self.assertEqual(self.node("lab.spark-w1")["listen_ports"], [7078, 7079, 7080, 7337, 8081])
        self.assertEqual(self.node("lab.spark")["listen_ports"], [7077, 8080])

    def test_not_in_a_cluster(self):
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={"cluster": "nope"})
        with self.assertRaises(ValueError):
            self.node("lab.spark-w1")


class Template(Base):
    """roles/spark_common/templates/spark.nix.j2, as each Spark role renders it."""

    def render(self, hid):
        node = spark_filter.spark_node(nc.network_config_inventory(self.configs), hid)
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "spark_common" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        env.filters["to_json"] = __import__("json").dumps
        return env.get_template("spark.nix.j2").render(spark=node, nixos_base_tls_dir="/etc/nixlab/tls")

    def test_master(self):
        self.cluster(master={"driver": {}})
        text = self.render("lab.spark")
        for line in ("package = pkgs.spark_4_0;", 'bind = "10.1.0.40";', 'SPARK_MASTER_PORT = "7077";',
                     'SPARK_MASTER_WEBUI_PORT = "8080";',
                     'systemd.services.spark-master.serviceConfig.EnvironmentFile = authEnvironment;',
                     'authEnvironment = "/etc/nixlab/spark/auth.env";',
                     "networking.firewall.allowedTCPPorts = [ 8080 ];",
                     "networking.firewall.allowedTCPPortRanges = [ { from = 4040; to = 4043; } ];"):
            self.assertIn(line, text)
        self.assertNotIn("worker = {", text)
        # The secret is never in the configuration: only the client
        # configuration made at boot adds it, from the root-only file.
        self.assertNotIn('"spark.authenticate.secret"', text)
        self.assertIn('echo "spark.authenticate.secret $_SPARK_AUTH_SECRET"', text)

    def test_worker(self):
        self.cluster()
        text = self.render("lab.spark-w1")
        for line in ('master = "10.1.0.40:7077";', 'workDir = "/var/lib/spark";',
                     'systemd.services.spark-worker.serviceConfig.EnvironmentFile = authEnvironment;',
                     'systemd.services.spark-worker.unitConfig.RequiresMountsFor = [ "/var/lib/spark" ];',
                     '"+${pkgs.systemd}/bin/systemd-tmpfiles --create --prefix=/var/lib/spark"'):
            self.assertIn(line, text)
        self.assertNotIn("master = {", text)

    def test_driver(self):
        self.cluster()
        text = self.render("lab.batch")
        for line in ('clientConfDir = "/run/spark-client";', 'export SPARK_CONF_DIR=${clientConfDir}',
                     'environment.systemPackages = map client [ "pyspark" "spark-submit" "spark-shell" "spark-sql" ];',
                     'echo "spark.authenticate.secret $_SPARK_AUTH_SECRET"',
                     "serviceConfig = { Type = \"oneshot\"; RemainAfterExit = true; EnvironmentFile = authEnvironment; };",
                     'users.users.spark = { isSystemUser = true; group = "spark"; description = "spark user."; };',
                     "networking.firewall.allowedTCPPortRanges = [ { from = 4040; to = 4043; } ];"):
            self.assertIn(line, text)
        self.assertNotIn("master = {", text)
        self.assertNotIn("worker = {", text)

    def test_a_master_runs_applications_only_with_a_driver_block(self):
        self.cluster()
        self.assertNotIn("spark-client-conf", self.render("lab.spark"))
        self.setUp()
        self.cluster(master={"driver": {}})
        text = self.render("lab.spark")
        self.assertIn("systemd.services.spark-client-conf", text)
        # The services module makes the spark user there.
        self.assertNotIn("users.users.spark", text)

    def test_settings_are_json_in_a_nix_string(self):
        # A value with Nix's string syntax in it can't escape the string.
        self.cluster()
        self.host("spark")["proxy"] = [{"name": "spark", "port": 8080}]
        text = self.render("lab.spark")
        start = text.index("builtins.fromJSON ''") + len("builtins.fromJSON ''")
        body = text[start:text.index("'';", start)]
        self.assertEqual(__import__("json").loads(body)["spark.master"], "spark://10.1.0.40:7077")


class AppSettings(unittest.TestCase):
    def test_reserved(self):
        spec = nc.app_settings_spec("spark_master")
        self.assertEqual(spec["option"], "nixlab.spark.settings")
        ok, _ = nc.app_settings_problems(spec, {"spark.deploy.defaultCores": 2, "spark.executor.memory": "2g",
                                                "spark.sql.shuffle.partitions": 64}, "w", "spark_master")
        self.assertEqual(ok, [])
        for key in ("spark.master", "spark.ui.port", "spark.blockManager.port", "spark.driver.port",
                    "spark.ui.reverseProxyUrl", "spark.master.rest.enabled", "spark.authenticate",
                    "spark.network.crypto.enabled", "spark.local.dir", "spark.port.maxRetries"):
            errors, _ = nc.app_settings_problems(spec, {key: "x"}, "w", "spark_master")
            self.assertTrue(any("is set by the spark_master role" in e for e in errors), (key, errors))
        errors, _ = nc.app_settings_problems(spec, {"spark.shuffle.service.enabled": True}, "w", "spark_master")
        self.assertIn("use settings.shuffle_service", errors[0])

    def test_the_spark_roles_reserve_the_same_keys(self):
        lists = {}
        for kind in ("spark_master", "spark_worker", "spark_driver"):
            path = pathlib.Path(ROOT) / "roles" / kind / "app-settings.yml"
            if path.is_file():
                lists[kind] = [(r["path"], r.get("match")) for r in yaml.safe_load(path.read_text())["reserved"]]
        self.assertTrue(lists)
        first = next(iter(lists.values()))
        for kind, reserved in lists.items():
            self.assertEqual(reserved, first, kind)



class Connect(Base):
    """Spark Connect on a driver host (docs/plans/SPARK.md, 2.1)."""

    def pki(self):
        # lab's certificates from home's OpenBao.
        self.configs["home"]["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                                              "data_disk": dict(DISK), "settings": {"tls": "pki", "pki": True}})
        for network in ("home", "lab"):
            self.configs[network]["network"]["security"] = {"pki": {"provider": "openbao", "instance": "home.openbao"}}

    def inventory(self):
        return nc.network_config_inventory(self.configs)

    def test_valid(self):
        self.cluster(driver={"connect": {}})
        self.values("batch", {"spark.cores.max": 1})   # a Connect server needs a cap
        self.assertEqual(self.errors(), [])

    def test_only_spark_4(self):
        self.cluster(master={"version": "3.5"}, driver={"connect": {}})
        self.assertError("settings.connect needs Spark 4.0, but its cluster runs 3.5")

    def test_a_token_needs_tls(self):
        self.cluster(driver={"connect": {"auth": "token"}})
        self.assertError("settings.connect.auth is token, but PySpark only sends a token over TLS")
        self.setUp()
        self.pki()
        self.cluster(driver={"connect": {"auth": "token"}})
        self.values("batch", {"spark.cores.max": 1})   # a Connect server needs a cap
        self.assertEqual(self.errors(), [])

    def test_its_port_is_one_of_the_hosts(self):
        self.cluster(driver={"connect": {"port": 4041}})
        self.assertError("settings.connect.port (4041) overlaps settings.ui_port (4040-4043)")

    def test_auth_follows_the_pki(self):
        self.assertEqual(nc.spark_connect_auth({"settings": {"connect": {}}}, "openbao"), "token")
        self.assertEqual(nc.spark_connect_auth({"settings": {"connect": {}}}, "self-signed"), "none")
        self.assertEqual(nc.spark_connect_auth({"settings": {"connect": {"auth": "none"}}}, "openbao"), "none")
        self.assertEqual(nc.spark_connect_auth({"settings": {}}, "openbao"), "")

    def test_node_with_a_token(self):
        self.pki()
        self.cluster(driver={"connect": {}})
        node = spark_filter.spark_node(self.inventory(), "lab.batch")
        self.assertEqual({k: node["connect"][k] for k in ("port", "auth", "tls", "bind_address", "health", "conf_dir")},
                         {"port": 15002, "auth": "token", "tls": True, "bind_address": "127.0.0.1",
                          "health": "tcp://127.0.0.1:15002", "conf_dir": "/run/spark-connect"})
        self.assertTrue(node["connect"]["url"].endswith(":15002/;use_ssl=true"))
        self.assertEqual(node["settings"]["spark.connect.grpc.binding.address"], "127.0.0.1")
        self.assertIn(15002, node["open_ports"])
        self.assertIn(15002, node["listen_ports"])

    def test_node_without(self):
        self.cluster(driver={"connect": {"port": 15003}})
        connect = spark_filter.spark_node(self.inventory(), "lab.batch")["connect"]
        self.assertEqual((connect["auth"], connect["tls"], connect["bind_address"], connect["conf_dir"]),
                         ("none", False, "10.1.0.42", "/run/spark-client"))
        self.assertRegex(connect["url"], r"^sc://[^:/]+:15003/$")

    def test_template_with_a_token(self):
        self.pki()
        self.cluster(driver={"connect": {}})
        text = Template.render(self, "lab.batch").replace("{{ nixos_base_tls_dir }}", "")
        for line in ("systemd.services.spark-connect = {", 'ExecStart = "${package}/sbin/start-connect-server.sh";',
                     'SPARK_CONF_DIR = "/run/spark-connect";', "path = with pkgs; [ bash coreutils procps gnused gawk ];", 'virtualHosts."https://:15002" = {',
                     'listenAddresses = [ "10.1.0.42" ];', "reverse_proxy h2c://127.0.0.1:15002",
                     'echo "spark.connect.authenticate.token $SPARK_CONNECT_TOKEN"'):
            self.assertIn(line, text)

    def test_template_without(self):
        self.cluster(driver={"connect": {}})
        text = Template.render(self, "lab.batch")
        self.assertIn("systemd.services.spark-connect = {", text)
        self.assertIn('SPARK_CONF_DIR = "/run/spark-client";', text)
        self.assertNotIn("services.caddy", text)
        self.assertNotIn("spark.connect.authenticate.token", text)

    def test_the_contract(self):
        self.pki()
        self.cluster(master={"version": "4.0"}, driver={"connect": {}})
        e = nc.service_endpoint(self.inventory(), "lab.batch", "spark-connect")
        self.assertEqual((e["port"], e["tls"], e["login"]["kind"], e["login"]["password_key"], e["extras"]),
                         (15002, "pki", "secrets", "SPARK_CONNECT_TOKEN", {"version": "4.0"}))

    def test_the_contract_without_a_token(self):
        self.pki()
        self.cluster(driver={"connect": {"auth": "none", "port": 15009}})
        e = nc.service_endpoint(self.inventory(), "lab.batch", "spark-connect")
        self.assertEqual((e["port"], e["tls"], e["login"]["kind"]), (15009, "none", "none"))
        self.setUp()
        self.cluster(driver={"connect": {}})
        e = nc.service_endpoint(self.inventory(), "lab.batch", "spark-connect")
        self.assertEqual((e["tls"], e["login"]["kind"]), ("none", "none"))



class PysparkClient(unittest.TestCase):
    """modules/pyspark-client.nix: the Connect client at each Connect
    version's own release (docs/plans/SPARK.md, 2.3)."""

    def releases(self):
        import re
        text = (pathlib.Path(ROOT) / "modules" / "pyspark-client.nix").read_text()
        return dict(re.findall(r'"([0-9.]+)" = \{ version = "([0-9.]+)";', text))

    def test_every_connect_version_has_a_release(self):
        releases = self.releases()
        for version in nc.SPARK_CONNECT_VERSIONS:
            self.assertIn(version, releases)
            self.assertTrue(releases[version].startswith(version + "."), releases[version])

    @unittest.skipUnless(__import__("os").environ.get("NIXLAB_TEST_NIX"), "set NIXLAB_TEST_NIX=1 to compare with the pin")
    def test_the_same_as_the_pins_spark(self):
        import subprocess
        for version, release in self.releases().items():
            attr = "spark_" + version.replace(".", "_")
            out = subprocess.run(["nix", "eval", "--raw", "--inputs-from", str(ROOT), f"nixpkgs#{attr}.version"],
                                 capture_output=True, text=True, check=True).stdout
            self.assertEqual(out, release, attr)


class Reaching(Base):
    """Spark Connect from elsewhere (docs/plans/SPARK.md, 2.2)."""

    def test_a_classic_driver_isnt_exposed(self):
        self.cluster()
        self.host("batch")["expose"] = [{"port": 7100, "from": ["192.168.1.50"]}]
        self.assertError("expose: forwards a port of a classic Spark driver")

    def test_connect_exposed_with_from(self):
        self.cluster(driver={"connect": {}})
        self.host("batch")["expose"] = [{"port": 15002, "from": ["192.168.1.50"]}]
        self.values("batch", {"spark.cores.max": 1})   # a Connect server needs a cap
        self.assertEqual(self.errors(), [])
        self.assertNoWarning("Spark Connect server, is forwarded without from:")

    def test_connect_exposed_without_from(self):
        self.cluster(driver={"connect": {}})
        self.host("batch")["expose"] = [{"port": 15002}]
        self.assertWarning("port 15002, its Spark Connect server, is forwarded without from:, so anything that "
                           "reaches the router can try it, and with connect.auth none, run jobs on the cluster")

    def dmz(self, reach=None):
        self.configs["lab"]["network"]["dmz"] = dict(DMZ)
        self.cluster(worker={"max_executors": 2}, driver={"connect": {}})
        self.host("batch").update(zone="dmz", ip="10.1.1.42")
        if reach is not None:
            self.host("batch")["reach"] = reach

    def test_a_dmz_connect_driver(self):
        self.dmz()
        self.values("batch", {"spark.cores.max": 1})   # a Connect server needs a cap
        self.assertEqual(self.errors(), [])
        self.assertWarning("Add to its reach: {host: spark, port: 7077}, {host: spark, port: 8080}, "
                           "{host: spark-w1, port: 7079}, {host: spark-w1, port: 7080}.")

    def test_a_dmz_connect_driver_with_its_reach(self):
        self.dmz([{"host": "spark", "port": 7077}, {"host": "spark", "port": 8080}, {"host": "spark-w1", "port": 7079},
                  {"host": "spark-w1", "port": 7080}])
        self.values("batch", {"spark.cores.max": 1})
        self.assertEqual(self.errors(), [])
        found = self.warnings()
        self.assertFalse([w for w in found if "batch" in w], found)

    def test_reach_to_a_connect_server_on_another_network(self):
        # From home: a host ID in reach: on an isolated network is its
        # upstream; here a home host's port forward. A lab host reaching a
        # home Connect server knows its port.
        self.add("spark", "spark_master", 940, "192.168.1.40", network="home")
        self.add("spark-w1", "spark_worker", 941, "192.168.1.41", network="home", settings={"cluster": "spark"})
        self.add("batch", "spark_driver", 942, "192.168.1.42", network="home",
                 settings={"cluster": "spark", "connect": {"auth": "none"}})
        lab_host = next(h for h in self.configs["lab"]["hosts"] if h["type"] != "router")
        lab_host["reach"] = [{"host": "home.batch", "port": 15002}]
        self.values("batch", {"spark.cores.max": 1}, network="home")   # a Connect server needs a cap
        self.assertEqual(self.errors(), [])
        found = self.warnings()
        self.assertFalse([w for w in found if "home.batch" in w and "isn't one" in w], found)

    def test_known_ports(self):
        self.cluster(master={"executor_port": 7300}, driver={"connect": {}})
        hosts = self.configs["lab"]["hosts"]
        self.assertTrue({7300, 7301, 7302, 7303, 7078, 8081} <= nc._known_ports(self.host("spark-w1"), hosts))
        self.assertTrue({7100, 7103, 15002} <= nc._known_ports(self.host("batch"), hosts))



class S3(Base):
    """A master's s3: (docs/plans/SPARK.md, 3.1)."""

    def home_cluster(self, s3, worker_reach=None):
        self.add("spark", "spark_master", 940, "192.168.1.40", network="home", settings={"s3": s3})
        self.add("spark-w1", "spark_worker", 941, "192.168.1.41", network="home",
                 settings={"cluster": "spark"}, **({"reach": worker_reach} if worker_reach else {}))

    def node(self, hid):
        return spark_filter.spark_node(nc.network_config_inventory(self.configs), hid)

    def test_a_garage_by_name(self):
        garage = next(h["name"] for h in self.configs["home"]["hosts"] if h["type"] == "garage")
        self.home_cluster({"host": garage, "bucket": "spark"})
        self.assertEqual(self.errors(), [])
        s3 = self.node("home.spark-w1")["s3"]
        self.assertEqual((s3["endpoint"], s3["bucket"], s3["region"], s3["path_style"], s3["network"]),
                         ("http://192.168.1.15:3900", "spark", "garage", True, "home"))
        inv = nc.network_config_inventory(self.configs)
        self.assertIn(("home.spark", f"home.{garage}", 3900),
                      {(e["from"], e["to"], e["port"]) for e in nc.host_relations(inv) if e["source"] == "service"})

    def test_an_endpoint(self):
        self.home_cluster({"endpoint": "https://s3.example.com/", "bucket": "spark", "region": "eu-west-1",
                           "path_style": False})
        self.assertEqual(self.errors(), [])
        s3 = self.node("home.spark")["s3"]
        self.assertEqual((s3["endpoint"], s3["region"], s3["path_style"], s3["host"]),
                         ("https://s3.example.com", "eu-west-1", False, ""))

    def test_one_of_host_or_endpoint(self):
        self.home_cluster({"bucket": "spark"})
        self.assertError("settings.s3 needs one of host")
        self.setUp()
        self.home_cluster({"host": "garage", "endpoint": "https://x", "bucket": "spark"})
        self.assertError("settings.s3 needs one of host")

    def test_a_bucket_name(self):
        self.home_cluster({"endpoint": "https://s3.example.com", "bucket": "Spark_Data"})
        self.assertError("settings.s3.bucket must be a bucket name")

    def test_an_endpoint_url(self):
        self.home_cluster({"endpoint": "s3.example.com/x", "bucket": "spark"})
        self.assertError("settings.s3.endpoint must be an http:// or https:// URL with no path")

    def test_a_host_that_offers_s3(self):
        self.home_cluster({"host": "webserver", "bucket": "spark"})
        found = self.errors()
        self.assertTrue(any("settings.s3.host is 'webserver'" in e and "doesn't offer s3" in e for e in found), found)

    def test_the_connector(self):
        self.home_cluster({"host": "garage", "bucket": "spark"})
        self.add("batch", "spark_driver", 942, "192.168.1.42", network="home", settings={"cluster": "spark"})
        settings = self.node("home.batch")["settings"]
        self.assertEqual((settings["spark.hadoop.fs.s3a.endpoint"], settings["spark.hadoop.fs.s3a.path.style.access"],
                          settings["spark.hadoop.fs.s3a.connection.ssl.enabled"],
                          settings["spark.hadoop.fs.s3a.endpoint.region"]),
                         ("http://192.168.1.15:3900", True, False, "garage"))
        # The key isn't among the role's keys: the client configuration adds it at boot.
        self.assertFalse([k for k in settings if "access.key" in k or "secret.key" in k])
        text = Template.render(self, "home.batch")
        for line in ('s3aJars = pkgs.callPackage ./spark-s3a.nix { inherit package; };',
                     's3aClassPath = "${s3aJars}/*";', '"spark.executor.extraClassPath" = s3aClassPath;',
                     'echo "spark.hadoop.fs.s3a.access.key $S3_ACCESS_KEY_ID"'):
            self.assertIn(line, text)
        # The jars themselves, one derivation for every host and image (decision 19).
        module = (pathlib.Path(ROOT) / "modules" / "spark-s3a.nix").read_text()
        for line in ("ln -s ${awsSdkBundle} $out/aws-sdk-bundle.jar",
                     'url = "https://repo1.maven.org/maven2/software/amazon/awssdk/bundle/2.29.52/bundle-2.29.52.jar";',
                     "cp ${package.hadoop}/share/hadoop/tools/lib/hadoop-aws-*.jar $out/"):
            self.assertIn(line, module)
        # A worker has the jars too, at the same store path, for its executors.
        self.assertIn("s3aJars", Template.render(self, "home.spark-w1"))

    def test_no_connector_without_s3(self):
        self.cluster()
        text = Template.render(self, "lab.batch")
        self.assertNotIn("s3aJars", text)
        self.assertNotIn("fs.s3a", text)

    def test_its_keys_are_reserved(self):
        for kind in ("spark_master", "spark_driver"):
            spec = nc.app_settings_spec(kind)
            for key in ("spark.hadoop.fs.s3a.endpoint", "spark.hadoop.fs.s3a.path.style.access",
                        "spark.executor.extraClassPath"):
                errors, _ = nc.app_settings_problems(spec, {key: "x"}, "w", kind)
                self.assertTrue(errors, (kind, key))
        # Tuning S3A is left open.
        ok, _ = nc.app_settings_problems(nc.app_settings_spec("spark_driver"),
                                         {"spark.hadoop.fs.s3a.connection.maximum": 64}, "w", "spark_driver")
        self.assertEqual(ok, [])

    def test_only_the_master(self):
        self.cluster(worker={"s3": {"endpoint": "https://s3.example.com", "bucket": "spark"}})
        self.assertError("settings.s3 is set for the whole cluster on its first node, spark")

    def test_every_node_reaches_a_garage_elsewhere(self):
        self.add("spark", "spark_master", 940, "10.1.0.40",
                 settings={"s3": {"host": "home.garage", "bucket": "spark"}},
                 reach=[{"host": "home.garage", "port": 3900}])
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={"cluster": "spark"})
        self.assertWarning("its Spark cluster's storage is home.garage (its master spark's settings.s3), and its "
                           "executors read and write there too. Add {host: home.garage, port: 3900} to its reach:")
        self.host("spark-w1")["reach"] = [{"host": "home.garage", "port": 3900}]
        self.assertNoWarning("its Spark cluster's storage is home.garage")


if __name__ == "__main__":
    unittest.main()


TEMPLATES = {"default": "old",
             "templates": {"old": {"vm_id": TEMPLATE_VM_ID, "release": "26.05"},
                           "new": {"vm_id": 112, "release": "26.11"}}}


class Kubernetes(Base):
    """A driver whose executors run on a k3s cluster (docs/plans/SPARK.md,
    phase 5, story 5.1)."""

    def k3s(self, network="lab", **server):
        self.add("k3s-1", "k3s_server", 950, "10.1.0.50", network, data_disk=dict(DISK), **server)
        self.add("k3s-a1", "k3s_agent", 951, "10.1.0.51", network, data_disk=dict(DISK), settings={"cluster": "k3s-1"})

    def driver(self, **settings):
        return self.add("batch", "spark_driver", 942, "10.1.0.42",
                        settings={"manager": "kubernetes", "cluster": "k3s-1", **settings})

    def test_valid(self):
        self.k3s()
        self.driver()
        self.assertEqual(self.errors(), [])

    def test_with_connect_and_its_ports(self):
        self.k3s()
        self.driver(version="4.0", connect={"port": 15002, "auth": "none"})
        self.assertEqual(self.errors(), [])

    def test_not_in_a_spark_cluster(self):
        self.k3s()
        self.driver()
        inv = nc.network_config_inventory(self.configs)
        self.assertIsNone(nc.host_cluster(inv, "lab.batch"))
        # Nor in the k3s cluster: it isn't one of its nodes.
        self.assertNotIn("lab.batch", nc.host_cluster(inv, "lab.k3s-1")["nodes"])

    def test_it_uses_the_api(self):
        self.k3s()
        self.driver()
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"], e["source"], e["port"]) for e in nc.host_relations(inv)}
        self.assertIn(("lab.batch", "lab.k3s-1", "service", 6443), edges)
        e = nc.service_endpoint(inv, "lab.k3s-1", "kubernetes-api", "lab.batch")
        self.assertEqual((e["address"], e["port"], e["tls"], e["login"]["kind"]), ("10.1.0.50", 6443, "own", "none"))

    def test_the_api_port_follows_the_server(self):
        self.k3s(settings={"api_port": 7443})
        self.driver()
        inv = nc.network_config_inventory(self.configs)
        self.assertEqual(nc.service_endpoint(inv, "lab.k3s-1", "kubernetes-api", "lab.batch")["port"], 7443)

    def test_a_standalone_driver_naming_k3s(self):
        self.k3s()
        self.add("batch", "spark_driver", 942, "10.1.0.42", settings={"cluster": "k3s-1"})
        self.assertError("settings.cluster is 'k3s-1', a k3s_server host; it must name a host of type spark_master. "
                         "To run its executors on that k3s cluster, set manager: kubernetes.")

    def test_kubernetes_naming_a_master(self):
        self.cluster()
        self.host("batch")["settings"]["manager"] = "kubernetes"
        self.assertError("settings.cluster is 'spark', which doesn't offer kubernetes-api")

    def test_needs_a_cluster(self):
        self.add("batch", "spark_driver", 942, "10.1.0.42", settings={"manager": "kubernetes"})
        self.assertError("settings.cluster must name the first server of the k3s cluster its executors run on")

    def test_a_cluster_on_its_own_network(self):
        self.k3s()
        self.driver(cluster="home.k3s-1")
        self.assertError("a driver's k3s cluster is on its own network")

    def test_the_first_server(self):
        self.k3s()
        self.add("k3s-2", "k3s_server", 952, "10.1.0.52", data_disk=dict(DISK), settings={"join": "k3s-1"})
        self.driver(cluster="k3s-2")
        self.assertError("settings.cluster is 'k3s-2', which joins k3s-1. Name the cluster's first server instead")

    def test_one_zone(self):
        self.configs["lab"]["network"]["dmz"] = dict(DMZ)
        self.k3s()
        self.driver(connect={"port": 15002, "auth": "none"}).update(zone="dmz", ip="10.1.1.42")
        self.assertError("it is in zone dmz, but its k3s cluster's first server k3s-1 is in zone lan")

    def test_one_release(self):
        self.k3s()
        self.driver()["template"] = "new"
        found = nc.network_config_errors(self.files, TEMPLATES, TEMPLATE_IP, app_settings=self.app_settings)
        self.assertTrue(any("its template is release 26.11, but its k3s cluster's first server k3s-1 is on 26.05"
                            in e for e in found), found)

    def test_only_kubernetes_has_its_settings(self):
        self.cluster(driver={"version": "4.0"})
        self.assertError("settings.version is only for manager: kubernetes")

    def test_connect_needs_spark_4(self):
        self.k3s()
        self.driver(version="3.5", connect={"port": 15002, "auth": "none"})
        self.assertError("settings.connect needs Spark 4.0, but its settings.version is 3.5")

    def test_a_kernel_follows_the_drivers_version(self):
        self.k3s()
        self.driver(version="4.0", connect={"port": 15002, "auth": "none"})
        inv = nc.network_config_inventory(self.configs)
        e = nc.service_endpoint(inv, "lab.batch", "spark-connect")
        self.assertEqual(e["extras"]["version"], "4.0")

    def test_the_schema_defaults_match(self):
        props = nc.settings_schema("spark_driver")["properties"]
        self.assertEqual(props["manager"]["default"], "standalone")
        self.assertNotIn("kubernetes", props, "executors have their pods' own ports (decision 11)")

    def test_a_name_that_fits_an_account(self):
        self.k3s()
        self.add("b" * 57, "spark_driver", 942, "10.1.0.42", settings={"manager": "kubernetes", "cluster": "k3s-1"})
        self.assertError("its name is 57 characters, and its service account on the k3s cluster")


class KubernetesNode(Kubernetes):
    """spark_node and the template for a driver on Kubernetes (story 5.3)."""

    def node(self, hid="lab.batch"):
        return spark_filter.spark_node(nc.network_config_inventory(self.configs), hid)

    def render(self, hid="lab.batch"):
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "spark_common" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        env.filters["to_json"] = __import__("json").dumps
        return env.get_template("spark.nix.j2").render(spark=self.node(hid), nixos_base_tls_dir="/etc/nixlab/tls")

    def test_node(self):
        self.k3s()
        self.driver()
        node = self.node()
        self.assertEqual((node["kind"], node["manager"], node["first_name"], node["version"], node["package"]),
                         ("driver", "kubernetes", "k3s-1", "4.0", "spark_4_0"))
        self.assertEqual(node["master_url"], "k8s://https://10.1.0.50:6443")
        conf = node["settings"]
        for key, value in {"spark.master": "k8s://https://10.1.0.50:6443", "spark.kubernetes.namespace": "spark",
                           "spark.kubernetes.container.image.pullPolicy": "Never",
                           "spark.kubernetes.authenticate.driver.serviceAccountName": "spark",
                           "spark.kubernetes.authenticate.caCertFile": "/etc/spark-kubernetes/ca.crt",
                           "spark.driver.port": 7100, "spark.port.maxRetries": 4,
                           "spark.authenticate": True, "spark.network.crypto.enabled": True}.items():
            self.assertEqual(conf[key], value, key)
        self.assertNotIn("spark.shuffle.service.enabled", conf)
        # Executors have their pods' own addresses, so their ports aren't fixed.
        self.assertNotIn("spark.blockManager.port", conf)
        k8s = node["kubernetes"]
        self.assertEqual((k8s["account"], k8s["token_secret"], k8s["first_id"], k8s["nodes"]),
                         ("nixlab-batch", "nixlab-batch-token", "lab.k3s-1", ["10.1.0.50", "10.1.0.51"]))
        self.assertEqual((k8s["cluster_cidr"], k8s["route_via"]), ("10.42.0.0/16", "10.1.0.50"))
        # The token is read by path, from a file made at boot: never in the
        # store, nor in a cluster-mode driver pod's config map (5.9).
        self.assertEqual({k: v for k, v in conf.items() if "oauthToken" in k},
                         {"spark.kubernetes.authenticate.oauthTokenFile": "/run/spark-kubernetes/token",
                          "spark.kubernetes.authenticate.submission.oauthTokenFile": "/run/spark-kubernetes/token"})

    def test_cluster_mode_takes_its_configuration(self):
        # Spark refuses these with --deploy-mode cluster (decision 16): the
        # clients give the host's address in their environment instead.
        self.k3s()
        self.driver()
        conf = self.node()["settings"]
        self.assertNotIn("spark.driver.host", conf)
        self.assertNotIn("spark.driver.bindAddress", conf)
        self.assertIn("export SPARK_LOCAL_HOSTNAME=10.1.0.42\n", self.render())

    def test_executors_connect_back_from_the_nodes(self):
        self.k3s()
        self.driver()
        self.assertEqual(self.node()["firewall"], [{"name": "spark-driver", "ports": ["7100-7103", "7200-7203"],
                                                     "sources": ["10.1.0.50", "10.1.0.51"]}])
        self.assertEqual(self.node()["open_port_ranges"], [{"from": 4040, "to": 4043}])

    def test_the_route_follows_the_cluster(self):
        self.k3s(settings={"cluster_cidr": "10.60.0.0/16"})
        self.driver()
        self.assertEqual(self.node()["kubernetes"]["cluster_cidr"], "10.60.0.0/16")
        self.assertIn('{ address = "10.60.0.0"; prefixLength = 16; via = "10.1.0.50"; }', self.render())

    def test_its_own_version(self):
        self.k3s()
        self.driver(version="3.5")
        self.assertEqual(self.node()["package"], "spark_3_5")

    def test_connect(self):
        self.k3s()
        self.driver(connect={"port": 15002, "auth": "none"})
        node = self.node()
        self.assertEqual(node["connect"]["url"], "sc://batch.lab.home.arpa:15002/")
        self.assertEqual(node["open_ports"], [15002])
        self.assertEqual(node["settings"]["spark.connect.grpc.binding.port"], 15002)

    def test_template(self):
        self.k3s()
        self.driver()
        text = self.render()
        for line in ('"spark.kubernetes.container.image" = "nixlab/spark:${package.version}";',
                     'networking.interfaces.ens18.ipv4.routes = [',
                     '{ address = "10.42.0.0"; prefixLength = 16; via = "10.1.0.50"; }',
                     """printf '%s' "$SPARK_KUBERNETES_TOKEN" > /run/spark-kubernetes/token.new""",
                     "install -d -m 0750 -o root -g spark /run/spark-kubernetes",
                     "settings = roleSettings // s3aSettings // kubernetesSettings // config.nixlab.spark.settings;"):
            self.assertIn(line, text)
        self.assertNotIn("spark.authenticate.secret $_SPARK_AUTH_SECRET", text)
        self.assertNotIn("hostNetwork", text)
        # No master or worker service on a driver host.
        self.assertNotIn("master = {", text)

    def test_the_cluster_ships_what_the_driver_names(self):
        # The driver's account, image and namespace are the cluster's (k3s.py).
        import k3s as k3s_filter
        self.k3s()
        self.driver()
        inv = nc.network_config_inventory(self.configs)
        shipped = k3s_filter.k3s_node(inv, "lab.k3s-1")["spark"]
        node = self.node()["kubernetes"]
        self.assertEqual((shipped["drivers"][0]["account"], shipped["drivers"][0]["token"], shipped["namespace"],
                          shipped["image"]), (node["account"], node["token_secret"], node["namespace"], node["image"]))

    def test_a_standalone_driver_is_unchanged(self):
        self.cluster()
        node = self.node()
        self.assertEqual((node["manager"], node["kubernetes"]), ("standalone", {}))
        self.assertIn('echo "spark.authenticate.secret $_SPARK_AUTH_SECRET"', self.render())
        self.assertNotIn("ipv4.routes", self.render())


class KubernetesS3(Kubernetes):
    """A Kubernetes driver's own s3: (docs/plans/SPARK.md, decision 18,
    story 5.7)."""

    GARAGE = {"host": "home.garage", "bucket": "spark"}

    def test_valid_with_its_reach(self):
        self.k3s()
        reach = [{"host": "home.garage", "port": 3900}]
        self.driver(s3=dict(self.GARAGE))["reach"] = list(reach)
        for name in ("k3s-1", "k3s-a1"):
            # A node's reach: wants its uses: too, as a standalone worker's.
            self.host(name).update(reach=list(reach), uses=[{"host": "home.garage"}])
        self.assertEqual(self.errors(), [])
        self.assertNoWarning("home.garage")

    def test_an_endpoint(self):
        self.k3s()
        self.driver(s3={"endpoint": "https://s3.example.com", "bucket": "spark"})
        self.assertEqual(self.errors(), [])

    def test_its_settings_are_checked(self):
        self.k3s()
        self.driver(s3={"endpoint": "https://s3.example.com", "bucket": "Spark_Data"})
        self.assertError("settings.s3.bucket must be a bucket name")

    def test_it_uses_the_garage(self):
        self.k3s()
        self.driver(s3=dict(self.GARAGE))
        inv = nc.network_config_inventory(self.configs)
        edges = {(e["from"], e["to"], e["source"], e["port"]) for e in nc.host_relations(inv)}
        self.assertIn(("lab.batch", "home.garage", "service", 3900), edges)
        self.assertIn(("lab.batch", "lab.k3s-1", "service", 6443), edges)

    def test_the_nodes_that_run_pods_reach_a_garage_elsewhere(self):
        self.k3s()
        self.add("k3s-2", "k3s_server", 952, "10.1.0.52", data_disk=dict(DISK),
                 settings={"join": "k3s-1", "workloads": False})
        self.driver(s3=dict(self.GARAGE))
        for name in ("k3s-1", "k3s-a1"):
            self.assertWarning(f"host {name} (network lab): Spark driver batch's storage is home.garage (its "
                               "settings.s3), and its executors' pods here read and write there, from this node's "
                               "address. Add {host: home.garage, port: 3900} to its reach:")
        # A server that runs no pods needn't.
        self.assertNoWarning("host k3s-2 (network lab): Spark driver batch's storage")
        for name in ("k3s-1", "k3s-a1"):
            self.host(name)["reach"] = [{"host": "home.garage", "port": 3900}]
        self.assertNoWarning("Spark driver batch's storage")

    def test_not_on_a_standalone_driver(self):
        self.cluster(driver={"s3": {"endpoint": "https://s3.example.com", "bucket": "spark"}})
        self.assertError("settings.s3 is set for the whole cluster on its first node, spark")


class KubernetesS3Node(KubernetesNode):
    """spark_node and the template for a Kubernetes driver with s3:
    (docs/plans/SPARK.md, decisions 18 and 19, story 5.8)."""

    def test_its_own_storage(self):
        self.k3s()
        self.driver(s3={"host": "home.garage", "bucket": "spark"})
        node = self.node()
        s3 = node["s3"]
        self.assertEqual((s3["endpoint"], s3["bucket"], s3["region"], s3["network"]),
                         ("http://192.168.1.15:3900", "spark", "garage", "home"))
        conf = node["settings"]
        self.assertEqual(conf["spark.hadoop.fs.s3a.endpoint"], "http://192.168.1.15:3900")
        # --deploy-mode cluster uploads a local application there.
        self.assertEqual(conf["spark.kubernetes.file.upload.path"], "s3a://spark/nixlab-uploads/batch")
        self.assertFalse([k for k in conf if "access.key" in k or "secret.key" in k])

    def test_none_without_s3(self):
        self.k3s()
        self.driver()
        node = self.node()
        self.assertEqual(node["s3"], {})
        self.assertNotIn("spark.kubernetes.file.upload.path", node["settings"])
        text = self.render()
        self.assertNotIn("s3aJars", text)
        self.assertNotIn("clientHome", text)
        self.assertIn('exec ${package}/bin/${name} "$@"', text)

    def test_template(self):
        self.k3s()
        self.driver(s3={"endpoint": "https://s3.example.com", "bucket": "spark"})
        text = self.render()
        for line in ("s3aJars = pkgs.callPackage ./spark-s3a.nix { inherit package; };",
                     's3aClassPath = "${s3aJars}/*:/opt/spark/s3a/*";',
                     '"spark.executor.extraClassPath" = s3aClassPath;',
                     'settings = roleSettings // s3aSettings // kubernetesSettings // config.nixlab.spark.settings;',
                     '"spark.kubernetes.container.image" = "nixlab/spark:${package.version}";',
                     # spark-submit's own classpath, for the upload (decision 19):
                     # every wrapper of the package's that sets it, in a Spark
                     # home of the clients' own.
                     """sed '/export SPARK_DIST_CLASSPATH=/s|$|:${s3aJars}/*|' "$f" > $out/bin/$n""",
                     "grep -q '${s3aJars}' $out/bin/spark-class",
                     "export SPARK_HOME=${clientHome}", 'exec ${clientHome}/bin/${name} "$@"',
                     # Its own key, in the client configuration at boot.
                     'echo "spark.hadoop.fs.s3a.access.key $S3_ACCESS_KEY_ID"',
                     "mv /run/spark-kubernetes/token.new /run/spark-kubernetes/token"):
            self.assertIn(line, text)

    def test_a_standalone_cluster_keeps_its_classpath(self):
        self.add("spark", "spark_master", 940, "10.1.0.40",
                 settings={"s3": {"endpoint": "https://s3.example.com", "bucket": "spark"}})
        self.add("spark-w1", "spark_worker", 941, "10.1.0.41", settings={"cluster": "spark"})
        self.add("old", "spark_driver", 943, "10.1.0.43", settings={"cluster": "spark"})
        text = self.render("lab.old")
        self.assertIn('s3aClassPath = "${s3aJars}/*";', text)
        self.assertNotIn("clientHome", text)
        self.assertIn('echo "spark.authenticate.secret $_SPARK_AUTH_SECRET"', text)
