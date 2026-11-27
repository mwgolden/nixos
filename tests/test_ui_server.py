"""Tests for the web app's server (ui/server).

    .venv/bin/python -m unittest discover -s tests

Each test runs against a temporary copy of a repository, with the fixture
networks, so the real networks/ are never read or changed.
"""

import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.networks import Networks
except ImportError as err:  # the UI's libraries aren't installed
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

TOKEN = "test-token"
PORT = 8470
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": BASE}


def make_repo():
    tmp = pathlib.Path(tempfile.mkdtemp())
    shutil.copytree(FIXTURES, tmp / "networks")
    (tmp / "proxmox").mkdir()
    shutil.copy(ROOT / "proxmox" / "vars.yaml", tmp / "proxmox" / "vars.yaml")
    (tmp / "plugins").symlink_to(ROOT / "plugins")
    return tmp


class UiTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.web = self.repo / "web"
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html><title>nixlab</title>")
        app = create_app(TOKEN, local_hosts(PORT), root=self.repo, web_dist=self.web)
        self.client = TestClient(app, base_url=BASE)

    def sign_in(self):
        response = self.client.get(f"/?token={TOKEN}", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        return response


class Access(UiTestCase):
    def test_no_cookie_is_refused(self):
        self.assertEqual(self.client.get("/api/networks").status_code, 401)
        self.assertEqual(self.client.get("/").status_code, 401)

    def test_token_swaps_for_a_cookie(self):
        response = self.sign_in()
        self.assertEqual(response.headers["location"], "/")
        cookie = response.headers["set-cookie"]
        self.assertIn(f"nixlab_ui_{PORT}={TOKEN}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertEqual(self.client.get("/api/networks").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_redirect_keeps_other_query_parameters(self):
        response = self.client.get(f"/networks?x=1&token={TOKEN}", follow_redirects=False)
        self.assertEqual(response.headers["location"], "/networks?x=1")

    def test_wrong_token(self):
        self.assertEqual(self.client.get("/?token=nope", follow_redirects=False).status_code, 401)
        self.assertEqual(self.client.get("/api/networks").status_code, 401)

    def test_foreign_host_is_refused(self):
        # DNS rebinding: the browser sends the attacker's name as Host.
        self.sign_in()
        response = self.client.get("/api/networks", headers={"Host": f"evil.example:{PORT}"})
        self.assertEqual(response.status_code, 421)
        response = self.client.get("/api/networks", headers={"Host": "127.0.0.1:9999"})
        self.assertEqual(response.status_code, 421)

    def test_localhost_name_is_accepted(self):
        self.sign_in()
        response = self.client.get("/api/networks", headers={"Host": f"localhost:{PORT}"})
        self.assertEqual(response.status_code, 200)

    def test_changes_need_our_origin(self):
        self.sign_in()
        body = {"name": "lab", "text": "network: {}\n"}
        self.assertEqual(self.client.post("/api/validate", json=body).status_code, 403)
        response = self.client.post("/api/validate", json=body,
                                    headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post("/api/validate", json=body, headers=ORIGIN).status_code, 200)

    def test_token_only_swapped_on_safe_methods(self):
        response = self.client.post(f"/api/validate?token={TOKEN}", headers=ORIGIN,
                                    json={"name": "lab", "text": ""})
        self.assertEqual(response.status_code, 401)


class NetworksApi(UiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_lists_fixture_networks(self):
        data = self.client.get("/api/networks").json()
        self.assertTrue(data["valid"])
        self.assertEqual([n["name"] for n in data["networks"]], ["home", "lab"])
        lab = data["networks"][1]
        self.assertEqual(lab["type"], "isolated")
        self.assertEqual(lab["upstream"], "home")
        self.assertIn({"name": "router", "type": "router", "vm_id": 113, "ip": "10.1.0.1"}, lab["hosts"])
        self.assertEqual(lab["errors"], [])

    def test_errors_go_to_their_file(self):
        path = self.repo / "networks" / "lab.yaml"
        path.write_text(path.read_text().replace("name: lab", "name: wrong", 1))
        data = self.client.get("/api/networks").json()
        by = {n["name"]: n for n in data["networks"]}
        self.assertFalse(data["valid"])
        self.assertFalse(by["lab"]["valid"])
        self.assertTrue(any("network.name must be 'lab'" in e for e in by["lab"]["errors"]))
        self.assertTrue(by["home"]["valid"])

    def test_broken_yaml_is_reported_not_raised(self):
        (self.repo / "networks" / "broken.yaml").write_text("network: [\n")
        data = self.client.get("/api/networks").json()
        broken = next(n for n in data["networks"] if n["name"] == "broken")
        self.assertIn("is not valid YAML", broken["errors"][0])
        self.assertEqual(broken["hosts"], [])

    def test_read_network(self):
        data = self.client.get("/api/networks/lab").json()
        self.assertEqual(data["text"], (self.repo / "networks" / "lab.yaml").read_text())
        self.assertTrue(data["valid"])

    def test_read_missing_and_bad_names(self):
        self.assertEqual(self.client.get("/api/networks/nope").status_code, 404)
        for path in ("/api/networks/..%2Fproxmox%2Fvars", "/api/networks/..", "/api/networks/.hidden"):
            response = self.client.get(path)
            self.assertIn(response.status_code, (400, 404), path)
            self.assertNotIn("template_vm_id", response.text)
        self.assertEqual(self.client.get("/api/networks/Lab").status_code, 400)

    def test_validate_unsaved_text_writes_nothing(self):
        path = self.repo / "networks" / "lab.yaml"
        before = path.read_text()
        text = before.replace("vm_id: 113", "vm_id: 111", 1)  # home.webserver's ID
        data = self.client.post("/api/validate", json={"name": "lab", "text": text},
                                headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertTrue(any("111" in e for e in data["errors"] + data["other_errors"]))
        self.assertEqual(path.read_text(), before)

    def test_validate_new_file(self):
        data = self.client.post("/api/validate", json={"name": "fresh", "text": "network:\n  name: fresh\n"},
                                headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertFalse((self.repo / "networks" / "fresh.yaml").exists())

    def test_unknown_api_path(self):
        self.assertEqual(self.client.get("/api/nothing").status_code, 404)


class SplitMessages(unittest.TestCase):
    def test_messages_without_a_file(self):
        by = Networks._split(["networks/lab.yaml: x", "vm_cpu_type in proxmox/vars.yaml: y",
                              "networks/gone.yaml: z"], ["lab"])
        self.assertEqual(by["lab"], ["networks/lab.yaml: x"])
        self.assertEqual(by[None], ["vm_cpu_type in proxmox/vars.yaml: y", "networks/gone.yaml: z"])

    def test_the_checkers_forms_of_where(self):
        messages = ["network lab: a", "network lab security: b",
                    "host postgres (network lab): c", "host x (network home): d",
                    "network laboratory: e"]
        by = Networks._split(messages, ["lab", "home"])
        self.assertEqual(by["lab"], messages[:3])
        self.assertEqual(by["home"], [messages[3]])
        self.assertEqual(by[None], [messages[4]])


if __name__ == "__main__":
    unittest.main()
