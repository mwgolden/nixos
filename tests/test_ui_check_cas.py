"""Tests for the CA lifetimes check (ui/server/check_cas.py;
docs/plans/SCHEDULED-CHECKS.md, E7).

    .venv/bin/python -m unittest tests.test_ui_check_cas
"""

import datetime
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from tls_fixtures import NOW, make_ca, make_leaf, pem  # noqa: E402
from ui.server import check_cas  # noqa: E402

INVENTORY = {"hosts": {
    "home.openbao": {"id": "home.openbao", "name": "openbao", "type": "openbao", "network": {"name": "home"}},
    "home.gitea": {"id": "home.gitea", "name": "gitea", "type": "gitea", "network": {"name": "home"}},
    "lab.openbao": {"id": "lab.openbao", "name": "openbao", "type": "openbao", "network": {"name": "lab"}},
}}


class Cas(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "secrets" / "home").mkdir(parents=True)
        self.ca, self.ca_key = make_ca("nixlab root", days=3650)
        self.write("home/openbao-pki-root.crt", self.ca)
        self.write("home/openbao-pki-lab.crt", make_ca("lab", self.ca, self.ca_key, days=100)[0])
        self.write("home/openbao-pki-home.crt", make_ca("home", self.ca, self.ca_key, days=1500)[0])
        self.write("home/gitea-pki-root.crt", self.ca)  # not an openbao host's: not looked at

    def write(self, rel, cert):
        (self.root / "secrets" / rel).write_text(pem(cert))

    def test_files(self):
        files = check_cas.ca_files(self.root, INVENTORY)
        self.assertEqual([(f["path"], f["kind"], f["network"]) for f in files], [
            ("secrets/home/openbao-pki-home.crt", "intermediate", "home"),
            ("secrets/home/openbao-pki-lab.crt", "intermediate", "lab"),
            ("secrets/home/openbao-pki-root.crt", "root", None)])
        self.assertEqual({f["host"] for f in files}, {"home.openbao"})

    def test_findings(self):
        files = check_cas.ca_files(self.root, INVENTORY)
        items = check_cas.ca_findings(self.root, files, NOW)
        self.assertEqual([(i["id"], i["severity"]) for i in items], [("ca:secrets/home/openbao-pki-lab.crt", "warn")])
        self.assertIn("lab's TLS intermediate from home.openbao", items[0]["text"])
        self.assertIn("ends in 99 days", items[0]["text"])
        self.assertEqual((items[0]["subject"], items[0]["link"]), ("openbao:home.openbao", "#/networks/home/host/openbao"))
        later = check_cas.ca_findings(self.root, files, NOW + datetime.timedelta(days=3640))
        by_id = {i["id"]: i for i in later}
        self.assertEqual(by_id["ca:secrets/home/openbao-pki-root.crt"]["severity"], "bad")
        self.assertIn("A new root has to be trusted again", by_id["ca:secrets/home/openbao-pki-root.crt"]["text"])
        self.assertIn("ended", by_id["ca:secrets/home/openbao-pki-lab.crt"]["text"])

    def test_unreadable(self):
        (self.root / "secrets" / "home" / "openbao-pki-lab.crt").write_text("garbage")
        items = check_cas.ca_findings(self.root, check_cas.ca_files(self.root, INVENTORY), NOW)
        self.assertEqual([i["id"] for i in items], ["ca-read:secrets/home/openbao-pki-lab.crt"])


if __name__ == "__main__":
    unittest.main()
