"""Tests for the structural diff of network files (ui/server/structure.py)
and selector paths in the editor's changes
(docs/plans/DRAFT-DIFF-AND-COMMANDS.md, S1.1).

    .venv/bin/python -m unittest discover -s tests
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from ui.server import editor
    from ui.server.structure import LIST_KEYS, shape, structure_diff
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

LAB = (ROOT / "tests" / "fixtures" / "networks" / "lab.yaml").read_text()
HOSTS = ["hosts", {"name": "postgres"}]


def diff(old_text, changes):
    """The entries a set of changes to old_text makes, without their labels."""
    new = editor.apply(old_text, changes)
    return [{k: v for k, v in e.items() if k != "label"} for e in structure_diff(editor.data(old_text), editor.data(new))]


def labels(old_text, changes):
    return [e["label"] for e in structure_diff(editor.data(old_text), editor.data(editor.apply(old_text, changes)))]


class StructureDiff(unittest.TestCase):
    def test_no_change(self):
        self.assertEqual(diff(LAB, []), [])

    def test_a_comment_only_edit_has_no_entries(self):
        new = LAB.replace("# Ports forwarded to this host", "# Ports the router forwards to this host")
        self.assertNotEqual(new, LAB)
        self.assertEqual(structure_diff(editor.data(LAB), editor.data(new)), [])

    def test_one_value(self):
        self.assertEqual(diff(LAB, [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}]),
                         [{"path": HOSTS + ["settings", "port"], "kind": "change", "old": 5432, "new": 5433}])
        self.assertEqual(labels(LAB, [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}]),
                         ["postgres: settings.port 5432 → 5433"])

    def test_a_network_value(self):
        self.assertEqual(labels(LAB, [{"op": "set", "path": ["network", "dhcp", "end"], "value": "10.1.0.150"}]),
                         ["network.dhcp.end 10.1.0.199 → 10.1.0.150"])

    def test_an_added_and_a_removed_host(self):
        web = {"name": "web", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40"}
        self.assertEqual(diff(LAB, [{"op": "append", "path": ["hosts"], "value": web}]),
                         [{"path": ["hosts", {"name": "web"}], "kind": "add", "old": None, "new": web}])
        self.assertEqual(labels(LAB, [{"op": "append", "path": ["hosts"], "value": web}]), ["add host web"])
        entries = diff(LAB, [{"op": "delete", "path": ["hosts", 1]}])
        self.assertEqual([(e["path"], e["kind"]) for e in entries], [(HOSTS, "remove")])
        self.assertEqual(entries[0]["old"]["type"], "postgres")

    def test_reordered_hosts_are_moves_not_changes(self):
        data = editor.data(LAB)
        moved = {**data, "hosts": list(reversed(data["hosts"]))}
        entries = structure_diff(data, moved)
        self.assertEqual({e["kind"] for e in entries}, {"move"})
        self.assertEqual(len(entries), 1)  # one host moved past the other

    def test_a_moved_host_that_changed(self):
        data = editor.data(LAB)
        hosts = list(reversed(data["hosts"]))
        hosts[0] = {**hosts[0], "vm_id": 999}
        entries = structure_diff(data, {**data, "hosts": hosts})
        self.assertIn({"path": HOSTS + ["vm_id"], "kind": "change", "old": 112, "new": 999,
                       "label": "postgres: vm_id 112 → 999"}, entries)

    def test_an_inserted_route(self):
        # A route put before the others is one add, not every later route changed.
        text = editor.apply(LAB, [{"op": "set", "path": ["hosts", 1, "proxy"], "value": [
            {"name": "a", "port": 80}, {"name": "b", "port": 81}]}])
        entries = diff(text, [{"op": "set", "path": ["hosts", 1, "proxy"], "value": [
            {"name": "z", "port": 90}, {"name": "a", "port": 80}, {"name": "b", "port": 81}]}])
        self.assertEqual(entries, [{"path": HOSTS + ["proxy", {"name": "z"}], "kind": "add", "old": None,
                                    "new": {"name": "z", "port": 90}}])

    def test_a_forward_without_a_name_by_its_port_and_proto(self):
        entries = diff(LAB, [{"op": "set", "path": ["hosts", 1, "expose", 0, "wan_port"], "value": 15432}])
        self.assertEqual(entries, [{"path": HOSTS + ["expose", {"port": 5432, "proto": "tcp"}, "wan_port"],
                                    "kind": "add", "old": None, "new": 15432}])

    def test_a_removed_data_disk(self):
        text = editor.apply(LAB, [{"op": "delete", "path": ["hosts", 1, "data_disk"]},
                                  {"op": "set", "path": ["hosts", 1, "data_disks"], "value": [
                                      {"size_gb": 20, "storage": "local-lvm"},
                                      {"size_gb": 50, "storage": "local-lvm", "mount": "/srv/a"},
                                      {"size_gb": 60, "storage": "local-lvm", "mount": "/srv/b"}]}])
        entries = diff(text, [{"op": "delete", "path": ["hosts", 1, "data_disks", 1]}])
        # The first disk has no mount, so the list is matched by value: the removed disk by its index.
        self.assertEqual([(e["path"], e["kind"]) for e in entries], [(HOSTS + ["data_disks", 1], "remove")])

    def test_a_list_without_identities_by_value(self):
        text = editor.apply(LAB, [{"op": "set", "path": ["network", "reserved"], "value": ["10.1.0.2", "10.1.0.3"]}])
        entries = diff(text, [{"op": "set", "path": ["network", "reserved"], "value": ["10.1.0.9", "10.1.0.2", "10.1.0.3"]}])
        self.assertEqual(entries, [{"path": ["network", "reserved", 0], "kind": "add", "old": None, "new": "10.1.0.9"}])

    def test_list_keys_name_keys_their_items_have(self):
        # Each identity key is one the checks take in that list's items.
        sys.path.insert(0, str(ROOT / "plugins" / "filter"))
        import network_config as nc
        tools = nc.settings_schema("workstation")["properties"]["tools"]["items"]["x-kinds"]
        items = {"hosts": nc.HOST_KEYS, "hosts[].proxy": nc.PROXY_KEYS, "hosts[].expose": nc.EXPOSE_KEYS,
                 "hosts[].reach": nc.REACH_KEYS, "hosts[].uses": nc.USES_KEYS, "hosts[].uses_ignore": nc.USES_IGNORE_KEYS,
                 "hosts[].data_disks": nc.DATA_DISK_KEYS, "hosts[].settings.vpn.peers": nc.VPN_PEER_KEYS,
                 "hosts[].settings.tools": set(tools)}
        self.assertEqual(set(LIST_KEYS), set(items))
        for place, alternatives in LIST_KEYS.items():
            for keys in alternatives:
                self.assertLessEqual(set(keys), items[place], place)
        # A tool is named by its kind's key, one alternative per kind.
        self.assertEqual({keys for keys in LIST_KEYS["hosts[].settings.tools"]}, {(k,) for k in tools})

    def test_shape(self):
        self.assertEqual(shape(["hosts", {"name": "a"}, "proxy", 0, "port"]), "hosts[].proxy[].port")


class HostsChanged(unittest.TestCase):
    """editor.hosts_changed, which the commit messages use, says what the
    structural diff does about which hosts were added, removed or changed."""

    def hosts_from(self, old, new):
        added, removed, changed, network = set(), set(), set(), False
        for e in structure_diff(editor.data(old), editor.data(new)):
            path = e["path"]
            if path[0] == "network":
                network = True
            elif path[0] == "hosts" and len(path) >= 2 and isinstance(path[1], dict):
                name = path[1]["name"]
                if len(path) == 2 and e["kind"] in ("add", "remove"):
                    (added if e["kind"] == "add" else removed).add(name)
                elif len(path) > 2:
                    changed.add(name)
        return network, [("add", sorted(added)), ("remove", sorted(removed)), ("change", sorted(changed))]

    def test_they_agree(self):
        web = {"name": "web", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40"}
        data = editor.data(LAB)
        edits = [
            [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}],
            [{"op": "append", "path": ["hosts"], "value": web}],
            [{"op": "delete", "path": ["hosts", 0]}],
            [{"op": "set", "path": ["network", "dhcp", "end"], "value": "10.1.0.150"}],
            [{"op": "set", "path": ["hosts"], "value": list(reversed(data["hosts"]))}],
            [{"op": "append", "path": ["hosts"], "value": web}, {"op": "delete", "path": ["hosts", 1]},
             {"op": "set", "path": ["hosts", 0, "vm_id"], "value": 7}],
        ]
        for changes in edits:
            with self.subTest(changes=changes):
                new = editor.apply(LAB, changes)
                network, verbs = editor.hosts_changed(LAB, new)
                self.assertEqual((network, [(v, sorted(n)) for v, n in verbs]), self.hosts_from(LAB, new))


class CommitBody(unittest.TestCase):
    def entry(self, path, label):
        return {"path": path, "kind": "change", "old": 1, "new": 2, "label": label}

    def test_the_network_first_then_each_host_together(self):
        entries = [self.entry(["hosts", {"name": "a"}, "cores"], "a: cores 1 → 2"),
                   self.entry(["hosts", {"name": "b"}, "cores"], "b: cores 1 → 2"),
                   self.entry(["network", "cidr"], "network.cidr x → y"),
                   self.entry(["app_settings", "a", "k"], "a: application settings k 1 → 2")]
        self.assertEqual(editor.commit_body(entries).splitlines(),
                         ["a: cores 1 → 2", "a: application settings k 1 → 2", "b: cores 1 → 2", "network.cidr x → y"])

    def test_at_most_thirty_lines(self):
        entries = [self.entry(["hosts", {"name": "a"}, f"k{i}"], f"a: k{i}") for i in range(40)]
        lines = editor.commit_body(entries).splitlines()
        self.assertEqual(len(lines), 30)
        self.assertEqual(lines[-1], "… and 11 more")
        self.assertEqual(editor.commit_body(entries[:30]).splitlines()[-1], "a: k29")

    def test_no_body_without_entries(self):
        self.assertEqual(editor.commit_message("lab: change", []), "lab: change")


class Selectors(unittest.TestCase):
    def test_set_and_delete_by_selector(self):
        by_index = editor.apply(LAB, [{"op": "set", "path": ["hosts", 1, "settings", "port"], "value": 5433}])
        by_name = editor.apply(LAB, [{"op": "set", "path": HOSTS + ["settings", "port"], "value": 5433}])
        self.assertEqual(by_name, by_index)
        self.assertEqual(editor.apply(LAB, [{"op": "delete", "path": HOSTS}]),
                         editor.apply(LAB, [{"op": "delete", "path": ["hosts", 1]}]))

    def test_a_selector_with_defaults(self):
        new = editor.apply(LAB, [{"op": "set", "path": HOSTS + ["expose", {"port": 5432, "proto": "tcp"}, "wan_port"],
                                  "value": 15432}])
        self.assertEqual(editor.data(new)["hosts"][1]["expose"], [{"port": 5432, "wan_port": 15432}])

    def test_a_selector_after_other_edits(self):
        # The point of selectors: an index would name another host once one is put before it.
        web = {"name": "web", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40"}
        text = editor.apply(LAB, [{"op": "set", "path": ["hosts"], "value": [web] + editor.data(LAB)["hosts"]}])
        new = editor.apply(text, [{"op": "set", "path": HOSTS + ["vm_id"], "value": 999}])
        self.assertEqual([h["vm_id"] for h in editor.data(new)["hosts"]], [140, 113, 999])

    def test_a_selector_that_names_nothing(self):
        with self.assertRaisesRegex(editor.EditError, r"No item \[nope\] at hosts"):
            editor.apply(LAB, [{"op": "set", "path": ["hosts", {"name": "nope"}, "vm_id"], "value": 1}])
        self.assertEqual(editor.apply(LAB, [{"op": "delete", "path": ["hosts", {"name": "nope"}]}]), LAB)

    def test_a_selector_that_names_two(self):
        text = editor.apply(LAB, [{"op": "append", "path": ["hosts"], "value": {"name": "postgres", "type": "webserver"}}])
        with self.assertRaisesRegex(editor.EditError, "names 2 items"):
            editor.apply(text, [{"op": "set", "path": HOSTS + ["vm_id"], "value": 1}])

    def test_the_yaml_change_by_selector(self):
        snippet = editor.item_yaml(LAB, ["hosts", 1]).replace("vm_id: 112", "vm_id: 998")
        self.assertEqual(editor.apply(LAB, [{"op": "yaml", "path": HOSTS, "value": snippet}]),
                         editor.apply(LAB, [{"op": "yaml", "path": ["hosts", 1], "value": snippet}]))


if __name__ == "__main__":
    unittest.main()
