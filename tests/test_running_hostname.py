"""The running host name (docs/plans/NEW-ROLES-DEVELOPMENT.md, F9): a
switch writes /etc/hostname, and nixos_base's switch.yml then sets the
kernel's name to it, which otherwise stays the template's until a reboot.

The task's own script runs here against temporary files.

    .venv/bin/python -m unittest discover -s tests -p test_running_hostname.py
"""

import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SWITCH = ROOT / "roles" / "nixos_base" / "tasks" / "switch.yml"


def tasks():
    return yaml.safe_load(SWITCH.read_text())


def task(name):
    return next(t for t in tasks() if t.get("name") == name)


class Script(unittest.TestCase):
    def run_it(self, configured, running):
        with tempfile.TemporaryDirectory() as tmp:
            etc, kernel = pathlib.Path(tmp) / "hostname", pathlib.Path(tmp) / "kernel"
            etc.write_text(configured)
            kernel.write_text(running)
            t = task("Use the configured host name now")
            env = dict(os.environ, **{k: str({"/etc/hostname": etc, "/proc/sys/kernel/hostname": kernel}[v])
                                      for k, v in t["environment"].items()})
            result = subprocess.run(["bash", "-c", t["ansible.builtin.shell"]["cmd"]], env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout, kernel.read_text()

    def test_sets_the_configured_name(self):
        out, kernel = self.run_it("test-k3s-1\n", "nixos\n")
        self.assertEqual(kernel, "test-k3s-1")
        self.assertIn("changed from nixos to test-k3s-1", out)

    def test_leaves_the_right_name(self):
        out, kernel = self.run_it("web\n", "web\n")
        self.assertEqual((out, kernel), ("", "web\n"))

    def test_leaves_it_without_a_configured_name(self):
        out, kernel = self.run_it("\n", "nixos\n")
        self.assertEqual((out, kernel), ("", "nixos\n"))


class Placement(unittest.TestCase):
    def test_after_the_switch_and_before_the_notes(self):
        names = [t.get("name") for t in tasks()]
        here = names.index("Use the configured host name now")
        self.assertLess(names.index("Switch to NixOS configuration"), here)
        self.assertLess(names.index("Wait for the switch to finish"), here)
        self.assertLess(here, names.index("Record the VM's address and DNS name in its Proxmox notes"))

    def test_changed_only_when_it_changes(self):
        t = task("Use the configured host name now")
        self.assertEqual(t["changed_when"], "'changed' in nixos_base_running_hostname.stdout")
        self.assertEqual(t["when"], "not ansible_check_mode")

    def test_verify_warns_about_a_wrong_name(self):
        text = (ROOT / "roles" / "network_verify" / "tasks" / "main.yml").read_text()
        self.assertIn("cmd: uname -n", text)
        self.assertIn("Warn about a running host name that isn't the host's", text)


if __name__ == "__main__":
    unittest.main()
