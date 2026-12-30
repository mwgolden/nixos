"""Tests for moving a host to another network (docs/plans/completed/MOVE-HOST.md):
the change to the network files in plugins/filter/network_move.py.
(test_move.py is the template move's.)

    .venv/bin/python -m unittest discover -s tests -p test_move_host.py
"""

import copy
import importlib.util
import os
import pathlib
import subprocess
import unittest

import yaml

from test_network_config import TEMPLATE_IP, TEMPLATE_VM_ID, network_config as nc

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
TRANSIT = ROOT / "networks" / "examples" / "test-transit"

spec = importlib.util.spec_from_file_location("network_move", ROOT / "plugins" / "filter" / "network_move.py")
nm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nm)

BASE = {p.stem: yaml.safe_load(p.read_text()) for p in list(FIXTURES.glob("*.yaml")) + list(TRANSIT.glob("*.yaml"))}


def configs():
    """home and lab from the fixtures, and the test-transit pair: test and
    test2 attached to test-tgw, routing both ways."""
    return copy.deepcopy(BASE)


def errors(cfg):
    files = [{"file": n, "config": c} for n, c in sorted(cfg.items())]
    return nc.network_config_errors(files, TEMPLATE_VM_ID, TEMPLATE_IP)


def add(cfg, network, host):
    cfg[network]["hosts"].append(host)
    return host


def entry_ops(plan, key):
    return [c for c in plan["entry"] if c["path"][0] == key]


def groups(plan, group):
    return [c for c in plan["changes"] if c["group"] == group]


class Base(unittest.TestCase):
    def plan(self, cfg, host, dst, ip, **kw):
        self.assertEqual(errors(cfg), [], "the files a test starts from must be valid")
        return nm.move_plan(cfg, host, dst, ip, **kw)


class Refusals(Base):
    def refused(self, cfg, host, dst="test2", ip="10.9.2.50", **kw):
        return " ".join(self.plan(cfg, host, dst, ip, **kw)["refused"])

    def test_router(self):
        self.assertIn("way out", self.refused(configs(), "test.test-router"))

    def test_proxy(self):
        self.assertIn("decision 7", self.refused(configs(), "test.test-proxy"))

    def test_openbao(self):
        cfg = configs()
        add(cfg, "test", {"name": "bao", "type": "openbao", "vm_id": 905, "ip": "10.9.0.20",
                          "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
        self.assertIn("pin its identity", self.refused(cfg, "test.bao"))

    def test_transit_gateway_and_transit_target(self):
        self.assertIn("only host", self.refused(configs(), "test-tgw.test-tgw", dst="test"))
        self.assertIn("transit network", self.refused(configs(), "test.test-web", dst="test-tgw"))

    def test_core(self):
        cfg = configs()
        add(cfg, "home", {"name": "ws", "type": "webserver", "vm_id": 130, "ip": "192.168.1.30", "core": True})
        self.assertIn("home core", self.refused(cfg, "home.ws"))

    def test_same_and_unknown_network(self):
        self.assertIn("already on", self.refused(configs(), "test.test-web", dst="test", ip="10.9.0.50"))
        self.assertIn("no network", self.refused(configs(), "test.test-web", dst="nowhere"))

    def test_dmz_the_target_hasnt_got(self):
        self.assertIn("no DMZ", self.refused(configs(), "test.test-web", zone="dmz"))

    def test_no_address(self):
        self.assertIn("needs an address", self.refused(configs(), "test.test-web", ip=None))

    def test_cluster_node(self):
        cfg = configs()
        add(cfg, "test", {"name": "k1", "type": "k3s_server", "vm_id": 930, "ip": "10.9.0.30",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"}})
        add(cfg, "test", {"name": "a1", "type": "k3s_agent", "vm_id": 931, "ip": "10.9.0.31",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"}, "settings": {"cluster": "k1"}})
        self.assertIn("never spans networks", self.refused(cfg, "test.k1"))
        self.assertIn("never spans networks", self.refused(cfg, "test.a1"))

    def test_lone_first_node_moves(self):
        cfg = configs()
        add(cfg, "test", {"name": "k1", "type": "k3s_server", "vm_id": 930, "ip": "10.9.0.30",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"}})
        self.assertEqual(self.plan(cfg, "test.k1", "test2", "10.9.2.30")["refused"], [])

    def test_gitea_with_runners(self):
        cfg = configs()
        add(cfg, "test", {"name": "git", "type": "gitea", "vm_id": 932, "ip": "10.9.0.32",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"}})
        add(cfg, "test", {"name": "run", "type": "gitea_runner", "vm_id": 933, "ip": "10.9.0.33"})
        self.assertIn("test.run", self.refused(cfg, "test.git"))


class OwnEntry(Base):
    def test_address_and_kept_keys(self):
        plan = self.plan(configs(), "test.test-web", "test2", "10.9.2.50")
        self.assertEqual(plan["refused"] + plan["blockers"], [])
        self.assertIn({"op": "set", "path": ["ip"], "value": "10.9.2.50"}, plan["entry"])
        self.assertTrue(any("vm_id 902" in c["text"] for c in groups(plan, "kept")))

    def test_proxy_dropped_without_a_proxy(self):
        plan = self.plan(configs(), "test.test-web", "test2", "10.9.2.50")
        self.assertEqual(entry_ops(plan, "proxy"), [{"op": "delete", "path": ["proxy"]}])

    def test_proxy_kept_with_a_proxy(self):
        cfg = configs()
        add(cfg, "test", {"name": "web2", "type": "webserver", "vm_id": 934, "ip": "10.9.0.34",
                          "proxy": [{"name": "two", "port": 80}]})
        add(cfg, "test2", {"name": "p2", "type": "proxy", "vm_id": 935, "ip": "10.9.2.35"})
        plan = self.plan(cfg, "test.web2", "test2", "10.9.2.50")
        self.assertEqual(entry_ops(plan, "proxy"), [])
        self.assertTrue(any("two.test2.home.arpa" in c["text"] for c in plan["changes"]))

    def test_expose_kept_on_isolated_dropped_on_home(self):
        to_test = self.plan(configs(), "lab.postgres", "test", "10.9.0.50")
        self.assertEqual(entry_ops(to_test, "expose"), [])
        to_home = self.plan(configs(), "lab.postgres", "home", "192.168.1.50")
        self.assertEqual(entry_ops(to_home, "expose"), [{"op": "delete", "path": ["expose"]}])

    def test_aliases_only_between_home_networks(self):
        cfg = configs()
        add(cfg, "home", {"name": "ws", "type": "webserver", "vm_id": 130, "ip": "192.168.1.30",
                          "aliases": ["www"]})
        plan = self.plan(cfg, "home.ws", "lab", "10.1.0.50")
        self.assertEqual(entry_ops(plan, "aliases"), [{"op": "delete", "path": ["aliases"]}])

    def test_zone_back_to_lan(self):
        cfg = configs()
        cfg["test"]["network"]["dmz"] = {"bridge": "vmbr8", "cidr": "10.9.1.0/24", "gateway": "10.9.1.1"}
        add(cfg, "test", {"name": "edge", "type": "webserver", "vm_id": 936, "ip": "10.9.1.36", "zone": "dmz"})
        plan = self.plan(cfg, "test.edge", "test2", "10.9.2.50")
        self.assertEqual(entry_ops(plan, "zone"), [{"op": "delete", "path": ["zone"]}])


class OwnReach(Base):
    def lab_web(self, cfg, reach):
        return add(cfg, "lab", {"name": "web", "type": "webserver", "vm_id": 937, "ip": "10.1.0.37",
                                "reach": reach})

    def test_upstream_kept_on_a_network_with_the_same_upstream(self):
        cfg = configs()
        self.lab_web(cfg, [{"host": "home.gitea", "port": 3000}])
        plan = self.plan(cfg, "lab.web", "test", "10.9.0.50")
        self.assertEqual(entry_ops(plan, "reach"), [])

    def test_upstream_dropped_when_moving_onto_it(self):
        cfg = configs()
        self.lab_web(cfg, [{"host": "home.gitea", "port": 3000}])
        plan = self.plan(cfg, "lab.web", "home", "192.168.1.50")
        self.assertEqual(entry_ops(plan, "reach"), [{"op": "delete", "path": ["reach"]}])
        self.assertTrue(any("nothing stands between" in c["text"] for c in groups(plan, "dropped")))

    def test_transit_reach_dropped_on_the_far_side(self):
        # test2-web reaches test.test-proxy across test-tgw; moved onto test,
        # it's on the proxy's own network.
        plan = self.plan(configs(), "test2.test2-web", "test", "10.9.0.50")
        self.assertEqual(entry_ops(plan, "reach"), [{"op": "delete", "path": ["reach"]}])

    def test_transit_reach_dropped_without_a_gateway(self):
        cfg = configs()
        self.lab_web(cfg, [{"host": "home.gitea", "port": 3000}])
        add(cfg, "test", {"name": "site", "type": "webserver", "vm_id": 938, "ip": "10.9.0.38",
                          "reach": [{"host": "test2.test2-web", "port": 80}]})
        plan = self.plan(cfg, "test.site", "lab", "10.1.0.50")
        self.assertEqual(entry_ops(plan, "reach"), [{"op": "delete", "path": ["reach"]}])
        self.assertTrue(any("no rule can open" in c["text"] for c in groups(plan, "dropped")))


class OwnUses(Base):
    def test_rewritten_for_where_it_is(self):
        cfg = configs()
        add(cfg, "lab", {"name": "web", "type": "webserver", "vm_id": 937, "ip": "10.1.0.37",
                         "reach": [{"host": "home.gitea", "port": 3000}],
                         "uses": [{"host": "postgres", "port": 5432}, {"host": "home.gitea", "port": 3000}],
                         "uses_ignore": [{"host": "router", "why": "not really"}]})
        plan = self.plan(cfg, "lab.web", "home", "192.168.1.50")
        self.assertIn({"op": "set", "path": ["uses"],
                       "value": [{"host": "lab.postgres", "port": 5432}, {"host": "gitea", "port": 3000}]},
                      plan["entry"])
        self.assertIn({"op": "set", "path": ["uses_ignore"],
                       "value": [{"host": "lab.router", "why": "not really"}]}, plan["entry"])


class Runner(Base):
    def runner(self, cfg, settings=None):
        entry = {"name": "run", "type": "gitea_runner", "vm_id": 939, "ip": "10.9.0.39"}
        add(cfg, "test", {"name": "git", "type": "gitea", "vm_id": 932, "ip": "10.9.0.32",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"}})
        if settings:
            entry["settings"] = settings
        return add(cfg, "test", entry)

    def git2(self, cfg, name="git2", vm_id=940):
        add(cfg, "test2", {"name": name, "type": "gitea", "vm_id": vm_id, "ip": f"10.9.2.{vm_id - 900}",
                           "data_disk": {"size_gb": 20, "storage": "local-lvm"}})

    def test_no_gitea_on_the_target(self):
        cfg = configs()
        self.runner(cfg)
        self.assertIn("no gitea", " ".join(self.plan(cfg, "test.run", "test2", "10.9.2.50")["blockers"]))

    def test_named_gitea_cleared_and_the_only_one_used(self):
        cfg = configs()
        self.runner(cfg, {"gitea": "git"})
        self.git2(cfg)
        plan = self.plan(cfg, "test.run", "test2", "10.9.2.50")
        self.assertEqual(plan["blockers"], [])
        self.assertIn({"op": "delete", "path": ["settings", "gitea"]}, plan["entry"])

    def test_two_giteas_need_a_choice(self):
        cfg = configs()
        self.runner(cfg)
        self.git2(cfg)
        self.git2(cfg, "git3", 941)
        self.assertIn("more than one", " ".join(self.plan(cfg, "test.run", "test2", "10.9.2.50")["blockers"]))
        chosen = self.plan(cfg, "test.run", "test2", "10.9.2.50", gitea="git3")
        self.assertEqual(chosen["blockers"], [])
        self.assertIn({"op": "set", "path": ["settings", "gitea"], "value": "git3"}, chosen["entry"])


class OwnServices(Base):
    def jupyter(self, cfg, network, ip, connections):
        return add(cfg, network, {"name": "nb", "type": "jupyter", "vm_id": 942, "ip": ip,
                                  "data_disk": {"size_gb": 20, "storage": "local-lvm"},
                                  "settings": {"kernels": [{"name": "data", "packages": [], "connections": connections}]}})

    def test_rewritten(self):
        cfg = configs()
        self.jupyter(cfg, "home", "192.168.1.42", [{"host": "garage"}])
        plan = self.plan(cfg, "home.nb", "lab", "10.1.0.50")
        self.assertEqual(plan["blockers"], [])
        self.assertIn({"op": "set", "path": ["settings", "kernels", 0, "connections", 0, "host"],
                       "value": "home.garage"}, plan["entry"])

    def test_unreachable_is_a_blocker(self):
        cfg = configs()
        self.jupyter(cfg, "lab", "10.1.0.42", [{"host": "postgres", "user": "aw_analyst"}])
        plan = self.plan(cfg, "lab.nb", "test", "10.9.0.50")
        self.assertIn("can't reach lab.postgres", " ".join(plan["blockers"]))


class Others(Base):
    def api(self, cfg, **extra):
        """test.api, a webserver that test2's cli reaches across test-tgw."""
        add(cfg, "test", dict({"name": "api", "type": "webserver", "vm_id": 943, "ip": "10.9.0.43"}, **extra))
        return add(cfg, "test2", {"name": "cli", "type": "webserver", "vm_id": 944, "ip": "10.9.2.44",
                                  "reach": [{"host": "test.api", "port": 80}],
                                  "uses": [{"host": "test.api", "port": 80}]})

    def test_reach_and_uses_rewritten(self):
        cfg = configs()
        self.api(cfg)
        plan = self.plan(cfg, "test.api", "home", "192.168.1.50")
        self.assertIn({"op": "set", "path": ["hosts", 2, "reach"], "value": [{"host": "home.api", "port": 80}]},
                      plan["files"]["test2"])
        self.assertIn({"op": "set", "path": ["hosts", 2, "uses"], "value": [{"host": "home.api", "port": 80}]},
                      plan["files"]["test2"])
        self.assertEqual(plan["blockers"], [])
        self.assertEqual(errors(nm.moved_configs(cfg, plan)), [])

    def test_reach_dropped_when_nothing_opens_it(self):
        cfg = configs()
        self.api(cfg)
        plan = self.plan(cfg, "test.api", "lab", "10.1.0.50")
        self.assertIn({"op": "delete", "path": ["hosts", 2, "reach"]}, plan["files"]["test2"])
        # cli's use of it is left unopened, which blocks deploying cli, not the move.
        self.assertTrue(any("blocks deploying test2.cli" in c["text"] for c in groups(plan, "check")))
        self.assertEqual(plan["blockers"], [])

    def test_dmz_reach_on_the_source_dropped(self):
        cfg = configs()
        cfg["lab"]["network"]["dmz"] = {"bridge": "vmbr8", "cidr": "10.1.1.0/24", "gateway": "10.1.1.1"}
        add(cfg, "lab", {"name": "edge", "type": "webserver", "vm_id": 945, "ip": "10.1.1.45", "zone": "dmz",
                         "reach": [{"host": "postgres", "port": 5432}]})
        plan = self.plan(cfg, "lab.postgres", "test", "10.9.0.50")
        lab = plan["files"]["lab"]
        self.assertIn({"op": "delete", "path": ["hosts", 2, "reach"]}, lab)

    def test_service_reference_rewritten(self):
        cfg = configs()
        add(cfg, "home", {"name": "nb", "type": "jupyter", "vm_id": 942, "ip": "192.168.1.42",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"},
                          "settings": {"kernels": [{"name": "data", "packages": [],
                                                    "connections": [{"host": "garage"}]}]}})
        plan = self.plan(cfg, "home.garage", "lab", "10.1.0.50")
        self.assertIn({"op": "set", "path": ["hosts", 3, "settings", "kernels", 0, "connections", 0, "host"],
                       "value": "lab.garage"}, plan["files"]["home"])
        # garage's login was read from home's store; on lab it's put in by hand.
        self.assertTrue(any("by hand" in c["text"] and "GARAGE_SECRET_ACCESS_KEY" in c["text"]
                            for c in groups(plan, "login")))

    def test_service_consumer_that_couldnt_reach_it(self):
        cfg = configs()
        add(cfg, "lab", {"name": "nb", "type": "jupyter", "vm_id": 942, "ip": "10.1.0.42",
                         "data_disk": {"size_gb": 20, "storage": "local-lvm"},
                         "settings": {"kernels": [{"name": "data", "packages": [],
                                                   "connections": [{"host": "postgres", "user": "aw_analyst"}]}]}})
        plan = self.plan(cfg, "lab.postgres", "test", "10.9.0.50")
        self.assertIn("lab.nb couldn't reach postgres on test", " ".join(plan["blockers"]))

    def test_login_back_in_the_store(self):
        cfg = configs()
        add(cfg, "lab", {"name": "nb", "type": "jupyter", "vm_id": 942, "ip": "10.1.0.42",
                         "data_disk": {"size_gb": 20, "storage": "local-lvm"},
                         "reach": [{"host": "home.garage", "port": 3900}],
                         "uses": [{"host": "home.garage", "port": 3900}],
                         "settings": {"kernels": [{"name": "data", "packages": [],
                                                   "connections": [{"host": "home.garage"}]}]}})
        plan = self.plan(cfg, "lab.nb", "home", "192.168.1.50")
        self.assertIn({"op": "set", "path": ["settings", "kernels", 0, "connections", 0, "host"], "value": "garage"},
                      plan["entry"])
        self.assertTrue(any("no longer used" in c["text"] for c in groups(plan, "login")))

    def test_app_settings_and_layout(self):
        plan = self.plan(configs(), "test.test-web", "test2", "10.9.2.50")
        self.assertEqual(plan["app_settings"], {"from": "test/test-web.yaml", "to": "test2/test-web.yaml"})
        self.assertEqual(plan["layout"], {"network": "test", "host": "test-web"})
        self.assertEqual(plan["new_id"], "test2.test-web")


class Offers(Base):
    def test_own_use_across_the_gateway(self):
        cfg = configs()
        add(cfg, "test", {"name": "api", "type": "webserver", "vm_id": 943, "ip": "10.9.0.43",
                          "uses": [{"host": "test-web", "port": 80}]})
        plan = self.plan(cfg, "test.api", "test2", "10.9.2.50")
        self.assertEqual([o["id"] for o in plan["offers"]], ["test2.api->test.test-web:80/tcp"])
        self.assertIn({"op": "append", "path": ["reach"], "value": {"host": "test.test-web", "port": 80}},
                      plan["entry"])
        self.assertEqual(plan["blockers"], [])
        self.assertEqual(errors(nm.moved_configs(cfg, plan)), [])

    def test_declining_an_own_use_blocks(self):
        cfg = configs()
        add(cfg, "test", {"name": "api", "type": "webserver", "vm_id": 943, "ip": "10.9.0.43",
                          "uses": [{"host": "test-web", "port": 80}]})
        plan = self.plan(cfg, "test.api", "test2", "10.9.2.50", declined=["test2.api->test.test-web:80/tcp"])
        self.assertIn("stops the move-host run", " ".join(plan["blockers"]))
        self.assertFalse([c for c in plan["entry"] if c["op"] == "append"])

    def test_expose_offered_on_the_target(self):
        cfg = configs()
        cfg["home"]["hosts"][0]["uses"] = [{"host": "garage", "port": 3900}]
        plan = self.plan(cfg, "home.garage", "lab", "10.1.0.50")
        self.assertIn({"op": "append", "path": ["expose"], "value": {"port": 3900, "from": ["home.webserver"]}},
                      plan["entry"])
        self.assertEqual(errors(nm.moved_configs(cfg, plan)), [])

    def test_own_use_nothing_can_open(self):
        cfg = configs()
        add(cfg, "test", {"name": "api", "type": "webserver", "vm_id": 943, "ip": "10.9.0.43",
                          "uses": [{"host": "test-web", "port": 80}]})
        plan = self.plan(cfg, "test.api", "lab", "10.1.0.50")
        self.assertIn("nothing can open it", " ".join(plan["blockers"]))


class Detected(Base):
    def test_listed_to_check(self):
        cfg = configs()
        add(cfg, "lab", {"name": "web", "type": "webserver", "vm_id": 937, "ip": "10.1.0.37",
                         "reach": [{"host": "home.gitea", "port": 3000}]})
        plan = self.plan(cfg, "home.gitea", "test", "10.9.0.50")
        self.assertTrue(any("doesn't declare uses: home.gitea" in c["text"] for c in groups(plan, "check")))


def vm(vmid=902, name="test-web", tags="nixlab;net-test;type-webserver"):
    return {"vmid": vmid, "name": name, "config": {"tags": tags}}


class State(unittest.TestCase):
    def state(self, vms, source="test", network="test2"):
        return nm.move_host_state(vms, 902, "test-web", source, network)

    def test_a_move(self):
        self.assertEqual(self.state([vm()])["state"], "move")

    def test_missing_vm_is_not_a_move(self):
        found = self.state([vm(vmid=903, name="test-proxy")])
        self.assertEqual(found["state"], "stop")
        self.assertIn("isn't a move", found["message"])
        self.assertIn("deploy-host.yaml -e network=test2 -e host=test-web", found["message"])

    def test_wrong_name(self):
        found = self.state([vm(name="other")])
        self.assertEqual(found["state"], "stop")
        self.assertIn("qm set 902 --name test-web", found["message"])

    def test_already_moved_is_a_redeploy(self):
        self.assertEqual(self.state([vm(tags="nixlab;net-test2")])["state"], "redeploy")

    def test_tagged_elsewhere(self):
        found = self.state([vm(tags="nixlab;net-lab")])
        self.assertEqual(found["state"], "stop")
        self.assertIn("-e from=lab", found["message"])

    def test_untagged(self):
        self.assertIn("no network tag", self.state([vm(tags="")])["message"])

    def test_tags_outside_config(self):
        self.assertEqual(self.state([{"vmid": "902", "name": "test-web", "tags": "net-test"}])["state"], "move")


class Lock(unittest.TestCase):
    def test_needs_the_source_network(self):
        self.assertIn("nixlab_lock_also=lab", nm.move_host_lock_error("lab", "home", ""))
        self.assertIn("nixlab_lock_also=lab", nm.move_host_lock_error("lab", "home", "shared"))
        self.assertEqual(nm.move_host_lock_error("lab", "home", "shared, lab"), "")

    def test_without_locks(self):
        self.assertEqual(nm.move_host_lock_error("lab", "home", "", lock="false"), "")

    @unittest.skipUnless((ROOT / ".venv" / "bin" / "ansible-playbook").exists(), "needs .venv with Ansible")
    def test_the_playbook_stops_before_reading_anything(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROXMOX_")}
        run = subprocess.run([str(ROOT / ".venv" / "bin" / "ansible-playbook"), "playbooks/move-host.yaml",
                              # Names no real network has, so its lock never meets a real run's.
                              "-e", "from=movetest-a", "-e", "network=movetest-b", "-e", "host=x"],
                             cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("Run with -e nixlab_lock_also=movetest-a", run.stdout)
        self.assertNotIn("Load and check the network files", run.stdout)


class Secrets(unittest.TestCase):
    def test_names(self):
        self.assertEqual(nm.move_secret_names({"name": "web", "type": "webserver"}), [])
        self.assertEqual(nm.move_secret_names({"name": "git", "type": "gitea"}), ["git"])
        self.assertEqual(nm.move_secret_names({"name": "pg", "type": "postgres"}), ["pg", "pg-users"])
        self.assertEqual(nm.move_secret_names({"name": "mq", "type": "rabbitmq"}), ["mq", "mq-users"])

    def decide(self, source, target):
        return nm.move_secrets(source, target, "pg", "lab", "home")

    def test_copy_when_the_target_has_none(self):
        found = self.decide({"A": "1"}, {})
        self.assertEqual((found["action"], found["keys"]), ("copy", ["A"]))
        self.assertIn("secrets/home/pg.env", found["message"])

    def test_same(self):
        self.assertEqual(self.decide({"A": "1"}, {"A": "1"})["action"], "same")

    def test_differ_names_keys_never_values(self):
        found = self.decide({"A": "secret1", "B": "x"}, {"A": "secret2", "B": "x", "C": "y"})
        self.assertEqual((found["action"], found["keys"]), ("differ", ["A", "C"]))
        self.assertNotIn("secret", found["message"].replace("Secrets are", ""))
        self.assertIn("Nothing was changed", found["message"])

    def test_only_the_target_or_neither(self):
        self.assertEqual(self.decide({}, {"A": "1"})["action"], "keep")
        self.assertEqual(self.decide({}, {})["action"], "none")


class SecretsTasks(unittest.TestCase):
    """playbooks/tasks/move-host-secrets.yml reads both sides without making
    anything, and never writes the source."""

    def setUp(self):
        self.tasks = yaml.safe_load((ROOT / "playbooks" / "tasks" / "move-host-secrets.yml").read_text())

    def test_reads_make_nothing(self):
        reads = [t for t in self.tasks if t.get("ansible.builtin.include_role", {}).get("name") == "host_secrets"]
        self.assertEqual(len(reads), 2)
        for t in reads:
            self.assertEqual(t["vars"]["host_secrets_spec"], {})
            self.assertFalse(t["vars"]["host_secrets_required"])

    def test_writes_only_the_target_and_never_over_a_file(self):
        copy_block = next(t for t in self.tasks if "block" in t)
        writes = [t for t in copy_block["block"] if "ansible.builtin.copy" in t]
        self.assertEqual(len(writes), 1)
        self.assertIn("secrets/{{ network }}/", writes[0]["ansible.builtin.copy"]["dest"])
        self.assertFalse(writes[0]["ansible.builtin.copy"]["force"])
        self.assertTrue(writes[0]["no_log"])

    def test_the_playbook_copies_only_for_a_move(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "move-host.yaml").read_text())
        task = next(t for t in plays[0]["tasks"] if t.get("ansible.builtin.include_tasks") == "tasks/move-host-secrets.yml")
        self.assertEqual(task["when"], "move_state.state == 'move'")


class FollowUps(Base):
    def followups(self, cfg, host, dst, ip):
        plan = self.plan(cfg, host, dst, ip)
        after = nc.network_config_inventory(nm.moved_configs(cfg, plan))
        return nm.move_followups(after, plan["new_id"], plan["src"])

    def test_routers_and_proxies(self):
        found = self.followups(configs(), "test.test-web", "test2", "10.9.2.50")
        self.assertEqual([f["host"] for f in found], ["test2.test2-router", "test.test-router", "test.test-proxy"])
        self.assertEqual(found[0]["command"], "ansible-playbook playbooks/deploy-host.yaml -e network=test2 "
                                              "-e host=test2-router")

    def test_hosts_that_use_it(self):
        cfg = configs()
        add(cfg, "home", {"name": "nb", "type": "jupyter", "vm_id": 942, "ip": "192.168.1.42",
                          "data_disk": {"size_gb": 20, "storage": "local-lvm"},
                          "settings": {"kernels": [{"name": "data", "packages": [],
                                                    "connections": [{"host": "garage"}]}]}})
        found = self.followups(cfg, "home.garage", "lab", "10.1.0.50")
        self.assertEqual([f["host"] for f in found], ["lab.router", "home.nb"])
        self.assertIn("old address", found[1]["why"])


class Playbooks(unittest.TestCase):
    def test_follow_ups_only_with_the_flag(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "move-host.yaml").read_text())
        add_host = next(t for t in plays[2]["tasks"] if t.get("name") == "Add the follow-up deploys")
        self.assertEqual(add_host["when"], "follow_ups | default(false) | bool")
        self.assertEqual(plays[3]["hosts"], "nixlab_followups")

    def test_deploy_host_says_when_it_is_a_move(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "deploy-host.yaml").read_text())
        task = next(t for t in plays[0]["tasks"] if t.get("name") == "Say when this is a move")
        self.assertIn("move-host.yaml", task["ansible.builtin.debug"]["msg"])
        self.assertIn("vm_tagged_networks", task["vars"]["deploy_host_tagged"])


class AddressSwitch(unittest.TestCase):
    """roles/nixos_base/tasks/switch.yml: a VM still on the address
    first-address.py set at boot gets its new one without a reboot (found
    live, M6.1)."""

    def task(self):
        tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "switch.yml").read_text())
        block = next(t for t in tasks if t.get("name") == "Switch to NixOS configuration and move the VM")["block"]
        return next(t for t in block if t.get("name") == "Switch to NixOS configuration in the background")

    def test_applies_the_address_after_the_switch(self):
        task = self.task()
        argv = task["ansible.builtin.command"]["argv"]
        self.assertIn("'nixos-rebuild', 'switch']", argv)
        self.assertIn("+ nixos_base_nixpkgs_args", argv)
        script = task["vars"]["nixos_base_switch_then_address"]
        self.assertLess(script.index('"$@"'), script.index("systemctl restart network-addresses-ens18"))
        self.assertIn("ip -4 addr flush dev ens18", script)
        self.assertIn('exit "$rc"', script)
        self.assertEqual(task["environment"]["NIXLAB_IP"], "{{ final.ip }}")
        self.assertEqual((task["async"], task["poll"]), (300, 0))

    def test_only_when_the_address_is_missing(self):
        script = self.task()["vars"]["nixos_base_switch_then_address"]
        self.assertIn('! ip -4 -o addr show dev ens18 | grep -q " inet $NIXLAB_IP/"', script)

    def test_the_script_runs_the_switch_and_keeps_its_status(self):
        """The script as sh runs it, with stand-ins for the VM's commands."""
        import tempfile
        script = self.task()["vars"]["nixos_base_switch_then_address"]
        with tempfile.TemporaryDirectory() as tmp:
            log = pathlib.Path(tmp) / "log"
            for name, body in (("ip", 'echo "ip $*" >> "$LOG"; [ "$1 $2" = "-4 -o" ] && echo "2: ens18 inet 10.0.0.5/24"; exit 0'),
                               ("systemctl", 'echo "systemctl $*" >> "$LOG"'), ("resolvconf", 'echo "resolvconf $*" >> "$LOG"')):
                (pathlib.Path(tmp) / name).write_text(f"#!/bin/sh\n{body}\n")
                (pathlib.Path(tmp) / name).chmod(0o755)
            env = {"PATH": f"{tmp}:/usr/bin:/bin", "LOG": str(log), "NIXLAB_IP": "10.0.0.9", "NIXLAB_GATEWAY": "10.0.0.1"}
            # Without the unit (a stand-in path that isn't there): only the switch runs.
            run = subprocess.run(["/bin/sh", "-c", script, "nixlab-switch", "sh", "-c", "exit 3"], env=env)
            self.assertEqual(run.returncode, 3)
            self.assertFalse(log.exists())


class SuggestIp(unittest.TestCase):
    def test_first_free_outside_dhcp(self):
        cfg = configs()
        self.assertEqual(nm.move_suggest_ip(cfg, "test2"), "10.9.2.10")
        add(cfg, "test2", {"name": "x", "type": "webserver", "vm_id": 950, "ip": "10.9.2.10"})
        self.assertEqual(nm.move_suggest_ip(cfg, "test2"), "10.9.2.12")  # .11 is test2-web

    def test_no_dmz(self):
        self.assertIsNone(nm.move_suggest_ip(configs(), "test2", "dmz"))


if __name__ == "__main__":
    unittest.main()
