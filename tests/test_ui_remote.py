"""Gitea as the network repository's remote (ui/server/remote.py; roadmap
S13.1d).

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
    from ui.server.networks import Networks
    from ui.server.remote import GiteaRemote, RemoteError
    from ui.server.secrets import HostSecrets
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

from tests.test_ui_server import make_repo  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
