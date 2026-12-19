"""Tests for deploying a network's hosts in parallel
(docs/plans/completed/PARALLEL-DEPLOY.md).

    .venv/bin/python -m unittest discover -s tests
"""

import copy
import importlib.util
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
spec = importlib.util.spec_from_file_location(
    "network_config", ROOT / "plugins" / "filter" / "network_config.py")
nc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nc)

BASE = {p.stem: yaml.safe_load(p.read_text()) for p in FIXTURES.glob("*.yaml")}


def fake(hosts, network="net"):
    """An inventory with only what the order needs: (name, type) pairs in
    file order, on one network."""
    return {"hosts": {f"{network}.{n}": {"id": f"{network}.{n}", "type": t, "network": {"name": network}}
                      for n, t in hosts}}


def needs(*pairs, network="net"):
    """Ordering edges: (host, host it depends on) by name."""
    return [{"from": f"{network}.{a}", "to": f"{network}.{b}", "order": True} for a, b in pairs]


def ids(lists, network="net"):
    """Host IDs back to bare names, for short expectations."""
    return [[h.removeprefix(network + ".") for h in batch] for batch in lists]


def tasks_in(path):
    """Every task in a tasks file, blocks opened up."""
    out = []

    def walk(items):
        for t in items or []:
            if not isinstance(t, dict):
                continue
            out.append(t)
            for key in ("block", "rescue", "always"):
                walk(t.get(key))

    walk(yaml.safe_load(path.read_text()))
    return out


class KnownHostsTasks(unittest.TestCase):
    """Hosts deployed together run each task at the same time. The
    known_hosts module rewrites the whole file, so two at once can undo
    each other's removals: every one in a deploy must run one host at a
    time."""

    DEPLOY_ROLES = ("nixos_base", "host_deploy", "proxmox_vm", "host_secrets")

    def test_known_hosts_tasks_are_throttled(self):
        found = []
        for role in self.DEPLOY_ROLES:
            for path in sorted((ROOT / "roles" / role / "tasks").glob("*.yml")):
                for t in tasks_in(path):
                    if "ansible.builtin.known_hosts" in t or "known_hosts" in t:
                        found.append((path.relative_to(ROOT), t.get("name"), t.get("throttle")))
        self.assertGreaterEqual(len(found), 3)
        for path, name, throttle in found:
            with self.subTest(task=f"{path}: {name}"):
                self.assertEqual(throttle, 1)


class LoopedIncludes(unittest.TestCase):
    """Ansible runs an include once for all the hosts whose loop item is the
    same, in the order the first of them listed it. With hosts deployed
    together, a shared item (the old template's address in placement.yml)
    then ran before a host's own items: in the first parallel home deploy,
    ws and gitea tried 192.168.1.10 before their own addresses. A looped
    include in a deploy role must make its items its host's own."""

    def test_items_carry_the_host(self):
        found = []
        for role in KnownHostsTasks.DEPLOY_ROLES:
            for path in sorted((ROOT / "roles" / role / "tasks").glob("*.yml")):
                for t in tasks_in(path):
                    include = next((k for k in t if k.split(".")[-1] in ("include_tasks", "include_role")), None)
                    if include and ("loop" in t or "with_items" in t):
                        found.append((path.relative_to(ROOT), t.get("name"), str(t.get("loop", t.get("with_items")))))
        self.assertTrue(found)
        for path, name, loop in found:
            with self.subTest(task=f"{path}: {name}"):
                self.assertIn("inventory_hostname", loop)


class Levels(unittest.TestCase):
    def test_independent_hosts_share_a_level(self):
        inv = fake([("a", "webserver"), ("b", "nats"), ("c", "postgres")])
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "net", 3, [])["levels"]), [["a", "b", "c"]])

    def test_router_then_openbao_each_alone(self):
        # Wherever the file lists them.
        inv = fake([("web", "webserver"), ("bao", "openbao"), ("db", "postgres"), ("router", "router")])
        got = nc.network_config_deploy_batches(inv, "net", 3, [])
        self.assertEqual(ids(got["levels"]), [["router"], ["bao"], ["web", "db"]])

    def test_a_host_waits_for_what_it_depends_on(self):
        inv = fake([("runner", "gitea_runner"), ("gitea", "gitea"), ("web", "webserver"), ("app", "nats")])
        rel = needs(("runner", "gitea"), ("app", "runner"))
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "net", 3, rel)["levels"]),
                         [["gitea", "web"], ["runner"], ["app"]])

    def test_first_level_after_all_its_dependencies(self):
        inv = fake([("a", "webserver"), ("b", "webserver"), ("c", "webserver"), ("d", "webserver")])
        rel = needs(("b", "a"), ("c", "b"), ("d", "a"))
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "net", 3, rel)["levels"]),
                         [["a"], ["b", "d"], ["c"]])

    def test_file_order_within_a_level(self):
        inv = fake([("z", "webserver"), ("y", "webserver"), ("x", "webserver")])
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "net", 3, [])["levels"]), [["z", "y", "x"]])

    def test_a_cycle_goes_one_at_a_time(self):
        # a and b wait on each other, c waits on a: each alone, in file
        # order, as network_config_deploy_order does it.
        inv = fake([("free", "webserver"), ("a", "webserver"), ("b", "webserver"), ("c", "webserver")])
        rel = needs(("a", "b"), ("b", "a"), ("c", "a"))
        got = nc.network_config_deploy_batches(inv, "net", 3, rel)
        self.assertEqual(ids(got["levels"]), [["free"], ["a"], ["b"], ["c"]])
        self.assertEqual(got["order"], nc.network_config_deploy_order(inv, "net", rel))

    def test_other_networks_are_ignored(self):
        inv = fake([("a", "webserver"), ("b", "webserver")])
        inv["hosts"].update(fake([("x", "postgres")], network="other")["hosts"])
        rel = [{"from": "net.a", "to": "other.x", "order": True}]
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "net", 3, rel)["levels"]), [["a", "b"]])

    def test_edges_that_dont_order_are_ignored(self):
        inv = fake([("proxy", "proxy"), ("web", "webserver")])
        rel = [{"from": "net.proxy", "to": "net.web", "order": False}]
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "net", 3, rel)["levels"]), [["proxy", "web"]])

    def test_from_the_network_files(self):
        # The runner's edge to its gitea comes from host_relations.
        cfg = copy.deepcopy(BASE)
        cfg["lab"]["hosts"] += [{"name": "runner", "type": "gitea_runner", "vm_id": 132, "ip": "10.1.0.32"},
                                {"name": "gitea", "type": "gitea", "vm_id": 131, "ip": "10.1.0.31"}]
        inv = nc.network_config_inventory(cfg)
        self.assertEqual(ids(nc.network_config_deploy_batches(inv, "lab", 3)["levels"], "lab"),
                         [["router"], ["postgres", "gitea"], ["runner"]])


class Batches(unittest.TestCase):
    INV = fake([("router", "router")] + [(f"h{i}", "webserver") for i in range(1, 8)] + [("last", "nats")])
    REL = needs(("last", "h1"))

    def test_cut_at_the_cap_and_never_across_levels(self):
        got = nc.network_config_deploy_batches(self.INV, "net", 3, self.REL)
        self.assertEqual(ids(got["batches"]), [["router"], ["h1", "h2", "h3"], ["h4", "h5", "h6"], ["h7"], ["last"]])
        self.assertEqual(got["sizes"], [1, 3, 3, 1, 1])
        self.assertEqual(got["order"], [h for b in got["batches"] for h in b])

    def test_the_cap_above_a_level(self):
        got = nc.network_config_deploy_batches(self.INV, "net", 8, self.REL)
        self.assertEqual(got["sizes"], [1, 7, 1])

    def test_one_at_a_time_is_todays_order(self):
        got = nc.network_config_deploy_batches(self.INV, "net", 1, self.REL)
        self.assertEqual(got["order"], nc.network_config_deploy_order(self.INV, "net", self.REL))
        self.assertEqual(got["sizes"], [1] * 9)

    def test_one_at_a_time_from_the_network_files(self):
        inv = nc.network_config_inventory(copy.deepcopy(BASE))
        for network in ("home", "lab"):
            with self.subTest(network=network):
                self.assertEqual(nc.network_config_deploy_batches(inv, network, 1)["order"],
                                 nc.network_config_deploy_order(inv, network))

    def test_parallel_as_a_string(self):
        # Extra vars arrive as strings.
        self.assertEqual(nc.network_config_deploy_batches(self.INV, "net", "3", self.REL)["sizes"], [1, 3, 3, 1, 1])

    def test_no_hosts(self):
        self.assertEqual(nc.network_config_deploy_batches(self.INV, "empty", 3, []),
                         {"levels": [], "batches": [], "sizes": [], "order": []})


class ParallelValue(unittest.TestCase):
    def test_accepted(self):
        for value in (1, 3, 8, "1", " 8 "):
            with self.subTest(value=value):
                self.assertEqual(nc.deploy_parallel_error(value), "")

    def test_refused(self):
        for value in (0, 9, -1, "", "two", "2.5", 2.5, None, True, [3]):
            with self.subTest(value=value):
                self.assertIn("from 1 to 8", nc.deploy_parallel_error(value))


class DeployNetworkPlaybook(unittest.TestCase):
    """The parts of playbooks/deploy-network.yaml that run hosts in
    batches; tests/test_parallel_deploy.py's filter tests cover the plan."""

    def setUp(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "deploy-network.yaml").read_text())
        self.first = plays[0]
        self.deploy = next(p for p in plays if p.get("hosts") == "nixlab_deploy")

    def test_value_checked_before_anything_changes(self):
        names = [t.get("name") for t in self.first["tasks"]]
        self.assertLess(names.index("Check deploy_parallel"),
                        names.index("Compare the network with Proxmox, and prune if asked"))

    def test_batches_from_the_plan(self):
        self.assertIn("deploy_plan.sizes", self.deploy["serial"])
        self.assertEqual(self.deploy["order"], "inventory")

    def test_one_default_everywhere(self):
        # The playbook's, the UI's and DEPLOY_PARALLEL_DEFAULT agree, and so
        # do the limits (decision 5 of the plan: 3).
        import re
        n = nc.DEPLOY_PARALLEL_DEFAULT
        self.assertEqual(n, 3)
        text = (ROOT / "playbooks" / "deploy-network.yaml").read_text()
        self.assertEqual(set(re.findall(r"deploy_parallel \| default\((\d+)\)", text)), {str(n)})
        app = (ROOT / "ui" / "web" / "src" / "App.tsx").read_text()
        self.assertIn(f"const DEPLOY_PARALLEL_DEFAULT = {n};", app)
        self.assertIn(f"const DEPLOY_PARALLEL_MAX = {nc.DEPLOY_PARALLEL_MAX};", app)
        import sys
        sys.path.insert(0, str(ROOT))  # for ui.server, wherever the tests run from
        from ui.server.runs import ACTIONS
        self.assertEqual(ACTIONS["deploy-network"][2]["parallel"][1:], (1, nc.DEPLOY_PARALLEL_MAX))

    def test_a_failure_lets_the_batch_finish(self):
        self.assertNotIn("any_errors_fatal", self.deploy)
        self.assertNotIn("max_fail_percentage", self.deploy)
        last = self.deploy["tasks"][-1]
        self.assertTrue(last["any_errors_fatal"])
        self.assertIn("ansible_play_hosts_all | difference(ansible_play_hosts)", last["vars"]["failed_hosts"])


if __name__ == "__main__":
    unittest.main()
