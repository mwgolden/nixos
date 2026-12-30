"""Tests for the web app's runs (ui/server/runs.py) and their API.

    .venv/bin/python -m unittest discover -s tests

The runs here are throwaway playbooks in a temporary copy of a
repository, on localhost only. None of the project's playbooks is run.
"""

import fcntl
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from fastapi.testclient import TestClient
    from test_ui_server import BASE, ORIGIN, PORT, log_in, make_accounts, FakeProxmox, make_repo
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.locks import Locks
    from ui.server.networks import Networks
    from ui.server.runs import RunError, Runs, load_env_file
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

SECRET = "not-a-real-token-123"

PLAYBOOKS = {
    "quick.yaml": """
- name: Quick
  hosts: localhost
  gather_facts: false
  vars:
    nixlab_lock: network
  tasks:
    - ansible.builtin.import_tasks: tasks/lock.yml
    - name: Say hello
      ansible.builtin.debug:
        msg: "HELLO {{ network | default('none') }} {{ lookup('env', 'FAKE_SECRET') | length }}"
    - name: Change something
      ansible.builtin.command: "true"
    - name: Say the run
      ansible.builtin.debug:
        msg: "RUN {{ lookup('env', 'NIXLAB_UI_RUN') }}"
""",
    "fails.yaml": """
- name: Fails
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Break
      ansible.builtin.fail:
        msg: "it broke"
""",
    "sealed.yaml": """
- name: Sealed
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Require OpenBao
      ansible.builtin.assert:
        that: [false]
        fail_msg: >-
          OpenBao on openbao (https://192.168.1.20:8200)
          is sealed or down (health check: HTTP 503).
          It holds postgres's secrets, so deploy it first.
        quiet: true
""",
    "slow.yaml": """
- name: Slow
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Wait a long time
      ansible.builtin.command: sleep 60
""",
}

ACTIONS = {
    "quick": ("playbooks/quick.yaml", ("network",),
              {"restart": "proxmox_vm_restart", "parallel": ("deploy_parallel", 1, 8)}, "network"),
    "fails": ("playbooks/fails.yaml", (), {}, None),
    "sealed": ("playbooks/sealed.yaml", (), {}, None),
    "slow": ("playbooks/slow.yaml", (), {}, None),
    "destroy-host": ("playbooks/quick.yaml", ("network", "host", "confirm"), {}, "network"),
    "remove-data-disk": ("playbooks/quick.yaml", ("network", "host", "confirm-remove"),
                         {"keep_volume": "keep_volume"}, "network"),
    "destroy-network": ("playbooks/quick.yaml", ("network", "confirm"), {"remove_bridge": "remove_bridge"}, "network"),
}


def make_run_repo():
    repo = make_repo()
    (repo / "playbooks").mkdir()
    (repo / "playbooks" / "tasks").symlink_to(ROOT / "playbooks" / "tasks")
    for name, text in PLAYBOOKS.items():
        (repo / "playbooks" / name).write_text(text)
    (repo / "ansible.cfg").write_text("[defaults]\nlocalhost_warning = false\n"
                                      "interpreter_python = auto_silent\ncallback_plugins = plugins/callback\n")
    (repo / "proxmox" / ".env").write_text(f"export FAKE_SECRET='{SECRET}'\nexport FROM_ENV_FILE=yes\n")
    return repo


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class RunsTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = make_run_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.env = unittest.mock.patch.dict(os.environ, {"ANSIBLE_CONFIG": str(self.repo / "ansible.cfg")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.runs = self.make_runs()
        self.addCleanup(self.runs.stop_all, 2)

    def make_runs(self, **kw):
        networks = Networks(self.repo)
        return Runs(self.repo, networks, Locks(self.repo), ansible_playbook=str(ANSIBLE_PLAYBOOK),
                    actions=ACTIONS, grace=(3, 3), **kw)

    def wait(self, run_id, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.runs.get(run_id)
            if run["finished"]:
                return run
            time.sleep(0.2)
        self.fail(f"run {run_id} didn't finish")

    def events(self, run_id):
        return self.runs.read_from(run_id)["events"]


class Hints(RunsTestCase):
    def test_sealed_openbao_gets_a_hint(self):
        run = self.wait(self.runs.start("sealed")["id"])
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["hint"]["kind"], "openbao")
        self.assertEqual(run["hint"]["host"], "openbao")
        self.assertIn("unseal it there", run["hint"]["message"])

    def test_other_failures_get_none(self):
        run = self.wait(self.runs.start("fails")["id"])
        self.assertNotIn("hint", run)

    def test_the_pattern(self):
        from ui.server.runs import failure_hint
        through = ("OpenBao on openbao (https://10.3.1.5:8200, through agent-developer.router) is sealed or down "
                   "(health check: unreachable, timed out).")
        self.assertEqual(failure_hint(through)["host"], "openbao")
        self.assertIsNone(failure_hint("OpenBao on openbao (https://x:8200) answered nothing reading lab/web."))


class Running(RunsTestCase):
    def test_success(self):
        run = self.runs.start("quick", network="lab", options={"restart": True})
        self.assertEqual(run["status"], "running")
        self.assertEqual(run["command"], ["ansible-playbook", "playbooks/quick.yaml",
                                          "-e", "network=lab", "-e", "proxmox_vm_restart=true"])
        run = self.wait(run["id"])
        self.assertEqual((run["status"], run["rc"]), ("succeeded", 0))
        data = self.runs.read_from(run["id"])
        self.assertIn(f"HELLO lab {len(SECRET)}", data["output"])  # proxmox/.env was loaded
        self.assertIn(f"RUN {run['id']}", data["output"])  # recorded in template notes, say
        results = [e for e in data["events"] if e["type"] == "result"]
        self.assertIn(("Say hello", "ok", False), [(e["task"], e["status"], e["changed"]) for e in results])
        self.assertIn(("Change something", "ok", True), [(e["task"], e["status"], e["changed"]) for e in results])
        self.assertEqual(data["events"][0]["type"], "playbook")
        self.assertEqual(data["events"][-1]["type"], "stats")

    def wait_then(self, run_id, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.runs.get(run_id)
            if run["finished"]:
                self.assertTrue("then_result" in run or "then_error" in run, "finished before its follow-up")
                return run
            time.sleep(0.2)
        self.fail(f"run {run_id}'s follow-up didn't finish")

    def test_then_after_success(self):
        run = self.runs.start("quick", network="lab", then=("say done", lambda: "done"))
        self.assertEqual(run["then"], "say done")
        run = self.wait_then(run["id"])
        self.assertEqual((run["status"], run["then_result"]), ("succeeded", "done"))

    def test_then_skipped_after_failure(self):
        run = self.wait_then(self.runs.start("fails", then=("never", lambda: self.fail("ran")))["id"])
        self.assertEqual(run["status"], "failed")
        self.assertIn("Not done", run["then_result"])

    def test_secrets_stay_off_disk(self):
        run = self.wait(self.runs.start("quick", network="lab")["id"])
        for path in (self.repo / "ui-runs" / run["id"]).iterdir():
            self.assertNotIn(SECRET, path.read_text(), path.name)

    def test_failure(self):
        run = self.wait(self.runs.start("fails")["id"])
        self.assertEqual(run["status"], "failed")
        failed = [e for e in self.events(run["id"]) if e["type"] == "result" and e["status"] == "failed"]
        self.assertEqual(failed[0]["msg"], "it broke")

    def test_cancel(self):
        run = self.runs.start("slow")
        deadline = time.monotonic() + 30
        while not any(e["type"] == "start" for e in self.events(run["id"])):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.2)
        self.assertEqual(self.runs.cancel(run["id"])["status"], "cancelling")
        run = self.wait(run["id"], timeout=20)
        self.assertEqual(run["status"], "cancelled")
        with self.assertRaises(RunError):
            self.runs.cancel(run["id"])

    def test_refused_while_the_network_is_locked(self):
        (self.repo / ".locks").mkdir()
        fd = os.open(self.repo / ".locks" / "lab.lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaises(RunError) as caught:
            self.runs.start("quick", network="lab")
        self.assertEqual(caught.exception.status, 409)
        self.assertIn("Network lab is busy", str(caught.exception))
        self.assertEqual(self.runs.list(), [])

    def test_history(self):
        first = self.wait(self.runs.start("fails")["id"])
        second = self.wait(self.runs.start("quick", network="home")["id"])
        self.assertEqual([r["id"] for r in self.runs.list()], [second["id"], first["id"]])


class Arguments(RunsTestCase):
    def test_checks(self):
        cases = [
            (("nope",), {}, "Unknown action"),
            (("quick",), {}, "no network ''"),
            (("quick",), {"network": "../x"}, "no network"),
            (("quick",), {"network": "missing"}, "no network 'missing'"),
            (("destroy-host",), {"network": "lab", "host": "ghost", "confirm": "ghost"}, "no host 'ghost'"),
            (("destroy-host",), {"network": "lab", "host": "postgres", "confirm": "lab"}, "Type 'postgres'"),
            (("quick",), {"network": "lab", "options": {"rm": True}}, "isn't an option"),
            (("quick",), {"network": "lab", "options": {"restart": "yes"}}, "true or false"),
        ]
        for args, kw, message in cases:
            with self.assertRaises(RunError, msg=(args, kw)) as caught:
                self.runs.check(*args, **kw)
            self.assertIn(message, str(caught.exception))

    def test_confirmed_destroy(self):
        _, extra, _ = self.runs.check("destroy-host", network="lab", host="postgres", confirm="postgres")
        self.assertEqual(extra, {"network": "lab", "host": "postgres", "confirm_destroy": "postgres"})

    def test_remove_data_disk(self):
        # docs/plans/completed/DATA-DISK.md, 3.10: the typed host name goes to the
        # playbook as confirm_remove, so it doesn't prompt.
        _, extra, _ = self.runs.check("remove-data-disk", network="lab", host="postgres", confirm="postgres",
                                      options={"keep_volume": True})
        self.assertEqual(extra, {"network": "lab", "host": "postgres", "confirm_remove": "postgres",
                                 "keep_volume": "true"})
        with self.assertRaises(RunError) as caught:
            self.runs.check("remove-data-disk", network="lab", host="postgres", confirm="lab")
        self.assertIn("Type 'postgres'", str(caught.exception))
        from ui.server.runs import ACTIONS as REAL
        self.assertEqual(REAL["remove-data-disk"][:2], ("playbooks/remove-data-disk.yaml",
                                                        ("network", "host", "confirm-remove")))
        self.assertEqual(REAL["deploy-host"][2]["move_disks"], "nixos_base_data_disk_move")
        self.assertEqual(REAL["deploy-network"][2]["move_disks"], "nixos_base_data_disk_move")

    def test_number_option(self):
        _, extra, _ = self.runs.check("quick", network="lab", options={"parallel": 3, "restart": True})
        self.assertEqual(extra, {"network": "lab", "deploy_parallel": "3", "proxmox_vm_restart": "true"})
        for value in (0, 9, -1, True, False, "3", 2.5, None):
            with self.subTest(value=value), self.assertRaises(RunError) as caught:
                self.runs.check("quick", network="lab", options={"parallel": value})
            self.assertIn("whole number from 1 to 8", str(caught.exception))

    def test_deploy_network_takes_parallel(self):
        # The real action, with the playbook's limits (deploy_parallel_error).
        from ui.server.runs import ACTIONS as REAL
        self.assertEqual(REAL["deploy-network"][2]["parallel"], ("deploy_parallel", 1, 8))
        self.assertNotIn("parallel", REAL["deploy-host"][2])

    def test_false_options_are_left_out(self):
        _, extra, _ = self.runs.check("quick", network="lab", options={"restart": False})
        self.assertEqual(extra, {"network": "lab"})


class Tidy(RunsTestCase):
    def test_interrupted_and_kept(self):
        for i in range(5):
            path = self.repo / "ui-runs" / f"20260101-00000{i}-fails-abcdef"
            path.mkdir(parents=True)
            (path / "run.json").write_text(json.dumps({"id": path.name, "status": "running", "finished": None}))
        runs = self.make_runs(keep=3)
        listed = runs.list()
        self.assertEqual(len(listed), 3)
        self.assertEqual({r["status"] for r in listed}, {"interrupted"})

    def test_bad_ids(self):
        for run_id in ("..", "../ui-runs", "x", ""):
            self.assertIsNone(self.runs.path(run_id))
            self.assertIsNone(self.runs.get(run_id))


class EnvFile(unittest.TestCase):
    def test_sourced_like_the_readme(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / ".env").write_text('export A=1\nB="$HOME/x"\n# comment\nexport C=\'two words\'\n')
        env = load_env_file(tmp / ".env", {"HOME": "/home/me", "PATH": os.environ["PATH"]})
        self.assertEqual(env, {"A": "1", "B": "/home/me/x", "C": "two words"})
        self.assertEqual(load_env_file(tmp / "missing", {}), {})


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class RunsApi(RunsTestCase):
    def setUp(self):
        super().setUp()
        web = self.repo / "web"
        web.mkdir()
        (web / "index.html").write_text("<!doctype html>")
        app = create_app(make_accounts(self.repo), local_hosts(PORT), root=self.repo, web_dist=web, proxmox=FakeProxmox(),
                         runs=self.runs)
        self.client = TestClient(app, base_url=BASE)
        log_in(self.client, make_accounts(self.repo))

    def test_start_and_stream(self):
        body = {"action": "quick", "network": "lab"}
        self.assertEqual(self.client.post("/api/runs", json=body).status_code, 403)  # no Origin
        response = self.client.post("/api/runs", json=body, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.json()["id"]
        self.assertEqual(response.json()["user"], "admin")
        with self.client.stream("GET", f"/api/runs/{run_id}/stream") as stream:
            text = "".join(stream.iter_text())
        self.assertIn("event: update", text)
        self.assertTrue(text.rstrip().endswith("data: {}"))
        updates = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {\"output")]
        self.assertIn("HELLO lab", "".join(u["output"] for u in updates))
        self.assertEqual(updates[-1]["run"]["status"], "succeeded")
        self.assertEqual(self.client.get(f"/api/runs/{run_id}").json()["status"], "succeeded")
        self.assertEqual([r["id"] for r in self.client.get("/api/runs?network=lab").json()["runs"]], [run_id])
        self.assertEqual(self.client.get("/api/runs?network=home").json()["runs"], [])

    def code(self):
        from ui.server import totp
        from test_ui_server import SECRET
        return totp.code_at(SECRET, totp.step_at() + 1)  # the login used this step's

    def test_delete_network_destroys_its_vms_first(self):
        path = self.repo / "networks" / "lab.yaml"
        wrong = self.client.post("/api/networks/lab/delete", json={"confirm": "lav", "code": self.code()}, headers=ORIGIN)
        self.assertEqual(wrong.status_code, 400)
        body = self.client.post("/api/networks/lab/delete", json={"confirm": "lab", "code": self.code()}, headers=ORIGIN).json()
        self.assertFalse(body["deleted"])
        self.assertEqual(body["destroying"], ["router"])  # FakeProxmox: lab.router exists
        self.assertEqual((body["run"]["action"], body["run"]["then"]), ("destroy-network", "delete networks/lab.yaml"))
        self.assertTrue(path.exists())  # not until the destroy succeeds
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and "then_result" not in self.runs.get(body["run"]["id"]):
            time.sleep(0.2)
        self.assertEqual(self.runs.get(body["run"]["id"])["then_result"], "Deleted networks/lab.yaml.")
        self.assertFalse(path.exists())

    def test_make_then_delete_a_network_without_vms(self):
        suggested = self.client.get("/api/new-network/suggest?type=isolated").json()
        body = {"name": "spare", **{k: suggested[k] for k in ("type", "bridge", "cidr", "gateway", "nameserver", "upstream",
                                                              "dhcp_start", "dhcp_end", "wan_ip")},
                "router_vm_id": suggested["router_vm_id"]}
        check = self.client.post("/api/new-network", json={**body, "dry_run": True}, headers=ORIGIN).json()
        self.assertTrue(check["valid"], check)
        self.assertFalse((self.repo / "networks" / "spare.yaml").exists())
        made = self.client.post("/api/new-network", json=body, headers=ORIGIN)
        self.assertEqual(made.status_code, 200, made.text)
        self.assertIn("name: router", (self.repo / "networks" / "spare.yaml").read_text())
        again = self.client.post("/api/new-network", json=body, headers=ORIGIN)
        self.assertEqual(again.status_code, 422)
        gone = self.client.post("/api/networks/spare/delete", json={"confirm": "spare", "code": self.code()}, headers=ORIGIN).json()
        self.assertEqual((gone["deleted"], gone["run"]), (True, None))
        self.assertFalse((self.repo / "networks" / "spare.yaml").exists())

    def test_delete_refusals(self):
        code = self.code()
        upstream = self.client.post("/api/networks/home/delete", json={"confirm": "home", "code": code}, headers=ORIGIN)
        self.assertEqual(upstream.status_code, 409)
        self.assertIn("lab uses home as upstream", upstream.json()["detail"])
        bad = self.client.post("/api/new-network", json={"name": "x2", "type": "isolated", "cidr": "nonsense"}, headers=ORIGIN)
        self.assertEqual(bad.status_code, 422)

    def test_bad_request(self):
        response = self.client.post("/api/runs", json={"action": "quick", "network": "nope"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 400)
        self.assertIn("no network", response.json()["detail"])

    def test_locks(self):
        data = self.client.get("/api/locks").json()
        self.assertEqual(data["networks"], {"home": None, "lab": None})
        self.assertIsNone(data["template"])

    def test_unknown_run(self):
        self.assertEqual(self.client.get("/api/runs/20260101-000000-x-abcdef").status_code, 404)
        self.assertEqual(self.client.get("/api/runs/20260101-000000-x-abcdef/stream").status_code, 404)
        self.assertEqual(self.client.post("/api/runs/20260101-000000-x-abcdef/cancel",
                                          headers=ORIGIN).status_code, 409)


if __name__ == "__main__":
    unittest.main()


class TestActions(unittest.TestCase):
    """The Tests tab's runs: scripts in the repository, needing nothing."""

    def test_they_exist_and_need_nothing(self):
        import os
        from ui.server.access import ADMIN_ACTIONS
        from ui.server.runs import ACTIONS as REAL
        root = pathlib.Path(__file__).resolve().parents[1]
        for action in ("test-unit", "test-flake", "test-eval"):
            script, needs, options, lock = REAL[action]
            self.assertTrue(script.endswith(".sh"), action)
            self.assertTrue(os.access(root / script, os.X_OK), f"{script} isn't executable")
            self.assertEqual((needs, options, lock), ((), {}, None), action)
            self.assertNotIn(action, ADMIN_ACTIONS)

