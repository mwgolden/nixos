"""The network repository's remote (ui/server/remote.py): gitea on home
(roadmap S13.1d), and choosing the remote in the web UI.

    .venv/bin/python -m unittest tests.test_ui_remote

Gitea's API is faked; its clone address is a bare repository in a
temporary folder, so the push really happens. HOME is temporary too.
"""

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server import remote as remote_module
    from ui.server import totp
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.networks import Networks
    from ui.server.remote import GiteaRemote, RemoteError, check_url
    from ui.server.secrets import HostSecrets
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

from tests.test_ui_server import (BASE, ask_again, ORIGIN, PASSWORD, PORT, SECRET, FakeProxmox, log_in,  # noqa: E402
                                  make_accounts, make_repo)

IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@t"]


def git(path, *args):
    return subprocess.run(["git", *IDENTITY, *args], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


class Response:
    def __init__(self, status, data=None):
        self.status_code, self.data = status, data
        self.text = json.dumps(data) if data is not None else ""

    def json(self):
        return self.data


class FakeGitea:
    def __init__(self, clone_url, login=("gitadmin", "pw-from-secrets")):
        self.clone_url, self.login = clone_url, login
        self.repos, self.keys, self.calls = {}, [], []

    def request(self, method, url, json=None, auth=None, verify=None, timeout=None):
        path = url.split("/api/v1/", 1)[1]
        self.calls.append((method, path, url.split("/api/v1/")[0]))
        if auth != self.login:
            return Response(401, {"message": "user does not exist [uid: 0, name: x]"})
        if method == "GET" and path.startswith("repos/") and path.count("/") == 2:
            repo = self.repos.get(path[len("repos/"):])
            return Response(200, repo) if repo else Response(404, {"message": "not found"})
        if method == "POST" and path == "user/repos":
            repo = {"id": 1, "private": json["private"], "ssh_url": self.clone_url}
            self.repos[f"{self.login[0]}/{json['name']}"] = repo
            return Response(201, repo)
        if path.endswith("/keys"):
            if method == "GET":
                return Response(200, self.keys)
            self.keys.append(json)
            return Response(201, json)
        return Response(404, {"message": "no handler"})


class TestGiteaRemote(unittest.TestCase):
    def setUp(self):
        self.root = make_repo()
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "roles").symlink_to(ROOT / "roles")
        nets = self.root / "networks"
        git(nets, "init", "-q", "-b", "main")
        git(nets, "add", ".")
        git(nets, "commit", "-q", "-m", "Start")
        git(nets, "tag", "-a", "2026-12-13.1", "-m", "Code name: first_light")
        (self.root / "secrets" / "home").mkdir(parents=True)
        (self.root / "secrets" / "home" / "gitea.env").write_text(
            "GITEA_ADMIN_USER=gitadmin\nGITEA_ADMIN_PASSWORD=pw-from-secrets\n")
        self.home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.bare = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.bare)
        git(self.bare, "init", "-q", "--bare")
        self.gitea = FakeGitea(str(self.bare))
        networks = Networks(self.root, directory=nets)
        self.remote = GiteaRemote(self.root, networks, HostSecrets(self.root, networks), session=self.gitea,
                                  home=self.home)
        self.nets = nets
        self.said = []

    def test_setup_then_again(self):
        result = self.remote.setup(out=self.said.append)
        self.assertEqual(result, {"url": str(self.bare), "branch": "main"})
        self.assertEqual(self.gitea.repos["gitadmin/networks"]["private"], True)
        self.assertEqual(self.gitea.calls[0][2], "http://192.168.1.14:3000")
        key = (self.home / ".ssh" / "id_ed25519.pub").read_text().strip()
        self.assertEqual(self.gitea.keys, [{"title": "nixlab UI", "key": key, "read_only": False}])
        self.assertEqual(git(self.bare, "rev-parse", "main"), git(self.nets, "rev-parse", "main"))
        self.assertIn("2026-12-13.1", git(self.bare, "tag"))
        self.assertEqual(git(self.nets, "rev-parse", "--abbrev-ref", "main@{upstream}"), "origin/main")
        self.assertTrue(any("isn't covered by a host CA" in s for s in self.said))
        # Again: nothing new made, the key not added twice.
        self.said.clear()
        self.remote.setup(out=self.said.append)
        self.assertEqual(len(self.gitea.keys), 1)
        self.assertIn("ok: gitadmin/networks exists in gitea.", self.said)

    def test_refuses_a_public_repository(self):
        self.gitea.repos["gitadmin/networks"] = {"id": 9, "private": False, "ssh_url": str(self.bare)}
        with self.assertRaises(RemoteError) as caught:
            self.remote.setup(out=self.said.append)
        self.assertIn("is public", str(caught.exception))

    def test_wrong_login(self):
        self.gitea.login = ("gitadmin", "another")
        with self.assertRaises(RemoteError) as caught:
            self.remote.setup(out=self.said.append)
        self.assertIn("HTTP 401", str(caught.exception))
        self.assertNotIn("pw-from-secrets", str(caught.exception))

    def test_host_ca_trust(self):
        inventory = self.remote.networks.inventory()
        vm = dict(inventory["hosts"]["home.gitea"])
        vm["network"] = {**vm["network"], "security": {**vm["network"]["security"], "administrative_identity": {
            "provider": "openbao", "instance": "home.openbao", "ssh_host_ca": True}}}
        self.assertFalse(self.remote._trust(vm, inventory))  # no CA key here yet
        (self.root / "secrets" / "home" / "openbao-ssh-host-ca.pub").write_text("ssh-ed25519 AAAAhostca ca\n")
        self.assertTrue(self.remote._trust(vm, inventory))
        self.assertTrue(self.remote._trust(vm, inventory))  # not written twice
        known = (self.home / ".ssh" / "known_hosts").read_text()
        self.assertEqual(known, "@cert-authority gitea,gitea.home.arpa,192.168.1.14 ssh-ed25519 AAAAhostca ca\n")


class TestCheckUrl(unittest.TestCase):
    def test_accepted(self):
        for url in ("gitea@192.168.1.4:gitadmin/networks.git", "git@github.com:me/networks.git",
                    "ssh://git@git.home.arpa:2222/me/networks.git", "https://git.home.arpa/me/networks.git"):
            self.assertIsNone(check_url(url), url)

    def test_refused(self):
        for url, why in (("", "Enter"), ("http://git.home.arpa/me/n.git", "plain http"),
                         ("https://me:pw@git.home.arpa/me/n.git", "login"), ("/srv/git/networks", "isn't an SSH"),
                         ("file:///srv/git/networks", "isn't an SSH"), ("me@host:path; rm -rf /", "isn't an SSH"),
                         ("--upload-pack=x", "isn't an SSH")):
            self.assertIn(why, check_url(url), url)


class TestInTheUI(unittest.TestCase):
    """/api/remote, admins only, changes with a fresh code."""

    def setUp(self):
        ask_again(self)
        self.root = make_repo()
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "roles").symlink_to(ROOT / "roles")
        (self.root / "web").mkdir()
        (self.root / "web" / "index.html").write_text("<!doctype html>")
        self.nets = self.root / "networks"
        git(self.nets, "init", "-q", "-b", "main")
        git(self.nets, "add", ".")
        git(self.nets, "commit", "-q", "-m", "Start")
        git(self.nets, "tag", "-a", "2026-12-13.1", "-m", "Code name: first_light")
        (self.root / "secrets" / "home").mkdir(parents=True)
        (self.root / "secrets" / "home" / "gitea.env").write_text(
            "GITEA_ADMIN_USER=gitadmin\nGITEA_ADMIN_PASSWORD=pw-from-secrets\n")
        self.home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.bare = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.bare)
        git(self.bare, "init", "-q", "--bare")
        self.gitea = FakeGitea(str(self.bare))
        self.accounts = make_accounts(self.root)
        self.accounts.add("olivia", PASSWORD, "operator", SECRET)
        app = create_app(self.accounts, local_hosts(PORT), root=self.root, web_dist=self.root / "web",
                         proxmox=FakeProxmox(), gitea_session=self.gitea, home=self.home)
        self.client = TestClient(app, base_url=BASE)
        self.assertEqual(log_in(self.client, self.accounts).status_code, 200)

    def code(self):
        self.accounts._change(lambda data: data["users"]["admin"].__setitem__("totp_last_step", -1))
        return totp.code_at(SECRET, totp.step_at())

    def post(self, body):
        return self.client.post("/api/remote", json=body, headers=ORIGIN)

    def log(self):
        return [json.loads(line) for line in (self.root / "ui-state" / "remote.log").read_text().splitlines()]

    def local_paths_allowed(self):
        """The tests' remotes are bare repositories in folders, which the UI
        refuses; allow those here only."""
        original = remote_module.check_url
        remote_module.check_url = lambda url: None if url.startswith("/") else original(url)
        self.addCleanup(setattr, remote_module, "check_url", original)

    def test_status(self):
        status = self.client.get("/api/remote").json()
        self.assertEqual(status["url"], None)
        self.assertEqual(status["public_key"], None)  # not made just by looking
        self.assertEqual(status["gitea_hosts"], ["home.gitea"])

    def test_admins_only_and_a_fresh_code(self):
        refused = self.post({"kind": "none"})
        self.assertEqual(refused.status_code, 403)
        self.assertTrue(refused.json()["step_up"])
        self.client.cookies.clear()
        self.accounts._change(lambda data: data["users"]["olivia"].__setitem__("totp_last_step", -1))
        self.assertEqual(log_in(self.client, self.accounts, name="olivia").status_code, 200)
        self.assertEqual(self.client.get("/api/remote").status_code, 403)
        self.assertEqual(self.post({"kind": "none", "code": "x"}).status_code, 403)

    def test_gitea(self):
        made = self.post({"kind": "gitea", "host": "home.gitea", "repo": "networks", "code": self.code()})
        self.assertEqual(made.status_code, 200, made.text)
        self.assertEqual(made.json()["url"], str(self.bare))
        self.assertIn("Made gitadmin/networks in gitea, private.", made.json()["said"])
        self.assertNotIn("pw-from-secrets", made.text)
        self.assertEqual(git(self.bare, "rev-parse", "main"), git(self.nets, "rev-parse", "main"))
        status = self.client.get("/api/remote").json()
        self.assertEqual(status["url"], str(self.bare))
        self.assertTrue(status["public_key"].startswith("ssh-ed25519 "))
        self.assertEqual([(e["user"], e["action"]) for e in self.log()], [("admin", "gitea home.gitea")])
        self.assertEqual(self.post({"kind": "gitea", "host": "home.webserver", "code": self.code()}).status_code, 409)
        self.assertEqual(self.post({"kind": "gitea", "host": "home.gitea", "repo": "../x"}).status_code, 409)

    def test_another_address(self):
        self.assertIn("plain http", self.post({"kind": "url", "url": "http://x/y.git", "code": self.code()})
                      .json()["detail"])
        self.local_paths_allowed()
        used = self.post({"kind": "url", "url": str(self.bare), "code": self.code()})
        self.assertEqual(used.status_code, 200, used.text)
        self.assertIsNone(used.json()["error"])
        self.assertEqual(used.json()["pushed"], 1)
        self.assertEqual(git(self.bare, "rev-parse", "main"), git(self.nets, "rev-parse", "main"))
        self.assertIn("2026-12-13.1", git(self.bare, "tag"))
        self.assertEqual(git(self.nets, "rev-parse", "--abbrev-ref", "main@{upstream}"), "origin/main")
        self.assertTrue((self.home / ".ssh" / "id_ed25519.pub").is_file())

    def test_another_address_with_its_own_history(self):
        """A remote whose branch has other commits: nothing is merged or
        pushed, and both sides are listed."""
        other = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, other)
        git(other, "init", "-q", "-b", "main")
        (other / "README").write_text("someone else's\n")
        git(other, "add", ".")
        git(other, "commit", "-q", "-m", "Theirs")
        git(other, "push", "-q", str(self.bare), "main")
        self.local_paths_allowed()
        used = self.post({"kind": "url", "url": str(self.bare), "code": self.code()})
        self.assertEqual(used.status_code, 200, used.text)
        self.assertIn("both have commits", used.json()["error"])
        self.assertEqual([c["subject"] for c in used.json()["diverged"]["theirs"]], ["Theirs"])
        self.assertEqual(git(self.bare, "log", "--format=%s", "main"), "Theirs")
        self.assertNotIn("2026-12-13.1", git(self.bare, "tag"))

    def test_moving_and_removing(self):
        self.local_paths_allowed()
        self.post({"kind": "url", "url": str(self.bare), "code": self.code()})
        second = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, second)
        git(second, "init", "-q", "--bare")
        moved = self.post({"kind": "url", "url": str(second)})  # the code is good for a while
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(moved.json()["pushed"], 1)
        self.assertEqual(git(second, "rev-parse", "main"), git(self.nets, "rev-parse", "main"))
        removed = self.post({"kind": "none"})
        self.assertEqual(removed.json(), {"url": None, "was": str(second)})
        self.assertIsNone(self.client.get("/api/remote").json()["url"])
        self.assertEqual(self.client.get("/api/repo").json()["remote"], None)
        self.assertEqual([e["action"] for e in self.log()], ["url", "url", "remove"])


if __name__ == "__main__":
    unittest.main()
