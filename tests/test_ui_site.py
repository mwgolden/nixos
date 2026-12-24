"""F15.8: the Site settings page (ui/server/site.py) and its API; TP1 of
docs/plans/completed/TEMPLATES-PAGE.md: a new default pins deployed hosts, not networks.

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
        # Deployed: home.webserver (111) and lab.router (113). lab.postgres's
        # ID is someone else's VM, so it isn't; nor are home's gitea and garage.
        self.proxmox = FakeProxmox()
        self.settings = SiteSettings(self.repo, Networks(self.repo), self.proxmox)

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


DEPLOYED = ["home.webserver", "lab.router"]
UNDEPLOYED = ["home.gitea", "home.garage", "lab.postgres"]


class DefaultTemplate(Case):
    def network(self, name):
        return yaml.safe_load((self.repo / "networks" / f"{name}.yaml").read_text())

    def set_key(self, name, path, value):
        file = self.repo / "networks" / f"{name}.yaml"
        file.write_text(editor.apply(file.read_text(), [{"op": "set", "path": path, "value": value}]))

    def test_a_new_default_moves_hosts(self):
        self.second_template()
        got = self.settings.preview({"default_template": "nixos-2611"})
        self.assertIn("+default: nixos-2611", got["diffs"]["site/templates.yaml"])
        moved = {c["host"] for c in got["template_changes"]}
        self.assertTrue(moved and all(c["new"] == "nixos-2611" for c in got["template_changes"]))
        self.assertEqual(got["pinned"], [])

    def test_the_hosts_taking_the_default_split_into_deployed_and_not(self):
        self.second_template()
        hosts = self.settings.preview({"default_template": "nixos-2611"})["default_hosts"]
        self.assertEqual(sorted(hosts["deployed"]), sorted(DEPLOYED))
        self.assertEqual(sorted(hosts["undeployed"]), sorted(UNDEPLOYED))
        self.assertEqual(sorted(hosts["all"]), sorted(hosts["deployed"] + hosts["undeployed"]))

    def test_a_host_or_network_naming_a_template_doesnt_take_the_default(self):
        self.second_template()
        self.set_key("home", ["hosts", 0, "template"], "nixos-2605")  # webserver
        self.set_key("lab", ["network", "template"], "nixos-2605")
        hosts = self.settings.default_takers()
        self.assertEqual(sorted(hosts["all"]), ["home.garage", "home.gitea"])

    def test_pin_current_hosts_pins_only_deployed_hosts(self):
        self.second_template()
        before = {n: self.network(n)["network"] for n in ("home", "lab")}
        request = {"default_template": "nixos-2611", "pin_hosts": True}
        got = self.settings.preview(request)
        self.assertEqual(got["pinned"], sorted(DEPLOYED))
        self.assertEqual(got["errors"], [])
        # Only the undeployed hosts change template, and they clone the new default.
        self.assertEqual(sorted(c["host"] for c in got["template_changes"]), sorted(UNDEPLOYED))
        texts = self.settings.changed(request)["networks"]
        configs = {n: yaml.safe_load(t) for n, t in texts.items()}
        self.assertEqual({n: c["network"] for n, c in configs.items()}, before)  # no network block changes
        lab = {h["name"]: h for h in configs["lab"]["hosts"]}
        self.assertEqual(lab["router"]["template"], "nixos-2605")
        self.assertNotIn("template", lab["postgres"])

    def test_a_pinned_host_keeps_its_template_and_a_new_host_gets_the_new_one(self):
        self.second_template()
        got = self.settings.changed({"default_template": "nixos-2611", "pin_hosts": True})
        configs = {n: yaml.safe_load(t) for n, t in got["networks"].items()}
        configs["lab"]["hosts"].append({"name": "newcomer", "type": "webserver", "vm_id": 130})
        resolved = self.settings.nc.resolved_templates(configs, yaml.safe_load(got["texts"]["templates.yaml"]))
        self.assertEqual(resolved["lab.router"], "nixos-2605")
        self.assertEqual(resolved["lab.postgres"], "nixos-2611")
        self.assertEqual(resolved["lab.newcomer"], "nixos-2611")

    def test_a_network_with_its_own_template_is_left_alone(self):
        self.second_template()
        self.set_key("lab", ["network", "template"], "nixos-2611")
        text = (self.repo / "networks" / "lab.yaml").read_text()
        got = self.settings.changed({"default_template": "nixos-2611", "pin_hosts": True})
        self.assertEqual(got["pinned"], ["home.webserver"])
        self.assertNotIn("lab", got["networks"])
        self.assertEqual((self.repo / "networks" / "lab.yaml").read_text(), text)

    def test_a_host_with_its_own_template_is_left_alone(self):
        self.second_template()
        self.set_key("lab", ["hosts", 0, "template"], "nixos-2611")  # router
        got = self.settings.changed({"default_template": "nixos-2611", "pin_hosts": True})
        self.assertEqual(got["pinned"], ["home.webserver"])
        self.assertNotIn("lab", got["networks"])

    def test_without_proxmox_pinning_is_refused(self):
        self.second_template()
        self.proxmox.available = False
        with self.assertRaises(SiteError) as caught:
            self.settings.preview({"default_template": "nixos-2611", "pin_hosts": True})
        self.assertEqual(caught.exception.status, 409)
        self.assertIn("Proxmox can't be read", str(caught.exception))
        # Without pinning, the change is allowed, and the split is unknown.
        hosts = self.settings.preview({"default_template": "nixos-2611"})["default_hosts"]
        self.assertIsNone(hosts["deployed"])
        self.assertTrue(hosts["error"])

    def test_an_undeclared_default(self):
        with self.assertRaises(SiteError):
            self.settings.preview({"default_template": "nixos-9905"})


class HostTemplates(Case):
    """TP7: Move hosts sets template: on the chosen hosts only."""

    def test_only_the_chosen_hosts_lines_change(self):
        self.second_template()
        before = yaml.safe_load((self.repo / "networks" / "lab.yaml").read_text())
        got = self.settings.preview_host_templates({"template": "nixos-2611", "hosts": ["lab.router"]})
        self.assertEqual(got["errors"], [])
        self.assertEqual([c["host"] for c in got["template_changes"]], ["lab.router"])
        self.assertEqual(list(got["diffs"]), ["lab.yaml"])
        after = yaml.safe_load(self.settings.host_templates({"template": "nixos-2611", "hosts": ["lab.router"]})
                               ["networks"]["lab"])
        self.assertEqual(after["hosts"][0]["template"], "nixos-2611")
        after["hosts"][0].pop("template")
        self.assertEqual(after, before)

    def test_unknown_hosts_and_templates_are_refused(self):
        self.second_template()
        with self.assertRaises(SiteError) as caught:
            self.settings.host_templates({"template": "nixos-2611", "hosts": ["lab.nobody", "nowhere.x"]})
        self.assertEqual(len(caught.exception.errors), 2)
        with self.assertRaises(SiteError):
            self.settings.host_templates({"template": "nixos-9905", "hosts": ["lab.router"]})
        with self.assertRaises(SiteError):
            self.settings.host_templates({"template": "nixos-2611", "hosts": []})

    def test_a_host_already_there_changes_nothing(self):
        self.second_template()
        self.settings.networks.write_text("lab", editor.apply(self.settings.networks.read_text("lab"), [
            {"op": "set", "path": ["hosts", 0, "template"], "value": "nixos-2611"}]))
        self.assertFalse(self.settings.preview_host_templates({"template": "nixos-2611", "hosts": ["lab.router"]})["changed"])


class Api(Case):
    def client(self, role="admin", proxmox=None):
        web = self.repo / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(self.repo)
        if role != "admin":
            accounts.add("vic", "a long password here", role, "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
        client = TestClient(create_app(accounts, local_hosts(PORT), root=self.repo, web_dist=web,
                                       proxmox=proxmox or FakeProxmox()), base_url=BASE)
        log_in(client, accounts, **({} if role == "admin" else {"name": "vic", "password": "a long password here"}))
        return client

    def test_admin_only(self):
        self.assertEqual(self.client("operator").get("/api/site").status_code, 403)

    def test_save(self):
        self.second_template()
        client = self.client()
        hashes = client.get("/api/site").json()["hashes"]
        request = {"values": {"cores": 4}, "default_template": "nixos-2611", "pin_hosts": True, "hashes": hashes}
        pinned = client.post("/api/site/preview", json=request, headers=ORIGIN).json()["pinned"]
        response = client.put("/api/site", json={**request, "pinned": pinned}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("cores: 4", (self.site / "proxmox.yaml").read_text())
        self.assertIn("default: nixos-2611", (self.site / "templates.yaml").read_text())
        lab = yaml.safe_load((self.repo / "networks" / "lab.yaml").read_text())
        self.assertNotIn("template", lab["network"])
        self.assertEqual(lab["hosts"][0]["template"], "nixos-2605")
        self.assertEqual(response.json()["pinned"], sorted(DEPLOYED))
        # The page's hashes are old now.
        again = client.put("/api/site", json={"values": {"cores": 6}, "hashes": hashes}, headers=ORIGIN)
        self.assertEqual(again.status_code, 409)

    def test_a_host_deployed_since_the_preview_refuses_the_save(self):
        self.second_template()
        proxmox = FakeProxmox()
        client = self.client(proxmox=proxmox)
        request = {"default_template": "nixos-2611", "pin_hosts": True,
                   "hashes": client.get("/api/site").json()["hashes"]}
        pinned = client.post("/api/site/preview", json=request, headers=ORIGIN).json()["pinned"]
        texts = {p: p.read_text() for p in (self.repo / "networks").rglob("*.yaml")}
        vms = proxmox.vms
        proxmox.vms = lambda refresh=False: {**vms(refresh), "vms": vms(refresh)["vms"] + [
            {"vmid": 114, "name": "gitea", "status": "running"}]}
        response = client.put("/api/site", json={**request, "pinned": pinned}, headers=ORIGIN)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("home.gitea", response.json()["preview"]["pinned"])
        self.assertEqual({p: p.read_text() for p in texts}, texts)  # nothing written

    def test_without_proxmox_nothing_is_written(self):
        self.second_template()
        proxmox = FakeProxmox()
        client = self.client(proxmox=proxmox)
        hashes = client.get("/api/site").json()["hashes"]
        texts = {p: p.read_text() for p in (self.repo / "networks").rglob("*.yaml")}
        proxmox.available = False
        response = client.put("/api/site", json={"default_template": "nixos-2611", "pin_hosts": True,
                                                 "pinned": DEPLOYED, "hashes": hashes}, headers=ORIGIN)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual({p: p.read_text() for p in texts}, texts)

    def test_host_templates_save_and_its_hash(self):
        self.second_template()
        client = self.client()
        request = {"template": "nixos-2611", "hosts": ["lab.router"]}
        preview = client.post("/api/site/host-templates/preview", json=request, headers=ORIGIN).json()
        stale = client.put("/api/site/host-templates", json={**request, "hashes": {"lab": "0" * 64}}, headers=ORIGIN)
        self.assertEqual(stale.status_code, 409)
        self.assertNotIn("nixos-2611", (self.repo / "networks" / "lab.yaml").read_text())
        response = client.put("/api/site/host-templates", json={**request, "hashes": preview["hashes"]}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(yaml.safe_load((self.repo / "networks" / "lab.yaml").read_text())["hosts"][0]["template"],
                         "nixos-2611")
        self.assertEqual(self.client("operator").put("/api/site/host-templates", json=request,
                                                     headers=ORIGIN).status_code, 403)

    def test_refused_with_problems(self):
        client = self.client()
        response = client.put("/api/site", json={"values": {"cores": "lots"}}, headers=ORIGIN)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("lots", (self.site / "proxmox.yaml").read_text())

    def test_message(self):
        self.second_template()
        request = {"values": {"cores": 4}, "default_template": "nixos-2611", "pin_hosts": True}
        message = self.settings.message(request, self.settings.changed(request))
        self.assertEqual(message, "site: change cores; make nixos-2611 the default template; "
                                  "keep 2 deployed hosts on nixos-2605")


if __name__ == "__main__":
    unittest.main()
