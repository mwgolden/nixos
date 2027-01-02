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

from ui.server.checks import Check, Store  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
