"""roles/nixos_base/tasks/template-check.yml (story F8.2): reads
nixpkgs.json and nixos-version on the VM and branches only on
template_deploy_action. Runs the task file on localhost with a stand-in
nixos-version and a scratch /etc/nixos.

    .venv/bin/python -m unittest discover -s tests -p test_template_check.py
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
REV = "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"
WANTED = {"name": "nixos-2605", "release": "26.05", "vm_id": 110, "vm_name": "nixos-template",
          "nixpkgs": {"branch": "nixos-26.05", "rev": REV, "narHash": "sha256-x", "date": "2026-09-18"}}


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TemplateCheck(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.etc = self.dir / "etc-nixos"
        self.etc.mkdir()
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.out = self.dir / "out.json"
        (self.dir / "play.yaml").write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [
                {"ansible.builtin.include_role": {"name": "nixos_base", "tasks_from": "template-check"}},
                {"ansible.builtin.copy": {"dest": str(self.out),
                                          "content": "{{ nixos_base_template_action | to_json }}"}},
            ]}]))

    def run_check(self, version="26.05.20260918.cf9d2fb (Yarara)", recorded=None, new_clone=False):
        if recorded is not None:
            (self.etc / "nixpkgs.json").write_text(json.dumps(recorded))
        stub = self.bin / "nixos-version"
        stub.write_text(f"#!/bin/sh\necho '{version}'\n")
        stub.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"), PATH=f"{self.bin}:{env['PATH']}")
        variables = {"vm": {"name": "nats", "template": None}, "nixos_base_template_wanted": WANTED,
                     "nixos_base_new_clone": new_clone, "nixos_base_state_version_dir": str(self.etc),
                     "ansible_become": False}
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(self.dir / "play.yaml"), "-e", json.dumps(variables)],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        return result, (json.loads(self.out.read_text()) if self.out.exists() else None)

    def test_a_vm_from_before_is_adopted(self):
        result, action = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(action["action"], "adopt")
        self.assertIn("nats: Adopting the VM as nixos-2605", result.stdout)

    def test_a_new_clone_is_pinned(self):
        result, action = self.run_check(new_clone=True)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(action["action"], "pin")

    def test_same_pin_carries_on(self):
        recorded = {"template": "nixos-2605", "release": "26.05", "rev": REV, "narHash": "sha256-x",
                    "date": "2026-09-18"}
        result, action = self.run_check(recorded=recorded)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(action["action"], "deploy")

    def test_same_pin_other_name_retags(self):
        recorded = {"template": "old-name", "release": "26.05", "rev": REV, "date": "2026-09-18"}
        result, action = self.run_check(recorded=recorded)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(action["action"], "retag")

    def test_stops_on_another_release(self):
        result, action = self.run_check(recorded={"template": "nixos-2511", "release": "25.11", "rev": "a" * 40,
                                                  "date": "2025-12-01"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(action)
        self.assertIn("nats: The VM runs 25.11 (nixos-2511)", result.stdout)
        self.assertIn("Nothing was changed", result.stdout)

    def test_stops_without_a_record_on_another_release(self):
        result, action = self.run_check(version="25.11.20250601.abcdef0 (Xantusia)")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Adopt it on a 25.11 template first", result.stdout)

    def test_stops_for_an_update(self):
        result, _ = self.run_check(recorded={"template": "nixos-2605", "release": "26.05", "rev": "a" * 40,
                                             "date": "2026-08-01"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("-e nixos_update=true", result.stdout)


if __name__ == "__main__":
    unittest.main()
