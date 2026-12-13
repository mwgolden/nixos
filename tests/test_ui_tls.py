"""The UI machine's own certificate (ui/server/tlscert.py) and the server
serving it (ui/server/__main__.py; roadmap S9.2).

    .venv/bin/python -m unittest tests.test_ui_tls

The renewal runs against a fake OpenBao that issues real certificates
from a throwaway root and intermediate. The server runs on 127.0.0.1 on
free ports, with HTTPS and the plain local listener, and is checked to
wait for its certificate and to pick up a renewed one.
"""

import asyncio
import datetime
import io
import ipaddress
import os
import pathlib
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import requests
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from fastapi.testclient import TestClient
    from ui.server import tlscert
    from ui.server.access import local_hosts
    from ui.server.app import create_app
except ImportError as err:  # the UI's libraries aren't installed
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

from tests.test_ui_server import FakeProxmox, PASSWORD, SECRET, make_accounts, make_repo  # noqa: E402
from ui.server import totp  # noqa: E402

NAMES = ["nixlab.home.arpa", "192.168.1.2"]
NOW = datetime.datetime(2026, 12, 13, tzinfo=datetime.timezone.utc)


def pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


class Authority:
    """A root and an intermediate, issuing leaf certificates."""

    def __init__(self, name="test"):
        self.root_key = ec.generate_private_key(ec.SECP256R1())
        self.root = self.ca(f"{name} root", self.root_key, None, None)
        self.int_key = ec.generate_private_key(ec.SECP256R1())
        self.intermediate = self.ca(f"{name} intermediate", self.int_key, self.root, self.root_key)

    @staticmethod
    def ca(cn, key, issuer, issuer_key):
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=400)
        return (x509.CertificateBuilder().subject_name(subject)
                .issuer_name(issuer.subject if issuer else subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=4000))
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False,
                                             key_encipherment=False, data_encipherment=False, key_agreement=False,
                                             key_cert_sign=True, crl_sign=True, encipher_only=False,
                                             decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    (issuer_key or key).public_key()), critical=False)
                .sign(issuer_key or key, hashes.SHA256()))

    def leaf(self, names, days=365, start=None):
        key = ec.generate_private_key(ec.SECP256R1())
        dns, ips = tlscert.split_names(names)
        start = start or datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns[0] if dns else "x")]))
                .issuer_name(self.intermediate.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=days))
                .add_extension(x509.SubjectAlternativeName(
                    [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]),
                    critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.int_key.public_key()),
                               critical=False)
                .sign(self.int_key, hashes.SHA256()))
        return cert, key

    def files(self, names, **kw):
        cert, key = self.leaf(names, **kw)
        return pem(cert) + pem(self.intermediate), key_pem(key)


class Response:
    def __init__(self, status, data):
        self.status_code, self.data = status, data

    def json(self):
        return self.data


class FakeOpenBao:
    """Stands in for requests.Session: renew-self and issue, with one
    token, issuing from an Authority."""

    def __init__(self, authority, token="the-token", days=365, names_override=None, include_root=True):
        self.authority, self.token, self.days = authority, token, days
        self.names_override, self.include_root = names_override, include_root
        self.calls, self.down = [], False

    def post(self, url, json=None, verify=None, timeout=None, headers=None):
        path = url.split("/v1/", 1)[1]
        self.calls.append((path, json, verify))
        if self.down:
            raise requests.ConnectionError("down")
        if headers.get("X-Vault-Token") != self.token:
            return Response(403, {"errors": ["permission denied"]})
        if path == "auth/token/renew-self":
            return Response(200, {"auth": {"lease_duration": 768 * 3600}})
        if path == "pki-nixlab/issue/ui":
            names = self.names_override or ([json["common_name"]] + [n for n in json["alt_names"].split(",") if n]
                                            + [n for n in json["ip_sans"].split(",") if n])
            cert, key = self.authority.leaf(names, days=self.days)
            chain = [pem(self.authority.intermediate)] + ([pem(self.authority.root)] if self.include_root else [])
            return Response(200, {"data": {"certificate": pem(cert), "issuing_ca": chain[0], "ca_chain": chain,
                                           "private_key": key_pem(key)}})
        return Response(404, {"errors": ["no handler"]})


class TestState(unittest.TestCase):
    def setUp(self):
        self.authority = Authority()
        self.ca = pem(self.authority.root)

    def test_keep(self):
        cert, key = self.authority.files(NAMES)
        self.assertEqual(tlscert.state(cert, key, self.ca, NAMES), "keep")

    def test_reasons(self):
        cert, key = self.authority.files(NAMES)
        other_cert, other_key = self.authority.files(NAMES)
        self.assertEqual(tlscert.state("", "", self.ca, NAMES), "there is none")
        self.assertEqual(tlscert.state("junk", key, self.ca, NAMES), "the files can't be read")
        self.assertEqual(tlscert.state(cert, other_key, self.ca, NAMES), "the key isn't the certificate's")
        self.assertEqual(tlscert.state(cert, key, pem(Authority("other").root), NAMES),
                         "it isn't signed by the trusted root")
        only_name, only_name_key = self.authority.files(NAMES[:1])
        self.assertEqual(tlscert.state(only_name, only_name_key, self.ca, NAMES), "it isn't for 192.168.1.2")
        short, short_key = self.authority.files(NAMES, days=20)
        self.assertEqual(tlscert.state(short, short_key, self.ca, NAMES), "19 days are left")
        self.assertEqual(tlscert.state(short, short_key, self.ca, NAMES, renew_days=0), "keep")
        later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)
        self.assertEqual(tlscert.state(short, short_key, self.ca, NAMES, now=later), "it has expired")

    def test_a_leaf_without_its_intermediate_isnt_kept(self):
        cert, key = self.authority.leaf(NAMES)
        self.assertEqual(tlscert.state(pem(cert), key_pem(key), self.ca, NAMES), "it isn't signed by the trusted root")


class TestRun(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.authority = Authority()
        (self.dir / "ca.crt").write_text(pem(self.authority.root))
        (self.dir / "token").write_text("the-token\n")
        self.env = {
            "NIXLAB_UI_PKI_URL": "https://192.168.1.20:8200/",
            "NIXLAB_UI_PKI_CA": str(self.dir / "ca.crt"),
            "NIXLAB_UI_PKI_ISSUE": "pki-nixlab/issue/ui",
            "NIXLAB_UI_PKI_TOKEN": str(self.dir / "token"),
            "NIXLAB_UI_NAMES": ",".join(NAMES),
            "NIXLAB_UI_TLS_CERT": str(self.dir / "cert.pem"),
            "NIXLAB_UI_TLS_KEY": str(self.dir / "key.pem"),
        }
        self.bao = FakeOpenBao(self.authority)

    def run_once(self, **kw):
        out = io.StringIO()
        code = tlscert.run(self.env, session=self.bao, out=out, **kw)
        return code, out.getvalue()

    def files(self):
        return (self.dir / "cert.pem").read_text(), (self.dir / "key.pem").read_text()

    def test_first_certificate_then_kept(self):
        code, said = self.run_once()
        self.assertEqual(code, 0, said)
        self.assertIn("New certificate for nixlab.home.arpa, 192.168.1.2 (there is none)", said)
        self.assertEqual([c[0] for c in self.bao.calls], ["auth/token/renew-self", "pki-nixlab/issue/ui"])
        path, body, verify = self.bao.calls[1]
        self.assertEqual(body, {"common_name": "nixlab.home.arpa", "alt_names": "", "ip_sans": "192.168.1.2",
                                "format": "pem"})
        self.assertEqual(verify, str(self.dir / "ca.crt"))
        cert, key = self.files()
        # The certificate and the intermediate, without the root.
        chain = x509.load_pem_x509_certificates(cert.encode())
        self.assertEqual([c.subject for c in chain], [chain[0].subject, self.authority.intermediate.subject])
        self.assertEqual(tlscert.state(cert, key, pem(self.authority.root), NAMES), "keep")
        self.assertEqual(oct((self.dir / "key.pem").stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct((self.dir / "cert.pem").stat().st_mode & 0o777), "0o644")
        self.assertFalse(list(self.dir.glob("*.new")))

        self.bao.calls.clear()
        code, said = self.run_once()
        self.assertEqual(code, 0, said)
        self.assertIn("Kept the certificate", said)
        self.assertEqual([c[0] for c in self.bao.calls], ["auth/token/renew-self"])
        self.assertEqual(self.files(), (cert, key))

    def test_renewed_near_its_end(self):
        cert, key = self.authority.files(NAMES, days=10)
        (self.dir / "cert.pem").write_text(cert)
        (self.dir / "key.pem").write_text(key)
        code, said = self.run_once()
        self.assertEqual(code, 0, said)
        self.assertIn("(9 days are left)", said)
        self.assertNotEqual(self.files()[0], cert)

    def test_renewed_for_a_new_root(self):
        cert, key = Authority("old").files(NAMES)
        (self.dir / "cert.pem").write_text(cert)
        (self.dir / "key.pem").write_text(key)
        code, said = self.run_once()
        self.assertEqual(code, 0, said)
        self.assertIn("(it isn't signed by the trusted root)", said)

    def test_no_token_yet(self):
        (self.dir / "token").unlink()
        code, said = self.run_once()
        self.assertEqual(code, 0)
        self.assertIn("comes with the bootstrap set", said)
        self.assertEqual(self.bao.calls, [])

    def test_refused_or_down_keeps_the_old_one(self):
        cert, key = self.authority.files(NAMES, days=10)
        (self.dir / "cert.pem").write_text(cert)
        (self.dir / "key.pem").write_text(key)
        (self.dir / "token").write_text("revoked\n")
        code, said = self.run_once()
        self.assertEqual(code, 1)
        self.assertIn("auth/token/renew-self: HTTP 403: permission denied", said)
        self.bao.down = True
        code, said = self.run_once()
        self.assertEqual(code, 1)
        self.assertIn("can't be reached: ConnectionError", said)
        self.assertEqual(self.files(), (cert, key))

    def test_a_wrong_certificate_isnt_installed(self):
        self.bao.names_override = ["other.home.arpa"]
        code, said = self.run_once()
        self.assertEqual(code, 1)
        self.assertIn("doesn't check out (it isn't for nixlab.home.arpa, 192.168.1.2)", said)
        self.assertFalse((self.dir / "cert.pem").exists())
        self.assertFalse((self.dir / "key.pem").exists())

    def test_settings_missing(self):
        del self.env["NIXLAB_UI_PKI_URL"]
        self.assertEqual(self.run_once()[0], 2)
        self.env["NIXLAB_UI_PKI_URL"] = "https://x"
        self.env["NIXLAB_UI_NAMES"] = "192.168.1.2"
        self.assertEqual(self.run_once()[0], 2)


class TestAccessBySchema(unittest.TestCase):
    """HTTPS for the names, plain HTTP for 127.0.0.1 alone (the tunnel)."""

    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        self.accounts = make_accounts(self.repo)
        self.app = create_app(self.accounts, local_hosts(443, NAMES), root=self.repo, web_dist=self.repo / "web",
                              proxmox=FakeProxmox(), secure=True, plain_hosts=local_hosts(8470))

    def log_in(self, client, origin):
        code = totp.code_at(SECRET, totp.step_at())
        self.accounts._change(lambda data: data["users"]["admin"].__setitem__("totp_last_step", -1))
        return client.post("/api/login", json={"name": "admin", "password": PASSWORD, "code": code},
                           headers={"Origin": origin})

    def test_https_names(self):
        client = TestClient(self.app, base_url="https://nixlab.home.arpa")
        response = self.log_in(client, "https://nixlab.home.arpa")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("Secure", response.headers["set-cookie"])
        self.assertIn("strict-transport-security", response.headers)
        # The tunnel's name isn't an HTTPS one.
        self.assertEqual(client.get("/", headers={"Host": "127.0.0.1:8470"}).status_code, 421)

    def test_plain_local(self):
        client = TestClient(self.app, base_url="http://127.0.0.1:8470")
        response = self.log_in(client, "http://127.0.0.1:8470")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("Secure", response.headers["set-cookie"])
        self.assertNotIn("strict-transport-security", response.headers)
        self.assertEqual(client.get("/api/networks").status_code, 200)
        # The UI's names aren't served over plain HTTP, nor are HTTPS origins taken.
        self.assertEqual(client.get("/", headers={"Host": "nixlab.home.arpa"}).status_code, 421)
        self.assertEqual(client.post("/api/logout", headers={"Origin": "https://nixlab.home.arpa"}).status_code, 403)

    def test_no_plain_hosts_no_plain_http(self):
        app = create_app(self.accounts, local_hosts(443, NAMES), root=self.repo, web_dist=self.repo / "web",
                         proxmox=FakeProxmox(), secure=True)
        client = TestClient(app, base_url="http://127.0.0.1:443")
        self.assertEqual(client.get("/").status_code, 421)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestServing(unittest.TestCase):
    """ui.server's serve(): HTTPS once the files exist, reloaded when they change."""

    def setUp(self):
        from ui.server.__main__ import options
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        self.authority = Authority()
        self.port, self.local = free_port(), free_port()
        self.args = options(["--port", str(self.port), "--local-port", str(self.local), "--name", "localhost",
                             "--tls-cert", str(self.dir / "cert.pem"), "--tls-key", str(self.dir / "key.pem")],
                            environ={})
        app = create_app(make_accounts(self.repo), local_hosts(self.port, ["localhost"]), root=self.repo,
                         web_dist=self.repo / "web", proxmox=FakeProxmox(), secure=True,
                         plain_hosts=local_hosts(self.local))
        self.said = []
        self.loop = asyncio.new_event_loop()
        self.stop = asyncio.Event()
        self.error = []

        def run():
            asyncio.set_event_loop(self.loop)
            from ui.server.__main__ import serve
            try:
                self.loop.run_until_complete(serve(app, self.args, self.said.append, check_seconds=0.1,
                                                   stop=self.stop))
            except BaseException as err:  # noqa: BLE001 - reported by the test
                self.error.append(err)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.addCleanup(self.finish)

    def finish(self):
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.error, [])

    def install(self, days=365):
        cert, key = self.authority.files(["localhost", "127.0.0.1"], days=days)
        tlscert.write(self.dir / "key.pem", key, 0o600)
        tlscert.write(self.dir / "cert.pem", cert, 0o644)
        return x509.load_pem_x509_certificates(cert.encode())[0]

    def served(self):
        """The serial number of the certificate the HTTPS port serves, or None."""
        context = ssl.create_default_context(cafile=None)
        context.load_verify_locations(cadata=pem(self.authority.root))
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=2) as raw:
                with context.wrap_socket(raw, server_hostname="localhost") as tls:
                    return x509.load_der_x509_certificate(tls.getpeercert(binary_form=True)).serial_number
        except OSError:
            return None

    def wait_for(self, check, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            value = check()
            if value:
                return value
            time.sleep(0.1)
        self.fail(f"timed out; the server said {self.said}")

    def test_waits_for_its_certificate_then_reloads_it(self):
        # The local listener answers at once, HTTPS not yet.
        local = self.wait_for(lambda: self.get(f"http://127.0.0.1:{self.local}/api/session"))
        self.assertEqual(local, 200)
        self.assertIsNone(self.served())
        self.assertTrue(any("No TLS certificate yet" in s for s in self.said))

        first = self.install()
        self.wait_for(lambda: self.served() == first.serial_number)
        second = self.install()
        self.wait_for(lambda: self.served() == second.serial_number)
        self.assertIn("Loaded the renewed TLS certificate.", self.said)

    def get(self, url):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return response.status
        except OSError:
            return None


class TestOptions(unittest.TestCase):
    def test_local_port(self):
        from ui.server.__main__ import options
        env = {"NIXLAB_UI_LISTEN": "192.168.1.2", "NIXLAB_UI_PORT": "443", "NIXLAB_UI_LOCAL_PORT": "8470",
               "NIXLAB_UI_TLS_CERT": "c", "NIXLAB_UI_TLS_KEY": "k", "NIXLAB_UI_NAMES": ",".join(NAMES)}
        args = options([], environ=env)
        self.assertEqual((args.listen, args.port, args.local_port, args.names),
                         ("192.168.1.2", 443, 8470, NAMES))
        import contextlib
        for argv, environ in ((["--local-port", "8471"], {}),
                              (["--local-port", "8470", "--tls-cert", "c", "--tls-key", "k"], {})):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                options(argv, environ=environ)


if __name__ == "__main__":
    unittest.main()
