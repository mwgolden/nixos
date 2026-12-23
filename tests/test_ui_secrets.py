"""Hosts' secrets in the web UI (ui/server/secrets.py; roadmap S12.4).

    .venv/bin/python -m unittest tests.test_ui_secrets

Against a temporary copy of a repository with the fixture networks: secrets
in .env files, and, with an openbao host added to home, in a fake OpenBao.
"""

import io
import json
import pathlib
import shutil
import sys
import tarfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server import totp
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.secrets import env_updated, parse_env
except ImportError as err:  # the UI's libraries aren't installed
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

from tests.test_ui_server import BASE, ask_again, ORIGIN, PASSWORD, PORT, SECRET, FakeProxmox, log_in, make_accounts, make_repo  # noqa: E402

import yaml  # noqa: E402


class Response:
    def __init__(self, status, data=None):
        self.status_code, self.data = status, data
        self.text = json.dumps(data) if data is not None else ""

    def json(self):
        return self.data


class FakeBao:
    """KV version 2 at <mount>/data/<name>, for one token."""

    def __init__(self, token="deploy-token"):
        self.token, self.data, self.calls = token, {}, []

    def request(self, method, url, json=None, verify=None, timeout=None, headers=None):
        path = url.split("/v1/", 1)[1]
        self.calls.append((method, path, headers.get("X-Vault-Token")))
        if headers.get("X-Vault-Token") != self.token:
            return Response(403, {"errors": ["permission denied"]})
        if method == "LIST":
            mount = path.split("/metadata/")[0]
            keys = [k.split("/data/", 1)[1] for k in self.data if k.startswith(mount + "/data/")]
            return Response(200, {"data": {"keys": sorted(keys)}}) if keys else Response(404, {})
        if method == "GET":
            return Response(200, {"data": {"data": self.data[path]}}) if path in self.data else Response(404, {})
        self.data[path] = dict(json["data"])
        return Response(200, {"data": {"version": 1}})


class Case(unittest.TestCase):
    bao = None

    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "roles").symlink_to(ROOT / "roles")
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        self.prepare()
        self.accounts = make_accounts(self.repo)
        self.accounts.add("olivia", PASSWORD, "operator", SECRET)
        app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=self.repo / "web",
                         proxmox=FakeProxmox(), bao_session=self.bao)
        self.client = TestClient(app, base_url=BASE)
        self.assertEqual(log_in(self.client, self.accounts).status_code, 200)

    def prepare(self):
        pass

    def code(self):
        self.accounts._change(lambda data: data["users"]["admin"].__setitem__("totp_last_step", -1))
        return totp.code_at(SECRET, totp.step_at())

    def post(self, path, body):
        return self.client.post(path, json=body, headers=ORIGIN)

    def env(self, name="gitea"):
        return self.repo / "secrets" / "home" / f"{name}.env"


class TestEnvFiles(unittest.TestCase):
    def test_updated_keeps_the_rest(self):
        text = "# mine\nexport A=1\nB='x y'\n"
        self.assertEqual(env_updated(text, {"B": "new value", "C": "3"}),
                         "# mine\nexport A=1\nB='new value'\nC=3\n")
        self.assertEqual(parse_env(env_updated(text, {"A": "it's", "D": 'a "b"'})),
                         {"A": "it's", "B": "x y", "D": 'a "b"'})


class TestWithFiles(Case):
    def setUp(self):
        ask_again(self)
        super().setUp()

    def test_listing_has_no_values(self):
        self.env().parent.mkdir(parents=True)
        self.env().write_text("GITEA_ADMIN_USER=me\nGITEA_ADMIN_PASSWORD=hunter2hunter2\n")
        response = self.client.get("/api/secrets")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("hunter2", response.text)
        gitea = next(h for h in response.json()["hosts"] if h["id"] == "home.gitea")
        self.assertEqual(gitea["where"], "secrets/home/gitea.env")
        self.assertEqual(gitea["keys"], [{"key": "GITEA_ADMIN_USER", "set": True, "made": True},
                                         {"key": "GITEA_ADMIN_PASSWORD", "set": True, "made": True},
                                         {"key": "GITEA_ADMIN_EMAIL", "set": False, "made": True}])
        # A type without secrets isn't listed; one with them is, even with none yet.
        ids = [h["id"] for h in response.json()["hosts"]]
        self.assertNotIn("home.webserver", ids)
        self.assertIn("home.garage", ids)

    def test_reading_asks_for_a_code(self):
        self.env().parent.mkdir(parents=True)
        self.env().write_text("GITEA_ADMIN_PASSWORD=hunter2hunter2\n")
        refused = self.post("/api/secrets/home.gitea/read", {"code": ""})
        self.assertEqual(refused.status_code, 403)
        self.assertTrue(refused.json()["step_up"])
        self.assertNotIn("hunter2", refused.text)
        read = self.post("/api/secrets/home.gitea/read", {"code": self.code()})
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["values"], {"GITEA_ADMIN_PASSWORD": "hunter2hunter2"})
        log = [json.loads(line) for line in (self.repo / "ui-state" / "secrets.log").read_text().splitlines()]
        self.assertEqual([(e["user"], e["host"], e["action"], e["keys"]) for e in log],
                         [("admin", "home.gitea", "read", ["GITEA_ADMIN_PASSWORD"])])
        self.assertNotIn("hunter2", (self.repo / "ui-state" / "secrets.log").read_text())

    def test_writing_keeps_the_file(self):
        self.env().parent.mkdir(parents=True)
        self.env().write_text("# made by a deploy\nGITEA_ADMIN_USER=gitadmin\nGITEA_ADMIN_PASSWORD=old\n")
        response = self.post("/api/secrets/home.gitea", {"code": self.code(),
                                                         "values": {"GITEA_ADMIN_PASSWORD": "my own pw"}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["changed"], ["GITEA_ADMIN_PASSWORD"])
        self.assertEqual(self.env().read_text(),
                         "# made by a deploy\nGITEA_ADMIN_USER=gitadmin\nGITEA_ADMIN_PASSWORD='my own pw'\n")
        self.assertEqual(self.env().stat().st_mode & 0o777, 0o600)

    def test_writing_makes_the_file(self):
        response = self.post("/api/secrets/home.garage", {"code": self.code(),
                                                          "values": {"GARAGE_ACCESS_KEY_ID": "GK" + "a" * 24}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.env("garage").read_text(), "GARAGE_ACCESS_KEY_ID=GK" + "a" * 24 + "\n")

    def test_bad_changes(self):
        for values in ({}, {"1BAD": "x"}, {"A": ""}, {"A": "two\nlines"}):
            response = self.post("/api/secrets/home.gitea", {"code": self.code(), "values": values})
            self.assertEqual(response.status_code, 400, values)
        self.assertEqual(self.post("/api/secrets/home.nothing/read", {"code": self.code()}).status_code, 404)
        self.assertEqual(self.post("/api/secrets/lab.router/read", {"code": self.code()}).status_code, 404)

    def test_admins_only(self):
        self.client.cookies.clear()
        self.accounts._change(lambda data: data["users"]["olivia"].__setitem__("totp_last_step", -1))
        self.assertEqual(log_in(self.client, self.accounts, name="olivia").status_code, 200)
        self.assertEqual(self.client.get("/api/secrets").status_code, 403)
        self.assertEqual(self.post("/api/secrets/home.gitea/read", {"code": "x"}).status_code, 403)
        self.assertEqual(self.post("/api/secrets/home.gitea", {"code": "x", "values": {"A": "b"}}).status_code, 403)


def archive(response):
    """{name inside the top folder: bytes} of a backup download."""
    out = {}
    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as tar:
        for member in tar.getmembers():
            out[member.name.split("/", 1)[1]] = tar.extractfile(member).read()
            assert member.mode == 0o600, member.name
    return out


class TestBackup(Case):
    def setUp(self):
        ask_again(self)
        super().setUp()

    def prepare(self):
        secrets = self.repo / "secrets" / "home"
        secrets.mkdir(parents=True)
        (secrets / "gitea.env").write_text("GITEA_ADMIN_PASSWORD=hunter2hunter2\n")
        (secrets / "backups").mkdir()
        (secrets / "backups" / "openbao-1.snap").write_bytes(b"snapshot")
        keys = self.repo / "keys"
        keys.mkdir()
        (keys / "deploy").write_text("PRIVATE KEY\n")
        (self.repo / "proxmox" / ".env").write_text(
            f"export PROXMOX_TOKEN_SECRET=s\nexport NIXOS_DEPLOYMENT_PRIVATE_KEY={keys / 'deploy'}\n"
            "export NIXOS_INSTALLER_KEY=/missing/key\n")

    def test_download(self):
        refused = self.post("/api/secrets/backup", {"code": ""})
        self.assertEqual(refused.status_code, 403)
        response = self.post("/api/secrets/backup", {"code": self.code()})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "application/gzip")
        self.assertRegex(response.headers["content-disposition"], r'attachment; filename="nixlab-backup-\d{8}-\d{6}\.tar\.gz"')
        files = archive(response)
        self.assertEqual(files["secrets/home/gitea.env"], b"GITEA_ADMIN_PASSWORD=hunter2hunter2\n")
        self.assertEqual(files["secrets/home/backups/openbao-1.snap"], b"snapshot")
        self.assertIn(b"PROXMOX_TOKEN_SECRET=s", files["proxmox/.env"])
        self.assertEqual(files["keys/deploy"], b"PRIVATE KEY\n")
        self.assertIn("ui/users.json", files)
        readme = files["README.txt"].decode()
        self.assertIn("made", readme)
        self.assertIn("by admin", readme)
        self.assertIn("NIXOS_INSTALLER_KEY names /missing/key, which isn't there.", readme)
        log = (self.repo / "ui-state" / "secrets.log").read_text()
        self.assertIn('"action": "backup"', log)
        self.assertNotIn("hunter2", log)

    def test_admins_only(self):
        self.client.cookies.clear()
        self.accounts._change(lambda data: data["users"]["olivia"].__setitem__("totp_last_step", -1))
        log_in(self.client, self.accounts, name="olivia")
        self.assertEqual(self.post("/api/secrets/backup", {"code": "x"}).status_code, 403)


class TestWithOpenBao(Case):
    """home with an openbao host, deployed (its init file exists)."""

    def prepare(self):
        self.bao = FakeBao()
        home = self.repo / "networks" / "home.yaml"
        data = yaml.safe_load(home.read_text())
        data["hosts"].append({"name": "openbao", "type": "openbao", "vm_id": 120, "ip": "192.168.1.20",
                              "data_disk": {"size_gb": 10, "storage": "local-lvm"}})
        home.write_text(yaml.safe_dump(data))
        secrets = self.repo / "secrets" / "home"
        secrets.mkdir(parents=True)
        (secrets / "openbao-init.json").write_text('{"root_token": "root"}')
        (secrets / "openbao-deploy-token").write_text("deploy-token\n")

    def test_read_and_write_in_openbao(self):
        self.bao.data["home/data/gitea"] = {"GITEA_ADMIN_USER": "gitadmin", "GITEA_ADMIN_PASSWORD": "Zq9-made-by-deploy"}
        listing = self.client.get("/api/secrets").json()
        gitea = next(h for h in listing["hosts"] if h["id"] == "home.gitea")
        self.assertEqual(gitea["where"], "home/gitea in OpenBao on openbao")
        self.assertNotIn("Zq9-made-by-deploy", json.dumps(listing))
        read = self.post("/api/secrets/home.gitea/read", {"code": self.code()}).json()
        self.assertEqual(read["values"]["GITEA_ADMIN_PASSWORD"], "Zq9-made-by-deploy")
        written = self.post("/api/secrets/home.gitea", {"code": self.code(),
                                                        "values": {"GITEA_ADMIN_PASSWORD": "mine-now"}})
        self.assertEqual(written.status_code, 200, written.text)
        self.assertEqual(self.bao.data["home/data/gitea"],
                         {"GITEA_ADMIN_USER": "gitadmin", "GITEA_ADMIN_PASSWORD": "mine-now"})
        self.assertFalse(self.env().exists())
        self.assertTrue(all(token == "deploy-token" for *_, token in self.bao.calls))

    def test_a_file_too_is_kept_in_step(self):
        self.env().write_text("GITEA_ADMIN_USER=gitadmin\nGITEA_ADMIN_PASSWORD=Zq9-made-by-deploy\n")
        self.bao.data["home/data/gitea"] = {"GITEA_ADMIN_USER": "gitadmin", "GITEA_ADMIN_PASSWORD": "Zq9-made-by-deploy"}
        self.post("/api/secrets/home.gitea", {"code": self.code(), "values": {"GITEA_ADMIN_PASSWORD": "both"}})
        self.assertEqual(parse_env(self.env().read_text())["GITEA_ADMIN_PASSWORD"], "both")
        self.assertEqual(self.bao.data["home/data/gitea"]["GITEA_ADMIN_PASSWORD"], "both")

    def test_backup_exports_openbao(self):
        self.bao.data["home/data/gitea"] = {"GITEA_ADMIN_PASSWORD": "Zq9-made-by-deploy"}
        self.bao.data["home/data/nats"] = {"NATS_USER": "app"}
        files = archive(self.post("/api/secrets/backup", {"code": self.code()}))
        self.assertEqual(json.loads(files["openbao/home/gitea.json"]), {"GITEA_ADMIN_PASSWORD": "Zq9-made-by-deploy"})
        self.assertEqual(json.loads(files["openbao/home/nats.json"]), {"NATS_USER": "app"})
        self.assertIn("secrets/home/openbao-init.json", files)
        self.assertIn(("LIST", "home/metadata/", "deploy-token"), self.bao.calls)

    def test_openbao_refusing(self):
        self.bao.token = "another"
        response = self.post("/api/secrets/home.gitea/read", {"code": self.code()})
        self.assertEqual(response.status_code, 502)
        self.assertIn("HTTP 403: permission denied", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
