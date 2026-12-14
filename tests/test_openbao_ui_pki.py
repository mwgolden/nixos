"""The UI machine's intermediate, pki-nixlab/, on its home network's
OpenBao (roles/openbao/tasks/pki.yml and tokens.yml, plugins/filter/pki.py;
docs/plans/HOME-CORE-ROADMAP.md, S9.1).

    .venv/bin/python -m unittest tests.test_openbao_ui_pki

pki.yml runs against a fake OpenBao on 127.0.0.1 that issues real
certificates, as a made-up network, uipkitest. Its files go to
secrets/uipkitest/ in this checkout, which the tests remove. The main
check: the requests for the network's own intermediate are the same with
and without the UI machine's settings, so adding pki-nixlab/ changes
nothing for the intermediates an OpenBao already keeps.
"""

import datetime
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

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
NETWORK = "uipkitest"
SECRETS = ROOT / "secrets" / NETWORK
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import network_config as nc  # noqa: E402
import pki  # noqa: E402

NETWORK_FILE = {
    "network": {"name": NETWORK, "type": "home", "bridge": "vmbr0", "cidr": "192.168.1.0/24",
                "gateway": "192.168.1.1", "nameserver": "192.168.1.1", "reserved": ["192.168.1.2"],
                "security": {"pki": {"provider": "openbao", "instance": f"{NETWORK}.openbao"}}},
    "hosts": [{"name": "openbao", "type": "openbao", "vm_id": 520, "ip": "192.168.1.20",
               "data_disk": {"size_gb": 10, "storage": "local-lvm"}, "settings": {"tls": "self-signed", "pki": True}}],
}
UI_SETTINGS = {"vm_id": 101, "name": "nixlab", "ip": "192.168.1.2", "network": NETWORK,
               "admin_key_files": ["~/.ssh/nixlab_admin.pub"]}


def pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode()


class FakeOpenBao:
    """Enough of OpenBao's API for pki.yml and tokens.yml, recording every
    request as (method, path, body)."""

    def __init__(self):
        self.requests, self.mounts, self.certs, self.keys = [], {"secret/": {}}, {}, {}
        self.used = []  # (method, path, token sent)
        self.roles, self.policies, self.tokens = {}, {}, {}
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self, method):
                path = self.path.split("?")[0].removeprefix("/v1/")
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                fake.requests.append((method, path, body))
                fake.used.append((method, path, self.headers.get("X-Vault-Token")))
                status, reply = fake.answer(method, path, body)
                self.send_response(status)
                if isinstance(reply, str):
                    self.send_header("Content-Type", "application/x-pem-file")
                    self.end_headers()
                    self.wfile.write(reply.encode())
                elif reply is None:
                    self.end_headers()
                else:
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(reply).encode())

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_PUT(self):
                self.handle_any("PUT")

            def do_DELETE(self):
                self.handle_any("DELETE")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def cert(self, subject, key, issuer_name, issuer_key, days, domains, path_length):
        now = datetime.datetime.now(datetime.timezone.utc)
        builder = (x509.CertificateBuilder()
                   .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
                   .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)]))
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=days))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=path_length), critical=True))
        if domains:
            builder = builder.add_extension(
                x509.NameConstraints(permitted_subtrees=[x509.DNSName(d) for d in domains], excluded_subtrees=None),
                critical=True)
        return builder.sign(issuer_key, hashes.SHA256())

    def answer(self, method, path, body):
        parts = path.split("/")
        if path == "sys/mounts" and method == "GET":
            return 200, {"data": self.mounts}
        if parts[:2] == ["sys", "mounts"] and method == "POST":
            self.mounts[parts[2] + "/"] = body
            return 204, None
        if parts[:2] == ["sys", "mounts"] and method == "DELETE":
            self.mounts.pop(parts[2] + "/", None)
            return 204, None
        if parts[:3] == ["sys", "policies", "acl"]:
            self.policies[parts[3]] = body["policy"]
            return 204, None
        if path == "auth/token/create-orphan":
            token = f"token-{len(self.tokens) + 1}"
            self.tokens[token] = body
            return 200, {"auth": {"client_token": token}}
        if path == "sys/capabilities-self":
            # Enough for admin-token.yml: what the token's policies name.
            names = self.tokens.get(self.used[-1][2], {}).get("policies", [])
            text = "".join(self.policies.get(n, "") for n in names)
            return 200, {p: (["create", "update"] if f'path "{p}"' in text else ["deny"]) for p in body["paths"]}
        if path == "auth/token/lookup-self":
            token = self.used[-1][2]
            return (200, {"data": self.tokens[token]}) if token in self.tokens else (403, {"errors": ["bad token"]})
        if path == "auth/token/lookup":
            return (200, {"data": self.tokens[body["token"]]}) if body.get("token") in self.tokens else (
                403, {"errors": ["bad token"]})
        if path in ("auth/token/renew", "auth/token/revoke"):
            return 200, {}
        mount = parts[0]
        rest = "/".join(parts[1:])
        if rest == "ca/pem":
            return (200, pem(self.certs[mount])) if mount in self.certs else (204, None)
        if rest == "root/generate/internal":
            key = ec.generate_private_key(ec.SECP384R1())
            self.keys[mount] = key
            self.certs[mount] = self.cert(body["common_name"], key, body["common_name"], key, 3650,
                                          body["permitted_dns_domains"], 1)
            return 200, {"data": {"certificate": pem(self.certs[mount])}}
        if rest == "issuer/default":
            return 200, {"data": {}}
        if rest == "intermediate/generate/internal":
            self.keys[mount] = ec.generate_private_key(ec.SECP256R1())
            return 200, {"data": {"csr": f"CSR for {mount}"}}
        if rest == "root/sign-intermediate":
            child = body["csr"].removeprefix("CSR for ")
            cert = self.cert(body["common_name"], self.keys[child], self.certs[mount].subject.rfc4514_string()[3:],
                             self.keys[mount], 1825, body["permitted_dns_domains"], 0)
            return 200, {"data": {"certificate": pem(cert)}}
        if rest == "intermediate/set-signed":
            self.certs[mount] = x509.load_pem_x509_certificate(body["certificate"].encode())
            return 200, {"data": {"imported_issuers": [f"issuer-{mount}"]}}
        if rest == "config/issuers":
            return 200, {"data": body}
        if parts[1:2] == ["roles"]:
            self.roles[f"{mount}/{parts[2]}"] = body
            return 204, None
        return 404, {"errors": [f"no handler for {method} {path}"]}


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
@unittest.skipIf(SECRETS.exists(), f"{SECRETS} exists; not touching it")
class TestPkiTasks(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.addCleanup(shutil.rmtree, SECRETS, True)
        SECRETS.mkdir(parents=True)
        self.bao = FakeOpenBao()
        self.addCleanup(self.bao.server.shutdown)
        self.settings = self.dir / "settings.yaml"
        self.settings.write_text(json.dumps(UI_SETTINGS))
        (self.dir / "play.yaml").write_text("""
- hosts: localhost
  gather_facts: false
  tasks:
    - ansible.builtin.include_role:
        name: openbao
        tasks_from: pki
      vars:
        nixlab: "{{ configs | network_config_inventory }}"
        vm: {id: uipkitest.openbao, name: openbao, network: {name: uipkitest}}
        openbao_settings: {pki: true}
        openbao_local_url: "{{ bao_url }}"
        openbao_uri_ca: ""
        openbao_init: {root_token: ROOT}
""")

    def play(self, settings_file=None, play="play.yaml", **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        variables = {"configs": {NETWORK: NETWORK_FILE}, "bao_url": self.bao.url,
                     "openbao_ui_host_settings_file": str(settings_file or self.settings), **extra}
        return subprocess.run([str(ANSIBLE_PLAYBOOK), str(self.dir / play), "-e", json.dumps(variables)],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_the_ui_intermediate_and_its_token(self):
        result = self.play()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("pki-nixlab/", self.bao.mounts)
        cert = self.bao.certs["pki-nixlab"]
        self.assertEqual(pki.x509_permitted_dns(pem(cert)), ["nixlab.home.arpa"])
        role = self.bao.roles["pki-nixlab/ui"]
        self.assertEqual(role["allowed_domains"], ["nixlab.home.arpa"])
        self.assertIs(role["allow_bare_domains"], True)
        self.assertIs(role["allow_subdomains"], False)
        self.assertEqual(role["allowed_ip_sans_cidr"], ["192.168.1.2/32"])
        self.assertNotIn("pki-nixlab/hosts", self.bao.roles)
        # The network's own role: a home network's hosts' exact names (S12.5).
        own = self.bao.roles[f"pki-{NETWORK}/hosts"]
        self.assertEqual(own["allowed_domains"], ["openbao.home.arpa"])
        self.assertIs(own["allow_subdomains"], False)
        self.assertIs(own["allow_bare_domains"], True)
        self.assertEqual(pki.x509_permitted_dns(pem(self.bao.certs[f"pki-{NETWORK}"])), ["openbao.home.arpa"])

        self.assertEqual(self.bao.policies["nixlab-ui-pki"],
                         'path "pki-nixlab/issue/ui" {\n  capabilities = ["update"]\n}\n')
        token_file = SECRETS / "openbao-nixlab-ui-pki-token"
        token = token_file.read_text().strip()
        self.assertEqual(self.bao.tokens[token]["policies"], ["nixlab-ui-pki"])
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(pki.x509_fingerprint((SECRETS / "openbao-pki-nixlab.crt").read_text()),
                         pki.x509_fingerprint(pem(cert)))

        # A second deploy keeps the intermediate and the token, and doesn't
        # call pki-nixlab/ unused, even when pruning.
        self.bao.requests.clear()
        result = self.play(openbao_pki_prune=True)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual(token_file.read_text().strip(), token)
        self.assertEqual(len(self.bao.tokens), 1)
        self.assertNotIn(("DELETE", "sys/mounts/pki-nixlab", {}), self.bao.requests)
        self.assertFalse(any(p.endswith("intermediate/generate/internal") for _, p, _ in self.bao.requests))
        self.assertNotIn("that no network's security.pki uses", result.stdout)

    def test_the_network_intermediates_are_unchanged(self):
        def theirs(requests):
            ui = ("pki-nixlab", "sys/mounts/pki-nixlab", "sys/policies/acl/nixlab-ui-pki", "auth/token/")
            # The root signing pki-nixlab's request goes to pki/, with its CSR.
            return [(m, p, b) for m, p, b in requests
                    if not p.startswith(ui) and b.get("csr") != "CSR for pki-nixlab"]

        without = self.play(settings_file=self.dir / "missing.yaml")
        self.assertEqual(without.returncode, 0, without.stdout[-4000:])
        self.assertNotIn("pki-nixlab/", self.bao.mounts)
        self.assertEqual(self.bao.tokens, {})
        before = theirs(self.bao.requests)

        shutil.rmtree(SECRETS)
        SECRETS.mkdir()
        self.bao.server.shutdown()
        self.bao = FakeOpenBao()
        self.addCleanup(self.bao.server.shutdown)
        with_ui = self.play()
        self.assertEqual(with_ui.returncode, 0, with_ui.stdout[-4000:])
        after = theirs(self.bao.requests)

        def shape(requests):
            # Certificates and CSRs differ from run to run; the requests don't.
            return [(m, p, sorted(b)) if "certificate" in b or "csr" in b else (m, p, b) for m, p, b in requests]

        self.assertEqual(shape(after), shape(before))

    def test_not_this_hosts_when_the_ui_is_elsewhere(self):
        self.settings.write_text(json.dumps(dict(UI_SETTINGS, network="home")))
        result = self.play()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertNotIn("pki-nixlab/", self.bao.mounts)

    def test_the_admin_token(self):
        """As configure.yml runs them (roadmap S10.1, S10.2): the token is
        chosen, the admin token made or renewed, chosen again, then the
        deploy's work, here pki.yml. Its policy names this host's
        intermediates, the UI's included; the token is made once and kept;
        after it exists, only what is kept for the root token uses that."""
        (self.dir / "admin.yaml").write_text("""
- hosts: localhost
  gather_facts: false
  vars:
    nixlab: "{{ configs | network_config_inventory }}"
    vm: {id: uipkitest.openbao, name: openbao, network: {name: uipkitest}}
    openbao_settings: {pki: true, kv_mounts: [], ssh_user_ca: false, ssh_host_ca: false, admins: [], admin_mfa: false}
    openbao_local_url: "{{ bao_url }}"
    openbao_uri_ca: ""
    openbao_init: {root_token: ROOT}
  tasks:
    - {ansible.builtin.include_role: {name: openbao, tasks_from: token}}
    - {ansible.builtin.include_role: {name: openbao, tasks_from: admin-token}}
    - {ansible.builtin.include_role: {name: openbao, tasks_from: token}}
    - {ansible.builtin.include_role: {name: openbao, tasks_from: pki}}
""")
        result = self.play(play="admin.yaml")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("This deploy uses the root token", result.stdout)
        sys.path.insert(0, str(ROOT / "plugins" / "filter"))
        import openbao_admin
        expected = openbao_admin.openbao_admin_policy(
            [NETWORK], [{"mount": f"pki-{NETWORK}"}, {"mount": "pki-nixlab", "role": "ui"}],
            [f"deploy-{NETWORK}", "nixlab-ui-pki"], [],
            pki=True)
        self.assertEqual(self.bao.policies["nixlab-admin"], expected)
        token_file = SECRETS / "openbao-admin-token"
        token = token_file.read_text().strip()
        self.assertEqual(self.bao.tokens[token]["policies"], ["nixlab-admin"])
        self.assertEqual(self.bao.tokens[token]["period"], "768h")
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
        # Once it's made, only making the root uses the root token.
        made = next(i for i, (m, p, _) in enumerate(self.bao.used) if p == "auth/token/create-orphan")
        after = [(m, p) for m, p, t in self.bao.used[made + 1:] if t == "ROOT"]
        self.assertEqual(after, [("POST", "sys/mounts/pki"), ("POST", "pki/root/generate/internal")])

        self.bao.used.clear()
        result = self.play(play="admin.yaml")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("This deploy uses the admin token (nixlab-admin)", result.stdout)
        self.assertEqual(token_file.read_text().strip(), token)
        self.assertEqual([t["policies"] for t in self.bao.tokens.values()].count(["nixlab-admin"]), 1)
        # The second deploy sends the root token nowhere.
        self.assertEqual([(m, p) for m, p, t in self.bao.used if t == "ROOT"], [])
        self.assertIn(("PUT", "sys/policies/acl/nixlab-admin", token), self.bao.used)
        self.assertIn(("POST", f"pki-{NETWORK}/roles/hosts", token), self.bao.used)

        # An admin token whose policy can't rewrite itself (made before it
        # could): the root token writes the new one, once.
        self.bao.policies["nixlab-admin"] = expected.replace('path "sys/policies/acl/nixlab-admin"', 'path "x"')
        self.bao.used.clear()
        result = self.play(play="admin.yaml")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("the root token writes the new one this time", result.stdout)
        self.assertIn(("PUT", "sys/policies/acl/nixlab-admin", "ROOT"), self.bao.used)
        self.assertEqual(self.bao.policies["nixlab-admin"], expected)
        self.assertEqual([p for m, p, t in self.bao.used if t == "ROOT"],
                         ["sys/policies/acl/nixlab-admin", "auth/token/lookup", "auth/token/renew"])

        # A refused admin token: back to the root token, and a new one made.
        token_file.write_text("revoked\n")
        self.bao.used.clear()
        result = self.play(play="admin.yaml")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("was refused (expired or revoked)", result.stdout)
        self.assertNotEqual(token_file.read_text().strip(), "revoked")


class TestFilter(unittest.TestCase):
    def setUp(self):
        self.inv = nc.network_config_inventory({NETWORK: NETWORK_FILE})

    def test_entry(self):
        (entry,) = pki.pki_ui_host(UI_SETTINGS, self.inv, f"{NETWORK}.openbao")
        self.assertEqual((entry["mount"], entry["domains"], entry["ip_cidrs"], entry["role"], entry["bare"]),
                         ("pki-nixlab", ["nixlab.home.arpa"], ["192.168.1.2/32"], "ui", True))
        self.assertEqual(entry["file"], f"secrets/{NETWORK}/openbao-pki-nixlab.crt")
        self.assertEqual(entry["token"]["file"], f"secrets/{NETWORK}/openbao-nixlab-ui-pki-token")

    def test_none(self):
        self.assertEqual(pki.pki_ui_host({}, self.inv, f"{NETWORK}.openbao"), [])
        self.assertEqual(pki.pki_ui_host(UI_SETTINGS, self.inv, "other.openbao"), [])
        self.assertEqual(pki.pki_ui_host(dict(UI_SETTINGS, network="nowhere"), self.inv, f"{NETWORK}.openbao"), [])

    def test_stale_mounts_keep_it(self):
        mounts = ["pki/", f"pki-{NETWORK}/", "pki-nixlab/", "pki-gone/"]
        self.assertEqual(pki.pki_stale_mounts(mounts, self.inv, f"{NETWORK}.openbao"), ["pki-gone", "pki-nixlab"])
        extra = pki.pki_ui_host(UI_SETTINGS, self.inv, f"{NETWORK}.openbao")
        self.assertEqual(pki.pki_stale_mounts(mounts, self.inv, f"{NETWORK}.openbao", extra), ["pki-gone"])


if __name__ == "__main__":
    unittest.main()
