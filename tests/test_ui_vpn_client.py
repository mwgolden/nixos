"""Tests for a VPN peer's client file in the web UI
(docs/plans/NETWORK-FEATURES-UI.md, N4.1): a peer that brought its own key
gets its placeholder file, to operators; a key the deploy made needs an
admin and a fresh code, and is logged without the file.

    .venv/bin/python -m unittest discover -s tests -p test_ui_vpn_client.py
"""

import json
import pathlib
import shutil
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server import totp
    from ui.server.access import local_hosts
    from ui.server.app import create_app
except ImportError as err:  # pragma: no cover
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

from tests.test_ui_server import BASE, ask_again, ORIGIN, PASSWORD, PORT, SECRET, FakeProxmox, log_in, make_accounts, make_repo  # noqa: E402

KEY = "x" * 43 + "="
PRIVATE = "PRIVATEKEYPRIVATEKEYPRIVATEKEYPRIVATEKEY12="
VPN = """      vpn:
        cidr: 10.200.0.0/24
        peers:
          - name: laptop
            ip: 10.200.0.2
          - name: phone
            ip: 10.200.0.3
            public_key: {key}
""".format(key=KEY)


class VpnClient(unittest.TestCase):
    def setUp(self):
        ask_again(self)
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        lab = self.repo / "networks" / "lab.yaml"
        text = lab.read_text()
        anchor = "        - 10.0.0.0/8\n"
        self.assertIn(anchor, text)
        lab.write_text(text.replace(anchor, anchor + VPN, 1))
        self.vpn = self.repo / "secrets" / "lab" / "vpn"
        self.vpn.mkdir(parents=True)
        (self.vpn / "laptop.conf").write_text(f"[Interface]\nPrivateKey = {PRIVATE}\n")
        (self.vpn / "phone.conf").write_text("[Interface]\nPrivateKey = <the device's own private key>\n")
        self.accounts = make_accounts(self.repo)
        self.accounts.add("olivia", PASSWORD, "operator", SECRET)
        app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=self.repo / "web", proxmox=FakeProxmox())
        self.client = TestClient(app, base_url=BASE)

    def code(self, name="admin"):
        self.accounts._change(lambda data: data["users"][name].__setitem__("totp_last_step", -1))
        return totp.code_at(SECRET, totp.step_at())

    def post(self, peer, code=""):
        return self.client.post(f"/api/networks/lab/vpn/peers/{peer}/client", json={"code": code}, headers=ORIGIN)

    def log(self):
        path = self.repo / "ui-state" / "secrets.log"
        return path.read_text() if path.exists() else ""

    def test_own_key_to_operators(self):
        self.assertEqual(log_in(self.client, self.accounts, name="olivia").status_code, 200)
        got = self.post("phone")
        self.assertEqual(got.status_code, 200, got.text)
        body = got.json()
        self.assertIn("qr_svg", body)  # None where qrencode isn't installed
        body.pop("qr_svg")
        self.assertEqual(body, {"peer": "phone", "own_key": True, "file": "secrets/lab/vpn/phone.conf",
                                "text": "[Interface]\nPrivateKey = <the device's own private key>\n"})
        self.assertEqual(got.headers["cache-control"], "no-store")
        self.assertEqual(self.log(), "")

    def test_generated_key_not_to_operators(self):
        self.assertEqual(log_in(self.client, self.accounts, name="olivia").status_code, 200)
        got = self.post("laptop", self.code("olivia"))
        self.assertEqual(got.status_code, 403)
        self.assertNotIn(PRIVATE, got.text)

    def test_generated_key_to_admins_with_a_code(self):
        self.assertEqual(log_in(self.client, self.accounts).status_code, 200)
        refused = self.post("laptop")
        self.assertEqual(refused.status_code, 403)
        self.assertTrue(refused.json()["step_up"])
        self.assertNotIn(PRIVATE, refused.text)
        got = self.post("laptop", self.code())
        self.assertEqual(got.status_code, 200, got.text)
        self.assertIn(PRIVATE, got.json()["text"])
        self.assertFalse(got.json()["own_key"])
        entry = json.loads(self.log().splitlines()[-1])
        self.assertEqual((entry["user"], entry["host"], entry["action"], entry["keys"]),
                         ("admin", "lab.router", "show VPN client file", ["vpn/laptop.conf"]))
        self.assertNotIn(PRIVATE, self.log())

    def test_missing_or_unknown(self):
        self.assertEqual(log_in(self.client, self.accounts).status_code, 200)
        (self.vpn / "phone.conf").unlink()
        missing = self.post("phone")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("secrets/lab/vpn/", missing.json()["detail"])
        self.assertEqual(self.post("tablet", self.code()).status_code, 404)
        self.assertEqual(self.post("..", self.code()).status_code, 404)
        self.assertEqual(self.client.post("/api/networks/home/vpn/peers/laptop/client", json={}, headers=ORIGIN).status_code, 404)

    def test_viewers_get_nothing(self):
        self.accounts.add("vera", PASSWORD, "viewer", SECRET)
        self.assertEqual(log_in(self.client, self.accounts, name="vera").status_code, 200)
        self.assertEqual(self.post("phone").status_code, 403)


if __name__ == "__main__":
    unittest.main()
