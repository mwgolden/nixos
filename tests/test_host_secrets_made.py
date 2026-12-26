"""Secrets a deploy makes when a host has none (roadmap S12.3):
roles/<type>/secrets.yaml, the host_secrets_generate filter, and
roles/host_secrets making what's missing.

    .venv/bin/python -m unittest tests.test_host_secrets_made

The role runs against a temporary .env file, and, with OpenBao, against a
dev server (bao server -dev, in memory, removed afterwards), so neither
the real secrets/ nor a real OpenBao is touched.
"""

import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"
sys.path.insert(0, str(ROOT / "plugins" / "filter"))

import host_secrets  # noqa: E402

SPEC_TYPES = ["garage", "gitea", "jupyter", "k3s_server", "kafka", "ldap", "monitoring", "nats", "postgres", "rabbitmq", "spark_driver", "spark_master"]


def spec(kind):
    return yaml.safe_load((ROOT / "roles" / kind / "secrets.yaml").read_text())


def env_keys(kind):
    text = (ROOT / "roles" / kind / "env.example").read_text()
    return re.findall(r"(?m)^\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)=", text)


class TestGenerate(unittest.TestCase):
    def test_defaults_and_random(self):
        out = host_secrets.host_secrets_generate(spec("gitea"), {}, "gitea", "home")
        values = out["values"]
        self.assertEqual(values["GITEA_ADMIN_USER"], "gitadmin")
        self.assertEqual(values["GITEA_ADMIN_EMAIL"], "gitadmin@gitea.home.home.arpa")
        self.assertRegex(values["GITEA_ADMIN_PASSWORD"], r"^[A-Za-z0-9]{32}$")
        self.assertEqual(out["made"], [{"key": "GITEA_ADMIN_USER", "how": "default"},
                                       {"key": "GITEA_ADMIN_PASSWORD", "how": "generated"},
                                       {"key": "GITEA_ADMIN_EMAIL", "how": "default"}])
        again = host_secrets.host_secrets_generate(spec("gitea"), {}, "gitea", "home")["values"]
        self.assertNotEqual(again["GITEA_ADMIN_PASSWORD"], values["GITEA_ADMIN_PASSWORD"])

    def test_only_whats_missing(self):
        out = host_secrets.host_secrets_generate(spec("gitea"), {"GITEA_ADMIN_USER": "me", "GITEA_ADMIN_PASSWORD": "x"})
        self.assertEqual(list(out["values"]), ["GITEA_ADMIN_EMAIL"])
        full = {k: "x" for k in spec("gitea")}
        self.assertEqual(host_secrets.host_secrets_generate(spec("gitea"), full), {"values": {}, "made": []})
        self.assertEqual(host_secrets.host_secrets_generate({}, {}), {"values": {}, "made": []})

    def test_made_holds_no_values(self):
        out = host_secrets.host_secrets_generate(spec("ldap"), {})
        for value in out["values"].values():
            self.assertNotIn(value, json.dumps(out["made"]))

    def test_a_bad_rule(self):
        with self.assertRaises(ValueError):
            host_secrets.host_secrets_generate({"X": {"generate": "words"}}, {})

    def test_appended(self):
        self.assertEqual(host_secrets.host_secrets_appended("# c\nA=1", {"B": "2"}), "# c\nA=1\nB=2\n")
        self.assertEqual(host_secrets.host_secrets_appended("A=1\n", {"B": "2"}), "A=1\nB=2\n")
        self.assertEqual(host_secrets.host_secrets_appended("", {"B": "2"}, "nats"),
                         "# Made by a deploy (roles/host_secrets); see roles/nats/secrets.yaml.\nB=2\n")

    def test_lines(self):
        self.assertEqual(host_secrets.host_secrets_lines({"A": "1", "B": "x@y"}), "A=1\nB=x@y\n")


class TestSpecs(unittest.TestCase):
    def test_every_type_with_secrets_has_a_spec(self):
        with_example = sorted(p.parent.name for p in (ROOT / "roles").glob("*/env.example"))
        # The workstation's is the hash of your own login password, which
        # can't be made for you; its deploy goes on without it.
        self.assertEqual([k for k in with_example if k != "workstation"], SPEC_TYPES)
        self.assertFalse((ROOT / "roles" / "workstation" / "secrets.yaml").exists())

    def test_same_keys_as_env_example(self):
        for kind in SPEC_TYPES:
            self.assertEqual(sorted(spec(kind)), sorted(env_keys(kind)), kind)

    def test_made_values_pass_each_types_checks(self):
        # The checks in roles/<type>/tasks/prepare.yml.
        checks = {
            "GITEA_ADMIN_USER": r"^[A-Za-z0-9][A-Za-z0-9._-]*$", "GITEA_ADMIN_PASSWORD": r"^.{8,}$",
            "GITEA_ADMIN_EMAIL": r"^[^@\s]+@[^@\s]+$",
            "GARAGE_ACCESS_KEY_ID": r"^GK[0-9a-f]{24}$", "GARAGE_SECRET_ACCESS_KEY": r"^[0-9a-f]{64}$",
            "LLDAP_ADMIN_PASSWORD": r"^.{8,}$", "LLDAP_JWT_SECRET": r"^.{32,}$",
            "GRAFANA_ADMIN_PASSWORD": r"^\S{12,}$", "GRAFANA_SECRET_KEY": r"^[A-Za-z0-9+/=_-]{32,}$",
            "NATS_USER": r"^[A-Za-z0-9_-]+$", "NATS_PASSWORD": r"^[A-Za-z0-9._~+/=-]{16,}$",
            "POSTGRES_ADMIN_USER": r"^[a-z_][a-z0-9_]*$", "POSTGRES_ADMIN_PASSWORD": r"^.+$",
            "K3S_TOKEN": r"^[A-Za-z0-9]{32,}$", "K3S_AGENT_TOKEN": r"^[A-Za-z0-9]{32,}$",
            "JUPYTER_USER": r"^[a-z_][a-z0-9_-]{0,31}$", "JUPYTER_PASSWORD": r"^.{12,}$",
            "SPARK_AUTH_SECRET": r"^[A-Za-z0-9]{32,}$", "SPARK_CONNECT_TOKEN": r"^[A-Za-z0-9]{32,}$",
            "RABBITMQ_ERLANG_COOKIE": r"^[A-Za-z0-9]{32,255}$", "RABBITMQ_ADMIN_USER": r"^[A-Za-z0-9_-]+$",
            "KAFKA_ADMIN_PASSWORD": r"^.{12,}$", "KAFKA_USER": r"^[A-Za-z0-9_-]+$", "KAFKA_PASSWORD": r"^.{12,}$",
            "RABBITMQ_ADMIN_PASSWORD": r"^.{12,}$", "RABBITMQ_USER": r"^[A-Za-z0-9_-]+$", "RABBITMQ_PASSWORD": r"^.{12,}$",
        }
        for kind in SPEC_TYPES:
            for key, value in host_secrets.host_secrets_generate(spec(kind), {}, "h", "n")["values"].items():
                self.assertRegex(value, checks[key], f"{kind} {key}")
        self.assertNotEqual(host_secrets.host_secrets_generate(spec("gitea"), {})["values"]["GITEA_ADMIN_USER"],
                            "admin")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class TestRole(unittest.TestCase):
    """roles/host_secrets for a gitea host, without OpenBao and with it."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.file = self.dir / "secrets" / "hstest" / "gitea.env"
        self.store = {}

    def run_role(self, kind="gitea", required=True):
        play = self.dir / "play.yaml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "vars": {"vm": {"name": "gitea", "type": kind, "network": {"name": "hstest"}},
                     "host_secrets_store": self.store, "host_secrets_file": str(self.file),
                     "host_secrets_required": required,
                     "host_secrets_init_file": str(self.dir / "init.json"),
                     "host_secrets_deploy_token_file": str(self.dir / "none")},
            "tasks": [{"ansible.builtin.include_role": {"name": "host_secrets"}},
                      {"ansible.builtin.copy": {"content": "{{ dotenv_values | to_json }}",
                                                "dest": str(self.dir / "values.json")}}],
        }]))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))
        result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(play)], cwd=ROOT, env=env, capture_output=True,
                                text=True, timeout=300)
        values = json.loads((self.dir / "values.json").read_text()) if result.returncode == 0 else None
        return result, values

    def file_values(self):
        return dict(re.findall(r"(?m)^([A-Z_]+)=(.*)$", self.file.read_text()))

    def test_file_made(self):
        result, values = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("Made gitea's GITEA_ADMIN_USER, GITEA_ADMIN_PASSWORD, GITEA_ADMIN_EMAIL (1 of them random)",
                      " ".join(result.stdout.split()))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file_values(), values)
        self.assertEqual(values["GITEA_ADMIN_USER"], "gitadmin")
        self.assertNotIn(values["GITEA_ADMIN_PASSWORD"], result.stdout)
        # Kept as it is next time.
        before = self.file.read_text()
        result, again = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual((self.file.read_text(), again), (before, values))
        self.assertNotIn("Made gitea's", result.stdout)

    def test_file_completed(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("# my own\nGITEA_ADMIN_USER=me\nGITEA_ADMIN_PASSWORD='quoted pw'")
        result, values = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        text = self.file.read_text()
        self.assertTrue(text.startswith("# my own\nGITEA_ADMIN_USER=me\nGITEA_ADMIN_PASSWORD='quoted pw'\n"), text)
        self.assertEqual(values, {"GITEA_ADMIN_USER": "me", "GITEA_ADMIN_PASSWORD": "quoted pw",
                                  "GITEA_ADMIN_EMAIL": "gitadmin@gitea.hstest.home.arpa"})

    def test_a_type_without_a_spec_still_needs_its_file(self):
        result, _ = self.run_role(kind="webserver")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gitea.env is missing", result.stdout)
        self.assertFalse(self.file.exists())


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists() and shutil.which("bao"), "needs .venv with Ansible and bao")
class TestRoleWithOpenBao(TestRole):
    """The same, with the network's secrets in OpenBao."""

    def setUp(self):
        super().setUp()
        import requests
        self.requests = requests
        self.url = f"http://127.0.0.1:{free_port()}"
        log = open(self.dir / "log", "w")
        self.addCleanup(log.close)
        server = subprocess.Popen(["bao", "server", "-dev", "-dev-root-token-id=root",
                                   f"-dev-listen-address={self.url[7:]}"], stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(server.wait, 10)
        self.addCleanup(server.terminate)
        for _ in range(100):
            try:
                if requests.get(f"{self.url}/v1/sys/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                pass
            time.sleep(0.1)
        self.bao("POST", "sys/mounts/hstest", {"type": "kv", "options": {"version": "2"}})
        (self.dir / "init.json").write_text('{"root_token": "root"}')
        self.store = {"host_id": "hstest.openbao", "name": "openbao", "mount": "hstest", "url": self.url,
                      "via_router": "", "init_file": "x", "deploy_token_file": "x", "ca_file": ""}

    def bao(self, method, path, body=None):
        response = self.requests.request(method, f"{self.url}/v1/{path}", json=body, timeout=10,
                                         headers={"X-Vault-Token": "root"})
        return response.json() if response.text else {}

    def stored(self):
        return (self.bao("GET", "hstest/data/gitea").get("data") or {}).get("data")

    def test_file_made(self):
        # In OpenBao alone: no file.
        result, values = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("in hstest/gitea in OpenBao", " ".join(result.stdout.split()))
        self.assertFalse(self.file.exists())
        self.assertEqual(self.stored(), values)
        self.assertRegex(values["GITEA_ADMIN_PASSWORD"], r"^[A-Za-z0-9]{32}$")
        result, again = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(again, values)
        self.assertEqual(self.bao("GET", "hstest/metadata/gitea")["data"]["current_version"], 1)

    def test_a_type_without_a_spec_still_needs_its_file(self):
        result, _ = self.run_role(kind="webserver")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gitea's secrets are neither in secrets/hstest/gitea.env nor at hstest/gitea", result.stdout)
        self.assertIsNone(self.stored())

    def test_store_completed(self):
        self.bao("POST", "hstest/data/gitea", {"data": {"GITEA_ADMIN_USER": "me", "GITEA_ADMIN_PASSWORD": "pw123456"}})
        result, values = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(values, {"GITEA_ADMIN_USER": "me", "GITEA_ADMIN_PASSWORD": "pw123456",
                                  "GITEA_ADMIN_EMAIL": "gitadmin@gitea.hstest.home.arpa"})
        self.assertEqual(self.stored(), values)
        self.assertFalse(self.file.exists())

    def test_file_completed(self):
        # A file and nothing in OpenBao: the file is completed, then imported.
        super().test_file_completed()
        self.assertEqual(self.stored(), self.file_values() | {"GITEA_ADMIN_PASSWORD": "quoted pw"})


if __name__ == "__main__":
    unittest.main()
