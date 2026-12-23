"""bootstrap.sh's stages, run in a scratch copy with stubs for nix and
ansible-playbook (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11; F11).

    .venv/bin/python -m unittest discover -s tests -p test_bootstrap_stages.py
"""

import fcntl
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from site_fixture import write_site

ROOT = pathlib.Path(__file__).resolve().parent.parent
VENV_PYTHON = ROOT / ".venv" / "bin" / "python"


@unittest.skipUnless(VENV_PYTHON.exists(), "needs .venv")
class Stages(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.work = self.dir / "repo"
        (self.work / "scripts").mkdir(parents=True)
        (self.work / "proxmox").mkdir()
        for name in ("bootstrap.sh",):
            shutil.copy(ROOT / name, self.work / name)
        for name in ("build-iso", "iso_tool.py"):
            if (ROOT / "scripts" / name).exists():
                shutil.copy(ROOT / "scripts" / name, self.work / "scripts" / name)
        for name in ("plugins", "playbooks"):
            (self.work / name).symlink_to(ROOT / name)
        (self.work / "proxmox" / "defaults.yaml").symlink_to(ROOT / "proxmox" / "defaults.yaml")
        (self.work / "proxmox" / "schema").symlink_to(ROOT / "proxmox" / "schema")
        write_site(self.work / "networks")
        keys = self.dir / "keys"
        keys.mkdir()
        for k in ("installer", "installer.pub", "deploy", "deploy.pub"):
            (keys / k).write_text("ssh-ed25519 AAAA key\n")
        (self.work / "proxmox" / ".env").write_text(
            f"export PROXMOX_TOKEN_SECRET=s\nexport NIXOS_INSTALLER_KEY={keys}/installer\n"
            f"export NIXOS_INSTALLER_PUBLIC_KEY={keys}/installer.pub\nexport NIXOS_DEPLOYMENT_PUBLIC_KEY={keys}/deploy.pub\n"
            f"export NIXOS_DEPLOYMENT_PRIVATE_KEY={keys}/deploy\n")
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        self.log = self.dir / "calls.log"
        store = self.dir / "store" / "abcdefghijkl-iso"
        (store / "iso").mkdir(parents=True)
        (store / "iso" / "nixos.iso").write_text("iso")
        self.stub(bin_dir / "nix", f'#!/bin/sh\necho "nix $*" >> {self.log}\necho {store}\n')
        self.stub(bin_dir / "nix-collect-garbage", f'#!/bin/sh\necho "nix-collect-garbage $*" >> {self.log}\n')
        self.stub(bin_dir / "ansible-playbook",
                  f"#!{VENV_PYTHON}\nimport sys\nopen({str(self.log)!r}, 'a').write('ansible-playbook ' + ' '.join(sys.argv[1:]) + '\\n')\n")
        self.stub(bin_dir / "ansible-galaxy",
                  "#!/bin/sh\necho \"$3 1.0.0\"\n")
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", NIXLAB_NATIVE_NIX="1",
                        NIXLAB_NETWORKS_DIR=str(self.work / "networks"))
        for k in list(self.env):
            if k.startswith(("ANSIBLE_", "PROXMOX_", "NIXOS_")):
                del self.env[k]

    @staticmethod
    def stub(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def run_bootstrap(self, *args):
        return subprocess.run(["./bootstrap.sh", *args], cwd=self.work, env=self.env, capture_output=True, text=True,
                              timeout=120)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_iso_only_builds_and_stops(self):
        got = self.run_bootstrap("--iso-only")
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        self.assertEqual(got.stdout.strip().splitlines()[-1],
                         f"{self.work}/build/nixos-installer-nixos-2605-abcdefghijkl.iso")
        self.assertTrue((self.work / "build" / "nixos-installer-nixos-2605-abcdefghijkl.iso.json").exists())
        # Then the clean-up (F11.6), and nothing else.
        playbooks = [c.split()[1] for c in self.calls() if c.startswith("ansible-playbook")]
        self.assertEqual(playbooks, ["proxmox/clean-isos.yaml"])
        self.assertIn("nix-collect-garbage --delete-older-than 14d", self.calls())

    def test_iso_only_waits_for_no_one(self):
        (self.work / ".locks").mkdir()
        fd = os.open(self.work / ".locks" / "iso.lock", os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_SH)
        try:
            got = self.run_bootstrap("--iso-only")
        finally:
            os.close(fd)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn(".locks/iso.lock is held", got.stderr)
        self.assertFalse([c for c in self.calls() if c.startswith("nix ")])

    def test_upload_only(self):
        iso = self.work / "build" / "nixos-installer-x-abc.iso"
        iso.parent.mkdir()
        iso.write_text("iso")
        got = self.run_bootstrap("--upload-only", "build/nixos-installer-x-abc.iso")
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        (call,) = [c for c in self.calls() if c.startswith("ansible-playbook")]
        self.assertIn("proxmox/upload.yaml", call)
        self.assertIn(json.dumps({"installer_iso": str(iso)}), call)
        self.assertFalse([c for c in self.calls() if c.startswith("nix ")])

    def test_upload_only_needs_the_file(self):
        got = self.run_bootstrap("--upload-only", "build/nope.iso")
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("no ISO at build/nope.iso", got.stderr)

    # F11.5: free space.
    def test_too_little_space_stops_the_build(self):
        site = self.work / "networks" / "site" / "proxmox.yaml"
        site.write_text(site.read_text() + "iso_build_min_free_gb: 999999\nnix_build_min_free_gb: 999999\n")
        got = self.run_bootstrap("--iso-only")
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("an ISO build needs 999999 GB (iso_build_min_free_gb)", got.stderr)
        self.assertIn("(nix_build_min_free_gb)", got.stderr)
        self.assertIn("./bootstrap.sh --clean", got.stderr)
        self.assertFalse([c for c in self.calls() if c.startswith("nix ")])

    def test_space_messages(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("iso_tool", ROOT / "scripts" / "iso_tool.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.assertEqual(tool.space_problems(20 * tool.GB, 9 * tool.GB, 10, 8), [])
        found = tool.space_problems(5 * tool.GB, 9 * tool.GB, 10, 8)
        self.assertEqual(len(found), 2)
        self.assertIn("build/ has 5.0 GB free", found[0])

    # F11.4: --from-iso.
    def iso(self, record=None, name="nixos-installer-nixos-2605-abc.iso"):
        path = self.work / "build" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("iso")
        if record is not None:
            (self.work / "build" / f"{name}.json").write_text(json.dumps(record))
        return f"build/{name}"

    PIN = {"rev": "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49",
           "narHash": "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk="}

    def test_from_iso_with_the_templates_pin(self):
        got = self.run_bootstrap("--from-iso", self.iso(dict(self.PIN, template="nixos-2605")))
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        (call,) = [c for c in self.calls() if c.startswith("ansible-playbook")]
        self.assertIn("proxmox/bootstrap.yaml", call)
        self.assertIn(f'"installer_iso": "{self.work}/build/nixos-installer-nixos-2605-abc.iso"', call)
        self.assertIn('"template": "nixos-2605"', call)
        self.assertFalse([c for c in self.calls() if c.startswith("nix ")])

    def test_from_iso_refuses_another_pin(self):
        got = self.run_bootstrap("--from-iso", self.iso(dict(self.PIN, rev="a" * 40, template="nixos-2611")))
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("was built from aaaaaaa (nixos-2611), but template nixos-2605 is pinned to cf9d2fb", got.stderr)
        self.assertFalse([c for c in self.calls() if c.startswith("ansible-playbook")])

    def test_from_iso_refuses_an_unknown_iso_unless_allowed(self):
        path = self.iso(None, name="nixos-installer-7sff6fc9glcw.iso")
        got = self.run_bootstrap("--from-iso", path)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("has no record", got.stderr)
        self.assertIn("--allow-unknown", got.stderr)
        got = self.run_bootstrap("--from-iso", path, "--allow-unknown")
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        self.assertEqual(len([c for c in self.calls() if c.startswith("ansible-playbook")]), 1)

    # F11.6: clean-up.
    def test_clean(self):
        got = self.run_bootstrap("--clean")
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        self.assertEqual([c.split()[1] for c in self.calls() if c.startswith("ansible-playbook")],
                         ["proxmox/clean-isos.yaml"])
        self.assertIn("nix-collect-garbage --delete-older-than 14d", self.calls())
        self.assertFalse([c for c in self.calls() if c.startswith("nix ")])

    def test_a_full_build_cleans_up_before_the_template_build(self):
        got = self.run_bootstrap()
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        self.assertEqual([c.split()[1] for c in self.calls() if c.startswith("ansible-playbook")],
                         ["proxmox/clean-isos.yaml", "proxmox/bootstrap.yaml"])

    def test_clean_up_takes_the_iso_lock_alone(self):
        import yaml
        plays = yaml.safe_load((ROOT / "proxmox" / "clean-isos.yaml").read_text())
        self.assertEqual(plays[0]["vars"]["nixlab_lock"], "iso")

    def test_upload_playbook_shares_the_iso_lock(self):
        import yaml
        plays = yaml.safe_load((ROOT / "proxmox" / "upload.yaml").read_text())
        self.assertEqual(plays[0]["vars"]["nixlab_lock"], "iso-upload")


if __name__ == "__main__":
    unittest.main()
