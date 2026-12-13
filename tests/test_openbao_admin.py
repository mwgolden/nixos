"""The narrower admin token's policy (plugins/filter/openbao_admin.py,
roles/openbao/tasks/admin-token.yml; roadmap S10.1).

    .venv/bin/python -m unittest tests.test_openbao_admin

First, the list of calls in the filter must be every call the deploys make
with the root token, read from the tasks themselves. Then the policy runs
against a real OpenBao: a dev server (bao server -dev, in memory, on
127.0.0.1, removed afterwards) set up as a deploy leaves it, where each
call the list gives the admin token must work with it, and each one kept
for the root token must be refused, as must reading secrets.
"""

import collections
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import openbao_admin  # noqa: E402

TASK_FILES = [ROOT / "roles" / "openbao" / "tasks" / f for f in (
    "admins.yml", "ssh-host-roles.yml", "ssh-user-roles.yml", "ssh-ca.yml", "pki.yml", "configure.yml",
    "tokens.yml", "backup.yml", "restore.yml", "prepare.yml", "identity.yml", "verify.yml", "tls.yml",
    "ports.yml", "restart.yml", "admin-token.yml")] + [
    ROOT / "roles" / "nixos_base" / "tasks" / "host-cert.yml", ROOT / "roles" / "nixos_base" / "tasks" / "tls-cert.yml",
    ROOT / "roles" / "host_secrets" / "tasks" / "main.yml", ROOT / "playbooks" / "openbao-check.yaml"]


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))


def root_token_calls():
    """(file, method, url) for each request made with the root token."""
    found = []

    def walk(tasks, name):
        for task in tasks or []:
            if not isinstance(task, dict):
                continue
            for key in ("block", "rescue", "always", "tasks"):
                walk(task.get(key), name)
            uri = task.get("ansible.builtin.uri")
            if uri and re.search(r"root_token|openbao_init\b", str(uri.get("headers", ""))):
                url = re.sub(r"\s+", " ", str(uri["url"])).replace("{{ openbao_local_url }}", "")
                found.append((name, uri.get("method", "GET"), url))
            for key in ("ansible.builtin.shell", "ansible.builtin.command"):
                if key in task and "root_token" in str(task.get("environment", "")):
                    match = re.search(r"bao (operator raft snapshot \w+)", str(task[key]))
                    found.append((name, "BAO", match.group(1) if match else str(task[key])[:80]))

    for path in TASK_FILES:
        data = yaml.load(path.read_text(), Loader=Loader)
        if data and isinstance(data[0], dict) and "hosts" in data[0]:
            for play in data:
                walk(play.get("tasks"), path.name)
        else:
            walk(data, path.name)
    return found


class TestTheList(unittest.TestCase):
    def test_every_root_token_call_is_listed(self):
        listed = collections.Counter((f, m, u) for f, m, u, _ in openbao_admin.CALLS)
        found = collections.Counter(root_token_calls())
        self.assertEqual(found - listed, collections.Counter(), "calls in the tasks missing from CALLS")
        self.assertEqual(listed - found, collections.Counter(), "calls in CALLS no task makes")

    def test_each_is_admin_or_root(self):
        self.assertEqual({who for *_, who in openbao_admin.CALLS}, {"admin", "root"})


def policy(**kw):
    args = dict(kv_mounts=["home"], intermediates=[{"mount": "pki-home"}, {"mount": "pki-lab"},
                                                    {"mount": "pki-nixlab", "role": "ui"}],
                token_policies=["deploy-home", "home-web-read", "nixlab-ui-pki", "nixlab-admin"],
                admins=[{"name": "alice"}], ssh_user_ca=True, ssh_host_ca=True, pki=True)
    args.update(kw)
    return openbao_admin.openbao_admin_policy(**args)


class TestPolicy(unittest.TestCase):
    def test_exact_names(self):
        text = policy()
        for wanted in ('path "sys/mounts/pki-lab"', 'path "pki-lab/roles/hosts"', 'path "pki-nixlab/roles/ui"',
                       'path "pki-home/sign/hosts"', 'path "sys/policies/acl/ssh-admin-alice"',
                       'path "sys/policies/acl/deploy-home"', 'path "ssh-host-signer/sign/hosts-*"'):
            self.assertIn(wanted, text)
        # Its own policy isn't one it may write; the UI's intermediate isn't signed with.
        self.assertNotIn('"sys/policies/acl/nixlab-admin"', text)
        self.assertNotIn('"pki-nixlab/sign/', text)

    def test_parts_left_out(self):
        text = policy(ssh_user_ca=False, ssh_host_ca=False, pki=False)
        for unwanted in ('"pki', 'path "sys/mounts/pki', "ssh-", "userpass", "identity/"):
            self.assertNotIn(unwanted, text)

    def test_token_entry(self):
        self.assertEqual(openbao_admin.openbao_admin_token("home", "openbao"),
                         {"name": "nixlab-admin", "file": "secrets/home/openbao-admin-token"})


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(shutil.which("bao"), "the bao CLI isn't installed")
class TestAgainstOpenBao(unittest.TestCase):
    """The policy against a dev server set up as a deploy leaves it."""

    @classmethod
    def setUpClass(cls):
        import requests
        cls.requests = requests
        cls.dir = pathlib.Path(tempfile.mkdtemp())
        cls.url = f"http://127.0.0.1:{free_port()}"
        cls.log = open(cls.dir / "log", "w")
        cls.server = subprocess.Popen(
            ["bao", "server", "-dev", "-dev-root-token-id=root", f"-dev-listen-address={cls.url[7:]}"],
            stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                if requests.get(f"{cls.url}/v1/sys/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                pass
            time.sleep(0.1)
        else:
            cls.tearDownClass()
            raise RuntimeError("the OpenBao dev server didn't start")
        cls.set_up()

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(10)
        cls.log.close()
        shutil.rmtree(cls.dir)

    @classmethod
    def call(cls, method, path, token="root", body=None):
        return cls.requests.request(method, f"{cls.url}/v1/{path}", json=body, timeout=10,
                                    headers={"X-Vault-Token": token})

    @classmethod
    def ok(cls, method, path, body=None, token="root"):
        response = cls.call(method, path, token, body)
        assert response.status_code in (200, 204), (method, path, response.status_code, response.text)
        return response.json() if response.status_code == 200 and response.text else {}

    @classmethod
    def set_up(cls):
        """What a host's first deploy leaves, made with the root token."""
        ok = cls.ok
        ok("POST", "sys/mounts/home", {"type": "kv", "options": {"version": "2"}})
        ok("POST", "home/data/web", {"data": {"PASSWORD": "secret"}})
        ok("POST", "sys/mounts/pki", {"type": "pki", "config": {"max_lease_ttl": "87600h"}})
        ok("POST", "pki/root/generate/internal", {"common_name": "test root", "ttl": "87600h"})
        for mount in ("pki-home", "pki-agent-developer"):
            ok("POST", f"sys/mounts/{mount}", {"type": "pki", "config": {"max_lease_ttl": "43800h"}})
            csr = ok("POST", f"{mount}/intermediate/generate/internal", {"common_name": mount})["data"]["csr"]
            cert = ok("POST", "pki/root/sign-intermediate", {"csr": csr, "format": "pem_bundle",
                                                              "ttl": "43800h"})["data"]["certificate"]
            ok("POST", f"{mount}/intermediate/set-signed", {"certificate": cert})
            ok("POST", f"{mount}/roles/hosts", {"allowed_domains": [f"{mount[4:]}.home.arpa"],
                                                "allow_subdomains": True, "key_type": "ec", "key_bits": 256})
        for mount in ("ssh-client-signer", "ssh-host-signer"):
            ok("POST", f"sys/mounts/{mount}", {"type": "ssh"})
            ok("POST", f"{mount}/config/ca", {"generate_signing_key": True})
        ok("POST", "sys/auth/userpass", {"type": "userpass"})
        cls.accessor = ok("GET", "sys/auth")["data"]["userpass/"]["accessor"]
        # The admin token, as admin-token.yml makes it.
        ok("PUT", "sys/policies/acl/nixlab-admin", {"policy": policy()})
        cls.token = ok("POST", "auth/token/create-orphan", {"policies": ["nixlab-admin"], "period": "768h",
                                                            "display_name": "nixlab-admin"})["auth"]["client_token"]

    def admin(self, method, path, body=None, allowed=(200, 204)):
        response = self.call(method, path, self.token, body)
        self.assertIn(response.status_code, allowed, f"{method} {path}: {response.status_code} {response.text}")
        return response.json() if response.status_code == 200 and response.text else {}

    def refused(self, method, path, body=None):
        response = self.call(method, path, self.token, body)
        self.assertEqual(response.status_code, 403, f"{method} {path} wasn't refused: {response.text}")

    def test_admins(self):
        self.admin("GET", "sys/auth")
        self.admin("PUT", "sys/policies/acl/ssh-admin-alice", {"policy": 'path "ssh-client-signer/sign/x" '
                                                                         '{ capabilities = ["update"] }'})
        self.admin("LIST", "auth/userpass/users", allowed=(200, 404))
        self.admin("POST", "auth/userpass/users/alice", {"password": "pw", "token_policies": ["ssh-admin-alice"]})
        self.admin("GET", "identity/entity/name/admin-alice", allowed=(200, 204, 404))
        entity = self.admin("POST", "identity/entity", {"name": "admin-alice", "policies": ["ssh-admin-alice"]})
        self.admin("POST", "identity/entity-alias", {"name": "alice", "canonical_id": entity["data"]["id"],
                                                     "mount_accessor": self.accessor})
        self.admin("LIST", "identity/mfa/method/totp", allowed=(200, 404))
        method = self.admin("POST", "identity/mfa/method/totp", {"issuer": "nixlab", "period": 30,
                                                                 "algorithm": "SHA1", "digits": 6})
        self.admin("POST", "identity/mfa/login-enforcement/admins-totp",
                   {"mfa_method_ids": [method["data"]["method_id"]], "auth_method_accessors": [self.accessor]})
        self.admin("DELETE", "identity/mfa/login-enforcement/admins-totp")

    def test_ssh(self):
        self.admin("GET", "ssh-client-signer/config/ca")
        self.admin("POST", "ssh-client-signer/roles/home-admin", {"key_type": "ca", "allow_user_certificates": True,
                                                                  "allowed_users": "admin"})
        self.admin("LIST", "ssh-client-signer/roles")
        self.admin("POST", "ssh-host-signer/roles/hosts-home", {"key_type": "ca", "allow_host_certificates": True,
                                                                "allowed_domains": "home.arpa",
                                                                "allow_subdomains": True})
        key = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.dir / "host")],
                             check=True)
        del key
        public = (self.dir / "host.pub").read_text()
        self.admin("POST", "ssh-host-signer/sign/hosts-home", {"public_key": public, "cert_type": "host",
                                                               "valid_principals": "web.home.arpa"})

    def test_pki(self):
        self.admin("GET", "sys/mounts")
        self.admin("POST", "pki/issuer/default", {"leaf_not_after_behavior": "truncate"})
        # A new network's intermediate, all the way.
        self.admin("POST", "sys/mounts/pki-lab", {"type": "pki", "config": {"max_lease_ttl": "43800h"}})
        csr = self.admin("POST", "pki-lab/intermediate/generate/internal", {"common_name": "lab"})["data"]["csr"]
        cert = self.admin("POST", "pki/root/sign-intermediate", {"csr": csr, "format": "pem_bundle",
                                                                 "ttl": "43800h"})["data"]["certificate"]
        imported = self.admin("POST", "pki-lab/intermediate/set-signed", {"certificate": cert})
        self.admin("POST", "pki-lab/config/issuers", {"default": imported["data"]["imported_issuers"][0]})
        self.admin("POST", "pki-lab/roles/hosts", {"allowed_domains": ["lab.home.arpa"], "allow_subdomains": True,
                                                   "key_type": "ec", "key_bits": 256})
        # A host's certificate (tls-cert.yml).
        subprocess.run(["openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                        "-keyout", str(self.dir / "k.pem"), "-subj", "/CN=web.home.home.arpa",
                        "-out", str(self.dir / "r.csr")], check=True, capture_output=True)
        self.admin("POST", "pki-home/sign/hosts", {"csr": (self.dir / "r.csr").read_text(),
                                                   "common_name": "web.home.home.arpa"})

    def test_kv_and_tokens(self):
        self.admin("POST", "sys/mounts/home", {"type": "kv", "options": {"version": "2"}}, allowed=(200, 204, 400))
        self.admin("PUT", "sys/policies/acl/deploy-home", {"policy": 'path "home/data/*" { capabilities = ["read"] }'})
        made = self.admin("POST", "auth/token/create-orphan", {"policies": ["deploy-home"], "period": "768h",
                                                               "display_name": "deploy-home"})
        token = made["auth"]["client_token"]
        self.admin("POST", "auth/token/lookup", {"token": token})
        self.admin("POST", "auth/token/renew", {"token": token})
        self.admin("POST", "auth/token/revoke", {"token": token})
        self.admin("POST", "auth/token/renew-self")

    def test_snapshots_granted(self):
        # The dev server keeps nothing on disk, so there's no snapshot to
        # take; OpenBao says what the token may do there.
        caps = self.admin("POST", "sys/capabilities-self", {"paths": ["sys/storage/raft/snapshot",
                                                                      "sys/storage/raft/snapshot-force"]})
        self.assertEqual(sorted(caps["sys/storage/raft/snapshot"]), ["read", "sudo"])
        self.assertEqual(caps["sys/storage/raft/snapshot-force"], ["deny"])

    def test_kept_for_the_root_token(self):
        listed = {(f, m, u) for f, m, u, who in openbao_admin.CALLS if who == "root"}
        self.assertEqual(len(listed), 8)
        self.refused("POST", "sys/auth/userpass2", {"type": "userpass"})
        self.refused("POST", "sys/mounts/ssh-other", {"type": "ssh"})
        self.refused("POST", "ssh-client-signer/config/ca", {"generate_signing_key": True})
        self.refused("POST", "sys/mounts/pki-root2", {"type": "pki"})
        self.refused("POST", "pki/root/generate/internal", {"common_name": "another root"})
        self.refused("DELETE", "sys/mounts/pki-home")
        self.refused("POST", "sys/storage/raft/snapshot-force")

    def test_what_it_cant_reach(self):
        # Secrets themselves, its own policy, and intermediates it wasn't given.
        self.refused("GET", "home/data/web")
        self.refused("PUT", "sys/policies/acl/nixlab-admin", {"policy": 'path "*" { capabilities = ["sudo"] }'})
        self.refused("PUT", "sys/policies/acl/anything", {"policy": 'path "*" { capabilities = ["read"] }'})
        self.refused("POST", "pki-agent-developer/roles/hosts", {"allowed_domains": ["evil.example"]})
        self.refused("POST", "pki-agent-developer/intermediate/generate/internal", {"common_name": "x"})
        self.refused("POST", "pki-agent-developer/sign/hosts", {"csr": "x"})
        self.refused("POST", "sys/mounts/pki-agent-developer/tune", {"max_lease_ttl": "1h"})
        self.refused("POST", "sys/audit/file", {"type": "file"})


if __name__ == "__main__":
    unittest.main()
