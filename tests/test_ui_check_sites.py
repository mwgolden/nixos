"""Tests for the proxy's sites check (ui/server/check_sites.py;
docs/plans/SCHEDULED-CHECKS.md, E2).

    .venv/bin/python -m unittest tests.test_ui_check_sites
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import datetime  # noqa: E402
import socket  # noqa: E402
import ssl  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

from tls_fixtures import NOW, key_pem, make_ca, make_leaf, pem  # noqa: E402
from ui.server.check_sites import check, pki_root_file, probe, proxy_sites, site_items  # noqa: E402
from ui.server.networks import load_filter  # noqa: E402


def route(name, host, port, external):
    return {"name": name, "fqdn": f"{name}.lab.home.arpa", "host": host, "port": port, "external": external}


def inventory():
    openbao = {"provider": "openbao", "instance": "home.openbao"}
    internal = {"provider": "proxy-internal", "instance": ""}
    return {
        "hosts": {"lab.proxy": {"name": "proxy", "ip": "10.1.1.10"}, "home.proxy": {"name": "proxy", "ip": "192.168.1.20"},
                  "shared.web-proxy": {"name": "web-proxy", "ip": "10.5.0.3"}},
        "networks": {
            "lab": {"type": "isolated", "proxy": "proxy", "proxy_id": "lab.proxy", "router_wan_ip": "192.168.1.13",
                    "security": {"pki": openbao},
                    "proxy_routes": [route("git", "gitea", 3000, True), route("api", "web", 8080, False)]},
            "home": {"type": "home", "proxy": "proxy", "proxy_id": "home.proxy", "security": {"pki": openbao},
                     "proxy_routes": [{"name": "grafana", "fqdn": "grafana.home.arpa", "host": "monitoring", "port": 3000,
                                       "external": False}]},
            "shared": {"type": "isolated", "proxy": "web-proxy", "proxy_id": "shared.web-proxy", "router_wan_ip": "",
                       "security": {"pki": internal},
                       "proxy_routes": [{"name": "docs", "fqdn": "docs.shared.home.arpa", "host": "web", "port": 80,
                                         "external": True}]},
            "quiet": {"type": "isolated", "proxy_routes": []},
        },
    }


class Sites(unittest.TestCase):
    def test_where_each_is_asked(self):
        sites = {s["fqdn"]: s for s in proxy_sites(inventory())}
        self.assertEqual(list(sites), ["grafana.home.arpa", "api.lab.home.arpa", "git.lab.home.arpa", "docs.shared.home.arpa"])
        git = sites["git.lab.home.arpa"]
        self.assertEqual((git["address"], git["url"], git["proxy"], git["host"], git["root"]),
                         ("192.168.1.13", "https://git.lab.home.arpa/", "lab.proxy", "lab.gitea",
                          "secrets/home/openbao-pki-root.crt"))
        # Internal on an isolated network: not from here.
        self.assertIsNone(sites["api.lab.home.arpa"]["address"])
        self.assertIn("internal route", sites["api.lab.home.arpa"]["why"])
        # Home: the proxy itself, internal or not.
        self.assertEqual(sites["grafana.home.arpa"]["address"], "192.168.1.20")
        # The proxy's own CA; no WAN address in the file.
        docs = sites["docs.shared.home.arpa"]
        self.assertEqual(docs["root"], "secrets/shared/web-proxy-ca.crt")
        self.assertIsNone(docs["address"])
        self.assertIn("no WAN address", docs["why"])

    def test_the_root_file_is_the_plugins(self):
        self.assertEqual(pki_root_file("home.openbao"), load_filter(ROOT, "pki").pki_root_file("home.openbao"))


class Server:
    """A TLS server on 127.0.0.1 that answers each request with status, serving chain."""

    def __init__(self, chain, key, status=200, handshake=True):
        self.tmp = tempfile.TemporaryDirectory()
        cert_file, key_file = pathlib.Path(self.tmp.name) / "c.pem", pathlib.Path(self.tmp.name) / "k.pem"
        cert_file.write_text("".join(pem(c) for c in chain))
        key_file.write_text(key_pem(key))
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(cert_file, key_file)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.status, self.handshake = status, handshake
        self.requests = []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            if not self.handshake:
                continue  # never answers: the client times out
            try:
                with self.ctx.wrap_socket(conn, server_side=True) as tls_conn:
                    self.requests.append(tls_conn.recv(1024).decode())
                    tls_conn.sendall(f"HTTP/1.1 {self.status} OK\r\nContent-Length: 0\r\n\r\n".encode())
            except (OSError, ssl.SSLError):
                pass

    def close(self):
        self.sock.close()
        self.tmp.cleanup()


class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root, root_key = make_ca("nixlab root")
        cls.inter, cls.inter_key = make_ca("nixlab lab", issuer=cls.root, issuer_key=root_key)
        cls.other_root, _ = make_ca("someone else")

    def serve(self, days=90, names=("git.lab.home.arpa",), **kw):
        leaf, key = make_leaf(self.inter, self.inter_key, list(names), days=days)
        server = Server([leaf, self.inter], key, **kw)
        self.addCleanup(server.close)
        return server

    def ask(self, server, fqdn="git.lab.home.arpa", root=None, **kw):
        return probe(fqdn, "127.0.0.1", pem(self.root) if root is None else root, port=server.port, **kw)

    def test_answers(self):
        server = self.serve()
        result = self.ask(server)
        self.assertEqual((result["state"], result["status"]), ("answers", 200), result)
        self.assertAlmostEqual(result["days_left"], 90, delta=0.2)
        self.assertIn("Host: git.lab.home.arpa", server.requests[0])

    def test_status_is_reported(self):
        self.assertEqual(self.ask(self.serve(status=502))["status"], 502)

    def test_untrusted(self):
        result = self.ask(self.serve(), root=pem(self.other_root))
        self.assertEqual(result["state"], "untrusted")
        self.assertIn("doesn't chain to the root", result["detail"])

    def test_wrong_name(self):
        result = self.ask(self.serve(names=("other.lab.home.arpa",)))
        self.assertEqual(result["state"], "wrong-name")
        self.assertIn("other.lab.home.arpa", result["detail"])

    def test_expired(self):
        result = self.ask(self.serve(days=10), now=NOW + datetime.timedelta(days=12))
        self.assertEqual(result["state"], "expired")
        self.assertIn("ended 2 days ago", result["detail"])

    def test_no_root_known_checks_the_rest(self):
        self.assertEqual(self.ask(self.serve(), root="")["state"], "answers")

    def test_refused_and_timeout(self):
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        self.assertEqual(probe("git.lab.home.arpa", "127.0.0.1", None, port=port)["state"], "refused")
        silent = self.serve(handshake=False)
        result = self.ask(silent, timeout=0.3)
        self.assertEqual(result["state"], "timeout", result)


class Items(unittest.TestCase):
    SITE = {"network": "lab", "fqdn": "git.lab.home.arpa", "url": "https://git.lab.home.arpa/", "proxy": "lab.proxy",
            "host": "lab.gitea", "port": 3000}

    def items(self, **result):
        return site_items(self.SITE, {"state": "answers", "status": 200, "days_left": 90, "detail": None, **result})

    def test_well(self):
        self.assertEqual(self.items(), [])

    def test_down(self):
        items = self.items(state="refused", detail="Connection refused", status=None, days_left=None)
        self.assertEqual([(i["id"], i["severity"], i["subject"]) for i in items], [("site:git.lab.home.arpa", "bad", "lab.proxy")])
        self.assertIn("refuses the connection: Connection refused", items[0]["text"])
        self.assertEqual(items[0]["link"], "#/networks/lab/host/proxy")

    def test_days_left(self):
        self.assertEqual([i["severity"] for i in self.items(days_left=20)], ["warn"])
        self.assertEqual([i["severity"] for i in self.items(days_left=3.5)], ["bad"])
        self.assertIn("ends in 1 day.", self.items(days_left=1.2)[0]["text"])

    def test_backend_down(self):
        items = self.items(status=502)
        self.assertEqual([i["id"] for i in items], ["site-status:git.lab.home.arpa"])
        self.assertIn("lab.gitea (port 3000) isn't answering", items[0]["text"])


class CheckTest(unittest.TestCase):
    def test_a_run(self):
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, root)
        (root / "secrets" / "home").mkdir(parents=True)
        (root / "secrets" / "home" / "openbao-pki-root.crt").write_text("ROOT PEM")
        asked = []

        def fake_probe(fqdn, address, root_pem):
            asked.append((fqdn, address, root_pem))
            return {"state": "answers", "status": 200, "days_left": 10 if fqdn.startswith("git") else 200, "detail": None}

        class Files:
            def inventory(self):
                return inventory()

        items, state = check(root, Files, probe_fn=fake_probe).run({})
        self.assertEqual(sorted(a[0] for a in asked), ["git.lab.home.arpa", "grafana.home.arpa"])
        self.assertIn(("git.lab.home.arpa", "192.168.1.13", "ROOT PEM"), asked)
        ids = [i["id"] for i in items]
        self.assertIn("site-cert:git.lab.home.arpa", ids)
        # shared's CA file isn't here; docs isn't asked (no WAN address), so nothing is said about its root.
        self.assertNotIn("site-root:secrets/shared/web-proxy-ca.crt", ids)
        self.assertEqual(state["sites"]["api.lab.home.arpa"]["state"], "not-checked")
        self.assertEqual(state["sites"]["git.lab.home.arpa"]["days_left"], 10)


class ApiTest(unittest.TestCase):
    def test_sites_results_for_viewers(self):
        import shutil
        from fastapi.testclient import TestClient
        from tests.test_ui_server import BASE, PORT, FakeProxmox, log_in, make_accounts, make_repo
        from ui.server.access import local_hosts
        from ui.server.app import create_app
        from ui.server.checks import Store

        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo)
        (repo / "web").mkdir()
        (repo / "web" / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(repo)
        client = TestClient(create_app(accounts, local_hosts(PORT), root=repo, web_dist=repo / "web", proxmox=FakeProxmox(),
                                       run_checks=False), base_url=BASE)
        self.assertEqual(log_in(client, accounts).status_code, 200)
        self.assertEqual(client.get("/api/checks/sites").json(), {"sites": {}, "ran_at": None})
        Store(repo).save("sites", [], state={"sites": {"git.lab.home.arpa": {"state": "answers", "days_left": 80}}})
        got = client.get("/api/checks/sites").json()
        self.assertEqual(got["sites"]["git.lab.home.arpa"]["state"], "answers")
        self.assertIsNotNone(got["ran_at"])


if __name__ == "__main__":
    unittest.main()
