"""Tests for the checks the web UI runs by itself (ui/server/checks.py;
docs/plans/SCHEDULED-CHECKS.md).

    .venv/bin/python -m unittest tests.test_ui_checks
"""

import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import asyncio  # noqa: E402

from ui.server.checks import Check, Scheduler, Store, enabled  # noqa: E402


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def item(id_, text="VM 112 is stopped.", severity="warn", subject="lab.db"):
    return {"id": id_, "severity": severity, "subject": subject, "text": text, "link": "#/networks/lab"}


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.clock = Clock()
        self.store = Store(self.root, clock=self.clock)
        self.check = Check("proxmox", "Proxmox state", 60, lambda state: ([], None))

    def tearDown(self):
        self.tmp.cleanup()

    def view(self, **kw):
        return self.store.view([self.check], **kw)["checks"][0]

    def test_a_run_is_recorded(self):
        self.store.save("proxmox", [item("vm:112")], state={"seen": [112]}, took=0.4)
        entry = self.store.record()["proxmox"]
        self.assertEqual(entry["ran_at"], 1000.0)
        self.assertEqual(entry["ok_at"], 1000.0)
        self.assertEqual(entry["items"][0]["since"], 1000.0)
        self.assertEqual(self.store.state("proxmox"), {"seen": [112]})
        self.assertEqual(oct(self.store.record_path.stat().st_mode & 0o777), "0o600")
        v = self.view()
        self.assertEqual([i["id"] for i in v["items"]], ["vm:112"])
        self.assertEqual(v["items"][0]["check"], "proxmox")
        self.assertIsNone(v["error"])

    def test_since_is_kept_while_the_item_stays(self):
        self.store.save("proxmox", [item("vm:112")])
        self.clock.now = 1060
        self.store.save("proxmox", [item("vm:112"), item("vm:113")])
        since = {i["id"]: i["since"] for i in self.store.record()["proxmox"]["items"]}
        self.assertEqual(since, {"vm:112": 1000.0, "vm:113": 1060})
        self.clock.now = 1120
        self.store.save("proxmox", [item("vm:113")])
        self.clock.now = 1180
        self.store.save("proxmox", [item("vm:112"), item("vm:113")])
        since = {i["id"]: i["since"] for i in self.store.record()["proxmox"]["items"]}
        self.assertEqual(since["vm:112"], 1180)  # it went away, so it's new again

    def test_a_failed_run_keeps_the_last_good_items(self):
        self.store.save("proxmox", [item("vm:112")], state={"seen": [112]})
        self.clock.now = 1060
        self.store.save("proxmox", error="Couldn't read Proxmox: timed out")
        entry = self.store.record()["proxmox"]
        self.assertEqual((entry["ran_at"], entry["ok_at"]), (1060, 1000.0))
        self.assertEqual(self.store.state("proxmox"), {"seen": [112]})
        v = self.view()
        self.assertEqual(v["error"], "Couldn't read Proxmox: timed out")
        self.assertEqual(v["items"][0]["stale_from"], 1000.0)
        # The next good run clears the error.
        self.store.save("proxmox", [])
        self.assertIsNone(self.view()["error"])

    def test_a_bad_item_is_refused(self):
        with self.assertRaises(ValueError):
            self.store.save("proxmox", [{"id": "x", "severity": "loud", "subject": "lab", "text": "t"}])
        with self.assertRaises(ValueError):
            self.store.save("proxmox", [{"id": "x", "severity": "warn", "subject": "lab"}])

    def test_an_overdue_check_says_so(self):
        # Not while the scheduler doesn't run here.
        self.clock.now = 5000
        self.assertEqual(self.view()["items"], [])
        # Never ran, the scheduler up for more than twice the interval.
        v = self.view(running_since=4800)
        self.assertEqual([i["id"] for i in v["items"]], ["proxmox:overdue"])
        self.assertIn("hasn't run since the server started", v["items"][0]["text"])
        self.assertEqual(self.view(running_since=4950)["items"], [])
        # Ran, then nothing.
        self.store.save("proxmox", [])
        self.clock.now = 5121
        self.assertIn("since its last run", self.view(running_since=4000)["items"][0]["text"])
        # Turned off: not overdue.
        self.store.set_check("proxmox", enabled=False)
        self.assertEqual(self.view(running_since=4000)["items"], [])

    def test_a_dismissal_holds_while_the_text_stays(self):
        self.store.save("proxmox", [item("vm:112")])
        self.assertTrue(self.store.dismiss("proxmox", "vm:112", "alice"))
        self.assertFalse(self.store.dismiss("proxmox", "vm:999", "alice"))
        v = self.view()
        self.assertEqual(v["items"], [])
        self.assertEqual(v["dismissed"][0]["dismissed_by"], "alice")
        self.store.save("proxmox", [item("vm:112")])
        self.assertEqual(self.view()["items"], [])
        # A new text shows it again.
        self.store.save("proxmox", [item("vm:112", text="VM 112 is stopped, and its disk is gone.")])
        self.assertEqual(len(self.view()["items"]), 1)

    def test_a_dismissal_goes_with_its_item(self):
        self.store.save("proxmox", [item("vm:112")])
        self.store.dismiss("proxmox", "vm:112", "alice")
        self.store.save("proxmox", [])  # it started again
        self.assertEqual(self.store.settings()["dismissed"]["proxmox"], {})
        self.store.save("proxmox", [item("vm:112")])  # and stopped again later
        self.assertEqual(len(self.view()["items"]), 1)

    def test_a_failed_run_forgets_no_dismissal(self):
        self.store.save("proxmox", [item("vm:112")])
        self.store.dismiss("proxmox", "vm:112", "alice")
        self.store.save("proxmox", error="timed out")
        self.assertIn("vm:112", self.store.settings()["dismissed"]["proxmox"])

    def test_restore(self):
        self.store.save("proxmox", [item("vm:112")])
        self.store.dismiss("proxmox", "vm:112", "alice")
        self.assertTrue(self.store.restore("proxmox", "vm:112"))
        self.assertFalse(self.store.restore("proxmox", "vm:112"))
        self.assertEqual(len(self.view()["items"]), 1)

    def test_settings_of_a_check(self):
        self.assertEqual(self.store.check_settings(self.check), {"enabled": True, "interval": 60})
        self.store.set_check("proxmox", interval=300)
        self.assertEqual(self.store.check_settings(self.check)["interval"], 300)
        self.store.set_check("proxmox", interval=5)  # too often: the default
        self.assertEqual(self.store.check_settings(self.check)["interval"], 60)

    def test_unreadable_files_read_as_empty(self):
        self.store.record_path.parent.mkdir(parents=True)
        self.store.record_path.write_text("{not json")
        self.store.settings_path.write_text(json.dumps([1, 2]))
        self.assertEqual(self.store.record(), {})
        self.assertEqual(self.view()["items"], [])
        self.store.save("proxmox", [item("vm:112")])
        self.assertEqual(len(self.store.record()["proxmox"]["items"]), 1)


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.store = Store(pathlib.Path(self.tmp.name), clock=self.clock)
        self.calls = []
        self.spawned = []

    def tearDown(self):
        self.tmp.cleanup()

    def scheduler(self, *checks):
        # Threads are held, so a test decides when each runs.
        return Scheduler(self.store, checks, clock=self.clock, rand=lambda: 0.5, spawn=self.spawned.append)

    def check(self, name="proxmox", interval=60, items=(), here=True):
        def run(state):
            self.calls.append((name, state))
            return list(items), {"n": state.get("n", 0) + 1}
        return Check(name, name.title(), interval, run, enabled_here=lambda: here)

    def test_first_run_within_the_first_seconds(self):
        s = self.scheduler(self.check())
        self.assertEqual(s.due(), [])  # due at 1000 + 0.5 * 20
        self.clock.now = 1010
        self.assertEqual(s.due(), ["proxmox"])

    def test_due_after_its_interval_from_the_record(self):
        s = self.scheduler(self.check())
        self.store.save("proxmox", [])
        self.clock.now = 1060
        self.assertEqual(s.due(), [])  # + 0.5 * min(30, 3) of jitter
        self.clock.now = 1062
        self.assertEqual(s.due(), ["proxmox"])
        self.store.set_check("proxmox", interval=600)
        self.assertEqual(s.due(), [])

    def test_a_run_records_and_passes_its_state(self):
        s = self.scheduler(self.check(items=[item("vm:1")]))
        self.assertTrue(s.run_now("proxmox"))
        self.assertFalse(s.run_now("proxmox"))  # running already
        self.assertEqual(s.due(self.clock.now + 999), [])
        self.spawned.pop()()
        s.run_now("proxmox")
        self.spawned.pop()()
        self.assertEqual(self.calls, [("proxmox", {}), ("proxmox", {"n": 1})])
        self.assertEqual(self.store.record()["proxmox"]["items"][0]["id"], "vm:1")
        self.assertEqual(s.running, set())
        with self.assertRaises(KeyError):
            s.run_now("nothing")

    def test_a_failing_check_records_its_error_and_stops_no_other(self):
        def boom(state):
            raise RuntimeError("Couldn't read Proxmox")
        s = self.scheduler(Check("proxmox", "Proxmox", 60, boom), self.check("repo"))
        self.clock.now = 1100
        s.tick()
        self.assertEqual(len(self.spawned), 2)
        for run in self.spawned:
            run()
        record = self.store.record()
        self.assertEqual(record["proxmox"]["error"], "Couldn't read Proxmox")
        self.assertEqual(record["repo"]["items"], [])
        self.assertEqual(s.running, set())

    def test_off_and_not_here_arent_run(self):
        s = self.scheduler(self.check("proxmox"), self.check("repo", here=False))
        self.store.set_check("proxmox", enabled=False)
        self.clock.now = 5000
        self.assertEqual(s.due(), [])

    def test_the_loop_ticks_until_cancelled(self):
        s = self.scheduler(self.check())
        s.TICK = 0.01
        self.clock.now = 1100

        async def go():
            task = asyncio.create_task(s.loop())
            await asyncio.sleep(0.05)
            self.assertIsNotNone(s.started)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(go())
        self.assertEqual(len(self.spawned), 1)  # started once: it's still "running"
        self.assertIsNone(s.started)

    def test_enabled(self):
        self.assertTrue(enabled({"NIXLAB_CHECKS": "on"}))
        self.assertFalse(enabled({}))
        self.assertFalse(enabled({"NIXLAB_CHECKS": "off"}))


class ServerTest(unittest.TestCase):
    """The server runs the checks from its lifespan with run_checks, and not without."""

    def app(self, run_checks):
        import shutil
        import unittest.mock
        from fastapi.testclient import TestClient
        from tests.test_ui_server import BASE, PORT, FakeProxmox, make_accounts, make_repo
        from ui.server.access import local_hosts
        from ui.server.app import create_app

        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo)
        (repo / "web").mkdir()
        (repo / "web" / "index.html").write_text("<!doctype html>")
        for name, value in (("TICK", 0.01), ("FIRST", 0)):
            patcher = unittest.mock.patch.object(Scheduler, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        check = Check("probe", "Probe", 60, lambda state: ([item("x")], None))
        app = create_app(make_accounts(repo), local_hosts(PORT), root=repo, web_dist=repo / "web", proxmox=FakeProxmox(),
                         checks=[check], run_checks=run_checks)
        return repo, TestClient(app, base_url=BASE)

    def wait_for_record(self, repo):
        import time
        store = Store(repo)
        for _ in range(200):
            if store.record().get("probe"):
                return store.record()["probe"]
            time.sleep(0.01)
        return None

    def test_on(self):
        repo, client = self.app(True)
        with client:
            entry = self.wait_for_record(repo)
        self.assertEqual(entry["items"][0]["id"], "x")

    def test_off(self):
        repo, client = self.app(False)
        with client:
            self.assertIsNone(self.wait_for_record(repo))


class ApiTest(unittest.TestCase):
    """GET /api/checks for viewers, Check now and dismissing for operators,
    settings and restoring for admins."""

    def setUp(self):
        import shutil
        from fastapi.testclient import TestClient
        from tests.test_ui_server import BASE, PASSWORD, PORT, SECRET, FakeProxmox, make_accounts, make_repo
        from ui.server.access import local_hosts
        from ui.server.app import create_app

        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        self.accounts = make_accounts(self.repo)
        self.accounts.add("olivia", PASSWORD, "operator", SECRET)
        self.accounts.add("vic", PASSWORD, "viewer", SECRET)
        self.found = [item("vm:112")]
        checks = [Check("proxmox", "Proxmox state", 60, lambda state: (list(self.found), None)),
                  Check("repo", "Network repository", 900, lambda state: ([], None), enabled_here=lambda: False,
                        description="the network folder isn't a git repository.")]
        app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=self.repo / "web",
                         proxmox=FakeProxmox(), checks=checks, run_checks=False)
        self.clients = {}
        for name in ("admin", "olivia", "vic"):
            self.clients[name] = TestClient(app, base_url=BASE)
            self.assertEqual(self.log_in(name).status_code, 200)

    def log_in(self, name):
        from tests.test_ui_server import log_in
        return log_in(self.clients[name], self.accounts, name=name)

    def call(self, who, method, path, body=None):
        from tests.test_ui_server import ORIGIN
        return self.clients[who].request(method, path, json=body, headers=ORIGIN)

    def run_proxmox(self, who="olivia"):
        import time
        response = self.call(who, "POST", "/api/checks/proxmox/run")
        for _ in range(200):
            state = self.call("vic", "GET", "/api/checks").json()
            mine = next(c for c in state["checks"] if c["name"] == "proxmox")
            if mine["ran_at"] and not mine["running"]:
                return response, mine
            time.sleep(0.01)
        self.fail("the check didn't run")

    def test_viewers_read(self):
        state = self.call("vic", "GET", "/api/checks").json()
        self.assertEqual([c["name"] for c in state["checks"]], ["proxmox", "repo"])
        self.assertFalse(state["scheduler"])
        self.assertIsNone(state["checks"][0]["ran_at"])

    def test_check_now(self):
        self.assertEqual(self.call("vic", "POST", "/api/checks/proxmox/run").status_code, 403)
        response, mine = self.run_proxmox()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([i["id"] for i in mine["items"]], ["vm:112"])
        self.assertEqual(self.call("olivia", "POST", "/api/checks/nothing/run").status_code, 404)
        refused = self.call("olivia", "POST", "/api/checks/repo/run")
        self.assertEqual(refused.status_code, 409)
        self.assertIn("isn't a git repository", refused.json()["detail"])

    def test_dismiss_and_restore(self):
        self.run_proxmox()
        body = {"check": "proxmox", "id": "vm:112"}
        self.assertEqual(self.call("vic", "POST", "/api/checks/dismiss", body).status_code, 403)
        response = self.call("olivia", "POST", "/api/checks/dismiss", body)
        self.assertEqual(response.status_code, 200, response.text)
        mine = response.json()["checks"][0]
        self.assertEqual((mine["items"], mine["dismissed"][0]["dismissed_by"]), ([], "olivia"))
        self.assertEqual(self.call("olivia", "POST", "/api/checks/dismiss", {"check": "proxmox", "id": "vm:9"}).status_code, 404)
        self.assertEqual(self.call("olivia", "POST", "/api/checks/restore", body).status_code, 403)
        response = self.call("admin", "POST", "/api/checks/restore", body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["checks"][0]["items"]), 1)

    def test_settings_are_for_admins(self):
        for who in ("vic", "olivia"):
            self.assertEqual(self.call(who, "GET", "/api/checks/settings").status_code, 403)
            self.assertEqual(self.call(who, "PUT", "/api/checks/settings", {"check": "proxmox", "enabled": False}).status_code, 403)
        response = self.call("admin", "PUT", "/api/checks/settings", {"check": "proxmox", "interval": 300})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["checks"][0], {"name": "proxmox", "title": "Proxmox state", "default_interval": 60,
                                                        "enabled": True, "interval": 300})
        self.assertEqual(self.call("admin", "PUT", "/api/checks/settings", {"check": "proxmox", "interval": 5}).status_code, 422)
        self.assertEqual(self.call("admin", "PUT", "/api/checks/settings", {"check": "nothing"}).status_code, 404)
        self.call("admin", "PUT", "/api/checks/settings", {"check": "proxmox", "enabled": False})
        self.assertFalse(self.call("vic", "GET", "/api/checks").json()["checks"][0]["enabled"])


if __name__ == "__main__":
    unittest.main()
