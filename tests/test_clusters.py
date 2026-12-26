"""Tests for the cluster model (docs/plans/NEW-ROLES-DEVELOPMENT.md, F1):
join: and cluster:, the rules every cluster shares, host_cluster and
cluster_addresses, and the edges to a cluster's first node.

They use made-up types, so they hold whatever real cluster types exist.

    .venv/bin/python -m unittest discover -s tests
"""

import unittest
from unittest import mock

from test_dmz import DMZ
from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc

TEMPLATES = {"default": "old",
             "templates": {"old": {"vm_id": TEMPLATE_VM_ID, "release": "26.05"},
                           "new": {"vm_id": 112, "release": "26.11"}}}


def voters(nodes):
    return [n for n in nodes if n.get("type") == "fake_first"]


RULES = {"fake_first": {"members": ("fake_member",), "cluster_wide": ("cidr",), "voters": voters,
                        "two_voters": "error", "why": "joins its fake cluster", "port": ("port", 7000),
                        "rolling": "peers"}}
TYPES = nc.HOST_TYPES + ("fake_first", "fake_member")


class Base(unittest.TestCase):
    def setUp(self):
        patches = [mock.patch.object(nc, "CLUSTER_RULES", RULES), mock.patch.object(nc, "HOST_TYPES", TYPES)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.files = load_networks()
        self.configs = {f["file"]: f["config"] for f in self.files}
        self.next_id = 920

    def node(self, name, kind="fake_first", network="home", **settings):
        ip = {"home": f"192.168.1.{self.next_id - 800}", "lab": f"10.1.0.{self.next_id - 800}"}[network]
        entry = {"name": name, "type": kind, "vm_id": self.next_id, "ip": ip}
        if settings:
            entry["settings"] = settings
        self.next_id += 1
        self.configs[network]["hosts"].append(entry)
        return entry

    def cluster(self, network="home"):
        """A first node, two peers and a member."""
        self.node("c1", network=network, port=7100)
        self.node("c2", network=network, join="c1")
        self.node("c3", network=network, join="c1")
        self.node("m1", "fake_member", network=network, cluster="c1")

    def errors(self, templates=TEMPLATE_VM_ID):
        return nc.network_config_errors(self.files, templates, TEMPLATE_IP)

    def warnings(self, templates=TEMPLATE_VM_ID):
        return nc.network_config_warnings(self.files, templates, TEMPLATE_IP)

    def inventory(self):
        return nc.network_config_inventory(self.configs)

    def assertError(self, text, templates=TEMPLATE_VM_ID):
        found = self.errors(templates)
        self.assertTrue(any(text in e for e in found), f"no error with {text!r} in {found}")


class Validation(Base):
    def test_a_valid_cluster(self):
        self.cluster()
        self.assertEqual(self.errors(), [])
        self.assertFalse([w for w in self.warnings() if "voting" in w])

    def test_join_names_a_host_here(self):
        self.node("c1")
        self.node("c2", join="nowhere")
        self.assertError("settings.join is 'nowhere', which isn't a host on network home")

    def test_join_never_crosses_networks(self):
        self.node("c1")
        self.node("c2", join="lab.c1")
        self.assertError("a cluster is on one network")

    def test_join_names_a_first_node_type(self):
        self.node("m1", "fake_member", cluster="gitea")
        self.assertError("it must name a host of type fake_first")

    def test_join_names_the_first_node_not_a_peer(self):
        self.node("c1")
        self.node("c2", join="c1")
        self.node("c3", join="c2")
        self.assertError("which itself joins c1. Name the cluster's first node instead")

    def test_a_member_names_its_cluster(self):
        self.node("c1")
        self.node("m1", "fake_member")
        self.assertError("settings.cluster must name the first node")

    def test_one_zone(self):
        self.configs["lab"]["network"]["dmz"] = dict(DMZ)
        self.cluster(network="lab")
        next(h for h in self.configs["lab"]["hosts"] if h["name"] == "c3").update(zone="dmz", ip="10.1.1.30")
        self.assertError("it is in zone dmz, but its cluster's first node, c1, is in lan")

    def test_one_release(self):
        self.cluster()
        next(h for h in self.configs["home"]["hosts"] if h["name"] == "m1")["template"] = "new"
        self.assertError("its template is release 26.11, but its cluster's first node, c1, is on 26.05", TEMPLATES)

    def test_cluster_wide_settings_only_on_the_first_node(self):
        self.node("c1", cidr="10.42.0.0/16")
        self.node("c2", join="c1", cidr="10.42.0.0/16")
        self.assertError("settings.cidr is set for the whole cluster on its first node, c1")

    def test_two_voters(self):
        self.node("c1")
        self.node("c2", join="c1")
        self.assertError("two voting nodes (c1, c2)")

    def test_two_voters_can_be_a_warning(self):
        rules = {"fake_first": dict(RULES["fake_first"], two_voters="warn")}
        with mock.patch.object(nc, "CLUSTER_RULES", rules):
            self.node("c1")
            self.node("c2", join="c1")
            self.assertEqual(self.errors(), [])
            self.assertTrue(any("two voting nodes" in w for w in self.warnings()))

    def test_even_voters_warn(self):
        self.cluster()
        self.node("c4", join="c1")
        self.assertEqual(self.errors(), [])
        self.assertTrue(any("4 voting nodes" in w for w in self.warnings()))

    def test_other_types_ignore_join(self):
        """join: means nothing to a type in no cluster; its schema refuses it."""
        self.assertEqual(nc._cluster_roles("webserver"), ([], []))


class Inventory(Base):
    def test_host_cluster(self):
        self.cluster()
        inv = self.inventory()
        want = {"first": "home.c1", "peers": ["home.c2", "home.c3"], "members": ["home.m1"],
                "nodes": ["home.c1", "home.c2", "home.c3", "home.m1"],
                "addresses": ["192.168.1.120", "192.168.1.121", "192.168.1.122", "192.168.1.123"]}
        for hid in want["nodes"]:
            with self.subTest(host=hid):
                self.assertEqual(nc.host_cluster(inv, hid), want)
        self.assertIsNone(nc.host_cluster(inv, "home.gitea"))

    def test_cluster_addresses(self):
        self.cluster()
        inv = self.inventory()
        self.assertEqual(nc.cluster_addresses(inv, "home.c2", kinds=("fake_first",), without_self=True),
                         ["192.168.1.120", "192.168.1.122"])
        self.assertEqual(nc.cluster_addresses(inv, "home.gitea"), [])

    def test_edges_to_the_first_node(self):
        self.cluster()
        edges = [e for e in nc.host_relations(self.inventory()) if e["source"] == "cluster"]
        self.assertEqual([(e["from"], e["to"], e["port"], e["order"]) for e in edges],
                         [("home.c2", "home.c1", 7100, True), ("home.c3", "home.c1", 7100, True),
                          ("home.m1", "home.c1", 7100, True)])
        self.assertEqual(edges[0]["why"], "joins its fake cluster")
        self.assertEqual(edges[0]["where"], "networks/home.yaml: host c2, settings.join")
        self.assertEqual(edges[2]["where"], "networks/home.yaml: host m1, settings.cluster")

    def test_the_first_node_deploys_first(self):
        self.node("c2", join="c1")
        self.node("m1", "fake_member", cluster="c1")
        self.node("c1")
        order = nc.network_config_deploy_order(self.inventory(), "home")
        self.assertLess(order.index("home.c1"), order.index("home.c2"))
        self.assertLess(order.index("home.c1"), order.index("home.m1"))


class Rolling(Base):
    """F4: a cluster's nodes deploy one at a time."""

    def rolling(self):
        return [(e["from"], e["to"], e["why"], e["order"]) for e in nc.host_relations(self.inventory())
                if e["source"] == "rolling"]

    def test_peers_go_one_after_another(self):
        self.cluster()
        self.assertEqual(self.rolling(), [("home.c2", "home.c1", "restarts after c1", True),
                                          ("home.c3", "home.c2", "restarts after c2", True)])

    def test_all_includes_members(self):
        rules = {"fake_first": dict(RULES["fake_first"], rolling="all")}
        with mock.patch.object(nc, "CLUSTER_RULES", rules):
            self.cluster()
            self.assertEqual([r[:2] for r in self.rolling()],
                             [("home.c2", "home.c1"), ("home.c3", "home.c2"), ("home.m1", "home.c3")])

    def test_none_without_rolling(self):
        rules = {"fake_first": dict(RULES["fake_first"], rolling=None)}
        with mock.patch.object(nc, "CLUSTER_RULES", rules):
            self.cluster()
            self.assertEqual(self.rolling(), [])

    def test_never_two_at_once(self):
        self.cluster()
        levels = nc.network_config_deploy_batches(self.inventory(), "home", parallel=3)["levels"]
        where = {hid: i for i, level in enumerate(levels) for hid in level}
        self.assertLess(where["home.c1"], where["home.c2"])
        self.assertLess(where["home.c2"], where["home.c3"])
        # The member only waits for the first node, so it may go with c2.
        self.assertEqual(where["home.m1"], where["home.c2"])

    def test_not_secret_readers(self):
        """A rolling edge isn't a reader: c3 doesn't read c2's secrets."""
        self.cluster()
        self.assertEqual(nc.host_secrets_readers(self.inventory(), "home.c2"), [])


class RestartHook(unittest.TestCase):
    """F4: switch.yml waits on a type's safe-to-restart.yml before any switch."""

    def test_before_every_switch(self):
        import yaml
        from test_network_config import ROOT
        tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "switch.yml").read_text())
        names = [t.get("name") for t in tasks]
        hook = next(i for i, n in enumerate(names) if n and n.startswith("Wait until") and "may restart" in n)
        for switch in ("Switch to NixOS configuration", "Switch to the system the move built",
                       "Switch to NixOS configuration and move the VM"):
            self.assertLess(hook, names.index(switch), switch)
        self.assertGreater(hook, names.index("Stop after the build"))
        when = tasks[hook]["when"]
        self.assertIn("not (force | default(false) | bool)", when)
        self.assertIn("not ansible_check_mode", when)
        self.assertEqual(tasks[hook]["ansible.builtin.include_role"]["tasks_from"], "safe-to-restart")


class DestroyHook(unittest.TestCase):
    """F5: destroy-host refuses a first node others use, and runs a type's
    before-destroy.yml, before deleting anything."""

    def tasks(self):
        import yaml
        from test_network_config import ROOT
        return yaml.safe_load((ROOT / "playbooks" / "destroy-host.yaml").read_text())[0]["tasks"]

    def test_order(self):
        names = [t.get("name") for t in self.tasks()]
        refuse = names.index("Refuse a cluster's first node while others use it")
        hook = next(i for i, n in enumerate(names) if n and n.startswith("Take ") and "out of what" in n)
        inventory = names.index("Add the VM and its router to the inventory")
        delete = names.index("Delete the VM")
        self.assertLess(refuse, inventory)
        self.assertLess(inventory, hook)
        self.assertLess(hook, delete)

    def test_the_hook_stops_unless_forced(self):
        hook = next(t for t in self.tasks() if (t.get("name") or "").startswith("Take "))
        self.assertIn("before-destroy.yml') is file", hook["when"])
        self.assertEqual(hook["block"][0]["ansible.builtin.include_role"]["tasks_from"], "before-destroy")
        stop = hook["rescue"][0]
        self.assertEqual(stop["when"], "not (force | default(false) | bool)")
        self.assertIn("nothing was deleted", stop["ansible.builtin.fail"]["msg"])

    def test_the_first_node_comes_too(self):
        add = next(t for t in self.tasks() if t.get("name") == "Add the VM and its router to the inventory")
        self.assertIn("destroy_first", add["loop"])
        self.assertIn("host_cluster(destroy_vm.id)", add["vars"]["destroy_first"])


if __name__ == "__main__":
    unittest.main()
