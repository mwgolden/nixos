"""state-version.nix (docs/plans/NIXOS-TEMPLATES.md, 3.4; stories F7.1-F7.3):
written once with the template's release, or 26.05 on a VM from before the
file; never overwritten; a VM without it that isn't on 26.05 stops.

    .venv/bin/python -m unittest discover -s tests -p test_state_version.py
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
import nixos_templates as nt  # noqa: E402

ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"


class Filters(unittest.TestCase):
    def test_the_file(self):
        text = nt.state_version_nix("26.11")
        self.assertIn('{ system.stateVersion = "26.11"; }', text)
        self.assertTrue(all(line.startswith("#") for line in text.splitlines()[:-1]))
        with self.assertRaises(ValueError):
            nt.state_version_nix("26.06")

    def test_actions(self):
        self.assertEqual(nt.state_version_action(True, "")["action"], "keep")
        self.assertEqual(nt.state_version_action(True, "27.05.20270601.abcdef0 (X)")["action"], "keep")
        written = nt.state_version_action(False, "26.05.20260918.cf9d2fb (Yarara)")
        self.assertEqual((written["action"], written["value"]), ("write", "26.05"))
        for version in ("26.11.20261201.abcdef0 (Z)", "", "garbage"):
            with self.subTest(version=version):
                stop = nt.state_version_action(False, version)
                self.assertEqual(stop["action"], "stop")
                self.assertIn("state-version.nix is missing", stop["message"])
                self.assertIn("Nothing was changed", stop["message"])


class Verify(unittest.TestCase):
    """F7.5: verify reports a stateVersion newer than the release."""

    def test_problems(self):
        file = nt.state_version_nix("26.05")
        self.assertEqual(nt.state_version_problem(file, "26.05.20260918.cf9d2fb (Yarara)"), "")
        self.assertEqual(nt.state_version_problem(file, "26.11.20261201.abcdef0 (Z)"), "")  # moved forward
        newer = nt.state_version_problem(nt.state_version_nix("26.11"), "26.05.20260918.cf9d2fb (Yarara)")
        self.assertIn("stateVersion 26.11 is newer than the release it runs, 26.05", newer)
        self.assertIn("missing", nt.state_version_problem(None, "26.05.x"))
        self.assertIn("doesn't set", nt.state_version_problem("{ }", "26.05.x"))
        self.assertIn("isn't a NixOS release", nt.state_version_problem('{ system.stateVersion = "26.06"; }',
                                                                         "26.05.x"))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class Task(unittest.TestCase):
    """roles/nixos_base/tasks/state-version.yml in a play on localhost,
    with a stand-in nixos-version on PATH."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.etc = self.dir / "etc-nixos"
        self.etc.mkdir()
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        (self.dir / "play.yaml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [{"ansible.builtin.include_role": {"name": "nixos_base", "tasks_from": "state-version"}}]}]))

    def run_task(self, nixos_version="26.05.20260918.cf9d2fb (Yarara)"):
        stub = self.bin / "nixos-version"
        stub.write_text(f"#!/bin/sh\necho '{nixos_version}'\n")
        stub.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"),
                   PATH=f"{self.bin}:{env['PATH']}")
        return subprocess.run([str(ANSIBLE_PLAYBOOK), str(self.dir / "play.yaml"), "-e",
                               json.dumps({"nixos_base_state_version_dir": str(self.etc)})],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_written_when_missing_then_left_alone(self):
        result = self.run_task()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        path = self.etc / "state-version.nix"
        self.assertEqual(path.read_text(), nt.state_version_nix("26.05"))
        again = self.run_task()
        self.assertEqual(again.returncode, 0, again.stdout[-3000:])
        self.assertIn("changed=0", again.stdout)

    def test_an_existing_file_is_kept_whatever_it_says(self):
        path = self.etc / "state-version.nix"
        path.write_text('{ system.stateVersion = "25.11"; }\n')
        result = self.run_task(nixos_version="26.11.20261201.abcdef0 (Z)")
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(path.read_text(), '{ system.stateVersion = "25.11"; }\n')

    def test_missing_on_another_release_stops_without_writing(self):
        result = self.run_task(nixos_version="26.11.20261201.abcdef0 (Z)")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("can't be known", result.stdout)
        self.assertFalse((self.etc / "state-version.nix").exists())


def names(tasks):
    return [t.get("name", "") for t in tasks]


class Wiring(unittest.TestCase):
    def test_nixos_base_writes_it_before_common_nix(self):
        tasks = yaml.safe_load((ROOT / "roles" / "nixos_base" / "tasks" / "main.yml").read_text())
        order = names(tasks)
        state = next(i for i, t in enumerate(tasks)
                     if (t.get("ansible.builtin.include_tasks") or "") == "state-version.yml")
        self.assertLess(state, order.index("Install common NixOS configuration"))

    def test_ui_host_writes_it_before_common_nix(self):
        plays = yaml.safe_load((ROOT / "playbooks" / "ui-host.yaml").read_text())
        tasks = next(p["tasks"] for p in plays if any(
            (t.get("ansible.builtin.include_role") or {}).get("tasks_from") == "state-version"
            for t in p.get("tasks") or []))
        order = names(tasks)
        self.assertLess(order.index("Make sure the machine records its stateVersion"),
                        order.index("Install the shared NixOS configuration"))

    def test_common_nix_imports_it_and_sets_nothing_itself(self):
        # F7.4: the value is the machine's, in state-version.nix.
        text = (ROOT / "modules" / "common.nix").read_text()
        code = "\n".join(line.split("#")[0] for line in text.splitlines())
        self.assertIn("./state-version.nix", code)
        self.assertNotIn("stateVersion", code)

    def test_install_nix_writes_the_templates_release_before_installing(self):
        plays = yaml.safe_load((ROOT / "proxmox" / "scripts" / "install-nix.yaml").read_text())
        tasks = [t for p in plays for t in p.get("tasks") or []]
        order = names(tasks)
        task = tasks[order.index("Record the release as the stateVersion")]
        self.assertEqual(task["ansible.builtin.copy"]["dest"], "/mnt/etc/nixos/state-version.nix")
        self.assertEqual(task["ansible.builtin.copy"]["content"], "{{ nixlab_tpl.release | state_version_nix }}")
        self.assertLess(order.index("Record the release as the stateVersion"), order.index("Install NixOS"))


if __name__ == "__main__":
    unittest.main()
