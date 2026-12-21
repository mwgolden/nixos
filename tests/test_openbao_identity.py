"""The pinned OpenBao identity (plugins/filter/openbao_identity.py and
roles/openbao/tasks/identity.yml; docs/plans/HOME-CORE.md, 6.5).

    .venv/bin/python -m unittest tests.test_openbao_identity

The task file runs against a fake OpenBao over plain HTTP on 127.0.0.1.
"""

import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import openbao_identity as oi  # noqa: E402
from site_fixture import write_site  # noqa: E402


class TestFilters(unittest.TestCase):
    def test_identity_and_comparison(self):
        a = oi.openbao_identity({"cluster_id": "C1"}, "ROOT", "USER", "")
        self.assertEqual(a["cluster_id"], "C1")
        self.assertTrue(a["pki_root"].startswith("sha256:"))
        self.assertEqual(a["ssh_host_ca"], "")
        self.assertEqual(oi.openbao_identity_problems(a, a), [])
        b = dict(a, cluster_id="C2")
        (problem,) = oi.openbao_identity_problems(a, b)
        self.assertIn("cluster ID is C2", problem)

    def test_missing_fields_arent_differences(self):
        old = oi.openbao_identity({"cluster_id": "C1"}, "ROOT", "USER", "")
        new = oi.openbao_identity({"cluster_id": "C1"}, "ROOT", "USER", "HOST")
        self.assertEqual(oi.openbao_identity_problems(old, new), [])
        self.assertEqual(oi.openbao_identity_added(old, new)["ssh_host_ca"], new["ssh_host_ca"])
        self.assertIsNone(oi.openbao_identity_added(new, new))


class FakeOpenBao:
    def __init__(self):
        self.health_status, self.cluster_id = 200, "cluster-1"
        self.public = {"pki/ca/pem": "ROOT PEM", "ssh-client-signer/public_key": "ssh-ed25519 USERCA",
                       "ssh-host-signer/public_key": None}
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0].removeprefix("/v1/")
                if path == "auth/token/lookup-self":
                    ok = self.headers.get("X-Vault-Token") == "ROOT"
                    body, status = json.dumps({"data": {"id": "x"}} if ok else {"errors": ["permission denied"]}), (
                        200 if ok else 403)
                elif path == "sys/health":
                    body, status = json.dumps({"cluster_id": fake.cluster_id, "initialized": True}), fake.health_status
                elif fake.public.get(path) is not None:
                    body, status = fake.public[path], 200
                else:
                    body, status = json.dumps({"errors": ["no handler"]}), 404
                self.send_response(status)
                is_json = body.startswith("{")
                self.send_header("Content-Type", "application/json" if is_json else "text/plain")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestTaskFile(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.bao = FakeOpenBao()
        self.addCleanup(self.bao.server.shutdown)
        self.file = self.dir / "openbao-identity.json"
        (self.dir / "play.yaml").write_text(f"""
- hosts: localhost
  gather_facts: false
  tasks:
    - ansible.builtin.include_role:
        name: openbao
        tasks_from: identity
      vars:
        openbao_identity_url: {self.bao.url}
        openbao_identity_ca: ""
        openbao_identity_via: localhost
        openbao_identity_file: {self.file}
        openbao_identity_record: "{{{{ record | default(false) | bool }}}}"
        openbao_identity_name: home.openbao
    - ansible.builtin.debug:
        msg: "STATE={{{{ openbao_identity_state }}}}"
""")

    def play(self, record=False):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        return subprocess.run([str(ANSIBLE_PLAYBOOK), str(self.dir / "play.yaml"), "-e", f"record={record}"],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_records_then_checks(self):
        result = self.play(record=True)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("STATE=recorded", result.stdout)
        recorded = json.loads(self.file.read_text())
        self.assertEqual(recorded["cluster_id"], "cluster-1")
        self.assertEqual(recorded["ssh_host_ca"], "")
        result = self.play()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("STATE=checked", result.stdout)

    def test_a_different_openbao_is_refused(self):
        self.play(record=True)
        self.bao.cluster_id = "cluster-2"
        result = self.play()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("isn't the home.openbao", result.stdout)
        self.assertIn("cluster ID is cluster-2", result.stdout)
        self.bao.cluster_id = "cluster-1"
        self.bao.public["pki/ca/pem"] = "ANOTHER ROOT"
        self.assertIn("TLS root certificate", self.play().stdout)

    def test_nothing_recorded_without_record(self):
        result = self.play()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertFalse(self.file.exists())

    def test_sealed_is_skipped(self):
        self.play(record=True)
        self.bao.health_status = 503
        result = self.play()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("STATE=skipped", result.stdout)

    def test_a_ca_made_later_is_added(self):
        self.play(record=True)
        self.bao.public["ssh-host-signer/public_key"] = "ssh-ed25519 HOSTCA"
        self.assertEqual(self.play().returncode, 0)
        self.assertEqual(json.loads(self.file.read_text())["ssh_host_ca"], "")
        self.assertEqual(self.play(record=True).returncode, 0)
        self.assertTrue(json.loads(self.file.read_text())["ssh_host_ca"].startswith("sha256:"))


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestCheckPlaybook(unittest.TestCase):
    """playbooks/openbao-check.yaml against the fake, as a made-up home
    network on 127.0.0.0/24, with its own network and secrets folders."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.bao = FakeOpenBao()
        self.addCleanup(self.bao.server.shutdown)
        port = self.bao.server.server_address[1]
        (self.dir / "networks").mkdir()
        (self.dir / "networks" / "baotest.yaml").write_text(json.dumps({
            "network": {"name": "baotest", "type": "home", "bridge": "vmbr0", "cidr": "127.0.0.0/24",
                        "gateway": "127.0.0.254", "nameserver": "127.0.0.254"},
            "hosts": [{"name": "openbao", "type": "openbao", "vm_id": 501, "ip": "127.0.0.1",
                       "data_disk": {"size_gb": 10, "storage": "local-lvm"}, "settings": {"port": port}}]}))
        write_site(self.dir / "networks")
        self.secrets = self.dir / "secrets" / "baotest"
        self.secrets.mkdir(parents=True)
        (self.secrets / "openbao-init.json").write_text(json.dumps({"root_token": "ROOT", "unseal_keys_b64": ["K"]}))
        (self.secrets / "openbao-pki-root.crt").write_text("ROOT PEM\n")
        (self.secrets / "openbao-ssh-user-ca.pub").write_text("ssh-ed25519 USERCA\n")

    def check(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1")
        return subprocess.run([str(ANSIBLE_PLAYBOOK), "playbooks/openbao-check.yaml", "-e", "openbao=baotest.openbao",
                               "-e", f"network_config_dir={self.dir / 'networks'}",
                               "-e", f"openbao_check_secrets={self.dir / 'secrets'}"],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_all_good_and_recorded(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("now recorded in openbao-identity.json", result.stdout)
        self.assertIn("Root token: works", result.stdout)
        self.assertIn("TLS root: matches", result.stdout)
        self.assertIn("SSH host CA: none (not turned on)", result.stdout)
        self.assertTrue((self.secrets / "openbao-identity.json").exists())
        self.assertIn("is the OpenBao recorded", self.check().stdout)

    def test_a_ca_that_differs_fails(self):
        (self.secrets / "openbao-ssh-user-ca.pub").write_text("ssh-ed25519 SOMETHINGELSE\n")
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SSH user CA: DIFFERS from ssh-user-ca.pub", result.stdout)

    def test_a_refused_root_token_fails(self):
        (self.secrets / "openbao-init.json").write_text(json.dumps({"root_token": "WRONG"}))
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Root token: REFUSED", result.stdout)

    def test_sealed_fails(self):
        self.bao.health_status = 503
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("isn't active", result.stdout)


class TestRestoreRefusal(unittest.TestCase):
    def test_each_case(self):
        r = oi.openbao_restore_refusal
        self.assertIn("doesn't exist", r(200, "home.openbao", "home.openbao", snapshot_exists=False))
        self.assertIn("doesn't answer", r(-1, "home.openbao"))
        self.assertIn("isn't initialized", r(501, "home.openbao"))
        self.assertIn("is sealed", r(503, "home.openbao"))
        self.assertIn("HTTP 429", r(429, "home.openbao"))
        self.assertIn("-e confirm_restore=home.openbao", r(200, "home.openbao"))
        self.assertIn("-e confirm_restore=home.openbao", r(200, "home.openbao", "home"))
        self.assertEqual(r(200, "home.openbao", "home.openbao"), "")


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestRestorePlaybook(TestCheckPlaybook):
    """openbao-restore.yaml's refusals, against the fake. Each run is in
    check mode, without a deployment key, so even a wrong decision couldn't
    reach a VM; only refusals are tested."""

    def restore(self, *extra, snapshot=True):
        snap = self.secrets / "backups" / "openbao-x.snap"
        if snapshot:
            snap.parent.mkdir(exist_ok=True)
            snap.write_bytes(b"snapshot")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ANSIBLE_", "NIXLAB_", "NIXOS_", "PROXMOX_"))}
        env.update(ANSIBLE_NOCOLOR="1")
        return subprocess.run([str(ANSIBLE_PLAYBOOK), "playbooks/openbao-restore.yaml", "--check",
                               "-e", "network=baotest", "-e", f"snapshot={snap}",
                               "-e", f"network_config_dir={self.dir / 'networks'}", *extra],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def refused(self, result, words):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Nothing was restored", result.stdout)
        self.assertIn(words, result.stdout)
        self.assertNotIn("Restore OpenBao", result.stdout)

    def test_active_needs_the_confirmation(self):
        self.refused(self.restore(), "-e confirm_restore=baotest.openbao")
        self.refused(self.restore("-e", "confirm_restore=baotest"), "-e confirm_restore=baotest.openbao")

    def test_sealed_is_refused(self):
        self.bao.health_status = 503
        self.refused(self.restore("-e", "confirm_restore=baotest.openbao"), "is sealed")

    def test_wiped_is_refused(self):
        self.bao.health_status = 501
        self.refused(self.restore("-e", "confirm_restore=baotest.openbao"), "isn't initialized")

    def test_missing_snapshot_is_refused(self):
        self.refused(self.restore("-e", "confirm_restore=baotest.openbao", snapshot=False), "doesn't exist")

    # TestCheckPlaybook's own tests aren't repeated here.
    test_all_good_and_recorded = test_a_ca_that_differs_fails = None
    test_a_refused_root_token_fails = test_sealed_fails = None


if __name__ == "__main__":
    unittest.main()
