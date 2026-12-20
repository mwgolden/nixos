"""core: true, the home core's protection (docs/plans/HOME-CORE.md, 6.4).

    .venv/bin/python -m unittest tests.test_core

The playbook tests run the real destroy playbooks against a made-up
network, coretest, that no VM is tagged for, from a temporary folder
named with -e network_config_dir, with an empty Proxmox token and in check
mode, and only test refusals that come before anything reads Proxmox.
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
sys.path.insert(0, str(ROOT))

from ui.server.networks import load_filter  # noqa: E402

nc = load_filter(ROOT, "network_config")


def coretest(core=True, network_type=None):
    """The fixture home network renamed coretest, its gitea host core."""
    doc = yaml.safe_load((FIXTURES / "home.yaml").read_text())
    doc["network"]["name"] = "coretest"
    if network_type:
        doc["network"]["type"] = network_type
    for host in doc["hosts"]:
        if host["name"] == "gitea":
            host["core"] = core
    return doc


class TestChecks(unittest.TestCase):
    def errors(self, doc):
        return nc.network_config_errors([{"file": "coretest", "config": doc}])

    def test_core_on_home(self):
        self.assertEqual(self.errors(coretest()), [])
        inventory = nc.network_config_inventory({"coretest": coretest()})
        self.assertTrue(inventory["hosts"]["coretest.gitea"]["core"])
        self.assertFalse(inventory["hosts"]["coretest.webserver"]["core"])

    def test_must_be_a_boolean(self):
        self.assertTrue(any("core must be true or false" in e for e in self.errors(coretest(core="yes"))))

    def test_home_networks_only(self):
        lab = yaml.safe_load((FIXTURES / "lab.yaml").read_text())
        lab["hosts"][1]["core"] = True
        home = yaml.safe_load((FIXTURES / "home.yaml").read_text())
        errors = nc.network_config_errors([{"file": "home", "config": home}, {"file": "lab", "config": lab}])
        self.assertTrue(any("core is only for hosts on a home network" in e for e in errors), errors)


class TestExample(unittest.TestCase):
    """networks/examples/home-core.yaml, the default home network."""

    def setUp(self):
        self.doc = yaml.safe_load((ROOT / "networks" / "examples" / "home-core.yaml").read_text())
        vars_ = yaml.safe_load((ROOT / "proxmox" / "vars.yaml").read_text())
        self.template = (vars_["template_vm_id"], vars_["template_ip"])

    def test_validates_on_its_own(self):
        files = [{"file": "home", "config": self.doc}]
        self.assertEqual(nc.network_config_errors(files, *self.template), [])
        self.assertEqual(nc.network_config_warnings(files, *self.template), [])

    def test_openbao_and_gitea_are_core(self):
        inventory = nc.network_config_inventory({"home": self.doc})
        self.assertEqual(sorted(h["name"] for h in inventory["hosts"].values() if h["core"]), ["gitea", "openbao"])
        self.assertEqual(inventory["hosts"]["home.openbao"]["type"], "openbao")

    def test_reserves_an_address_for_the_ui(self):
        self.assertEqual(len(self.doc["network"]["reserved"]), 1)
        ips = [h["ip"] for h in self.doc["hosts"]]
        self.assertNotIn(self.doc["network"]["reserved"][0], ips)


class TestReservedName(unittest.TestCase):
    def errors(self, name, domain=None):
        doc = coretest(core=False)
        doc["network"]["name"] = name
        if domain:
            doc["network"]["domain"] = domain
        return nc.network_config_errors([{"file": name, "config": doc}])

    def test_nixlab_is_reserved(self):
        self.assertTrue(any("can't be a network's name" in e for e in self.errors("nixlab")))

    def test_its_domain_is_too(self):
        self.assertTrue(any("web UI's machine's name" in e for e in self.errors("homey", "nixlab.home.arpa")))

    def test_others_are_fine(self):
        self.assertEqual(self.errors("nixlab-lab"), [])
        self.assertEqual(self.errors("sites"), [])

    def test_folder_names_are_reserved(self):
        self.assertTrue(any("site/ beside the network files" in e for e in self.errors("site")))
        self.assertTrue(any("app-settings/ beside" in e for e in self.errors("app-settings")))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestPlaybooks(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "coretest.yaml").write_text(yaml.safe_dump(coretest()))

    def play(self, playbook, *extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_", "PROXMOX_"))}
        env.update(ANSIBLE_NOCOLOR="1", PROXMOX_TOKEN_SECRET="")
        return subprocess.run([str(ANSIBLE_PLAYBOOK), f"playbooks/{playbook}", "--check",
                               "-e", f"network_config_dir={self.dir}", "-e", "network=coretest", *extra],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_destroy_network_refuses(self):
        result = self.play("destroy-network.yaml", "-e", "confirm_destroy=coretest")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("has core hosts (gitea)", result.stdout)
        self.assertNotIn("Look up VMs on the node", result.stdout)

    def test_destroy_host_asks_twice(self):
        result = self.play("destroy-host.yaml", "-e", "host=gitea", "-e", "confirm_destroy=gitea")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gitea is a core host of coretest", result.stdout)
        self.assertIn("-e confirm_core=gitea", result.stdout)


class TestUiChecks(unittest.TestCase):
    def setUp(self):
        from ui.server.locks import Locks
        from ui.server.networks import Networks
        from ui.server.runs import Runs
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "proxmox").mkdir()
        shutil.copy(ROOT / "proxmox" / "vars.yaml", self.dir / "proxmox")
        (self.dir / "plugins").symlink_to(ROOT / "plugins")
        (self.dir / "networks").mkdir()
        (self.dir / "networks" / "coretest.yaml").write_text(yaml.safe_dump(coretest()))
        self.networks = Networks(self.dir)
        self.runs = Runs(self.dir, self.networks, Locks(self.dir))

    def test_destroy_network_refused(self):
        from ui.server.runs import RunError
        with self.assertRaises(RunError) as caught:
            self.runs.check("destroy-network", network="coretest", confirm="coretest")
        self.assertIn("core hosts (gitea)", str(caught.exception))

    def test_destroy_core_host_needs_its_own_phrase(self):
        from ui.server.runs import RunError
        with self.assertRaises(RunError) as caught:
            self.runs.check("destroy-host", network="coretest", host="gitea", confirm="gitea")
        self.assertIn("type 'core gitea'", str(caught.exception))
        _, extra, _ = self.runs.check("destroy-host", network="coretest", host="gitea", confirm="core gitea")
        self.assertEqual((extra["confirm_destroy"], extra["confirm_core"]), ("gitea", "gitea"))
        _, extra, _ = self.runs.check("destroy-host", network="coretest", host="webserver", confirm="webserver")
        self.assertNotIn("confirm_core", extra)

    def test_diagram_says_which_are_core(self):
        hosts = {h["name"]: h["core"] for h in self.networks.diagram("coretest")["hosts"]}
        self.assertEqual((hosts["gitea"], hosts["webserver"]), (True, False))


if __name__ == "__main__":
    unittest.main()
