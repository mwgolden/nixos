"""Secrets one host's deploy reads from another host on its network
(docs/plans/HOST-SECRETS-SHARING.md, story 1): the host_secrets_readers
filter, and which secrets the roles read.

    .venv/bin/python -m unittest discover -s tests -p test_host_secrets_sharing.py
"""

import pathlib
import re
import unittest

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


if __name__ == "__main__":
    unittest.main()
