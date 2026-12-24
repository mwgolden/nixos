"""Tests for the run locks: plugins/callback/nixlab_lock.py and
playbooks/tasks/lock.yml.

    .venv/bin/python -m unittest discover -s tests

Each test runs ansible-playbook on a throwaway playbook in a temporary
directory, on localhost only, with that directory's own .locks/. Locks
held by "other runs" are held by the test process itself.
"""

import fcntl
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
sys.path.insert(0, str(ROOT / "plugins" / "callback"))

PLAYBOOK = """
- name: First play
  hosts: localhost
  gather_facts: false
  vars:
    nixlab_lock: {kind}
  tasks:
    - ansible.builtin.import_tasks: {root}/playbooks/tasks/lock.yml
    - name: Work
      ansible.builtin.debug:
        msg: "RAN {{{{ lookup('ansible.builtin.env', 'NIXLAB_RUN_ID') }}}}"

- name: Second play
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Still locked
      ansible.builtin.debug:
        msg: "SECOND"
"""


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class RunLock(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.locks = self.dir / ".locks"
        self.write_config(callback=True)
        self.held = []
        self.addCleanup(lambda: [os.close(fd) for fd in self.held])

    def write_config(self, callback):
        lines = ["[defaults]", "localhost_warning = false", "interpreter_python = auto_silent"]
        if callback:
            lines.append(f"callback_plugins = {ROOT / 'plugins' / 'callback'}")
        (self.dir / "ansible.cfg").write_text("\n".join(lines) + "\n")

    def run_play(self, kind="network", *extra):
        (self.dir / "play.yaml").write_text(PLAYBOOK.format(kind=kind, root=ROOT))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_CONFIG=str(self.dir / "ansible.cfg"), ANSIBLE_NOCOLOR="1",
                   NIXLAB_RUN_SOURCE="the tests")
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), "play.yaml", *extra], cwd=self.dir, env=env,
                                capture_output=True, text=True, timeout=120)
        return result.returncode, result.stdout + result.stderr

    def hold(self, name, mode=fcntl.LOCK_EX):
        self.locks.mkdir(exist_ok=True)
        fd = os.open(self.locks / name, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
        self.held.append(fd)
        return fd

    def fake_run(self, **record):
        """A run file as another run writes it, held like that run holds it."""
        name = f"run-{record.setdefault('id', 'f00')}.json"
        self.locks.mkdir(exist_ok=True)
        (self.locks / name).write_text(json.dumps({"pid": 4121, "host": "box", "locked": True,
                                                   "started": "2026-11-27T14:02:00+00:00", **record}))
        self.hold(name)

    def run_files(self):
        return sorted(p.name for p in self.locks.glob("run-*.json")) if self.locks.exists() else []

    def assertRan(self, result):
        rc, out = result
        self.assertEqual(rc, 0, out)
        self.assertIn("RAN ", out)
        self.assertIn("SECOND", out)

    def assertRefused(self, result, *fragments):
        rc, out = result
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("RAN ", out)
        for fragment in fragments:
            self.assertIn(fragment, out)

    def test_free(self):
        self.assertRan(self.run_play("network", "-e", "network=lab"))
        self.assertEqual(self.run_files(), [])  # removed at the end

    def test_network_busy(self):
        self.hold("lab.lock")
        self.assertRefused(self.run_play("network", "-e", "network=lab"),
                           "Network lab is busy", "nixlab_lock=false")

    def test_other_network_is_free(self):
        self.hold("lab.lock")
        self.assertRan(self.run_play("network", "-e", "network=home"))

    def test_names_the_holder(self):
        self.hold("lab.lock")
        self.fake_run(playbook="deploy-network.yaml", kind="network", network="lab", source="the app")
        self.assertRefused(self.run_play("network", "-e", "network=lab"),
                           "deploy-network.yaml for lab, started 14:02 from the app (pid 4121 on box)")

    def test_template_build_blocks_networks(self):
        self.hold("template.lock")
        self.assertRefused(self.run_play("network", "-e", "network=lab"), "The template is being built")

    def test_network_runs_block_the_template(self):
        self.hold("template.lock", fcntl.LOCK_SH)
        self.assertRefused(self.run_play("template"), "the template can't be rebuilt")

    def test_network_runs_share_the_template_lock(self):
        self.hold("template.lock", fcntl.LOCK_SH)
        self.assertRan(self.run_play("network", "-e", "network=home"))

    # F11.2: the iso kinds (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11).
    def test_iso_build_is_exclusive(self):
        self.hold("iso.lock", fcntl.LOCK_SH)
        self.assertRefused(self.run_play("iso"), "An ISO is being built, uploaded or used for a template build")

    def test_uploads_share(self):
        self.hold("iso.lock", fcntl.LOCK_SH)
        self.assertRan(self.run_play("iso-upload"))

    def test_upload_waits_for_a_build_or_clean_up(self):
        self.hold("iso.lock")
        self.assertRefused(self.run_play("iso-upload"), "An ISO is being built or cleaned up")

    def test_template_build_shares_the_isos(self):
        self.hold("iso.lock", fcntl.LOCK_SH)
        self.assertRan(self.run_play("template-build"))
        self.hold("template.lock", fcntl.LOCK_SH)
        self.assertRefused(self.run_play("template-build"), "the template can't be rebuilt")

    def test_an_iso_build_doesnt_stop_networks(self):
        self.hold("iso.lock")
        self.assertRan(self.run_play("network", "-e", "network=lab"))

    def test_template_alone(self):
        self.assertRan(self.run_play("template"))

    def test_skip(self):
        self.hold("lab.lock")
        self.assertRan(self.run_play("network", "-e", "network=lab", "-e", "nixlab_lock=false"))

    def test_without_the_plugin(self):
        self.write_config(callback=False)
        self.assertRefused(self.run_play("network", "-e", "network=lab"), "did not run")

    def test_no_network_given(self):
        # Left to the playbook's own argument check.
        self.assertRan(self.run_play("network"))

    def test_stale_run_files_are_removed(self):
        self.locks.mkdir()
        (self.locks / "run-dead.json").write_text(json.dumps({"locked": True, "network": "lab"}))
        self.hold("lab.lock")
        rc, out = self.run_play("network", "-e", "network=lab")
        self.assertNotIn("pid", out.split("busy", 1)[1].split("\n", 1)[0])
        self.assertNotIn("run-dead.json", self.run_files())


class Helpers(unittest.TestCase):
    def test_skipped(self):
        import nixlab_lock
        for value in (False, "false", "False", "no", "0", "off"):
            self.assertTrue(nixlab_lock.skipped(value), value)
        for value in ("network", "template", True):
            self.assertFalse(nixlab_lock.skipped(value), value)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class AlsoLocks(RunLock):
    """nixlab_lock_also: a network run that changes other networks' hosts
    (deploy-network -e transit_routers=true, docs/plans/completed/TRANSIT-GATEWAY.md)
    locks them too."""

    def test_takes_the_other_networks(self):
        code, out = self.run_play("network", "-e", "network=transit", "-e", "nixlab_lock_also=lab,shared")
        self.assertEqual(code, 0, out)
        self.assertIn("RAN ", out)

    def test_stops_when_another_is_busy(self):
        self.fake_run(network="lab", playbook="deploy-host.yaml")
        self.hold("lab.lock")
        code, out = self.run_play("network", "-e", "network=transit", "-e", "nixlab_lock_also=lab")
        self.assertNotEqual(code, 0)
        self.assertIn("Network lab is busy: deploy-host.yaml for lab", out)

    def test_names_only(self):
        code, out = self.run_play("network", "-e", "network=transit", "-e", "nixlab_lock_also=lab,../x")
        self.assertNotEqual(code, 0)
        self.assertIn("nixlab_lock_also must be network names", out)

    def test_also_shows_as_busy(self):
        import nixlab_lock
        self.assertEqual(nixlab_lock.also_networks(" lab, shared,lab "), ["lab", "shared"])
        self.assertEqual(nixlab_lock.also_networks(None), [])
        self.assertEqual([n for n, _ in nixlab_lock.wanted("network", "transit", ["lab", "transit"])],
                         ["template.lock", "transit.lock", "lab.lock"])
