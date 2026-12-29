"""Tests for the Certificates page's server side (ui/server/sshcert.py).

    .venv/bin/python -m unittest discover -s tests

OpenBao is a fake that records requests, so no test reaches a real one.
The networks are the four in tests/fixtures/repo-networks, whose home
network has an OpenBao with ssh_user_ca.
"""

import base64
import json
import pathlib
import shutil
import struct
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.sshcert import CertError, certificate_facts, public_key
    sys.path.insert(0, str(ROOT / "tests"))
    from test_ui_server import log_in, make_accounts
except ImportError as err:  # the UI's libraries aren't installed
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

BASE = "http://127.0.0.1:8470"
ORIGIN = {"Origin": BASE}


def ask_again(test):
    """Sessions whose login code doesn't count (access.LOGIN_STEPS_UP off),
    for the tests of asking again."""
    patcher = unittest.mock.patch("ui.server.access.LOGIN_STEPS_UP", False)
    patcher.start()
    test.addCleanup(patcher.stop)


def pack(*fields):
    return b"".join(struct.pack(">I", len(f)) + f for f in fields)


def ed25519_key(seed=b"k"):
    blob = pack(b"ssh-ed25519", (seed * 32)[:32])
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} you@desk"


def certificate(principal, key_id="userpass-admin-x", after=1000, before=2000):
    kind = b"ssh-ed25519-cert-v01@openssh.com"
    body = pack(kind, b"n" * 32, b"p" * 32)
    body += struct.pack(">QI", 7, 1) + pack(key_id.encode(), pack(principal.encode()))
    body += struct.pack(">QQ", after, before) + pack(b"", b"", b"", b"ca", b"sig")
    return f"{kind.decode()} {base64.b64encode(body).decode()}"


class FakeResponse:
    def __init__(self, status, data):
        self.status_code, self.data = status, data

    def json(self):
        return self.data


class FakeBao:
    """Answers OpenBao's login, MFA, sign and revoke calls."""

    def __init__(self, password="pw", roles=("homelab-admin",), totp=None):
        self.password, self.roles, self.totp = password, set(roles), totp
        self.calls = []

    def post(self, url, json, headers, verify, timeout):
        path = url.split("/v1/", 1)[1]
        self.calls.append({"path": path, "json": json, "headers": headers, "verify": verify})
        if path.startswith("auth/userpass/login/"):
            if json["password"] != self.password:
                return FakeResponse(400, {"errors": ["invalid username or password"]})
            if self.totp:
                return FakeResponse(200, {"auth": {"client_token": "", "mfa_requirement": {
                    "mfa_request_id": "req-1",
                    "mfa_constraints": {"c": {"any": [{"type": "totp", "id": "m-1", "uses_passcode": True}]}}}}})
            return FakeResponse(200, {"auth": {"client_token": "tok"}})
        if path == "sys/mfa/validate":
            if json == {"mfa_request_id": "req-1", "mfa_payload": {"m-1": [self.totp]}}:
                return FakeResponse(200, {"auth": {"client_token": "tok"}})
            return FakeResponse(403, {"errors": ["failed to validate"]})
        if path.startswith("ssh-client-signer/sign/"):
            role = path.rsplit("/", 1)[1]
            if headers.get("X-Vault-Token") != "tok" or role not in self.roles:
                return FakeResponse(403, {"errors": ["permission denied"]})
            return FakeResponse(200, {"data": {"signed_key": certificate(role) + "\n"}})
        if path == "auth/token/revoke-self":
            return FakeResponse(204, {})
        return FakeResponse(404, {})


class SshCertTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        shutil.copytree(ROOT / "tests" / "fixtures" / "repo-networks", self.repo / "networks")
        (self.repo / "proxmox").mkdir()
        (self.repo / "plugins").symlink_to(ROOT / "plugins")
        secrets = self.repo / "secrets" / "home"
        secrets.mkdir(parents=True)
        (secrets / "openbao-tls.crt").write_text("CERT\n")
        (secrets / "openbao-ssh-host-ca.pub").write_text("ssh-ed25519 HOSTCA\n")
        web = self.repo / "web"
        web.mkdir()
        (web / "index.html").write_text("<!doctype html>")
        self.bao = FakeBao()
        accounts = make_accounts(self.repo)
        app = create_app(accounts, local_hosts(8470), root=self.repo, web_dist=web, bao_session=self.bao)
        self.client = TestClient(app, base_url=BASE)
        log_in(self.client, accounts)

    def sign(self, **changes):
        body = {"instance": "home.openbao", "user": "admin", "password": "pw",
                "roles": ["homelab-admin"], "public_key": ed25519_key()} | changes
        return self.client.post("/api/ssh/sign", json=body, headers=ORIGIN)


class TestAuthorities(SshCertTestCase):
    def test_lists_the_ca_its_roles_and_networks(self):
        response = self.client.get("/api/ssh")
        self.assertEqual(response.status_code, 200)
        (ca,) = response.json()["authorities"]
        self.assertEqual(ca["id"], "home.openbao")
        self.assertTrue(ca["url"].startswith("https://"))
        self.assertEqual(ca["roles"][0], {"name": "homelab-admin", "admin": True})
        home = next(n for n in ca["networks"] if n["name"] == "home")
        self.assertEqual(home["patterns"], ["192.168.1.*"])
        self.assertIn("homelab-admin-cert.pub", home["certificates"])
        self.assertEqual(home["known_hosts"],
                         "@cert-authority 192.168.1.* ssh-ed25519 HOSTCA nixlab home hosts")


class TestSign(SshCertTestCase):
    def test_signs_and_revokes_the_token(self):
        response = self.sign()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        (cert,) = response.json()["certificates"]
        self.assertEqual(cert["file"], "homelab-admin-cert.pub")
        self.assertEqual(cert["principals"], ["homelab-admin"])
        self.assertEqual(cert["valid_before"], 2000)
        paths = [c["path"] for c in self.bao.calls]
        self.assertEqual(paths, ["auth/userpass/login/admin", "ssh-client-signer/sign/homelab-admin",
                                 "auth/token/revoke-self"])
        sign = self.bao.calls[1]
        self.assertEqual(sign["json"]["valid_principals"], "homelab-admin")
        self.assertNotIn("you@desk", sign["json"]["public_key"])
        self.assertEqual(sign["verify"], str(self.repo / "secrets" / "home" / "openbao-tls.crt"))

    def test_a_role_you_lack_is_reported_and_the_others_signed(self):
        response = self.sign(roles=["homelab-admin", "lab-admin"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual([c["role"] for c in response.json()["certificates"]], ["homelab-admin"])
        self.assertIn("isn't one of your roles", response.json()["errors"][0]["message"])
        self.assertEqual(self.bao.calls[-1]["path"], "auth/token/revoke-self")

    def test_wrong_password(self):
        response = self.sign(password="nope")
        self.assertEqual(response.status_code, 403)
        self.assertIn("wrong user name or password", response.json()["detail"])
        self.assertNotIn("nope", response.text)

    def test_totp(self):
        self.bao.totp = "123456"
        self.assertIn("TOTP code", self.sign().json()["detail"])
        self.assertIn("refused the TOTP code", self.sign(totp="000000").json()["detail"])
        self.assertEqual(self.sign(totp="123456").status_code, 200)

    def test_checks_before_logging_in(self):
        for changes, words in [
            ({"roles": ["nobody"]}, "doesn't sign nobody"),
            ({"roles": []}, "at least one role"),
            ({"ttl": "2 days"}, "lifetime"),
            ({"instance": "lab.nothing"}, "isn't an OpenBao host"),
            ({"public_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc"}, "private key"),
        ]:
            response = self.sign(**changes)
            self.assertGreaterEqual(response.status_code, 400)
            self.assertIn(words, response.json()["detail"])
        self.assertEqual(self.bao.calls, [])

    def test_needs_the_tls_certificate(self):
        (self.repo / "secrets" / "home" / "openbao-tls.crt").unlink()
        response = self.sign()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.bao.calls, [])

    def test_needs_same_origin(self):
        body = {"instance": "home.openbao", "user": "admin", "password": "pw",
                "roles": ["homelab-admin"], "public_key": ed25519_key()}
        self.assertEqual(self.client.post("/api/ssh/sign", json=body).status_code, 403)


class TestKeys(unittest.TestCase):
    def test_public_key(self):
        self.assertTrue(public_key(ed25519_key()).startswith("ssh-ed25519 "))
        for text, words in [
            ("", "one public key"),
            ("ssh-dss AAAA", "doesn't sign ssh-dss"),
            ("ssh-ed25519 !!!", "damaged"),
            (certificate("x"), "certificate"),
            (ed25519_key() + "\n" + ed25519_key(b"j"), "one public key"),
        ]:
            with self.assertRaises(CertError) as caught:
                public_key(text)
            self.assertIn(words, str(caught.exception))

    def test_certificate_facts(self):
        facts = certificate_facts(certificate("lab-admin", key_id="userpass-admin-lab-admin"))
        self.assertEqual(facts, {"key_id": "userpass-admin-lab-admin", "principals": ["lab-admin"],
                                 "valid_after": 1000, "valid_before": 2000})
        self.assertIsNone(certificate_facts("ssh-ed25519-cert-v01@openssh.com AAAA"))


if __name__ == "__main__":
    unittest.main()


class FakeHealth:
    def __init__(self, status):
        self.status, self.calls = status, []

    def get(self, url, verify, timeout):
        self.calls.append((url, verify))
        if self.status is None:
            raise ConnectionError("down")
        return FakeResponse(self.status, {"version": "2.6.2"})

    def post(self, *a, **k):
        raise AssertionError("health reads only")


class TestOpenBaoHealth(SshCertTestCase):
    def health(self, status):
        from ui.server.networks import Networks
        from ui.server.openbao import OpenBaoHealth
        fake = FakeHealth(status)
        return OpenBaoHealth(self.repo, Networks(self.repo), session=fake).state(), fake

    def test_states(self):
        for status, state in ((200, "active"), (503, "sealed"), (501, "not initialized"), (None, "unreachable")):
            result, fake = self.health(status)
            home = next(h for h in result["hosts"] if h["id"] == "home.openbao")
            self.assertEqual(home["state"], state)
        url, verify = fake.calls[0]
        self.assertIn("/v1/sys/health", url)
        self.assertEqual(verify, str(self.repo / "secrets" / "home" / "openbao-tls.crt"))

    def test_token_warnings_from_the_renewal(self):
        # The daily renewal's record (playbooks/openbao-renew-tokens.yaml):
        # warnings for every OpenBao, behind a router or not.
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)
        iso = lambda days: (now + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        record = {"checked": iso(0), "tokens": [
            {"openbao": "home.openbao", "name": "nixlab-admin", "file": "secrets/home/openbao-admin-token",
             "state": "renewed", "renewed": iso(0), "expires": iso(32), "error": None},
            {"openbao": "agent-developer.openbao", "name": "deploy-agent-developer",
             "file": "secrets/agent-developer/openbao-deploy-token", "state": "refused",
             "renewed": None, "expires": None, "error": "refused: expired or revoked"}]}
        (self.repo / "ui-state").mkdir(exist_ok=True)
        (self.repo / "ui-state" / "openbao-tokens.json").write_text(json.dumps(record))
        self.addCleanup((self.repo / "ui-state" / "openbao-tokens.json").unlink)
        result, _ = self.health(200)
        self.assertEqual([t["name"] for t in result["tokens"]], ["deploy-agent-developer"])
        self.assertIn("Deploy agent-developer.openbao", result["tokens"][0]["message"])

    def test_no_record_no_token_warnings(self):
        result, _ = self.health(200)
        self.assertEqual(result["tokens"], [])

    def test_isolated_ones_arent_checked(self):
        result, fake = self.health(200)
        behind = [h for h in result["hosts"] if h["error"] and "Behind" in h["error"]]
        self.assertTrue(behind, result)  # agent-developer's own OpenBao, behind its router
        self.assertTrue(all(h["state"] == "unknown" for h in behind))
        self.assertEqual(len(fake.calls), 1)  # only home.openbao was asked

    def test_api(self):
        response = self.client.get("/api/openbao")
        self.assertEqual(response.status_code, 200)
        self.assertIn("home.openbao", [h["id"] for h in response.json()["hosts"]])


class FakeSealed:
    """A sealed OpenBao that needs `needed` keys."""

    def __init__(self, needed=1):
        self.needed, self.given = needed, []

    def post(self, url, json, verify, timeout, **_):
        assert url.endswith("/v1/sys/unseal")
        self.given.append(json["key"])
        return FakeResponse(200, {"sealed": len(self.given) < self.needed})


class TestUnseal(SshCertTestCase):
    def setUp(self):
        ask_again(self)
        super().setUp()
        (self.repo / "secrets" / "home" / "openbao-init.json").write_text(
            '{"unseal_keys_b64": ["KEY1", "KEY2"], "root_token": "ROOT"}')

    def unseal(self, fake):
        from ui.server.networks import Networks
        from ui.server.openbao import OpenBaoHealth
        return OpenBaoHealth(self.repo, Networks(self.repo), session=fake).unseal("home.openbao")

    def test_unseals_with_the_keys_it_needs(self):
        fake = FakeSealed(needed=1)
        self.assertEqual(self.unseal(fake)["state"], "unsealed")
        self.assertEqual(fake.given, ["KEY1"])

    def test_not_enough_keys(self):
        from ui.server.openbao import UnsealError
        with self.assertRaises(UnsealError) as caught:
            self.unseal(FakeSealed(needed=3))
        self.assertIn("Still sealed", str(caught.exception))
        self.assertNotIn("KEY", str(caught.exception))

    def test_no_init_file(self):
        from ui.server.openbao import UnsealError
        (self.repo / "secrets" / "home" / "openbao-init.json").unlink()
        with self.assertRaises(UnsealError):
            self.unseal(FakeSealed())

    def test_api_is_admin_only_and_asks_again(self):
        response = self.client.post("/api/openbao/home.openbao/unseal", json={}, headers=ORIGIN)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["step_up"])
        from ui.server.access import needed_role
        self.assertEqual(needed_role("POST", "/api/openbao/home.openbao/unseal"), "admin")
