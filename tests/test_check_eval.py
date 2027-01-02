"""F13.1: scripts/check-eval.sh's stub network (docs/plans/completed/NIXOS-TEMPLATES.md,
3.9). The evaluation itself needs Nix, so it isn't run here; these tests
keep its inputs whole: a valid network with one host of every type, and
facts for what the playbook can't learn."""

import importlib.util
import pathlib
import subprocess
import unittest

import yaml

from site_fixture import BUILD_ADDRESS, TEMPLATES

ROOT = pathlib.Path(__file__).resolve().parent.parent
EVAL = ROOT / "scripts" / "check-eval"
spec = importlib.util.spec_from_file_location("network_config", ROOT / "plugins" / "filter" / "network_config.py")
nc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nc)


def stub_files():
    return [{"file": p.stem, "config": yaml.safe_load(p.read_text())}
            for p in sorted(EVAL.glob("eval*.yaml"))]


class StubNetwork(unittest.TestCase):

    def test_one_host_of_every_type(self):
        # A new host type needs a stub host here, or check-eval.sh skips it.
        # The transit gateway is in eval-transit, the only kind of network
        # it can be on.
        types = [h["type"] for f in stub_files() if f["file"] in ("eval", "eval-transit")
                 for h in f["config"]["hosts"]]
        self.assertEqual(sorted(set(types)), sorted(nc.HOST_TYPES))
        # A second stub of a type, for what only it renders (a Spark driver
        # on Kubernetes, docs/plans/SPARK.md phase 5), gets its own folder.
        seconds = sorted({t for t in types if types.count(t) > 1})
        self.assertEqual(seconds, ["spark_driver"])
        self.assertTrue(all(types.count(t) == 2 for t in seconds))
        playbook = (ROOT / "playbooks" / "check-eval.yaml").read_text()
        self.assertIn("else '-' ~ vm.name", playbook)

    def test_check_eval_copies_every_stub_file(self):
        script = (ROOT / "scripts" / "check-eval.sh").read_text()
        for f in stub_files():
            self.assertIn(f"scripts/check-eval/{f['file']}.yaml", script)

    def test_every_type_has_a_configuration(self):
        for host_type in nc.HOST_TYPES:
            self.assertTrue((ROOT / "roles" / host_type / "files" / "configuration.nix").is_file(), host_type)

    def test_valid(self):
        # With the stub's application settings, which check-eval.sh copies
        # beside the network files (a Connect driver needs a core cap).
        self.assertEqual(nc.network_config_errors(stub_files(), TEMPLATES, BUILD_ADDRESS,
                                                  app_settings=nc.app_settings_load(EVAL)), [])
        self.assertIn('cp -r scripts/check-eval/app-settings "$work/net/app-settings"',
                      (ROOT / "scripts" / "check-eval.sh").read_text())

    def test_never_deployed_ids(self):
        # Nowhere near the IDs real networks, templates or scratch VMs use.
        for f in stub_files():
            self.assertTrue(all(9900 < h["vm_id"] < 10000 for h in f["config"]["hosts"]), f["file"])


class Files(unittest.TestCase):

    def test_facts_parse(self):
        facts = yaml.safe_load((EVAL / "facts.yml").read_text())
        for name in ("final", "nixos_base_ssh_trust", "nixos_base_pki", "nixos_base_bao_store"):
            self.assertIn(name, facts)

    def test_ui_host_stand_ins(self):
        # Every value ui-host/configuration.nix.j2 uses.
        import jinja2
        import jinja2.meta
        used = jinja2.meta.find_undeclared_variables(
            jinja2.Environment().parse((ROOT / "ui-host" / "configuration.nix.j2").read_text()))
        given = yaml.safe_load((EVAL / "ui-host.yml").read_text())
        self.assertEqual(sorted(used - set(given)), [])

    def test_script_parses(self):
        script = ROOT / "scripts" / "check-eval.sh"
        self.assertTrue(script.stat().st_mode & 0o111)
        subprocess.run(["bash", "-n", str(script)], check=True)

    def test_usage(self):
        found = subprocess.run([str(ROOT / "scripts" / "check-eval.sh"), "--bogus"], capture_output=True, text=True)
        self.assertEqual(found.returncode, 2)
        self.assertIn("Usage: scripts/check-eval.sh", found.stderr)


if __name__ == "__main__":
    unittest.main()
