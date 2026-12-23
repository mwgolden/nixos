"""NIXLAB_NETWORKS_DIR: where the playbooks, the web UI and scripts/ssh-cert
read the network files from (docs/plans/HOME-CORE.md, 3.1).

    .venv/bin/python -m unittest tests.test_networks_dir

The playbook test runs the real validate-network.yaml, files only (no
Proxmox), against a temporary folder, so the real networks/ aren't read.
"""

import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from site_fixture import write_site

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
    env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_FORCE_COLOR="0", **extra)
    return env


class NetworksDirTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestPlaybooks(NetworksDirTestCase):
    def validate(self, **env):
        return subprocess.run(
            [str(ANSIBLE_PLAYBOOK), "playbooks/validate-network.yaml", "-e", "network_config_check_proxmox=false"],
            cwd=ROOT, env=clean_env(**env), capture_output=True, text=True, timeout=300)

    def test_reads_the_folder_named(self):
        for f in FIXTURES.glob("*.yaml"):
            shutil.copy(f, self.dir)
        write_site(self.dir)
        result = self.validate(NIXLAB_NETWORKS_DIR=str(self.dir))
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])

        # A file only in that folder is what fails, so it's that folder being read.
        (self.dir / "broken.yaml").write_text("network: [this is not a mapping\n")
        result = self.validate(NIXLAB_NETWORKS_DIR=str(self.dir))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("broken", result.stdout)

    def test_empty_folder_says_where(self):
        result = self.validate(NIXLAB_NETWORKS_DIR=str(self.dir))
        self.assertNotEqual(result.returncode, 0)
        # The site files are read first, and their message names the folder.
        self.assertIn(f"{self.dir.resolve()}/site/proxmox.yaml is missing", result.stdout)


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
@unittest.skipIf((ROOT / "releases").exists(), "releases/ exists here; not touching a real selection")
class TestSelectedRelease(NetworksDirTestCase):
    """releases/selected wins over NIXLAB_NETWORKS_DIR, and -e
    network_config_dir over both. The link is made in this repository,
    where the playbooks look, and removed after."""

    def setUp(self):
        super().setUp()
        self.release = self.dir / "release"
        self.branch = self.dir / "branch"
        for folder in (self.release, self.branch):
            folder.mkdir()
            for f in FIXTURES.glob("*.yaml"):
                shutil.copy(f, folder)
            write_site(folder)
        (ROOT / "releases").mkdir()
        self.addCleanup(shutil.rmtree, ROOT / "releases")
        (ROOT / "releases" / "selected").symlink_to(self.release)

    def validate(self, *extra, **env):
        return subprocess.run(
            [str(ANSIBLE_PLAYBOOK), "playbooks/validate-network.yaml", "-e", "network_config_check_proxmox=false", *extra],
            cwd=ROOT, env=clean_env(**env), capture_output=True, text=True, timeout=300)

    def test_selected_wins_over_the_variable(self):
        result = self.validate(NIXLAB_NETWORKS_DIR=str(self.branch))
        self.assertEqual(result.returncode, 0, result.stdout[-2000:])
        self.assertIn(f"Network files: {self.release.resolve()}", result.stdout)

    def test_command_line_wins_over_selected(self):
        result = self.validate("-e", f"network_config_dir={self.branch}")
        self.assertIn(f"Network files: {self.branch.resolve()}", result.stdout)

    def test_ssh_cert_reads_the_selected_release(self):
        (self.release / "zz.yaml").write_text("network:\n  name: zz\n  type: isolated\n  cidr: 10.98.0.0/24\n")
        result = subprocess.run([str(ROOT / "scripts" / "ssh-cert"), "--config", "zz"],
                                env=clean_env(NIXLAB_NETWORKS_DIR=str(self.branch)),
                                capture_output=True, text=True, timeout=60)
        self.assertIn("10.98.0.*", result.stdout, result.stderr)


class TestSshCert(NetworksDirTestCase):
    def test_config_reads_the_folder_named(self):
        (self.dir / "zz.yaml").write_text(
            "network:\n  name: zz\n  type: isolated\n  cidr: 10.99.0.0/24\n")
        result = subprocess.run([str(ROOT / "scripts" / "ssh-cert"), "--config", "zz"],
                                env=clean_env(NIXLAB_NETWORKS_DIR=str(self.dir)),
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Host *.zz.home.arpa 10.99.0.*", result.stdout)

    def test_missing_network_names_the_folder(self):
        result = subprocess.run([str(ROOT / "scripts" / "ssh-cert"), "--config", "nope"],
                                env=clean_env(NIXLAB_NETWORKS_DIR=str(self.dir)),
                                capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"no {self.dir}/nope.yaml", result.stderr)


if __name__ == "__main__":
    unittest.main()
