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

    def test_a_new_key_goes_above_the_next_keys_comment(self):
        # F15.2: network.template, added before dhcp, mustn't come between
        # dhcp and the comment about it; removing it again gives the text back.
        for line in ("  upstream: home\n", "  upstream: home  # its own note\n"):
            text = f"network:\n  name: lab\n{line}\n  # Addresses by DHCP.\n  dhcp:\n    start: 1\n"
            new = editor.apply(text, [{"op": "set", "path": ["network", "template"], "value": "nixos-2611"}])
            self.assertEqual(new, f"network:\n  name: lab\n{line}  template: nixos-2611\n\n"
                                  "  # Addresses by DHCP.\n  dhcp:\n    start: 1\n")
            self.assertEqual(editor.apply(new, [{"op": "delete", "path": ["network", "template"]}]), text)

    def test_deleting_a_key_keeps_the_next_keys_comment(self):
        text = "network:\n  name: lab\n  domain: x\n\n  # Addresses by DHCP.\n  dhcp:\n    start: 1\n"
        self.assertEqual(editor.apply(text, [{"op": "delete", "path": ["network", "domain"]}]),
                         "network:\n  name: lab\n\n  # Addresses by DHCP.\n  dhcp:\n    start: 1\n")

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


class HostYaml(unittest.TestCase):
    """A host's entry as YAML, for the host panel's YAML tab: cut out as the
    file has it, and put back in its place (the yaml change)."""

    def test_cut_out_as_written(self):
        snippet = editor.hosts_yaml(LAB)["postgres"]
        self.assertTrue(snippet.startswith("name: postgres\ntype: postgres\nvm_id: 112\n"))
        self.assertIn("# Ports forwarded to this host from the router's WAN address\n", snippet)
        self.assertIn("  - port: 5432\n", snippet)
        self.assertNotIn("name: router", snippet)
        self.assertEqual(set(editor.hosts_yaml(LAB)), {"router", "postgres"})

    def test_unchanged_put_back_is_the_same_file(self):
        for path in sorted(FIXTURES.glob("*.yaml")) + sorted((ROOT / "networks" / "examples").glob("*.yaml")):
            text = path.read_text()
            for i, name in enumerate(editor.hosts_yaml(text)):
                with self.subTest(file=path.name, host=name):
                    self.assertEqual(editor.apply(text, [{"op": "yaml", "path": ["hosts", i], "value":
                                                          editor.item_yaml(text, ["hosts", i])}]), text)

    def test_edit_changes_only_its_lines(self):
        snippet = editor.item_yaml(LAB, ["hosts", 1]).replace("version: 17", "version: 18  # newer")
        new = editor.apply(LAB, [{"op": "yaml", "path": ["hosts", 1], "value": snippet}])
        self.assertEqual(changed_lines(LAB, new), ["-      version: 17", "+      version: 18  # newer"])

    def test_first_host_and_new_keys(self):
        snippet = editor.item_yaml(LAB, ["hosts", 0]) + "cores: 2\n"
        new = editor.apply(LAB, [{"op": "yaml", "path": ["hosts", 0], "value": snippet}])
        self.assertEqual(editor.data(new)["hosts"][0]["cores"], 2)
        self.assertEqual(editor.data(new)["hosts"][1], editor.data(LAB)["hosts"][1])

    def test_with_other_changes(self):
        new = editor.apply(LAB, [{"op": "set", "path": ["hosts", 0, "cores"], "value": 2},
                                 {"op": "yaml", "path": ["hosts", 1], "value": "name: db\ntype: postgres\nvm_id: 112\nip: 10.1.0.12\n"}])
        data = editor.data(new)
        self.assertEqual((data["hosts"][0]["cores"], data["hosts"][1]), (2, {"name": "db", "type": "postgres", "vm_id": 112, "ip": "10.1.0.12"}))

    def test_refused(self):
        for value, fragment in (("name: [\n", "Not valid YAML"), ("- a\n- b\n", "must be a mapping"),
                                ("", "must be a mapping"), (3, "must be text")):
            with self.subTest(value=value), self.assertRaises(editor.EditError) as caught:
                editor.apply(LAB, [{"op": "yaml", "path": ["hosts", 1], "value": value}])
            self.assertIn(fragment, str(caught.exception))
        for path in (["hosts", 9], ["network"], ["network", "name"]):
            with self.subTest(path=path), self.assertRaises(editor.EditError):
                editor.apply(LAB, [{"op": "yaml", "path": path, "value": "name: x\n"}])

    def test_flow_style_isnt_cut(self):
        text = "network:\n  name: x\nhosts: [{name: a, type: webserver}]\n"
        self.assertEqual(editor.hosts_yaml(text), {})
        self.assertEqual(editor.hosts_yaml("hosts: [\n"), {})


class HostYamlApi(UiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_open_and_preview(self):
        opened = self.client.get("/api/networks/lab").json()
        self.assertEqual(set(opened["hosts_yaml"]), {"router", "postgres"})
        snippet = opened["hosts_yaml"]["postgres"].replace("version: 17", "version: 18")
        preview = self.client.post("/api/networks/lab/preview", headers=ORIGIN, json={
            "changes": [{"op": "yaml", "path": ["hosts", 1], "value": snippet}]}).json()
        self.assertEqual(preview["hosts_yaml"]["postgres"], snippet)
        self.assertEqual(changed_lines(opened["text"], preview["text"]), ["-      version: 17", "+      version: 18"])

    def test_refused(self):
        response = self.client.post("/api/networks/lab/preview", headers=ORIGIN, json={
            "changes": [{"op": "yaml", "path": ["hosts", 1], "value": "name: [\n"}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Not valid YAML", response.json()["detail"])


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
        # F15.2: the template: fields' choices, from the branch's site files.
        self.assertEqual(data["templates"], [{"name": "nixos-2605", "release": "26.05"}])
        self.assertEqual(data["default_template"], "nixos-2605")
        # PG extensions E3.1: names for postgres's x-suggest fields.
        seventeen = data["postgres_extensions"]["26.05"]["17"]
        self.assertIn("pgvector", seventeen["packages"])
        self.assertNotIn("plv8", seventeen["packages"])  # unavailable there
        self.assertIn("pg_stat_statements", seventeen["contrib"])
        self.assertEqual(seventeen["sql"]["pgvector"], ["vector"])
        # Data disks (docs/plans/completed/DATA-DISK.md, 3.9).
        self.assertEqual(data["data_disk_mounts"]["postgres"], "/var/lib/postgresql")
        self.assertEqual(data["data_disk_default_mount"], "/data")
        self.assertEqual(data["data_disks_max"], 8)
        self.assertEqual(data["swap_refused_types"], ["k3s_agent", "k3s_server", "transit_gateway"])
        self.assertEqual(data["settings"]["postgres"]["properties"]["extensions"]["x-suggest"], "postgres-packages")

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
