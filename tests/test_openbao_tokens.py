"""The tokens' renewal: renewing the deploy token on use (roles/host_secrets),
the daily renewal (playbooks/openbao-renew-tokens.yaml, its record in
plugins/filter/openbao_tokens.py) and the UI's warnings from that record
(ui/server/openbao.py, token_warnings)."""

import datetime
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "filter"))
sys.path.insert(0, str(ROOT))

import openbao_tokens  # noqa: E402
from ui.server.openbao import token_warnings  # noqa: E402

NOW = "2026-12-29T03:00:00Z"
TOKEN = {"openbao": "lab.openbao", "network": "lab", "name": "deploy-lab", "file": "secrets/lab/openbao-deploy-token"}


def at(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def tasks(path):
    """Every task in a task file or playbook, blocks opened."""
    out = []

    def walk(items):
        for task in items or []:
            out.append(task)
            for key in ("block", "rescue", "always", "tasks"):
                walk(task.get(key))
    walk(yaml.safe_load((ROOT / path).read_text()))
    return out


class TestAnswers(unittest.TestCase):
    def test_keeps_only_the_status_and_ttl(self):
        answers = {"results": [{"item": {"name": "deploy-lab", "file": "f", "policy": "p"}, "status": 200,
                                "json": {"auth": {"client_token": "s.SECRET", "lease_duration": 2764800}}}]}
        got = openbao_tokens.openbao_token_answers(answers, "lab.openbao", "lab")
        self.assertEqual(got, [{"openbao": "lab.openbao", "network": "lab", "name": "deploy-lab", "file": "f",
                                "status": 200, "ttl": 2764800, "unreachable": False}])
        self.assertNotIn("SECRET", repr(got))

    def test_an_unreachable_router_counts_every_token(self):
        items = [{"name": "a", "file": "fa"}, {"name": "b", "file": "fb"}]
        got = openbao_tokens.openbao_token_answers({"unreachable": True, "msg": "x"}, "lab.openbao", "lab", items)
        self.assertEqual([(t["name"], t["unreachable"]) for t in got], [("a", True), ("b", True)])

    def test_per_item_unreachable_and_no_json(self):
        got = openbao_tokens.openbao_token_answers(
            {"results": [{"item": {"name": "a", "file": "fa"}, "unreachable": True}]}, "x", "y")
        self.assertTrue(got[0]["unreachable"])
        self.assertEqual(got[0]["ttl"], 0)


class TestStatus(unittest.TestCase):
    def status(self, result, previous=None):
        return openbao_tokens.openbao_token_status([{**TOKEN, **result}], previous, NOW)

    def test_renewed(self):
        got = self.status({"status": 200, "ttl": 768 * 3600})
        self.assertEqual(got["checked"], NOW)
        token = got["tokens"][0]
        self.assertEqual((token["state"], token["renewed"], token["expires"]), ("renewed", NOW, "2027-01-30T03:00:00Z"))
        self.assertEqual(openbao_tokens.openbao_token_failures(got), [])

    def test_refused(self):
        for status in (400, 403):
            token = self.status({"status": status})["tokens"][0]
            self.assertEqual((token["state"], token["expires"]), ("refused", None))

    def test_not_reached_keeps_the_last_expiry(self):
        before = self.status({"status": 200, "ttl": 3600 * 24})
        for result, state in (({"status": -1}, "unreachable"), ({"unreachable": True, "status": -1}, "unreachable"),
                              ({"status": 503}, "sealed"), ({"status": 500}, "error")):
            token = openbao_tokens.openbao_token_status([{**TOKEN, **result}], before, "2026-12-29T10:00:00Z")["tokens"][0]
            self.assertEqual(token["state"], state)
            self.assertEqual((token["renewed"], token["expires"]), (NOW, "2026-12-30T03:00:00Z"))

    def test_first_record_not_reached(self):
        token = self.status({"status": -1})["tokens"][0]
        self.assertEqual((token["renewed"], token["expires"]), (None, None))

    def test_lines(self):
        record = openbao_tokens.openbao_token_status(
            [{**TOKEN, "status": 200, "ttl": 60}, {**TOKEN, "name": "x", "file": "fx", "status": 403}], None, NOW)
        lines = openbao_tokens.openbao_token_lines(record)
        self.assertIn("renewed", lines[0])
        self.assertIn("NOT RENEWED, refused", lines[1])
        self.assertEqual(len(openbao_tokens.openbao_token_failures(record)), 1)
        self.assertIn("No tokens", openbao_tokens.openbao_token_lines({"tokens": []})[0])

    def test_registered(self):
        self.assertEqual(set(openbao_tokens.FilterModule().filters()),
                         {"openbao_token_answers", "openbao_token_status", "openbao_token_lines",
                          "openbao_token_failures"})


class TestWarnings(unittest.TestCase):
    def warn(self, token, checked=NOW, now="2026-12-29T12:00:00Z"):
        return token_warnings({"checked": checked, "tokens": [{**TOKEN, **token}]}, at(now))

    def test_none_without_a_record(self):
        self.assertEqual(token_warnings(None), [])
        self.assertEqual(token_warnings("nonsense"), [])

    def test_a_renewed_token_is_quiet(self):
        self.assertEqual(self.warn({"state": "renewed", "expires": "2027-01-30T03:00:00Z"}), [])

    def test_refused(self):
        got = self.warn({"state": "refused", "expires": None, "error": "refused: expired or revoked"})
        self.assertEqual(len(got), 1)
        self.assertIn("Deploy lab.openbao", got[0]["message"])
        self.assertEqual(got[0]["file"], TOKEN["file"])

    def test_not_renewed_quiet_until_a_week_is_left(self):
        far = {"state": "unreachable", "expires": "2027-01-20T03:00:00Z", "error": "no answer from OpenBao"}
        self.assertEqual(self.warn(far), [])
        near = {**far, "expires": "2027-01-04T03:00:00Z"}
        got = self.warn(near)
        self.assertIn("expires 2027-01-04", got[0]["message"])
        self.assertIn("no answer from OpenBao", got[0]["message"])

    def test_expired(self):
        got = self.warn({"state": "unreachable", "expires": "2026-12-28T03:00:00Z", "error": "x"})
        self.assertIn("expired 2026-12-28", got[0]["message"])

    def test_unknown_expiry(self):
        got = self.warn({"state": "sealed", "expires": None, "error": "OpenBao is sealed"})
        self.assertIn("isn't known", got[0]["message"])

    def test_a_stale_record(self):
        got = self.warn({"state": "renewed", "expires": "2027-01-30T03:00:00Z"}, checked="2026-12-25T03:00:00Z")
        self.assertEqual(len(got), 1)
        self.assertIn("nixlab-openbao-tokens", got[0]["message"])


class TestTasks(unittest.TestCase):
    """What the YAML must keep: the tokens out of the log, and a renewal
    that never stops a deploy."""

    def test_host_secrets_renews_the_deploy_token_only(self):
        renew = next(t for t in tasks("roles/host_secrets/tasks/main.yml") if t.get("name") == "Renew the deploy token")
        uri = renew["ansible.builtin.uri"]
        self.assertTrue(uri["url"].endswith("/v1/auth/token/renew-self }}") or "renew-self" in uri["url"])
        self.assertEqual(uri["headers"]["X-Vault-Token"], "{{ host_secrets_deploy_token }}")
        self.assertIn("host_secrets_deploy_token | length > 0", renew["when"])
        self.assertTrue(renew["no_log"])
        self.assertFalse(renew["failed_when"])

    def test_the_playbook_logs_no_token(self):
        found = tasks("playbooks/tasks/openbao-renew-host.yml")
        renew = [t for t in found if "renew-self" in str(t.get("ansible.builtin.uri", {}).get("url", ""))]
        self.assertEqual(len(renew), 1)
        self.assertTrue(renew[0]["no_log"])
        self.assertTrue(renew[0]["ignore_unreachable"])
        noted = next(t for t in found if "renew_results" in (t.get("ansible.builtin.set_fact") or {}))
        self.assertTrue(noted["no_log"])
        self.assertIn("openbao_token_answers", noted["ansible.builtin.set_fact"]["renew_results"])

    def test_the_playbook_takes_no_lock(self):
        # It changes nothing a deploy alongside it would mind.
        play = yaml.safe_load((ROOT / "playbooks" / "openbao-renew-tokens.yaml").read_text())[0]
        self.assertNotIn("nixlab_lock", play.get("vars") or {})
        self.assertEqual(play["vars"]["renew_record_file"], "{{ renew_root }}/ui-state/openbao-tokens.json")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(shutil.which("bao"), "bao isn't installed")
class TestAgainstOpenBao(unittest.TestCase):
    """renew-self with tokens made as tokens.yml makes them: orphan,
    periodic, with only their own policy named (the default policy comes
    with it, and allows renew-self)."""

    @classmethod
    def setUpClass(cls):
        import requests
        cls.requests = requests
        cls.dir = pathlib.Path(tempfile.mkdtemp())
        cls.url = f"http://127.0.0.1:{free_port()}"
        cls.log = open(cls.dir / "log", "w")
        cls.server = subprocess.Popen(
            ["bao", "server", "-dev", "-dev-root-token-id=root", f"-dev-listen-address={cls.url[7:]}"],
            stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                if requests.get(f"{cls.url}/v1/sys/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                pass
            time.sleep(0.1)
        else:
            cls.tearDownClass()
            raise RuntimeError("the OpenBao dev server didn't start")
        cls.call("PUT", "sys/policies/acl/deploy-lab", body={"policy": 'path "lab/data/*" { capabilities = ["read"] }'})

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(10)
        cls.log.close()
        shutil.rmtree(cls.dir)

    @classmethod
    def call(cls, method, path, token="root", body=None):
        return cls.requests.request(method, f"{cls.url}/v1/{path}", json=body, timeout=10,
                                    headers={"X-Vault-Token": token})

    def make(self):
        response = self.call("POST", "auth/token/create-orphan",
                             body={"policies": ["deploy-lab"], "period": "768h", "display_name": "deploy-lab"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["auth"]["client_token"]

    def test_a_token_renews_itself(self):
        token = self.make()
        response = self.call("POST", "auth/token/renew-self", token, {})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["auth"]["lease_duration"], 768 * 3600)

    def test_a_revoked_token_is_refused(self):
        token = self.make()
        self.assertEqual(self.call("POST", "auth/token/revoke-self", token, {}).status_code, 204)
        self.assertEqual(self.call("POST", "auth/token/renew-self", token, {}).status_code, 403)

    def test_a_made_up_token_is_refused(self):
        self.assertIn(self.call("POST", "auth/token/renew-self", "s.nonsense", {}).status_code, (400, 403))


if __name__ == "__main__":
    unittest.main()
