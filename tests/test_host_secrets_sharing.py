"""Secrets one host's deploy reads from another host on its network
(docs/plans/completed/HOST-SECRETS-SHARING.md, story 1): the host_secrets_readers
filter, and which secrets the roles read.

    .venv/bin/python -m unittest discover -s tests -p test_host_secrets_sharing.py
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_network_config import ROOT, load_networks, network_config as nc

DISK = {"size_gb": 40, "storage": "local-lvm"}

# Every host_secrets_name a role reads, and why it may. A role reads its
# own host's secrets, a second set of its own, or a host on its network
# that its network file names: never another network's, and never a host
# the file doesn't tie it to.
ALLOWED_NAMES = {
    "{{ vm.name }}": "its own",
    "{{ vm.name }}-users": "its own second set (postgres)",
    "{{ gitea_runner_gitea.name }}": "the gitea its settings.gitea names",
    "{{ k3s.first_name }}": "its cluster's first server (settings.cluster)",
    "{{ spark.first_name }}": "its Spark cluster's master (settings.cluster)",
    "{{ rabbitmq.first_name }}": "its RabbitMQ cluster's first node (settings.join)",
    "{{ kafka.first_name }}": "its Kafka cluster's first node (settings.join)",
    "{{ kafka.first_name }}-users": "its Kafka cluster's declared users, at the first node's second set",
    "{{ rabbitmq.first_name }}-users": "its RabbitMQ cluster's declared users, at the first node's second set",
    "{{ conn.login.path }}": "a login service_endpoint returned, for a connection on its network (jupyter)",
}


class Readers(unittest.TestCase):
    def setUp(self):
        self.configs = {f["file"]: f["config"] for f in load_networks()}
        home = self.configs["home"]["hosts"]
        home.append({"name": "runner", "type": "gitea_runner", "vm_id": 940, "ip": "192.168.1.40"})
        home += [{"name": "k3s-1", "type": "k3s_server", "vm_id": 941, "ip": "192.168.1.41", "data_disk": DISK},
                 {"name": "k3s-a1", "type": "k3s_agent", "vm_id": 942, "ip": "192.168.1.42", "data_disk": DISK,
                  "settings": {"cluster": "k3s-1"}},
                 {"name": "k3s-a2", "type": "k3s_agent", "vm_id": 943, "ip": "192.168.1.43", "data_disk": DISK,
                  "settings": {"cluster": "k3s-1"}}]

    def readers(self, hid):
        return nc.host_secrets_readers(nc.network_config_inventory(self.configs), hid)

    def test_a_gitea_is_read_by_its_runners(self):
        self.assertEqual(self.readers("home.gitea"), ["home.runner"])

    def test_a_first_server_is_read_by_its_cluster(self):
        self.assertEqual(self.readers("home.k3s-1"), ["home.k3s-a1", "home.k3s-a2"])

    def test_nothing_reads_the_others(self):
        self.assertEqual(self.readers("home.k3s-a1"), [])
        self.assertEqual(self.readers("home.webserver"), [])


class RolesRead(unittest.TestCase):
    def test_only_secrets_the_network_file_ties_them_to(self):
        found = {}
        for path in sorted((ROOT / "roles").glob("*/tasks/*.yml")):
            for name in re.findall(r"host_secrets_name:\s*\"([^\"]*)\"", path.read_text()):
                found.setdefault(name, []).append(str(path.relative_to(ROOT)))
        for name, where in found.items():
            with self.subTest(name=name):
                self.assertIn(name, ALLOWED_NAMES, f"{where} read {name!r}: add it to ALLOWED_NAMES with why, "
                                                   "or read it through a contract (NEW-ROLES-DEVELOPMENT.md, F8)")


sys.path.insert(0, str(pathlib.Path(ROOT) / "plugins" / "filter"))
import host_secrets as hs  # noqa: E402

ANSIBLE_PLAYBOOK = pathlib.Path(ROOT) / ".venv" / "bin" / "ansible-playbook"


class EntriesSpec(unittest.TestCase):
    """Story 2: one secret per declared entry, at <host>-users."""

    def test_keys(self):
        self.assertEqual(hs.host_secrets_key("JUPYTER_USER", "alice"), "JUPYTER_USER_ALICE_PASSWORD")
        self.assertEqual(hs.host_secrets_key("RABBITMQ_USER", "data-team.1"), "RABBITMQ_USER_DATA_TEAM_1_PASSWORD")

    def test_spec(self):
        self.assertEqual(hs.host_secrets_entries_spec(["alice", "bob"], "JUPYTER_USER", length=24),
                         {"JUPYTER_USER_ALICE_PASSWORD": {"generate": "password", "length": 24},
                          "JUPYTER_USER_BOB_PASSWORD": {"generate": "password", "length": 24}})

    def test_names_that_clash(self):
        with self.assertRaises(ValueError) as caught:
            hs.host_secrets_entries_spec(["data-team", "data_team"], "X")
        self.assertIn("data-team and data_team would share the secret X_DATA_TEAM_PASSWORD", str(caught.exception))

    @unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
    def test_host_secrets_makes_them(self):
        """roles/host_secrets, given the spec, makes <host>-users without OpenBao and keeps it after."""
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        users_file = tmp / "secrets" / "hstest" / "hub-users.env"

        def run(names):
            play = tmp / "play.yaml"
            play.write_text(yaml.safe_dump([{
                "hosts": "localhost", "gather_facts": False,
                "vars": {"vm": {"name": "hub", "type": "jupyter", "network": {"name": "hstest"}},
                         "host_secrets_store": {}, "host_secrets_file": str(users_file),
                         "host_secrets_init_file": str(tmp / "init.json"),
                         "host_secrets_deploy_token_file": str(tmp / "none")},
                "tasks": [{"ansible.builtin.include_role": {"name": "host_secrets"},
                           "vars": {"host_secrets_name": "hub-users",
                                    "host_secrets_spec": "{{ " + json.dumps(names) + " | host_secrets_entries_spec('JUPYTER_USER') }}"}},
                          {"ansible.builtin.copy": {"content": "{{ dotenv_values | to_json }}", "dest": str(tmp / "values.json")}}],
            }]))
            env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
            env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(pathlib.Path(ROOT) / "ansible.cfg"))
            result = subprocess.run([str(ANSIBLE_PLAYBOOK), str(play)], cwd=ROOT, env=env, capture_output=True,
                                    text=True, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout[-3000:])
            return json.loads((tmp / "values.json").read_text())

        first = run(["alice", "bob"])
        self.assertEqual(sorted(first), ["JUPYTER_USER_ALICE_PASSWORD", "JUPYTER_USER_BOB_PASSWORD"])
        self.assertEqual(users_file.stat().st_mode & 0o777, 0o600)
        # A new entry gets its own; the others are kept, as is a removed one's.
        second = run(["alice", "carol"])
        self.assertEqual(second["JUPYTER_USER_ALICE_PASSWORD"], first["JUPYTER_USER_ALICE_PASSWORD"])
        self.assertIn("JUPYTER_USER_CAROL_PASSWORD", second)
        self.assertEqual(second["JUPYTER_USER_BOB_PASSWORD"], first["JUPYTER_USER_BOB_PASSWORD"])


class Hand(unittest.TestCase):
    """Story 3: keys put in by hand, for a credential from another network."""

    def test_never_made(self):
        spec = {"OWN_PASSWORD": {"generate": "password", "length": 8},
                "CONN_SHARED_KAFKA_PASSWORD": {"hand": "bao kv get shared/kafka on shared.openbao"}}
        made = hs.host_secrets_generate(spec, {})
        self.assertEqual(sorted(made["values"]), ["OWN_PASSWORD"])
        self.assertEqual(hs.host_secrets_hand_missing(spec, made["values"]),
                         [{"key": "CONN_SHARED_KAFKA_PASSWORD", "hint": "bao kv get shared/kafka on shared.openbao"}])
        self.assertEqual(hs.host_secrets_hand_missing(spec, {"CONN_SHARED_KAFKA_PASSWORD": "x"}), [])

    @unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
    def test_the_deploy_stops_until_it_is_there(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        own = tmp / "secrets" / "hstest" / "hub.env"
        spec = {"JUPYTER_USER": {"default": "hubadmin"},
                "CONN_SHARED_KAFKA_PASSWORD": {"hand": "the app login in shared/kafka (bao kv get shared/kafka)"}}

        def run():
            play = tmp / "play.yaml"
            play.write_text(yaml.safe_dump([{
                "hosts": "localhost", "gather_facts": False,
                "vars": {"vm": {"name": "hub", "type": "jupyter", "network": {"name": "hstest"}},
                         "host_secrets_store": {}, "host_secrets_file": str(own),
                         "host_secrets_init_file": str(tmp / "init.json"),
                         "host_secrets_deploy_token_file": str(tmp / "none")},
                "tasks": [{"ansible.builtin.include_role": {"name": "host_secrets"},
                           "vars": {"host_secrets_name": "hub", "host_secrets_spec": spec}}],
            }]))
            env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
            env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(pathlib.Path(ROOT) / "ansible.cfg"))
            return subprocess.run([str(ANSIBLE_PLAYBOOK), str(play)], cwd=ROOT, env=env, capture_output=True,
                                  text=True, timeout=300)

        result = run()
        self.assertNotEqual(result.returncode, 0)
        out = " ".join(result.stdout.split())
        self.assertIn("hub needs these put in by hand at secrets/hstest/hub.env", out)
        self.assertIn("CONN_SHARED_KAFKA_PASSWORD (the app login in shared/kafka (bao kv get shared/kafka))", out)
        # What could be made was made; the hand key wasn't.
        self.assertIn("JUPYTER_USER=hubadmin", own.read_text())
        self.assertNotIn("CONN_SHARED_KAFKA_PASSWORD", own.read_text())
        with own.open("a") as f:
            f.write("CONN_SHARED_KAFKA_PASSWORD=copied\n")
        self.assertEqual(run().returncode, 0)


if __name__ == "__main__":
    unittest.main()
