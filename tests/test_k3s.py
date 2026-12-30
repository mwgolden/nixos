"""Tests for k3s hosts in network files (docs/plans/completed/K3S.md, story 1.1):
the k3s_server and k3s_agent types, their cluster, and the rules only
k3s has. The rules every cluster shares are in test_clusters.py.

    .venv/bin/python -m unittest discover -s tests
"""

import os
import pathlib
import subprocess
import sys
import unittest

import jinja2

from test_network_config import ROOT, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
import k3s as k3s_filter  # noqa: E402
import source_firewall  # noqa: E402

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

    def test_every_node_reaches_the_same(self):
        self.cluster(network="lab")
        self.configs["lab"]["hosts"].append({"name": "k3s-a2", "type": "k3s_agent", "vm_id": 932, "ip": "10.1.0.32",
                                             "data_disk": dict(DISK), "settings": {"cluster": "k3s-1"}})
        for name in ("k3s-1", "k3s-a1"):
            next(h for h in self.configs["lab"]["hosts"] if h["name"] == name)["reach"] = [{"host": "home.gitea", "port": 443}]
        self.assertEqual(self.errors(), [])
        self.assertWarning("its cluster's nodes have different reach: entries (k3s-a2 lack some of home.gitea:443)")
        next(h for h in self.configs["lab"]["hosts"] if h["name"] == "k3s-a2")["reach"] = [{"host": "home.gitea", "port": 443}]
        self.assertFalse([w for w in self.warnings() if "different reach" in w])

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


class Node(Base):
    """plugins/filter/k3s.py: what each node gets from the network files."""

    def node(self, hid):
        return k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)

    def test_the_first_server(self):
        self.cluster(server_settings={"api_port": 7443, "cluster_cidr": "10.50.0.0/16"})
        node = self.node("lab.k3s-1")
        self.assertEqual({k: node[k] for k in ("role", "first", "first_name", "server_url", "api_port",
                                                "cluster_cidr", "service_cidr", "workloads", "node_ip")},
                         {"role": "server", "first": True, "first_name": "k3s-1", "server_url": "",
                          "api_port": 7443, "cluster_cidr": "10.50.0.0/16", "service_cidr": "10.43.0.0/16",
                          "workloads": True, "node_ip": "10.1.0.30"})
        self.assertEqual(node["node_name"], "k3s-1")
        # Its address and names; lab's domain is lab.home.arpa.
        self.assertEqual(node["tls_san"][:2], ["10.1.0.30", "k3s-1"])
        self.assertIn("k3s-1.lab.home.arpa", node["tls_san"])

    def test_an_agent_follows_its_first_server(self):
        self.cluster(server_settings={"api_port": 7443, "cluster_cidr": "10.50.0.0/16"})
        node = self.node("lab.k3s-a1")
        self.assertEqual((node["role"], node["first"], node["first_name"], node["server_url"], node["cluster_cidr"]),
                         ("agent", False, "k3s-1", "https://10.1.0.30:7443", "10.50.0.0/16"))
        self.assertEqual(node["tls_san"], [])
        self.assertTrue(node["workloads"])

    def test_the_routers_address_when_the_api_is_forwarded(self):
        self.cluster(expose=[{"port": 6443, "from": ["192.168.1.50"]}])
        self.assertIn("192.168.1.13", self.node("lab.k3s-1")["tls_san"])

    def test_only_the_cluster_reaches_its_ports(self):
        self.cluster()
        self.add("lab", "k3s-a2", "k3s_agent", 932, "10.1.0.32", settings={"cluster": "k3s-1"})
        rules = {r["name"]: r for r in self.node("lab.k3s-a1")["firewall"]}
        self.assertEqual(rules["k3s-kubelet"]["sources"], ["10.1.0.30"])
        self.assertEqual(rules["k3s-flannel"]["sources"], ["10.1.0.30", "10.1.0.32"])
        self.assertNotIn("k3s-etcd", rules)
        rules = {r["name"]: r for r in self.node("lab.k3s-1")["firewall"]}
        self.assertEqual(rules["k3s-flannel"]["sources"], ["10.1.0.31", "10.1.0.32"])
        # A lone server's etcd and kubelet ports are open to nobody.
        self.assertEqual(rules["k3s-etcd"]["sources"], [])
        self.assertEqual(rules["k3s-kubelet"]["sources"], [])
        source_firewall.source_firewall_lines(self.node("lab.k3s-1")["firewall"])

    def test_not_a_k3s_host(self):
        with self.assertRaises(ValueError):
            self.node("lab.postgres")


class Template(Base):
    """roles/k3s_common/templates/k3s.nix.j2, as both roles render it."""

    def render(self, hid):
        node = k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "k3s_common" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        return env.get_template("k3s.nix.j2").render(k3s=node, k3s_token_file="/etc/nixlab/k3s/token",
                                                     k3s_agent_token_file="/etc/nixlab/k3s/agent-token")

    def test_server(self):
        self.cluster()
        text = self.render("lab.k3s-1")
        for line in ('role = "server";', 'tokenFile = "/etc/nixlab/k3s/token";',
                     'agentTokenFile = "/etc/nixlab/k3s/agent-token";', 'disable = [ "traefik" "servicelb" ];',
                     '"https-listen-port" = 6443;', '"cluster-cidr" = "10.42.0.0/16";',
                     'networking.firewall.allowedTCPPorts = [ 6443 ];', 'nodeIP = "10.1.0.30";'):
            self.assertIn(line, text)
        self.assertNotIn("serverAddr", text)
        self.assertNotIn("nodeTaint", text)
        self.assertIn("systemd-tmpfiles --create --prefix=/var/lib/rancher/k3s", text)

    def test_server_without_workloads(self):
        self.cluster(server_settings={"workloads": False})
        self.assertIn('nodeTaint = [ "node-role.kubernetes.io/control-plane=true:NoSchedule" ];',
                      self.render("lab.k3s-1"))

    def test_agent(self):
        self.cluster()
        text = self.render("lab.k3s-a1")
        self.assertIn('role = "agent";', text)
        self.assertIn('serverAddr = "https://10.1.0.30:6443";', text)
        self.assertIn('tokenFile = "/etc/nixlab/k3s/agent-token";', text)
        for absent in ("agentTokenFile", "cluster-cidr", "disable ="):
            self.assertNotIn(absent, text)
        self.assertIn("networking.firewall.allowedTCPPorts = [ ];", text)


class Servers(Base):
    """K2.1: servers that join the first one, on etcd."""

    def three(self, **first):
        self.add("lab", "k3s-1", "k3s_server", 930, "10.1.0.30", **first)
        self.add("lab", "k3s-2", "k3s_server", 932, "10.1.0.32", settings={"join": "k3s-1"})
        self.add("lab", "k3s-3", "k3s_server", 933, "10.1.0.33", settings={"join": "k3s-1"})
        self.add("lab", "k3s-a1", "k3s_agent", 931, "10.1.0.31", settings={"cluster": "k3s-1"})

    def node(self, hid):
        return k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)

    def render(self, hid):
        return Template.render(self, hid)

    def test_etcd_with_more_than_one_server(self):
        self.three()
        self.assertEqual(self.errors(), [])
        for hid in ("lab.k3s-1", "lab.k3s-2", "lab.k3s-a1"):
            self.assertTrue(self.node(hid)["etcd"], hid)
        self.assertEqual(self.node("lab.k3s-2")["servers"], ["k3s-1", "k3s-2", "k3s-3"])

    def test_sqlite_for_one_server_unless_asked(self):
        self.cluster()
        self.assertFalse(self.node("lab.k3s-1")["etcd"])
        self.setUp()
        self.cluster(server_settings={"cluster_init": True})
        self.assertTrue(self.node("lab.k3s-1")["etcd"])

    def test_cluster_init_only_on_the_first_server(self):
        self.three()
        next(h for h in self.configs["lab"]["hosts"] if h["name"] == "k3s-2")["settings"]["cluster_init"] = True
        self.assertError("settings.cluster_init is set for the whole cluster on its first node, k3s-1")

    def test_the_first_server_starts_etcd_and_the_others_join(self):
        self.three()
        first, joiner = self.render("lab.k3s-1"), self.render("lab.k3s-2")
        self.assertIn("clusterInit = true;", first)
        self.assertNotIn("serverAddr", first)
        self.assertNotIn("clusterInit", joiner)
        self.assertIn('serverAddr = "https://10.1.0.30:6443";', joiner)
        self.assertIn('tokenFile = "/etc/nixlab/k3s/token";', joiner)
        self.assertIn('agentTokenFile = "/etc/nixlab/k3s/agent-token";', joiner)

    def test_etcd_only_between_servers(self):
        self.three()
        rules = {r["name"]: r for r in self.node("lab.k3s-2")["firewall"]}
        self.assertEqual(rules["k3s-etcd"]["sources"], ["10.1.0.30", "10.1.0.33"])
        self.assertEqual(rules["k3s-kubelet"]["sources"], ["10.1.0.30", "10.1.0.33"])
        self.assertEqual(rules["k3s-flannel"]["sources"], ["10.1.0.30", "10.1.0.31", "10.1.0.33"])

    def test_servers_deploy_one_at_a_time_and_agents_dont_wait_for_each_other(self):
        self.three()
        self.add("lab", "k3s-a2", "k3s_agent", 934, "10.1.0.34", settings={"cluster": "k3s-1"})
        inv = nc.network_config_inventory(self.configs)
        rolling = [(e["from"], e["to"]) for e in nc.host_relations(inv) if e["source"] == "rolling"]
        self.assertEqual(rolling, [("lab.k3s-2", "lab.k3s-1"), ("lab.k3s-3", "lab.k3s-2")])
        levels = nc.network_config_deploy_batches(inv, "lab", parallel=8)["levels"]
        where = {hid: i for i, level in enumerate(levels) for hid in level}
        self.assertTrue(where["lab.k3s-1"] < where["lab.k3s-2"] < where["lab.k3s-3"])
        self.assertEqual(where["lab.k3s-a1"], where["lab.k3s-a2"])

    def test_the_joiners_read_the_first_servers_tokens(self):
        self.three()
        inv = nc.network_config_inventory(self.configs)
        self.assertEqual(nc.host_secrets_readers(inv, "lab.k3s-1"), ["lab.k3s-2", "lab.k3s-3", "lab.k3s-a1"])


class Ingress(Base):
    """K3.1: Traefik on fixed NodePorts, for the network's proxy."""

    def render(self, hid):
        return Template.render(self, hid)

    def node(self, hid):
        return k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)

    def test_off_by_default(self):
        self.cluster()
        self.assertEqual(self.node("lab.k3s-1")["node_ports"], [])
        self.assertIn('disable = [ "traefik" "servicelb" ];', self.render("lab.k3s-1"))
        self.assertNotIn("HelmChartConfig", self.render("lab.k3s-1"))

    def test_enabled(self):
        self.cluster(server_settings={"ingress": {"enabled": True, "http_node_port": 31080}})
        self.assertEqual(self.errors(), [])
        server, agent = self.render("lab.k3s-1"), self.render("lab.k3s-a1")
        self.assertIn('disable = [ "servicelb" ];', server)
        self.assertIn('kind = "HelmChartConfig";', server)
        self.assertIn("ports.web.nodePort = 31080;", server)
        self.assertIn("ports.websecure.nodePort = 30443;", server)
        self.assertIn("networking.firewall.allowedTCPPorts = [ 6443 31080 30443 ];", server)
        self.assertIn("networking.firewall.allowedTCPPorts = [ 31080 30443 ];", agent)
        self.assertNotIn("HelmChartConfig", agent)

    def test_not_on_a_server_without_pods(self):
        self.cluster(server_settings={"ingress": {"enabled": True}, "workloads": False})
        self.assertEqual(self.node("lab.k3s-1")["node_ports"], [])
        self.assertEqual(self.node("lab.k3s-a1")["node_ports"], [30080, 30443])

    def test_ports_differ_and_stay_on_the_first_server(self):
        self.cluster(server_settings={"ingress": {"enabled": True, "http_node_port": 30443}})
        self.assertError("settings.ingress.http_node_port and https_node_port must differ")

    def test_node_ports(self):
        self.cluster(server_settings={"ingress": {"enabled": True}, "node_ports": [30777, 30778]},
                     expose=[{"port": 30777, "from": ["192.168.1.50"]}])
        self.assertEqual(self.errors(), [])
        self.assertFalse([w for w in self.warnings() if "30777" in w])
        self.assertEqual(self.node("lab.k3s-a1")["node_ports"], [30080, 30443, 30777, 30778])
        self.assertIn("networking.firewall.allowedTCPPorts = [ 30080 30443 30777 30778 ];", self.render("lab.k3s-a1"))

    def test_node_ports_validated(self):
        self.cluster(server_settings={"ingress": {"enabled": True}, "node_ports": [30080, 40000, 30777, 30777]})
        self.assertError("settings.node_ports: 30080 is listed twice, or is the ingress's")
        self.assertError("settings.node_ports: 40000 isn't a NodePort")
        self.assertError("settings.node_ports: 30777 is listed twice")

    def test_node_ports_stay_on_the_first_server(self):
        self.cluster()
        next(h for h in self.configs["lab"]["hosts"] if h["name"] == "k3s-a1")["settings"]["node_ports"] = [30777]
        self.assertTrue(any("node_ports" in e for e in self.errors() + self.warnings()))

    def test_a_proxy_route_to_it_is_known(self):
        """A proxy: entry to the ingress's port is to a port the host listens on."""
        self.cluster(server_settings={"ingress": {"enabled": True}}, proxy=[{"name": "apps", "port": 30080}])
        self.configs["lab"]["hosts"].append({"name": "proxy", "type": "proxy", "vm_id": 939, "ip": "10.1.0.39"})
        self.assertEqual(self.errors(), [])
        self.assertFalse([w for w in self.warnings() if "30080" in w])


class Registry(Base):
    """K4.1: the registry a cluster pulls from, by its oci-registry contract."""

    def node(self, hid):
        return k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)

    def gitea(self, proxy=False):
        entry = {"name": "forge", "type": "gitea", "vm_id": 938, "ip": "10.1.0.38", "data_disk": dict(DISK)}
        if proxy:
            entry["proxy"] = [{"name": "git", "port": 3000}]
            self.configs["lab"]["hosts"].append({"name": "proxy", "type": "proxy", "vm_id": 939, "ip": "10.1.0.39"})
        self.configs["lab"]["hosts"].append(entry)

    def test_through_its_proxy_route(self):
        self.gitea(proxy=True)
        self.cluster(server_settings={"registry": {"host": "forge"}})
        self.assertEqual(self.errors(), [])
        r = self.node("lab.k3s-a1")["registry"]
        self.assertEqual((r["url"], r["host"], r["private"], r["proxy_ca"]),
                         ("https://git.lab.home.arpa", "git.lab.home.arpa", False, True))
        inv = nc.network_config_inventory(self.configs)
        edges = [(e["from"], e["to"], e["order"]) for e in nc.host_relations(inv) if e["source"] == "service"]
        self.assertIn(("lab.k3s-1", "lab.forge", True), edges)
        # The proxy's CA is copied by the deploy: the proxy goes first.
        self.assertIn(("lab.k3s-1", "lab.proxy", True), edges)

    def test_plain_without_a_route(self):
        self.gitea()
        self.cluster(server_settings={"registry": {"host": "forge", "private": True}})
        r = self.node("lab.k3s-1")["registry"]
        self.assertEqual((r["url"], r["private"], r["proxy_ca"]), ("http://10.1.0.38:3000", True, False))

    def test_by_service(self):
        self.cluster(server_settings={"registry": {"host": "postgres"}})
        self.assertError("'postgres', which doesn't offer oci-registry")

    def test_cluster_wide(self):
        self.gitea()
        self.cluster()
        next(h for h in self.configs["lab"]["hosts"] if h["name"] == "k3s-a1")["settings"]["registry"] = {"host": "forge"}
        self.assertTrue(any("registry" in e for e in self.errors() + self.warnings()))

    def test_none(self):
        self.cluster()
        self.assertEqual(self.node("lab.k3s-1")["registry"], {})


class ImageExample(unittest.TestCase):
    """K4.2: the example image is built from the project's nixpkgs pin."""

    def test_same_pin(self):
        import json
        import re
        lock = json.loads((pathlib.Path(ROOT) / "flake.lock").read_text())["nodes"]["nixpkgs"]["locked"]["rev"]
        flake = (pathlib.Path(ROOT) / "docs" / "examples" / "k3s-image" / "flake.nix").read_text()
        self.assertEqual(re.search(r'github:NixOS/nixpkgs/([0-9a-f]{40})', flake).group(1), lock,
                         "docs/examples/k3s-image/flake.nix's nixpkgs should be the project's pin (flake.lock)")


class Removing(unittest.TestCase):
    """K2.3: both roles take a node out of its cluster before destroy-host deletes it."""

    def test_both_roles_use_the_shared_steps(self):
        import yaml
        for role in ("k3s_server", "k3s_agent"):
            tasks = yaml.safe_load((pathlib.Path(ROOT) / "roles" / role / "tasks" / "before-destroy.yml").read_text())
            self.assertEqual(tasks[0]["ansible.builtin.include_role"], {"name": "k3s_common", "tasks_from": "before-destroy"})

    def test_drains_then_deletes_on_the_first_server(self):
        import yaml
        tasks = yaml.safe_load((pathlib.Path(ROOT) / "roles" / "k3s_common" / "tasks" / "before-destroy.yml").read_text())
        block = next(t for t in tasks if "block" in t)["block"]
        cmds = [t["ansible.builtin.command"]["cmd"] for t in block if "ansible.builtin.command" in t]
        self.assertIn("get node", cmds[0])
        self.assertIn("drain", cmds[1])
        self.assertIn("--ignore-daemonsets", cmds[1])
        self.assertIn("delete node", cmds[2])
        for t in block:
            if "ansible.builtin.command" in t:
                self.assertEqual(t["delegate_to"], "{{ k3s_destroy_first }}")


KUBECONFIG = """apiVersion: v1
clusters:
- cluster:
    certificate-authority-data: Q0E=
    server: https://127.0.0.1:6443
  name: default
contexts:
- context:
    cluster: default
    user: default
  name: default
current-context: default
kind: Config
preferences: {}
users:
- name: default
  user:
    client-certificate-data: Q0VSVA==
    client-key-data: S0VZ
"""


class ApiAccess(Base):
    """K1.4: where this machine reaches the API, and the kubeconfig for it."""

    def address(self, hid, override=""):
        return k3s_filter.k3s_api_address(nc.network_config_inventory(self.configs), hid, override)

    def test_home_directly(self):
        self.cluster(network="home")
        self.assertEqual(self.address("home.k3s-a1"),
                         {"url": "https://192.168.1.30:6443", "how": "directly", "covered": True})

    def test_isolated_through_the_forward(self):
        self.cluster(expose=[{"port": 6443, "wan_port": 16443, "from": ["192.168.1.50"]}])
        self.assertEqual(self.address("lab.k3s-1"), {"url": "https://192.168.1.13:16443",
                                                     "how": "through the router's port forward", "covered": True})

    def test_isolated_without_a_forward(self):
        self.cluster()
        self.assertEqual(self.address("lab.k3s-1")["url"], "")

    def test_given(self):
        self.cluster()
        self.assertEqual(self.address("lab.k3s-1", "10.1.0.30"),
                         {"url": "https://10.1.0.30:6443", "how": "as given", "covered": True})
        self.assertFalse(self.address("lab.k3s-1", "10.200.0.1:443")["covered"])

    def test_reach_to_the_api_from_an_isolated_network(self):
        """A lab host (its postgres) may reach a home cluster's API, a port k3s_server is known to listen on."""
        self.cluster(network="home", server_settings={"api_port": 7443})
        web = next(h for h in self.configs["lab"]["hosts"] if h["type"] == "postgres")
        web["reach"] = [{"host": "home.k3s-1", "port": 7443}]
        web["uses"] = [{"host": "home.k3s-1", "port": 7443, "why": "kubectl"}]
        self.assertEqual(self.errors(), [])
        self.assertFalse([w for w in self.warnings() if "k3s-1" in w and "7443" in w])

    def test_kubeconfig(self):
        import yaml
        out = yaml.safe_load(k3s_filter.k3s_kubeconfig(KUBECONFIG, "https://192.168.1.13:16443", "lab-k3s-1"))
        self.assertEqual(out["clusters"], [{"cluster": {"certificate-authority-data": "Q0E=",
                                                        "server": "https://192.168.1.13:16443"}, "name": "lab-k3s-1"}])
        self.assertEqual(out["users"][0]["name"], "lab-k3s-1")
        self.assertEqual(out["users"][0]["user"]["client-key-data"], "S0VZ")
        self.assertEqual(out["contexts"], [{"name": "lab-k3s-1", "context": {"cluster": "lab-k3s-1", "user": "lab-k3s-1"}}])
        self.assertEqual(out["current-context"], "lab-k3s-1")
        with self.assertRaises(ValueError):
            k3s_filter.k3s_kubeconfig("kind: Config\n", "https://x", "y")

    @unittest.skipUnless((pathlib.Path(ROOT) / ".venv" / "bin" / "ansible-playbook").exists(), "needs .venv with Ansible")
    def test_playbook_parses(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        result = subprocess.run([str(pathlib.Path(ROOT) / ".venv" / "bin" / "ansible-playbook"), "--syntax-check",
                                 "playbooks/k3s-kubeconfig.yaml", "-e", "network=x", "-e", "host=y"],
                                cwd=ROOT, env=dict(env, ANSIBLE_CONFIG=str(pathlib.Path(ROOT) / "ansible.cfg")),
                                capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()


class Spark(Base):
    """What a k3s cluster ships for Spark drivers that name it
    (docs/plans/SPARK.md, phase 5, story 5.2)."""

    def driver(self, name="batch", ip="10.1.0.42", network="lab", **settings):
        entry = {"name": name, "type": "spark_driver", "vm_id": 900 + int(ip.rsplit(".", 1)[1]), "ip": ip,
                 "settings": {"manager": "kubernetes", "cluster": "k3s-1", **settings}}
        self.configs[network]["hosts"].append(entry)
        return entry

    def node(self, hid):
        return k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)["spark"]

    def render(self, hid):
        node = k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(pathlib.Path(ROOT) / "roles" / "k3s_common" / "templates")),
                                 trim_blocks=True, keep_trailing_newline=True)
        env.filters["to_json"] = __import__("json").dumps
        return env.get_template("k3s.nix.j2").render(k3s=node, k3s_token_file="/etc/nixlab/k3s/token",
                                                     k3s_agent_token_file="/etc/nixlab/k3s/agent-token")

    def firewall(self, hid):
        return k3s_filter.k3s_node(nc.network_config_inventory(self.configs), hid)["firewall"]

    def test_no_driver(self):
        self.cluster()
        for hid in ("lab.k3s-1", "lab.k3s-a1"):
            spark = self.node(hid)
            self.assertEqual((spark["drivers"], spark["images"], spark["manifests"]), ([], [], []))
        text = self.render("lab.k3s-1")
        self.assertNotIn("sparkImage", text)
        self.assertNotIn("nixlab-spark", text)

    def test_a_driver(self):
        self.cluster()
        self.driver()
        self.assertEqual(self.errors(), [])
        spark = self.node("lab.k3s-1")
        self.assertEqual(spark["drivers"], [{"name": "batch", "ip": "10.1.0.42", "account": "nixlab-batch",
                                             "token": "nixlab-batch-token", "version": "4.0", "package": "spark_4_0",
                                             "s3": False}])
        self.assertEqual(spark["images"], [{"version": "4.0", "package": "spark_4_0", "s3": False}])
        # Executors are pods: no port of the nodes' is opened for them.
        self.assertEqual([r["name"] for r in self.firewall("lab.k3s-1")], ["k3s-kubelet", "k3s-flannel", "k3s-etcd"])

    def test_agents_run_executors_too(self):
        self.cluster()
        self.driver()
        spark = self.node("lab.k3s-a1")
        self.assertEqual(spark["images"], [{"version": "4.0", "package": "spark_4_0", "s3": False}])
        self.assertEqual(spark["manifests"], [], "only the first server ships the accounts")

    def test_a_server_without_pods_runs_none(self):
        self.cluster(server_settings={"workloads": False})
        self.driver()
        spark = self.node("lab.k3s-1")
        self.assertEqual(spark["images"], [])
        self.assertNotEqual(spark["manifests"], [], "it still ships the accounts")

    def test_an_image_per_version(self):
        self.cluster()
        self.driver()
        self.driver("adhoc", "10.1.0.43")
        self.driver("old", "10.1.0.44", version="3.5")
        spark = self.node("lab.k3s-a1")
        self.assertEqual([d["name"] for d in spark["drivers"]], ["adhoc", "batch", "old"])
        self.assertEqual(spark["images"], [{"version": "3.5", "package": "spark_3_5", "s3": False},
                                           {"version": "4.0", "package": "spark_4_0", "s3": False}])

    def test_s3_jars_where_a_driver_of_the_version_has_s3(self):
        # SPARK.md decision 19: only those images carry the AWS SDK.
        self.cluster()
        self.driver(s3={"endpoint": "https://s3.example.com", "bucket": "spark"})
        self.driver("adhoc", "10.1.0.43")
        self.driver("old", "10.1.0.44", version="3.5")
        spark = self.node("lab.k3s-a1")
        self.assertEqual([(i["version"], i["s3"]) for i in spark["images"]], [("3.5", False), ("4.0", True)])
        text = self.render("lab.k3s-a1")
        self.assertIn("services.k3s.images = [ (sparkImage { package = pkgs.spark_3_5; s3 = false; }) "
                      "(sparkImage { package = pkgs.spark_4_0; s3 = true; }) ];", text)
        self.assertIn("ln -s ${pkgs.callPackage ./spark-s3a.nix { inherit package; }} opt/spark/s3a", text)

    def test_only_its_own_drivers(self):
        self.cluster()
        self.add("lab", "k3s-x", "k3s_server", 932, "10.1.0.32")
        self.driver(cluster="k3s-x")
        self.assertEqual(self.node("lab.k3s-1")["drivers"], [])
        self.assertEqual([d["name"] for d in self.node("lab.k3s-x")["drivers"]], ["batch"])

    def test_the_accounts(self):
        self.cluster()
        self.driver()
        manifests = self.node("lab.k3s-1")["manifests"]
        kinds = [(m["kind"], m["metadata"]["name"]) for m in manifests]
        self.assertEqual(kinds, [("Namespace", "spark"), ("Role", "spark"), ("ServiceAccount", "spark"),
                                 ("RoleBinding", "spark"), ("ServiceAccount", "nixlab-batch"),
                                 ("Secret", "nixlab-batch-token"), ("RoleBinding", "nixlab-batch")])
        secret = manifests[5]
        self.assertEqual(secret["type"], "kubernetes.io/service-account-token")
        self.assertEqual(secret["metadata"]["annotations"], {"kubernetes.io/service-account.name": "nixlab-batch"})
        # The deploy finds a driver's objects by this label.
        for m in manifests[4:]:
            self.assertEqual(m["metadata"]["labels"]["nixlab.io/spark-driver"], "batch")
            self.assertEqual(m["metadata"]["namespace"], "spark")
        self.assertEqual(manifests[6]["subjects"], [{"kind": "ServiceAccount", "name": "nixlab-batch",
                                                    "namespace": "spark"}])
        self.assertEqual(manifests[1]["rules"][0]["resources"],
                         ["pods", "pods/log", "services", "configmaps", "persistentvolumeclaims"])

    def test_template(self):
        self.cluster()
        self.driver()
        server = self.render("lab.k3s-1")
        self.assertIn("services.k3s.images = [ (sparkImage { package = pkgs.spark_4_0; s3 = false; }) ];", server)
        self.assertIn('name = "nixlab/spark";', server)
        # Spark's home and examples where Spark's own images have them, for
        # --deploy-mode cluster from local:// (SPARK.md decision 17).
        self.assertIn("${package}/examples", server)
        self.assertIn('for f in ${sparkHome}/*; do ln -s "$f" opt/spark/; done', server)
        self.assertIn("services.k3s.manifests.nixlab-spark.content =", server)
        self.assertIn('"kubernetes.io/service-account.name": "nixlab-batch"', server)
        agent = self.render("lab.k3s-a1")
        self.assertIn("services.k3s.images = [ (sparkImage { package = pkgs.spark_4_0; s3 = false; }) ];", agent)
        self.assertNotIn("nixlab-spark.content", agent)



class SparkImageLinks(unittest.TestCase):
    """roles/k3s_common/tasks/spark-images.yml reads tmpfiles' rules, which
    quote their paths: the quote mustn't be taken as the link's name, or
    every link looks stale and is removed (found live in SPARK.md 5.5)."""

    def test_the_pattern_leaves_the_quote_out(self):
        import re
        import yaml
        tasks = yaml.safe_load((pathlib.Path(ROOT) / "roles" / "k3s_common" / "tasks" / "spark-images.yml").read_text())
        argv = next(t for t in tasks if t["name"].startswith("Read the Spark images"))["ansible.builtin.command"]["argv"]
        pattern = argv[2].replace("[^ ']*", "[^ ']*")
        rule = ("'L+' '/var/lib/rancher/k3s/agent/images/nixlab-spark-4.0.1.tar.zst' '-' '-' '-' '-' "
                "/nix/store/x-nixlab-spark-4.0.1.tar.zst")
        self.assertEqual(re.findall(pattern, rule), ["/var/lib/rancher/k3s/agent/images/nixlab-spark-4.0.1.tar.zst"])

    def test_missing_links_are_put_back(self):
        text = (pathlib.Path(ROOT) / "roles" / "k3s_common" / "tasks" / "spark-images.yml").read_text()
        self.assertIn("systemd-tmpfiles, --create, --prefix=/var/lib/rancher/k3s/agent/images", text)
