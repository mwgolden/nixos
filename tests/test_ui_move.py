"""Tests for a host's move made to the files' texts (ui/server/move.py) and
scripts/move-host (docs/plans/completed/MOVE-HOST.md, 3.1).

    .venv/bin/python -m unittest discover -s tests -p test_ui_move.py
"""

import io
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
TRANSIT = ROOT / "networks" / "examples" / "test-transit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

try:
    from ui.server import editor, move
    from ui.server.networks import Networks
    import move_host
    sys.path.insert(0, str(ROOT / "tests"))
    from test_ui_server import ORIGIN, UiTestCase
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

WEB = """
  # The web server, served by test-proxy.
  - name: test-web
    type: webserver   # a plain one
    vm_id: 902
    ip: 10.9.0.11
    proxy:
      - name: web
        port: 80
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        shutil.copy(FIXTURES / "home.yaml", self.dir)
        shutil.copytree(FIXTURES / "site", self.dir / "site")
        for p in TRANSIT.glob("*.yaml"):
            shutil.copy(p, self.dir)
        test = (self.dir / "test.yaml").read_text()
        start = test.index("\n  - name: test-web")
        (self.dir / "test.yaml").write_text(test[:start] + WEB)
        self.networks = Networks(ROOT, self.dir)

    def text(self, name):
        return (self.dir / f"{name}.yaml").read_text()


class Texts(Base):
    def test_entry_moves_with_its_comments(self):
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertTrue(result["valid"], result["errors"] + result["plan"]["blockers"])
        old, new = result["texts"]["test2"]
        self.assertTrue(new.startswith(old))
        added = new[len(old):]
        self.assertIn("type: webserver   # a plain one", added)
        self.assertIn("ip: 10.9.2.50", added)
        self.assertNotIn("proxy:", added)
        self.assertTrue(added.startswith("\n  # The web server, served by test-proxy.\n  - name: test-web"), added)
        self.assertNotIn("test-web", result["texts"]["test"][1])
        self.assertNotIn("The web server", result["texts"]["test"][1])
        self.assertTrue(result["texts"]["test"][1].endswith("ip: 10.9.0.10\n"))

    def test_other_files_keep_their_lines(self):
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        old, new = result["texts"]["test2"]
        self.assertEqual(new.splitlines()[:len(old.splitlines())], old.splitlines())

    def test_invalid_as_a_whole(self):
        # test2-web's address: every check runs on the files together.
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.11")
        self.assertFalse(result["valid"])
        self.assertTrue(any("10.9.2.11" in e for e in result["errors"]), result["errors"])

    def test_refused_changes_nothing(self):
        result = move.move_texts(self.networks, "test.test-router", "test2", "10.9.2.50")
        self.assertTrue(result["plan"]["refused"])
        self.assertEqual(result["texts"], {})

    def test_address_suggested(self):
        result = move.move_texts(self.networks, "test.test-web", "test2")
        self.assertEqual(result["plan"]["ip"], "10.9.2.10")

    def test_only_the_warnings_it_adds(self):
        test2 = self.text("test2").replace("      - {host: test.test-proxy, port: 443}\n",
                                           "      - {host: test.test-proxy, port: 443}\n"
                                           "      - {host: test.test-proxy, port: 8443}\n", 1)
        (self.dir / "test2.yaml").write_text(test2)
        self.assertTrue(any("8443" in w for w in self.networks._check(
            {n: self.networks.read_text(n) for n in self.networks.names()})[3]))
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertFalse([w for w in result["warnings"] if "8443" in w])

    def test_message(self):
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertTrue(result["message"].startswith("Move test-web from test to test2\n\n- changed:"))


class Beside(Base):
    def test_app_settings_moved_and_layout_dropped(self):
        (self.dir / "app-settings" / "test").mkdir(parents=True)
        (self.dir / "app-settings" / "test" / "test-web.yaml").write_text("# nginx\nworkers: 2\n")
        (self.dir / "test.layout.json").write_text(json.dumps(
            {"positions": {"test-web": {"x": 1, "y": 2}, "test-proxy": {"x": 3, "y": 4}}}))
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertEqual(result["app_settings"]["to"], "test2/test-web.yaml")
        self.assertEqual(json.loads(result["layout"]["new"]), {"positions": {"test-proxy": {"x": 3, "y": 4}}})
        paths = move.write(self.networks, result)
        self.assertFalse((self.dir / "app-settings" / "test" / "test-web.yaml").exists())
        self.assertEqual((self.dir / "app-settings" / "test2" / "test-web.yaml").read_text(), "# nginx\nworkers: 2\n")
        self.assertIn("app-settings/test2/test-web.yaml", paths)
        self.assertIn("test.layout.json", paths)
        self.assertIn("ip: 10.9.2.50", self.text("test2"))

    def test_layout_without_others_is_removed(self):
        (self.dir / "test.layout.json").write_text(json.dumps({"positions": {"test-web": {"x": 1, "y": 2}}}))
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        move.write(self.networks, result)
        self.assertFalse((self.dir / "test.layout.json").exists())


class Script(Base):
    def run_script(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = move_host.main(list(args) + ["--networks", str(self.dir)])
        return code, out.getvalue() + err.getvalue()

    def test_dry_run_writes_nothing(self):
        before = self.text("test2")
        code, out = self.run_script("test.test-web", "test2", "--ip", "10.9.2.50", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("+  - name: test-web", out)
        self.assertEqual(self.text("test2"), before)

    def test_writes_and_says_what_next(self):
        code, out = self.run_script("test.test-web", "test2", "--ip", "10.9.2.50")
        self.assertEqual(code, 0, out)
        self.assertIn("playbooks/move-host.yaml -e from=test -e network=test2 -e host=test-web", out)
        self.assertIn("name: test-web", self.text("test2"))

    def test_invalid_writes_nothing(self):
        before = self.text("test2")
        code, out = self.run_script("test.test-web", "test2", "--ip", "10.9.2.11")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was written", out)
        self.assertEqual(self.text("test2"), before)

    def test_refused(self):
        code, out = self.run_script("test.test-router", "test2")
        self.assertEqual(code, 1)
        self.assertIn("Refused:", out)


class Endpoint(UiTestCase):
    """POST /api/networks/{src}/move/preview and /move: home.webserver
    (VM 111, which FakeProxmox has) to lab."""

    BODY = {"host": "webserver", "network": "lab", "ip": "10.1.0.50"}

    def git(self, *args):
        import subprocess
        return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                               "-c", "commit.gpgsign=false", *args], cwd=self.repo / "networks", check=True,
                              capture_output=True, text=True).stdout

    def preview(self, **body):
        response = self.client.post("/api/networks/home/move/preview", json=dict(self.BODY, **body), headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_preview_writes_nothing(self):
        self.sign_in()
        before = (self.repo / "networks" / "lab.yaml").read_text()
        body = self.preview()
        self.assertTrue(body["valid"], body["errors"])
        self.assertEqual(sorted(body["files"]), ["home.yaml", "lab.yaml"])
        self.assertIn("+  - name: webserver", body["files"]["lab.yaml"]["diff"])
        self.assertEqual(body["vm"], {"available": True, "exists": True, "networks": [], "error": None})
        self.assertEqual([f["host"] for f in body["followups"]], ["lab.router"])
        self.assertEqual((self.repo / "networks" / "lab.yaml").read_text(), before)

    def test_no_vm(self):
        self.sign_in()
        self.proxmox.available = True
        body = self.client.post("/api/networks/home/move/preview", json={"host": "gitea", "network": "lab",
                                                                        "ip": "10.1.0.50"}, headers=ORIGIN).json()
        self.assertFalse(body["vm"]["exists"])

    def test_save_is_one_commit_of_every_file(self):
        (self.repo / "networks" / "app-settings" / "home").mkdir(parents=True)
        (self.repo / "networks" / "app-settings" / "home" / "gitea.yaml").write_text("ui:\n  SHOW_USER_EMAIL: false\n")
        self.git("init", "-q"); self.git("add", "."); self.git("commit", "-q", "-m", "Start")
        self.sign_in()
        body = {"host": "gitea", "network": "lab", "ip": "10.1.0.50"}
        preview = self.client.post("/api/networks/home/move/preview", json=body, headers=ORIGIN).json()
        self.assertTrue(preview["valid"], preview["errors"])
        self.assertIn("app-settings/lab/gitea.yaml", preview["hashes"])
        response = self.client.post("/api/networks/home/move", json=dict(body, hashes=preview["hashes"]),
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["commit"])
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "Move gitea from home to lab")
        changed = sorted(self.git("show", "--no-renames", "--name-only", "--format=", "HEAD").split())
        self.assertEqual(changed, ["app-settings/home/gitea.yaml", "app-settings/lab/gitea.yaml",
                                   "home.yaml", "lab.yaml"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_changed_since_the_preview(self):
        self.sign_in()
        preview = self.preview()
        lab = self.repo / "networks" / "lab.yaml"
        lab.write_text(lab.read_text() + "# edited\n")
        response = self.client.post("/api/networks/home/move", json=dict(self.BODY, hashes=preview["hashes"]),
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertIn("lab.yaml changed", response.json()["detail"])

    def test_busy_network(self):
        self.sign_in()
        preview = self.preview()
        from unittest import mock
        with mock.patch("ui.server.locks.Locks.busy", lambda self, kind, network=None:
                        "deploy-host is running." if network == "lab" else None):
            response = self.client.post("/api/networks/home/move", json=dict(self.BODY, hashes=preview["hashes"]),
                                        headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertIn("lab", response.json()["detail"])

    def test_refused_and_invalid(self):
        self.sign_in()
        refused = self.client.post("/api/networks/lab/move", json={"host": "router", "network": "home",
                                                                   "ip": "192.168.1.50"}, headers=ORIGIN)
        self.assertEqual(refused.status_code, 422)
        preview = self.preview(ip="10.1.0.12")  # postgres's
        self.assertFalse(preview["valid"])
        invalid = self.client.post("/api/networks/home/move", json=dict(self.BODY, ip="10.1.0.12",
                                                                        hashes=preview["hashes"]), headers=ORIGIN)
        self.assertEqual(invalid.status_code, 422)

    def test_bad_names(self):
        self.sign_in()
        response = self.client.post("/api/networks/home/move/preview", json=dict(self.BODY, host="../x"),
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 400)


class RunAction(unittest.TestCase):
    """move-host in runs.ACTIONS: from is checked and also locked."""

    def setUp(self):
        from test_ui_server import make_repo
        from ui.server.locks import Locks
        from ui.server.runs import Runs
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.runs = Runs(self.repo, Networks(self.repo), Locks(self.repo))

    def test_from_is_locked_too(self):
        playbook, extra, _ = self.runs.check("move-host", network="lab", host="postgres", source="home",
                                             options={"follow_ups": True})
        self.assertEqual(playbook, "playbooks/move-host.yaml")
        self.assertEqual(extra, {"network": "lab", "host": "postgres", "from": "home", "nixlab_lock_also": "home",
                                 "follow_ups": "true"})

    def test_from_must_be_another_network(self):
        from ui.server.runs import RunError
        for source, said in ((None, "no network ''"), ("nope", "no network 'nope'"), ("lab", "already on lab")):
            with self.subTest(source=source), self.assertRaises(RunError) as caught:
                self.runs.check("move-host", network="lab", host="postgres", source=source)
            self.assertIn(said, str(caught.exception))

    def test_only_a_move_takes_from(self):
        from ui.server.runs import RunError
        with self.assertRaises(RunError):
            self.runs.check("deploy-host", network="lab", host="postgres", source="home")

    def test_operators_may_run_it(self):
        from ui.server.access import ADMIN_ACTIONS
        self.assertNotIn("move-host", ADMIN_ACTIONS)


class Pending(Base):
    """Between the commit and the run: the host on the target marked move
    pending, and a ghost on the network it left."""

    VMS = [{"vmid": 902, "name": "test-web", "status": "running", "tags": "nixlab;net-test;type-webserver"},
           {"vmid": 903, "name": "test-proxy", "status": "running", "tags": "nixlab;net-test;type-proxy"}]

    def test_pending_and_ghost(self):
        move.write(self.networks, move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50"))
        target = self.networks.diagram("test2", self.VMS)
        web = next(h for h in target["hosts"] if h["name"] == "test-web")
        self.assertEqual(web["move_from"], "test")
        source = self.networks.diagram("test", self.VMS)
        self.assertEqual(source["moved_out"], [{"id": "test2.test-web", "name": "test-web", "vm_id": 902,
                                                "to": "test2"}])
        self.assertIsNone(next(h for h in source["hosts"] if h["name"] == "test-proxy")["move_from"])

    def test_after_the_run(self):
        move.write(self.networks, move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50"))
        moved = [dict(self.VMS[0], tags="nixlab;net-test2;type-webserver")]
        self.assertIsNone(next(h for h in self.networks.diagram("test2", moved)["hosts"]
                                if h["name"] == "test-web")["move_from"])
        self.assertEqual(self.networks.diagram("test", moved)["moved_out"], [])

    def test_unknown_without_proxmox(self):
        self.assertTrue(all(h["move_from"] is None for h in self.networks.diagram("test", None)["hosts"]))


if __name__ == "__main__":
    unittest.main()
