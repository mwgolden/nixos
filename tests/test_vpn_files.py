"""Tests for plugins/filter/vpn.py: which VPN key files a router's deploy
deletes (docs/plans/NETWORK-FEATURES-UI.md, decision 7).

    .venv/bin/python -m unittest discover -s tests -p test_vpn_files.py
"""

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("vpn", ROOT / "plugins" / "filter" / "vpn.py")
vpn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vpn)

KEY = "x" * 43 + "="
DIR = "/repo/secrets/lab/vpn"


def files(*names):
    return [f"{DIR}/{n}" for n in names]


class StaleFiles(unittest.TestCase):
    def test_listed_peers_keep_theirs(self):
        peers = [{"name": "laptop", "ip": "10.201.0.2"}, {"name": "phone", "ip": "10.201.0.3", "public_key": KEY}]
        paths = files("router.key", "router.pub", "laptop.key", "laptop.pub", "laptop.conf", "phone.conf")
        self.assertEqual(vpn.vpn_stale_files(paths, "router", peers), [])

    def test_a_removed_peer_loses_its_files(self):
        peers = [{"name": "laptop", "ip": "10.201.0.2"}]
        paths = files("router.key", "router.pub", "laptop.key", "laptop.pub", "laptop.conf",
                      "old-phone.key", "old-phone.pub", "old-phone.conf")
        self.assertEqual(vpn.vpn_stale_files(paths, "router", peers),
                         files("old-phone.conf", "old-phone.key", "old-phone.pub"))

    def test_a_peer_that_brings_its_own_key(self):
        # Its client file stays (it's rewritten with a placeholder); the key the deploy made goes.
        peers = [{"name": "laptop", "ip": "10.201.0.2", "public_key": KEY}]
        paths = files("router.key", "router.pub", "laptop.key", "laptop.pub", "laptop.conf")
        self.assertEqual(vpn.vpn_stale_files(paths, "router", peers), files("laptop.key", "laptop.pub"))

    def test_no_peers_keeps_the_routers_key(self):
        self.assertEqual(vpn.vpn_stale_files(files("router.key", "router.pub", "a.conf"), "router", []), files("a.conf"))
        self.assertEqual(vpn.vpn_stale_files(files("router.key", "router.pub"), "router", None), [])

    def test_other_files_are_left_alone(self):
        self.assertEqual(vpn.vpn_stale_files(files("README", "notes.txt", "x.key.bak"), "router", []), [])


if __name__ == "__main__":
    unittest.main()
