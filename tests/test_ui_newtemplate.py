"""F15.6: New template... (ui/server/newtemplate.py), its run
(scripts/template_declare.py) and its API.

    .venv/bin/python -m unittest tests.test_ui_newtemplate

GitHub, Nix and Proxmox are faked: nothing here pins, evaluates or reads
anything outside the temporary repositories."""

import json
import pathlib
import shutil
import subprocess
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))

try:
    from fastapi.testclient import TestClient
    from test_ui_server import BASE, ORIGIN, PORT, FakeProxmox, log_in, make_accounts, make_repo
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.locks import Locks
    from ui.server.networks import Networks
    from ui.server.newtemplate import NewTemplates, TemplateFormError
    from ui.server.runs import RunError, Runs
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

import template_declare  # noqa: E402

BRANCHES = ["nixos-27.05", "nixos-26.11", "nixos-26.05"]
PIN = {"branch": "nixos-27.05", "rev": "e" * 40, "narHash": "sha256-" + "A" * 43 + "=", "date": "2027-05-30"}


class Proxmox(FakeProxmox):
    def __init__(self, extra=()):
        super().__init__()
        self.extra = list(extra)

    def vms(self, refresh=False):
        got = super().vms(refresh)
        got["vms"] = got["vms"] + self.extra
        return got


class Case(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "roles").symlink_to(ROOT / "roles")
        self.proxmox = Proxmox()
        self.new = NewTemplates(self.repo, Networks(self.repo), self.proxmox, branches=lambda: BRANCHES)

    def request(self, **over):
        return {"name": "nixos-2705", "branch": "nixos-27.05", "vm_id": 9000, **over}

    def checked(self, name="nixos-2705", entry=None):
        """A draft whose check run has finished, as template_declare.py leaves it."""
        self.new.prepare(self.request(name=name))
        folder = self.repo / "ui-state" / "template-drafts" / name
        request = json.loads((folder / "request.json").read_text())
        result = {"pin": PIN, "entry": {**(entry or request["entry"]), "nixpkgs": PIN}, "eval_ok": False,
                  "checked": "2027-06-01T10:00:00+00:00", "run": "r"}
        (folder / "result.json").write_text(json.dumps(result))
        return folder


class Form(Case):
    def test_releases_marked(self):
        form = self.new.form()
        by = {b["branch"]: b for b in form["branches"]}
        self.assertEqual(list(by), BRANCHES)
        self.assertTrue(by["nixos-26.11"]["checked"])  # roles have 26.11 catalogues
        self.assertFalse(by["nixos-27.05"]["checked"])
        self.assertEqual(by["nixos-26.05"]["declared"], ["nixos-2605"])
        self.assertIsNone(form["error"])

    def test_github_unreachable(self):
        def down():
            raise RuntimeError("timed out")
        new = NewTemplates(self.repo, Networks(self.repo), self.proxmox, branches=down)
        form = new.form()
        self.assertEqual(form["branches"], [])
        self.assertIn("timed out", form["error"])

    def test_cached(self):
        calls = []
        new = NewTemplates(self.repo, Networks(self.repo), self.proxmox, branches=lambda: calls.append(1) or BRANCHES)
        new.form()
        new.form()
        self.assertEqual(calls, [1])

    def test_build_settings_say_where_they_come_from(self):
        build = self.new.form()["build"]
        self.assertEqual(build["cores"], {"value": 2, "from": "default"})
        self.assertEqual(set(build), {"cores", "memory_mb", "disk_size_gb", "disk_storage", "cloudinit_storage",
                                      "cpu_type"})

    def test_vm_id_suggested(self):
        self.assertEqual(self.new.suggest_vm_id(), 9000)  # 110 is outside the range
        new = NewTemplates(self.repo, Networks(self.repo), Proxmox([{"vmid": 9000, "name": "x"},
                                                                     {"vmid": 9001, "name": "y"}]),
                           branches=lambda: BRANCHES)
        self.assertEqual(new.suggest_vm_id(), 9002)


class Entry(Case):
    def problems(self, **over):
        with self.assertRaises(TemplateFormError) as caught:
            self.new.entry(self.request(**over))
        return " ".join(caught.exception.errors)

    def test_a_good_one(self):
        name, branch, entry = self.new.entry(self.request(build={"cores": 4, "memory_mb": ""}))
        self.assertEqual((name, branch, entry), ("nixos-2705", "nixos-27.05",
                                                 {"release": "27.05", "vm_id": 9000, "cores": 4}))

    def test_refusals(self):
        self.assertIn("isn't a name", self.problems(name="Nixos 27"))
        self.assertIn("already", self.problems(name="nixos-2605"))
        self.assertIn("release branch", self.problems(branch="nixos-unstable"))
        self.assertIn("release branch", self.problems(branch="nixos-27.05-small"))
        self.assertIn("template range", self.problems(vm_id=110))
        self.assertIn("template range", self.problems(vm_id="9000"))
        self.assertIn("isn't a build setting", self.problems(build={"vmstate": 1}))
        new = NewTemplates(self.repo, Networks(self.repo), Proxmox([{"vmid": 9000, "name": "x"}]),
                           branches=lambda: BRANCHES)
        with self.assertRaises(TemplateFormError) as caught:
            new.entry(self.request())
        self.assertIn("Proxmox has a VM 9000", " ".join(caught.exception.errors))
        self.proxmox.available = False
        self.assertIn("can't be read", self.problems())

    def test_prepare_writes_the_draft(self):
        self.new.prepare(self.request(vm_name="tpl-2705"))
        draft = self.new.draft("nixos-2705")
        self.assertEqual(draft["request"]["entry"], {"release": "27.05", "vm_id": 9000, "vm_name": "tpl-2705"})
        self.assertEqual(draft["request"]["site_from"], str((self.repo / "networks").resolve()))
        self.assertIsNone(draft["result"])
        self.assertIn("nixos-2705", [d["name"] for d in self.new.form()["drafts"]])
        self.new.discard("nixos-2705")
        self.assertIsNone(self.new.draft("nixos-2705"))


class Save(Case):
    def test_needs_the_check(self):
        self.new.prepare(self.request())
        with self.assertRaises(TemplateFormError) as caught:
            self.new.saved_text("nixos-2705")
        self.assertEqual(caught.exception.status, 409)

    def test_the_file_keeps_its_comments(self):
        self.checked()
        path, old, new = self.new.saved_text("nixos-2705")
        self.assertEqual(path, self.repo / "networks" / "site" / "templates.yaml")
        self.assertTrue(new.startswith(old.split("default:")[0]))  # the header comments
        data = yaml.safe_load(new)
        self.assertEqual(data["templates"]["nixos-2705"]["nixpkgs"]["rev"], "e" * 40)
        self.assertEqual(data["templates"]["nixos-2605"], yaml.safe_load(old)["templates"]["nixos-2605"])
        self.assertEqual(self.new.check_saved(new), [])

    def test_the_network_files_are_checked_with_it(self):
        # A host's VM ID: refused when the check is made again before saving.
        self.checked()
        draft = self.repo / "ui-state" / "template-drafts" / "nixos-2705" / "request.json"
        data = json.loads(draft.read_text())
        _, _, new = self.new.saved_text("nixos-2705")
        bad = new.replace("vm_id: 9000", "vm_id: 113")
        self.assertTrue(any("113" in p for p in self.new.check_saved(bad)), self.new.check_saved(bad))
        data["form"]["vm_id"] = 113
        draft.write_text(json.dumps(data))
        with self.assertRaises(TemplateFormError):
            self.new.saved_text("nixos-2705")


class Edit(Case):
    """F15.7: a declared template's build settings."""

    def test_set_and_put_back(self):
        path, old, new = self.new.edit_text("nixos-2605", {"cores": 4, "memory_mb": 8192})
        entry = yaml.safe_load(new)["templates"]["nixos-2605"]
        self.assertEqual((entry["cores"], entry["memory_mb"]), (4, 8192))
        self.assertTrue(new.startswith(old.split("default:")[0]))  # its comments
        path.write_text(new)
        _, _, back = self.new.edit_text("nixos-2605", {"cores": None, "memory_mb": ""})
        self.assertEqual(back, old)

    def test_what_cant_change(self):
        for key, says in (("release", "release can't be changed"), ("vm_id", "vm id isn't changed"),
                          ("nixpkgs", "update pin"), ("vm_name", "name isn't changed")):
            with self.assertRaises(TemplateFormError) as caught:
                self.new.edit_text("nixos-2605", {key: "x"})
            self.assertIn(says, " ".join(caught.exception.errors).lower(), key)
        with self.assertRaises(TemplateFormError):
            self.new.edit_text("nixos-2605", {"vmstate": 1})
        with self.assertRaises(TemplateFormError) as caught:
            self.new.edit_text("nixos-9905", {"cores": 4})
        self.assertEqual(caught.exception.status, 404)


class Script(unittest.TestCase):
    """scripts/template_declare.py, with the pin and check-eval.sh stubbed."""

    def setUp(self):
        self.root = make_repo()
        self.addCleanup(shutil.rmtree, self.root)
        self.folder = self.root / "ui-state" / "template-drafts" / "nixos-2705"
        self.folder.mkdir(parents=True)
        (self.folder / "request.json").write_text(json.dumps({
            "name": "nixos-2705", "branch": "nixos-27.05", "entry": {"release": "27.05", "vm_id": 9000},
            "site_from": str(self.root / "networks")}))

    def main(self, rc=0, pin=None):
        calls = []

        def run(argv, cwd, env, out):
            calls.append(argv)
            return rc, "ok      webserver  /nix/store/x.drv\n" + ("FAILED  gitea_runner\n        why\n" if rc else "")

        out = open("/dev/null", "w")
        self.addCleanup(out.close)
        got = template_declare.main(["x", "--draft", "nixos-2705"], root=self.root,
                                    pin=pin or (lambda branch: dict(PIN)), run=run, environ={}, out=out)
        return got, calls

    def test_pins_writes_the_draft_and_checks_it(self):
        rc, calls = self.main()
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][1:], ["--template", "nixos-2705", "--site", str(self.folder)])
        site = yaml.safe_load((self.folder / "site" / "templates.yaml").read_text())
        self.assertEqual(site["templates"]["nixos-2705"]["nixpkgs"], PIN)
        self.assertIn("nixos-2605", site["templates"])
        result = json.loads((self.folder / "result.json").read_text())
        self.assertTrue(result["eval_ok"])
        self.assertEqual((result["types_ok"], result["types_failed"]), (["webserver"], []))
        # The network files' own site/ is untouched.
        self.assertNotIn("nixos-2705", (self.root / "networks" / "site" / "templates.yaml").read_text())

    def test_a_failed_check_is_recorded(self):
        rc, _ = self.main(rc=1)
        self.assertEqual(rc, 1)
        result = json.loads((self.folder / "result.json").read_text())
        self.assertFalse(result["eval_ok"])
        self.assertEqual(result["types_failed"], ["gitea_runner"])

    def test_no_pin(self):
        def fail(branch):
            raise template_declare.template_pin.PinError("no such branch")
        rc, calls = self.main(pin=fail)
        self.assertEqual((rc, calls), (2, []))
        self.assertFalse((self.folder / "result.json").exists())


class RunAndApi(Case):
    def test_the_run_needs_a_draft(self):
        runs = Runs(self.repo, Networks(self.repo), Locks(self.repo))
        with self.assertRaises(RunError):
            runs.check("template-declare", template="nixos-2705")
        self.new.prepare(self.request())
        self.assertEqual(runs.check("template-declare", template="nixos-2705"),
                         ("scripts/template-declare.sh", {}, ["--draft", "nixos-2705"]))
        with self.assertRaises(RunError):
            runs.check("template-declare", template="../x")

    def client(self, role="admin"):
        web = self.repo / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(self.repo)
        if role != "admin":
            accounts.add("vic", "a long password here", role, "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
        client = TestClient(create_app(accounts, local_hosts(PORT), root=self.repo, web_dist=web,
                                       proxmox=self.proxmox), base_url=BASE)
        if role == "admin":
            log_in(client, accounts)
        else:
            log_in(client, accounts, name="vic", password="a long password here")
        return client

    def test_admin_only_even_to_read(self):
        self.assertEqual(self.client("operator").get("/api/templates/new").status_code, 403)

    def test_save_through_the_api(self):
        client = self.client()
        self.checked()
        response = client.put("/api/templates/new/nixos-2705", headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("nixos-2705", (self.repo / "networks" / "site" / "templates.yaml").read_text())
        self.assertIsNone(self.new.draft("nixos-2705"))
        self.assertEqual(client.put("/api/templates/new/nixos-2705", headers=ORIGIN).status_code, 404)

    def test_edit_through_the_api(self):
        client = self.client()
        response = client.put("/api/templates/nixos-2605/settings", json={"build": {"cores": 4}}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("cores: 4", (self.repo / "networks" / "site" / "templates.yaml").read_text())
        response = client.put("/api/templates/nixos-2605/settings", json={"build": {"release": "26.11"}}, headers=ORIGIN)
        self.assertEqual(response.status_code, 400)
        self.assertIn("release can't be changed", " ".join(response.json()["errors"]))
        # Checked with every network file: a value the schema refuses isn't written.
        response = client.put("/api/templates/nixos-2605/settings", json={"build": {"cores": "lots"}}, headers=ORIGIN)
        self.assertEqual(response.status_code, 422)
        self.assertIn("cores: 4", (self.repo / "networks" / "site" / "templates.yaml").read_text())
        self.assertEqual(self.client("operator").put("/api/templates/nixos-2605/settings", json={"build": {}},
                                                     headers=ORIGIN).status_code, 403)

    def test_a_bad_form_is_refused_before_any_run(self):
        response = self.client().post("/api/templates/new", json=self.request(branch="nixos-unstable"), headers=ORIGIN)
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["errors"])
        self.assertFalse((self.repo / "ui-state" / "template-drafts" / "nixos-2705").exists())


if __name__ == "__main__":
    unittest.main()
