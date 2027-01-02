"""Tests for the Proxmox state check's comparison (ui/server/check_proxmox.py;
docs/plans/SCHEDULED-CHECKS.md, C1.1).

    .venv/bin/python -m unittest tests.test_ui_check_proxmox
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server.check_proxmox import findings  # noqa: E402


def host(network, name, vm_id, template=None):
    return {"id": f"{network}.{name}", "name": name, "vm_id": vm_id, "network": {"name": network},
            **({"template": template} if template else {})}


INVENTORY = {"hosts": {h["id"]: h for h in (host("lab", "router", 113), host("lab", "db", 112),
                                             host("lab", "web", 111, template="nixos-2611"), host("home", "gitea", 130))}}


def vm(vmid, name, status="running", tags="nixlab;net-lab;tpl-nixos-2605", template=False):
    return {"vmid": vmid, "name": name, "status": status, "tags": tags, "template": template}


def ids(items):
    return [i["id"] for i in items]


class FindingsTest(unittest.TestCase):
    def test_all_well(self):
        vms = [vm(113, "router"), vm(112, "db"), vm(111, "web", tags="nixlab;net-lab;tpl-nixos-2611"),
               vm(130, "gitea", tags="nixlab;net-home")]
        items, state = findings(INVENTORY, vms, default_template="nixos-2605")
        self.assertEqual(items, [])
        self.assertEqual(state, {"seen": ["home.gitea", "lab.db", "lab.router", "lab.web"]})

    def test_stopped(self):
        items, _ = findings(INVENTORY, [vm(112, "db", status="stopped")], default_template="nixos-2605")
        self.assertEqual(ids(items), ["stopped:lab.db"])
        self.assertEqual((items[0]["severity"], items[0]["subject"], items[0]["link"]),
                         ("warn", "lab.db", "#/networks/lab/host/db"))
        self.assertIn("stopped", items[0]["text"])

    def test_gone_only_when_seen_before(self):
        # Never deployed: not a finding.
        items, state = findings(INVENTORY, [], default_template="nixos-2605")
        self.assertEqual(items, [])
        # Seen, then gone: reported, and again on the next run.
        items, state = findings(INVENTORY, [], previous={"seen": ["lab.db"]})
        self.assertEqual(ids(items), ["gone:lab.db"])
        self.assertEqual(items[0]["severity"], "bad")
        items, state = findings(INVENTORY, [], previous=state)
        self.assertEqual(ids(items), ["gone:lab.db"])
        # Deployed again: gone from the list.
        items, state = findings(INVENTORY, [vm(112, "db")], previous=state, default_template="nixos-2605")
        self.assertEqual(items, [])
        # Its entry taken out: forgotten.
        fewer = {"hosts": {k: v for k, v in INVENTORY["hosts"].items() if k != "lab.db"}}
        _, state = findings(fewer, [], previous={"seen": ["lab.db"]})
        self.assertEqual(state, {"seen": []})

    def test_a_vm_with_another_name_is_not_the_host(self):
        items, _ = findings(INVENTORY, [vm(112, "something-else")], previous={"seen": ["lab.db"]})
        self.assertEqual(ids(items), ["gone:lab.db", "unnamed:112"])

    def test_unnamed_vms(self):
        vms = [vm(150, "left-over"), vm(101, "nixlab", tags="nixlab"), vm(9001, "nixos-2611", template=True),
               vm(160, "by-hand", tags="")]
        items, _ = findings(INVENTORY, vms, ui_vm_id=101)
        self.assertEqual(ids(items), ["unnamed:150"])
        self.assertEqual((items[0]["subject"], items[0]["link"]), ("proxmox", "#/networks/lab"))
        self.assertIn("for lab", items[0]["text"])

    def test_moves_pending(self):
        vms = [vm(112, "db", tags="nixlab;net-shared;tpl-nixos-2605"), vm(111, "web", tags="nixlab;net-lab;tpl-nixos-2605")]
        items, _ = findings(INVENTORY, vms, default_template="nixos-2605")
        self.assertEqual(ids(items), ["move:lab.db", "template:lab.web"])
        self.assertIn("network shared", items[0]["text"])
        self.assertIn("runs nixos-2605, and its file asks for nixos-2611", items[1]["text"])
        # Not adopted (no tpl- tag): nothing to say about its template.
        items, _ = findings(INVENTORY, [vm(111, "web", tags="nixlab;net-lab")], default_template="nixos-2605")
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
