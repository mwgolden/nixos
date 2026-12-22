"""F15.8: the Site settings page (ui/server/site.py) and its API.

    .venv/bin/python -m unittest tests.test_ui_site
"""

import pathlib
import shutil
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from fastapi.testclient import TestClient
    from test_ui_server import BASE, ORIGIN, PORT, FakeProxmox, log_in, make_accounts, make_repo
    from ui.server import editor
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.networks import Networks
    from ui.server.site import SiteError, SiteSettings
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")


class Case(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "proxmox" / "schema").symlink_to(ROOT / "proxmox" / "schema")
        shutil.copy(ROOT / "proxmox" / "defaults.yaml", self.repo / "proxmox" / "defaults.yaml")
        self.site = self.repo / "networks" / "site"
        self.settings = SiteSettings(self.repo, Networks(self.repo))

    def second_template(self):
        path = self.site / "templates.yaml"
        data = yaml.safe_load(path.read_text())
        data["templates"]["nixos-2611"] = dict(data["templates"]["nixos-2605"], release="26.11", vm_id=9011,
                                               vm_name="nixos-2611",
                                               nixpkgs=dict(data["templates"]["nixos-2605"]["nixpkgs"],
                                                            branch="nixos-26.11"))
        path.write_text(yaml.safe_dump(data))


class State(Case):
    def test_each_value_and_where_it_comes_from(self):
        state = self.settings.state()
        fields = {f["key"]: f for f in state["fields"]}
        self.assertEqual((fields["api_host"]["value"], fields["api_host"]["from"]), ("proxmox.home.lan", "site"))
        self.assertEqual((fields["cores"]["value"], fields["cores"]["from"], fields["cores"]["default"]),
                         (2, "default", 2))
        self.assertIsNone(fields["cores"]["site"])
        self.assertEqual(fields["template_build.address"]["from"], "site")
        self.assertEqual(fields["template_build.prefix_length"]["from"], "default")
        self.assertEqual(state["default_template"], "nixos-2605")
        self.assertEqual(set(state["hashes"]), {"proxmox.yaml", "templates.yaml"})


class Preview(Case):
    def test_a_value_set_and_put_back(self):
        got = self.settings.preview({"values": {"cores": 4}})
        self.assertEqual(got["errors"], [])
        self.assertIn("+cores: 4", got["diffs"]["site/proxmox.yaml"])
        self.assertEqual(got["warnings"], [])
        text = self.settings.changed({"values": {"cores": 4}})["texts"]["proxmox.yaml"]
        self.assertTrue(text.startswith("# This site's Proxmox"))  # its comments
        (self.site / "proxmox.yaml").write_text(text)
        back = self.settings.changed({"values": {"cores": None}})["texts"]["proxmox.yaml"]
        self.assertNotIn("cores", back)

    def test_a_nested_value(self):
        text = self.settings.changed({"values": {"template_build.nameserver": "192.168.1.53"}})["texts"]["proxmox.yaml"]
        self.assertEqual(yaml.safe_load(text)["template_build"]["nameserver"], "192.168.1.53")

    def test_api_host_and_node_warn(self):
        got = self.settings.preview({"values": {"api_host": "pve2.home.lan", "node": "pve2"}})
        self.assertEqual(len(got["warnings"]), 2)
        self.assertIn("from proxmox.home.lan to pve2.home.lan", got["warnings"][0])
        self.assertIn("this UI's own view of Proxmox", got["warnings"][0])

    def test_problems_are_the_checks(self):
        got = self.settings.preview({"values": {"cores": "lots"}})
        self.assertTrue(got["errors"])
        with self.assertRaises(SiteError):
            self.settings.preview({"values": {"vmstate": 1}})

    def test_nothing_changed(self):
        got = self.settings.preview({"values": {"cores": None, "api_host": "proxmox.home.lan"}})
        self.assertFalse(got["changed"])


class DefaultTemplate(Case):
    def test_a_new_default_moves_hosts(self):
        self.second_template()
        got = self.settings.preview({"default_template": "nixos-2611"})
        self.assertIn("+default: nixos-2611", got["diffs"]["site/templates.yaml"])
        moved = {c["host"] for c in got["template_changes"]}
        self.assertTrue(moved and all(c["new"] == "nixos-2611" for c in got["template_changes"]))
        self.assertEqual(got["pinned"], [])

    def test_pin_current_hosts(self):
        self.second_template()
        got = self.settings.preview({"default_template": "nixos-2611", "pin_hosts": True})
        self.assertEqual(got["template_changes"], [])  # nobody moves
        self.assertEqual(got["pinned"], sorted(Networks(self.repo).names()))
        lab = self.settings.changed({"default_template": "nixos-2611", "pin_hosts": True})["networks"]["lab"]
        self.assertEqual(yaml.safe_load(lab)["network"]["template"], "nixos-2605")
        self.assertEqual(got["errors"], [])

    def test_a_network_with_its_own_template_isnt_pinned(self):
        self.second_template()
        path = self.repo / "networks" / "lab.yaml"
        path.write_text(editor.apply(path.read_text(), [{"op": "set", "path": ["network", "template"],
                                                         "value": "nixos-2611"}]))
        got = self.settings.preview({"default_template": "nixos-2611", "pin_hosts": True})
        self.assertNotIn("lab", got["pinned"])

    def test_an_undeclared_default(self):
        with self.assertRaises(SiteError):
            self.settings.preview({"default_template": "nixos-9905"})


class Api(Case):
    def client(self, role="admin"):
        web = self.repo / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(self.repo)
        if role != "admin":
            accounts.add("vic", "a long password here", role, "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
        client = TestClient(create_app(accounts, local_hosts(PORT), root=self.repo, web_dist=web,
                                       proxmox=FakeProxmox()), base_url=BASE)
        log_in(client, accounts, **({} if role == "admin" else {"name": "vic", "password": "a long password here"}))
        return client

    def test_admin_only(self):
        self.assertEqual(self.client("operator").get("/api/site").status_code, 403)

    def test_save(self):
        self.second_template()
        client = self.client()
        hashes = client.get("/api/site").json()["hashes"]
        response = client.put("/api/site", json={"values": {"cores": 4}, "default_template": "nixos-2611",
                                                 "pin_hosts": True, "hashes": hashes}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("cores: 4", (self.site / "proxmox.yaml").read_text())
        self.assertIn("default: nixos-2611", (self.site / "templates.yaml").read_text())
        self.assertIn("template: nixos-2605", (self.repo / "networks" / "lab.yaml").read_text())
        self.assertEqual(response.json()["pinned"], sorted(Networks(self.repo).names()))
        # The page's hashes are old now.
        again = client.put("/api/site", json={"values": {"cores": 6}, "hashes": hashes}, headers=ORIGIN)
        self.assertEqual(again.status_code, 409)

    def test_refused_with_problems(self):
        client = self.client()
        response = client.put("/api/site", json={"values": {"cores": "lots"}}, headers=ORIGIN)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("lots", (self.site / "proxmox.yaml").read_text())

    def test_message(self):
        self.second_template()
        request = {"values": {"cores": 4}, "default_template": "nixos-2611", "pin_hosts": True}
        message = self.settings.message(request, self.settings.changed(request))
        self.assertTrue(message.startswith("site: change cores; make nixos-2611 the default template; keep "))


if __name__ == "__main__":
    unittest.main()
