"""Tests for editing network files (ui/server/editor.py) and the editor's
API. Everything runs on fixtures in a temporary repository.

    .venv/bin/python -m unittest discover -s tests
"""

import fcntl
import os
import pathlib
import shutil
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from ui.server import editor
    from test_ui_server import ORIGIN, UiTestCase
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

LAB = (FIXTURES / "lab.yaml").read_text()


def changed_lines(old, new):
    return [l for l in editor.diff(old, new, "x").splitlines()
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


class RoundTrip(unittest.TestCase):
    def test_unchanged_files_stay_byte_for_byte(self):
        for path in sorted(FIXTURES.glob("*.yaml")) + sorted((ROOT / "networks" / "examples").glob("*.yaml")):
            text = path.read_text()
            self.assertEqual(editor.apply(text, []), text, path.name)

    def test_whitespace_only_reformatting_is_undone(self):
        text = "\n\nnetwork: \n  name: x\nhosts:\n  - name: a\n    expose: [\n      {port: 22, wan_port: 2222},\n      {name: x, port: 80, wan_port: 8080}\n    ]\n"
        self.assertEqual(editor.apply(text, []), text)

    def test_one_value(self):
        new = editor.apply(LAB, [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}])
        self.assertEqual(changed_lines(LAB, new), ["-      port: 5432", "+      port: 5433"])

    def test_comments_kept(self):
        new = editor.apply(LAB, [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}])
        self.assertEqual([l for l in LAB.splitlines() if l.strip().startswith("#")],
                         [l for l in new.splitlines() if l.strip().startswith("#")])

    def test_new_value_goes_before_nested_keys(self):
        new = editor.apply(LAB, [{"op": "set", "path": ["hosts", 0, "cores"], "value": 2}])
        lines = new.splitlines()
        i = lines.index("    cores: 2")
        self.assertEqual(lines[i + 1], "    settings:")

    def test_set_creates_mappings(self):
        new = editor.apply(LAB, [{"op": "set", "path": ["hosts", 0, "settings", "made", "here"], "value": True}])
        self.assertEqual(editor.data(new)["hosts"][0]["settings"]["made"], {"here": True})

    def test_delete(self):
        new = editor.apply(LAB, [{"op": "delete", "path": ["hosts", 1, "settings", "version"]},
                                 {"op": "delete", "path": ["hosts", 1, "settings", "nothing"]}])
        self.assertEqual(changed_lines(LAB, new), ["-      version: 17"])

    def test_append_and_remove_host(self):
        host = {"name": "cache", "type": "nats", "vm_id": 150, "ip": "10.1.0.50"}
        new = editor.apply(LAB, [{"op": "append", "path": ["hosts"], "value": host}])
        self.assertEqual(editor.data(new)["hosts"][-1], host)
        self.assertEqual(editor.apply(new, [{"op": "delete", "path": ["hosts", -1]}]), LAB)

    def test_errors(self):
        for changes in ([{"op": "set", "path": ["hosts", 99, "x"], "value": 1}],
                        [{"op": "nope", "path": ["x"]}],
                        [{"op": "append", "path": ["network", "name"], "value": 1}]):
            with self.assertRaises(editor.EditError, msg=changes):
                editor.apply(LAB, changes)
        with self.assertRaises(editor.EditError):
            editor.apply("network: [\n", [])
        self.assertIsNone(editor.data("network: [\n"))


class EditorApi(UiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.path = self.repo / "networks" / "lab.yaml"

    def opened(self):
        return self.client.get("/api/networks/lab").json()

    def test_open(self):
        data = self.opened()
        self.assertEqual(data["hash"], editor.text_hash(self.path.read_text()))
        self.assertEqual(data["data"]["network"]["name"], "lab")

    def test_schema(self):
        data = self.client.get("/api/schema").json()
        self.assertIn("postgres", data["host_types"])
        self.assertIn("port", data["settings"]["postgres"]["properties"])
        self.assertEqual(data["next_vm_id"], 116)

    def test_preview_writes_nothing(self):
        before = self.path.read_text()
        change = {"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}
        data = self.client.post("/api/networks/lab/preview", json={"changes": [change]}, headers=ORIGIN).json()
        self.assertIn("+      port: 5433", data["diff"])
        self.assertTrue(data["valid"])
        self.assertEqual(self.path.read_text(), before)
        name = data["data"]["hosts"][1]["name"]
        self.assertEqual(data["summary"], f"lab: change {name}")
        self.assertEqual(data["changes"], {"network": False, "hosts": {"change": [name]}, "app_settings": []})

    def test_preview_without_changes(self):
        data = self.client.post("/api/networks/lab/preview", json={}, headers=ORIGIN).json()
        self.assertIsNone(data["summary"])
        self.assertEqual(data["changes"], {"network": False, "hosts": {}, "app_settings": []})

    def test_preview_of_text_with_problems(self):
        data = self.client.post("/api/networks/lab/preview", json={"text": "network: [\n"}, headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertIsNone(data["data"])
        self.assertIn("not valid YAML", data["errors"][0])

    def test_preview_bad_change(self):
        response = self.client.post("/api/networks/lab/preview", headers=ORIGIN,
                                    json={"changes": [{"op": "set", "path": ["hosts", 99, "x"], "value": 1}]})
        self.assertEqual(response.status_code, 400)

    def test_save(self):
        opened = self.opened()
        text = editor.apply(opened["text"], [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}])
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.path.read_text(), text)
        self.assertEqual(response.json()["hash"], editor.text_hash(text))
        self.assertEqual([p.name for p in self.path.parent.iterdir() if p.name.startswith(".")], [])

    def test_save_needs_our_origin(self):
        opened = self.opened()
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": opened["text"]})
        self.assertEqual(response.status_code, 403)

    def test_save_conflict(self):
        opened = self.opened()
        self.path.write_text(self.path.read_text() + "\n# changed elsewhere\n")
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": opened["text"]},
                                   headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertIn("changed on disk", response.json()["detail"])

    def test_save_refused_with_problems(self):
        opened = self.opened()
        before = self.path.read_text()
        text = opened["text"].replace("vm_id: 113", "vm_id: 111", 1)  # home.webserver's
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text}, headers=ORIGIN)
        self.assertEqual(response.status_code, 422)
        self.assertTrue(response.json()["errors"])
        self.assertEqual(self.path.read_text(), before)

    def test_save_refused_during_a_run(self):
        opened = self.opened()
        (self.repo / ".locks").mkdir()
        fd = os.open(self.repo / ".locks" / "lab.lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": opened["text"]},
                                   headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertIn("busy", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
