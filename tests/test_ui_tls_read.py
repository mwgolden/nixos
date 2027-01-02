"""Tests for reading TLS certificates (ui/server/tls.py;
docs/plans/SCHEDULED-CHECKS.md, C0.6).

    .venv/bin/python -m unittest tests.test_ui_tls_read
"""

import datetime
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from tls_fixtures import NOW, make_ca, make_leaf, pem  # noqa: E402
from ui.server import tls  # noqa: E402


class ReadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root, cls.root_key = make_ca("nixlab root")
        cls.inter, cls.inter_key = make_ca("nixlab lab", issuer=cls.root, issuer_key=cls.root_key)
        cls.leaf, _ = make_leaf(cls.inter, cls.inter_key, ["git.lab.home.arpa", "*.apps.lab.home.arpa"], ["10.1.0.3"],
                                days=20)

    def test_names_and_covers(self):
        self.assertEqual(tls.names(self.leaf), {"git.lab.home.arpa", "*.apps.lab.home.arpa", "10.1.0.3"})
        self.assertTrue(tls.covers(self.leaf, "git.lab.home.arpa"))
        self.assertTrue(tls.covers(self.leaf, "grafana.apps.lab.home.arpa"))
        self.assertFalse(tls.covers(self.leaf, "a.b.apps.lab.home.arpa"))
        self.assertFalse(tls.covers(self.leaf, "other.lab.home.arpa"))
        self.assertEqual(tls.names(self.root), set())

    def test_days_left(self):
        self.assertAlmostEqual(tls.days_left(self.leaf, NOW), 20, delta=0.01)
        self.assertLess(tls.days_left(self.leaf, NOW + datetime.timedelta(days=21)), 0)

    def test_chains_to(self):
        self.assertTrue(tls.chains_to([self.leaf, self.inter], self.root))
        self.assertFalse(tls.chains_to([self.leaf], self.root))  # the intermediate is missing
        other, _ = make_ca("someone else")
        self.assertFalse(tls.chains_to([self.leaf, self.inter], other))

    def test_load(self):
        text = pem(self.leaf) + pem(self.inter)
        self.assertEqual(tls.load_chain(text), [self.leaf, self.inter])
        self.assertEqual(tls.load_one(text.encode()), self.leaf)
        self.assertEqual(tls.subject(self.inter), "nixlab lab")
        with self.assertRaises(ValueError):
            tls.load_chain("not a certificate")


if __name__ == "__main__":
    unittest.main()
