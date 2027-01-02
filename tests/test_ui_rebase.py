"""Tests for replaying a draft on a file changed on disk (ui/server/rebase.py,
docs/plans/DRAFT-DIFF-AND-COMMANDS.md C4.1).

    .venv/bin/python -m unittest discover -s tests
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from ui.server import editor, rebase
    from test_ui_server import ORIGIN, UiTestCase
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

LAB = (ROOT / "tests" / "fixtures" / "networks" / "lab.yaml").read_text()
PG = ["hosts", {"name": "postgres"}]


def steps(*commands_lists, base=LAB):
    """Steps as the web UI keeps them: each its commands and the draft before it."""
    out, text = [], base
    for commands in commands_lists:
        out.append({"commands": commands, "before": {"text": text, "apps": {}}})
        for c in commands:
            if c["kind"] == "changes":
                text = editor.apply(text, c["changes"])
            elif c["kind"] == "text":
                text = c["to"]
    return out


def changes(*cs):
    return {"kind": "changes", "changes": list(cs)}


def theirs(*cs):
    return editor.apply(LAB, list(cs))


class Replay(unittest.TestCase):
    def test_no_overlap(self):
        # Mine changes postgres's port; theirs the DHCP range: both are kept.
        disk = theirs({"op": "set", "path": ["network", "dhcp", "end"], "value": "10.1.0.150"})
        mine = steps([changes({"op": "set", "path": PG + ["settings", "port"], "value": 5433})])
        result = rebase.rebase(disk, {}, LAB, {}, mine)
        data = editor.data(result["text"])
        self.assertEqual(data["network"]["dhcp"]["end"], "10.1.0.150")
        self.assertEqual(data["hosts"][1]["settings"]["port"], 5433)
        self.assertEqual((result["conflicts"], result["replayed"], result["steps"]), ([], 1, 1))
        self.assertEqual([e["label"] for e in result["theirs"]], ["network.dhcp.end 10.1.0.199 → 10.1.0.150"])
        # Only the edited lines differ from the file on disk.
        self.assertEqual([l for l in editor.diff(disk, result["text"], "x").splitlines()
                          if l[:1] in "+-" and not l.startswith(("+++", "---"))],
                         ["-      port: 5432", "+      port: 5433"])

    def test_a_conflict_on_one_key(self):
        disk = theirs({"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 6000})
        mine = steps([changes({"op": "set", "path": PG + ["settings", "port"], "value": 5433})],
                     [changes({"op": "set", "path": PG + ["vm_id"], "value": 119})])
        result = rebase.rebase(disk, {}, LAB, {}, mine)
        data = editor.data(result["text"])
        self.assertEqual(data["hosts"][1]["settings"]["port"], 6000)  # theirs stays
        self.assertEqual(data["hosts"][1]["vm_id"], 119)  # the other step is replayed
        [c] = result["conflicts"]
        self.assertEqual({k: c[k] for k in ("step", "kind", "reason", "mine", "theirs", "path")},
                         {"step": 0, "kind": "changes", "reason": "changed", "mine": 5433, "theirs": 6000,
                          "path": PG + ["settings", "port"]})
        self.assertEqual(c["change"], {"op": "set", "path": PG + ["settings", "port"], "value": 5433})
        self.assertEqual(result["replayed"], 1)

    def test_the_same_change_on_both_sides_isnt_a_conflict(self):
        disk = theirs({"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433})
        result = rebase.rebase(disk, {}, LAB, {}, steps([changes({"op": "set", "path": PG + ["settings", "port"], "value": 5433})]))
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["text"], disk)

    def test_a_host_removed_on_disk(self):
        disk = theirs({"op": "delete", "path": ["hosts", 1]})
        mine = steps([changes({"op": "set", "path": PG + ["settings", "port"], "value": 5433})])
        result = rebase.rebase(disk, {}, LAB, {}, mine)
        self.assertEqual(result["text"], disk)
        [c] = result["conflicts"]
        self.assertEqual(c["reason"], "gone")
        self.assertIn("No item [postgres]", c["message"])

    def test_deleting_what_is_gone_on_disk(self):
        disk = theirs({"op": "delete", "path": ["hosts", 1]})
        result = rebase.rebase(disk, {}, LAB, {}, steps([changes({"op": "delete", "path": PG})]))
        self.assertEqual((result["conflicts"], result["text"]), ([], disk))

    def test_adds_to_a_list_both_sides_keep(self):
        web = {"name": "web", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40"}
        other = {"name": "other", "type": "webserver", "vm_id": 141, "ip": "10.1.0.41"}
        disk = theirs({"op": "append", "path": ["hosts"], "value": other})
        result = rebase.rebase(disk, {}, LAB, {}, steps([changes({"op": "append", "path": ["hosts"], "value": web})]))
        self.assertEqual([h["name"] for h in editor.data(result["text"])["hosts"]], ["router", "postgres", "other", "web"])
        self.assertEqual(result["conflicts"], [])

    def test_a_typed_step_that_merges(self):
        disk = theirs({"op": "set", "path": ["network", "dhcp", "end"], "value": "10.1.0.150"})
        typed = LAB.replace("vm_id: 112", "vm_id: 119")
        result = rebase.rebase(disk, {}, LAB, {}, steps([{"kind": "text", "from": LAB, "to": typed}]))
        data = editor.data(result["text"])
        self.assertEqual((data["hosts"][1]["vm_id"], data["network"]["dhcp"]["end"]), (119, "10.1.0.150"))
        self.assertEqual(result["conflicts"], [])

    def test_a_typed_step_that_doesnt(self):
        disk = LAB.replace("vm_id: 112", "vm_id: 118")
        typed = LAB.replace("vm_id: 112", "vm_id: 119")
        result = rebase.rebase(disk, {}, LAB, {}, steps([{"kind": "text", "from": LAB, "to": typed}]))
        self.assertEqual(result["text"], disk)
        [c] = result["conflicts"]
        self.assertEqual((c["kind"], c["reason"]), ("text", "text"))

    def test_application_settings(self):
        base = {"gitea": "ui:\n  THEME: a\n"}
        disk_apps = {"gitea": "ui:\n  THEME: a\nserver:\n  X: 1\n"}
        mine = [{"commands": [{"kind": "app", "host": "gitea", "changes": [{"op": "set", "path": ["ui", "THEME"], "value": "b"}]}],
                 "before": {"text": LAB, "apps": {}}}]
        result = rebase.rebase(LAB, disk_apps, LAB, base, mine)
        self.assertEqual(editor.data(result["apps"]["gitea"]), {"ui": {"THEME": "b"}, "server": {"X": 1}})
        self.assertEqual([e["label"] for e in result["theirs"]], ["gitea: application settings + server {\"X\": 1}"])
        # Both sides changing the key conflicts, and names its host.
        clash = rebase.rebase(LAB, {"gitea": "ui:\n  THEME: c\n"}, LAB, base, mine)
        self.assertEqual([(c["host"], c["theirs"], c["mine"]) for c in clash["conflicts"]], [("gitea", "c", "b")])
        self.assertEqual(clash["apps"], {})


class RebaseApi(UiTestCase):
    def test_rebase_writes_nothing(self):
        self.sign_in()
        path = self.repo / "networks" / "lab.yaml"
        base = path.read_text()
        path.write_text(base.replace("lease_time: 12h", "lease_time: 6h"))
        body = {"base_text": base, "steps": steps([changes({"op": "set", "path": PG + ["vm_id"], "value": 119})], base=base)}
        response = self.client.post("/api/networks/lab/rebase", json=body, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(editor.data(data["text"])["hosts"][1]["vm_id"], 119)
        self.assertIn("lease_time: 6h", data["text"])
        self.assertEqual(data["hash"], editor.text_hash(path.read_text()))
        self.assertEqual(data["base_text"], path.read_text())  # the new draft's base
        self.assertEqual(path.read_text(), base.replace("lease_time: 12h", "lease_time: 6h"))

    def test_a_bad_host_name(self):
        self.sign_in()
        body = {"base_text": "", "base_apps": {"../x": "a: 1\n"}, "steps": []}
        self.assertEqual(self.client.post("/api/networks/lab/rebase", json=body, headers=ORIGIN).status_code, 400)

    def test_viewers_may_rebase(self):
        from ui.server.access import needed_role
        self.assertEqual(needed_role("POST", "/api/networks/lab/rebase"), "viewer")


if __name__ == "__main__":
    unittest.main()
