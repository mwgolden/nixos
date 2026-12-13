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
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.networks import Networks
    from ui.server.proxmox import Proxmox, read_env_file, token_secret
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


class FakeProxmox:
    """Stands in for ui.server.proxmox.Proxmox, so no test reaches a real
    Proxmox. Fixture VMs: home.webserver (111) and lab.router (113)."""

    def __init__(self):
        self.available = True
        self.calls = []

    def vms(self, refresh=False):
        self.calls.append(refresh)
        if not self.available:
            return {"available": False, "error": "Couldn't read Proxmox: down", "age": 0, "vms": []}
        return {"available": True, "error": None, "age": 0, "vms": [
            {"vmid": 111, "name": "webserver", "status": "running"},
            {"vmid": 113, "name": "router", "status": "stopped"},
            {"vmid": 112, "name": "someone-else", "status": "running"},  # ID matches, name doesn't
        ]}


class UiTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.web = self.repo / "web"
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html><title>nixlab</title>")
        self.proxmox = FakeProxmox()
        app = create_app(TOKEN, local_hosts(PORT), root=self.repo, web_dist=self.web, proxmox=self.proxmox)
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


class DiagramApi(UiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_hosts_with_state(self):
        data = self.client.get("/api/networks/lab/diagram").json()
        self.assertTrue(data["deployed_known"])
        self.assertTrue(data["proxmox"]["available"])
        hosts = {h["name"]: h for h in data["hosts"]}
        self.assertEqual(hosts["router"]["deployed"], True)
        self.assertEqual(hosts["router"]["status"], "stopped")
        self.assertEqual(hosts["router"]["zone"], "router")
        self.assertEqual(hosts["postgres"]["deployed"], False)
        self.assertIsNone(hosts["postgres"]["status"])

    def test_model(self):
        model = self.client.get("/api/networks/lab/diagram").json()["model"]
        self.assertEqual(model["type"], "isolated")
        self.assertEqual([g["id"] for g in model["groups"]], ["lan"])
        ids = {n["id"]: n for n in model["nodes"]}
        self.assertEqual(ids["h_postgres"]["group"], "lan")
        self.assertTrue(ids["h_postgres"]["pending"])
        self.assertFalse(ids["h_router"]["pending"])
        self.assertIn({"from": "h_router", "to": "lan", "kind": "link", "lines": ["ens19 LAN 10.1.0.1"]},
                      model["edges"])

    def test_proxmox_unavailable(self):
        self.proxmox.available = False
        data = self.client.get("/api/networks/lab/diagram").json()
        self.assertFalse(data["deployed_known"])
        self.assertEqual(data["proxmox"]["error"], "Couldn't read Proxmox: down")
        self.assertTrue(all(h["deployed"] is None for h in data["hosts"]))
        self.assertFalse(any(n["pending"] for n in data["model"]["nodes"]))

    def test_refresh_is_passed_on(self):
        self.client.get("/api/networks/lab/diagram?refresh=true")
        self.assertEqual(self.proxmox.calls, [True])

    def test_invalid_files(self):
        path = self.repo / "networks" / "lab.yaml"
        path.write_text(path.read_text().replace("name: lab", "name: wrong", 1))
        response = self.client.get("/api/networks/home/diagram")
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["errors"])

    def test_missing_network(self):
        self.assertEqual(self.client.get("/api/networks/nope/diagram").status_code, 404)

    def test_proxmox_summary(self):
        data = self.client.get("/api/proxmox").json()
        self.assertEqual(data, {"available": True, "error": None, "age": 0, "vm_count": 3})


class ProxmoxReader(unittest.TestCase):
    SETTINGS = {"proxmox_api_host": "pve.example", "proxmox_api_user": "ansible@pve",
                "proxmox_api_token_id": "automation", "proxmox_node": "com",
                "proxmox_validate_certs": False}

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "proxmox").mkdir()
        (self.repo / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET='s3cret'\n")
        self.now = 100.0
        self.requests = []

    def client(self, settings, secret):
        test = self

        class Node:
            def __init__(self, node):
                self.node = node

            @property
            def qemu(self):
                return self

            def get(self):
                test.requests.append((settings["proxmox_api_host"], secret, self.node))
                if getattr(test, "refuse", False):
                    raise ConnectionError(f"refused for token {secret}")
                return [{"vmid": "113", "name": "router", "status": "running", "tags": "nixlab;net-lab"},
                        {"vmid": 110, "name": "nixos-template", "template": 1}]

        class Api:
            def nodes(self, node):
                return Node(node)

        return Api()

    def reader(self, **kw):
        return Proxmox(self.repo, self.SETTINGS, client=self.client, clock=lambda: self.now, **kw)

    def test_reads_and_caches(self):
        proxmox = self.reader(max_age=15)
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            first = proxmox.vms()
            self.now += 10
            proxmox.vms()
            self.now += 10
            proxmox.vms()
        self.assertEqual(self.requests, [("pve.example", "s3cret", "com")] * 2)
        self.assertTrue(first["available"])
        self.assertEqual(first["vms"][0], {"vmid": 110, "name": "nixos-template", "status": None,
                                           "template": True, "tags": ""})
        self.assertEqual(first["vms"][1]["vmid"], 113)

    def test_refresh(self):
        proxmox = self.reader()
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            proxmox.vms()
            proxmox.vms(refresh=True)
        self.assertEqual(len(self.requests), 2)

    def test_environment_wins_over_env_file(self):
        with unittest.mock.patch.dict("os.environ", {"PROXMOX_TOKEN_SECRET": "from-env"}):
            self.reader().vms()
        self.assertEqual(self.requests[0][1], "from-env")

    def test_no_secret(self):
        (self.repo / "proxmox" / ".env").unlink()
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            state = self.reader().vms()
        self.assertFalse(state["available"])
        self.assertIn("PROXMOX_TOKEN_SECRET", state["error"])
        self.assertEqual(self.requests, [])

    def test_error_hides_the_secret(self):
        self.refuse = True
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            state = self.reader().vms()
        self.assertFalse(state["available"])
        self.assertNotIn("s3cret", state["error"])

    def test_read_env_file(self):
        path = self.repo / "x.env"
        path.write_text("# comment\nexport A=1\nB='two words'\nC=\"$HOME/x\" # note\n"
                        "if true; then\nexport D\n=bad\n")
        self.assertEqual(read_env_file(path), {"A": "1", "B": "two words", "C": "$HOME/x"})
        self.assertEqual(read_env_file(self.repo / "missing"), {})

    def test_token_secret(self):
        self.assertEqual(token_secret(self.repo, environ={}), "s3cret")
        self.assertEqual(token_secret(self.repo, environ={"PROXMOX_TOKEN_SECRET": "e"}), "e")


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


class NetworksDir(UiTestCase):
    """NIXLAB_NETWORKS_DIR: the app reads and saves the network files in the
    folder it names, and its runs read the same folder."""

    def setUp(self):
        super().setUp()
        self.elsewhere = self.repo / "elsewhere"
        shutil.move(self.repo / "networks", self.elsewhere)
        (self.repo / "networks").mkdir()
        with unittest.mock.patch.dict("os.environ", {"NIXLAB_NETWORKS_DIR": "elsewhere"}):
            app = create_app(TOKEN, local_hosts(PORT), root=self.repo, web_dist=self.web, proxmox=self.proxmox)
        self.client = TestClient(app, base_url=BASE)
        self.sign_in()

    def test_networks_dir(self):
        from ui.server.networks import networks_dir
        root = self.repo.resolve()
        self.assertEqual(networks_dir(root, {}), root / "networks")
        self.assertEqual(networks_dir(root, {"NIXLAB_NETWORKS_DIR": "elsewhere"}), root / "elsewhere")
        self.assertEqual(networks_dir(root, {"NIXLAB_NETWORKS_DIR": "/srv/n"}), pathlib.Path("/srv/n"))
        self.assertEqual(networks_dir(root, {"NIXLAB_NETWORKS_DIR": ""}), root / "networks")

    def test_lists_and_reads_the_folder_named(self):
        overview = self.client.get("/api/networks").json()
        self.assertEqual(overview["folder"], "elsewhere/")
        self.assertEqual(sorted(n["name"] for n in overview["networks"]), ["home", "lab"])
        self.assertEqual(overview["networks"][0]["file"], "elsewhere/home.yaml")
        self.assertEqual(self.client.get("/api/networks/lab").json()["file"], "elsewhere/lab.yaml")

    def test_saves_in_the_folder_named(self):
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"] + "# saved\n"
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text},
                                   headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((self.elsewhere / "lab.yaml").read_text(), text)
        self.assertEqual(list((self.repo / "networks").iterdir()), [])

    def test_runs_read_the_same_folder(self):
        from ui.server.locks import Locks
        from ui.server.runs import Runs
        runs = Runs(self.repo, Networks(self.repo, environ={"NIXLAB_NETWORKS_DIR": "elsewhere"}), Locks(self.repo))
        env = runs._env(self.repo / "ui-runs" / "x")
        self.assertEqual(env["NIXLAB_NETWORKS_DIR"], str(self.elsewhere.resolve()))


class RepoEndpoint(UiTestCase):
    def test_folder_that_isnt_a_repository(self):
        self.sign_in()
        state = self.client.get("/api/repo").json()
        self.assertFalse(state["git"])
        self.assertIn("isn't a git repository", state["reason"])

    def test_repository(self):
        import subprocess
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q"], cwd=self.repo / "networks", check=True)
        self.sign_in()
        state = self.client.get("/api/repo").json()
        self.assertTrue(state["git"])
        self.assertEqual(state["branch"], "main")
        self.assertEqual(len(state["changed"]), 2)  # home.yaml, lab.yaml: not committed yet

    def test_saving_commits(self):
        import subprocess
        nets = self.repo / "networks"
        def g(*a):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=nets, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"].replace("vm_id: 113", "vm_id: 120", 1)
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["commit_error"])
        self.assertEqual(body["commit"], g("rev-parse", "--short", "HEAD").strip())
        self.assertEqual(g("log", "-1", "--format=%s").strip(), "lab: change router")

    def test_saving_outside_a_repository_doesnt_commit(self):
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": opened["text"] + "# x\n"},
                                   headers=ORIGIN)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()["commit"], response.json()["commit_error"]), (None, None))


    def test_saving_pushes_and_sync_pulls(self):
        import subprocess
        nets = self.repo / "networks"
        remote = self.repo / "remote.git"
        def g(*a, cwd=nets):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=cwd, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q", "--bare", str(remote), cwd=self.repo)
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        g("remote", "add", "origin", str(remote)); g("push", "-q", "-u", "origin", "main")
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"] + "# pushed\n"
        body = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text},
                               headers=ORIGIN).json()
        self.assertIsNone(body["push_error"])
        self.assertEqual(g("log", "-1", "--format=%s", "main", cwd=remote).strip(), "Edit lab")

        other = self.repo / "other"
        g("clone", "-q", str(remote), str(other), cwd=self.repo)
        (other / "home.yaml").write_text((other / "home.yaml").read_text() + "# from elsewhere\n")
        g("commit", "-q", "-am", "Elsewhere", cwd=other); g("push", "-q", cwd=other)
        synced = self.client.post("/api/repo/sync", headers=ORIGIN).json()
        self.assertEqual((synced["pulled"], synced["error"]), (1, None))
        self.assertIn("# from elsewhere", (nets / "home.yaml").read_text())

    def test_making_a_release(self):
        import subprocess
        nets = self.repo / "networks"
        def g(*a):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=nets, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        self.sign_in()
        response = self.client.post("/api/releases", json={"code_name": "first_light", "notes": "x"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["code_name"], "first_light")
        listed = self.client.get("/api/releases").json()["releases"]
        self.assertEqual([r["code_name"] for r in listed], ["first_light"])
        again = self.client.post("/api/releases", json={"code_name": "first_light"}, headers=ORIGIN)
        self.assertEqual(again.status_code, 409)
        self.assertIn("already", again.json()["detail"])
