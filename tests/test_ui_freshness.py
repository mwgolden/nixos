"""F15.9: the GitHub comparison and its cache (ui/server/freshness.py), the
cards' freshness and the navigation's badge (ui/server/template.py), and
Update pin... (ui/server/newtemplate.py). GitHub, Nix and Proxmox are faked.

    .venv/bin/python -m unittest tests.test_ui_freshness
"""

import datetime
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from fastapi.testclient import TestClient
    from test_ui_server import BASE, ORIGIN, PORT, FakeProxmox, log_in, make_accounts, make_repo
    from test_ui_template import CONFIGS, TWO_SETTINGS, make_proxmox
    from ui.server.access import local_hosts
    from ui.server.app import create_app
    from ui.server.freshness import Freshness
    from ui.server.locks import Locks
    from ui.server.networks import Networks
    from ui.server.newtemplate import NewTemplates, TemplateFormError
    from ui.server.pindrafts import PinDrafts
    from test_ui_server import SECRET
    from ui.server.template import Template
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

REV = "a" * 40
T0 = datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.timezone.utc)
COMPARE = {"ahead_by": 1, "commits": [{"commit": {"committer": {"date": "2026-12-01T10:00:00Z"}}}]}


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


class Cache(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.calls, self.down, self.clock = [], False, Clock()

        def fetch(url):
            self.calls.append(url)
            if self.down:
                raise OSError("unreachable")
            return COMPARE

        self.fresh = Freshness(self.root, fetch=fetch, now=self.clock)

    def test_read_and_kept_for_a_day(self):
        got = self.fresh.compare("nixos-26.05", REV)
        self.assertEqual((got["ahead_by"], got["behind_since"], got["error"]), (1, "2026-12-01", None))
        self.assertEqual(self.calls, [f"https://api.github.com/repos/NixOS/nixpkgs/compare/{REV}...nixos-26.05"])
        self.assertEqual(got["url"], f"https://github.com/NixOS/nixpkgs/compare/{REV}...nixos-26.05")
        self.clock.now = T0 + datetime.timedelta(hours=23)
        self.fresh.compare("nixos-26.05", REV)
        self.assertEqual(len(self.calls), 1)
        self.clock.now = T0 + datetime.timedelta(hours=25)
        self.fresh.compare("nixos-26.05", REV)
        self.assertEqual(len(self.calls), 2)
        # Kept across restarts: it's a file.
        self.assertTrue((self.root / "ui-state" / "freshness.json").exists())

    def test_github_unreachable_keeps_the_last_result(self):
        self.fresh.compare("nixos-26.05", REV)
        self.down = True
        self.clock.now = T0 + datetime.timedelta(days=2)
        got = self.fresh.compare("nixos-26.05", REV)
        self.assertEqual(got["ahead_by"], 1)  # what it last knew
        self.assertEqual(got["checked"], T0.isoformat(timespec="seconds"))  # and when
        self.assertIn("unreachable", got["error"])
        # Not asked again for 15 minutes.
        self.clock.now += datetime.timedelta(minutes=10)
        self.fresh.compare("nixos-26.05", REV)
        self.assertEqual(len(self.calls), 2)
        self.down = False
        self.clock.now += datetime.timedelta(minutes=10)
        self.assertIsNone(self.fresh.compare("nixos-26.05", REV)["error"])

    def test_more_than_the_list_holds(self):
        # GitHub lists the newest 250: their first isn't when the pin fell behind.
        fresh = Freshness(self.root, fetch=lambda url: {"ahead_by": 6131, "commits": [
            {"commit": {"committer": {"date": "2026-12-12T00:00:00Z"}}}] * 250}, now=self.clock)
        got = fresh.compare("nixos-26.05", REV)
        self.assertEqual((got["ahead_by"], got["behind_since"]), (6131, None))

    def test_never_read(self):
        self.down = True
        got = self.fresh.compare("nixos-26.05", REV)
        self.assertIsNone(got["ahead_by"])
        self.assertIn("unreachable", got["error"])

    def test_only_a_branch_and_a_commit(self):
        got = self.fresh.compare("main; rm", REV)
        self.assertEqual(self.calls, [])
        self.assertTrue(got["error"])


class Cards(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "plugins").symlink_to(ROOT / "plugins")

    def template(self, notes):
        vms = [{"vmid": 110, "name": "nixos-template", "template": 1},
               {"vmid": 304, "name": "ws", "tags": "nixlab;net-lab;tpl-nixos-2605"}]
        configs = {**CONFIGS, 304: {"description": notes}}
        proxmox, _ = make_proxmox(self.repo, vms, configs=configs)

        class Fake:
            def compare(self, branch, rev):
                return {"ahead_by": 3, "behind_since": "2026-11-01", "url": "u", "checked": "c", "error": None}

        return Template(self.repo, TWO_SETTINGS, proxmox, Locks(self.repo), network_configs=lambda: {},
                        freshness=Fake(), today=lambda: datetime.date(2026, 12, 22))

    def test_card_and_badge(self):
        template = self.template(f"nixpkgs: template=nixos-2605 release=26.05 rev={'c' * 40}")
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            old, new = template.status()["templates"]
        fresh = old["freshness"]
        self.assertEqual((fresh["ahead_by"], fresh["days_behind"], fresh["eol_days"]), (3, 51, 9))
        self.assertEqual(fresh["hosts_behind"], ["lab.ws"])
        self.assertIn("move its hosts to nixos-2611", " ".join(fresh["reasons"]))
        badge = template.attention()
        self.assertEqual(badge["count"], 2)  # 26.05 ends soon; 26.11's pin is behind too
        self.assertEqual([t["name"] for t in badge["templates"]], ["nixos-2605", "nixos-2611"])

    def test_a_host_on_its_channel_isnt_on_the_pin(self):
        template = self.template(f"nixpkgs: template=nixos-2605 release=26.05 rev=channel:{'a' * 40}")
        with unittest.mock.patch.object(Template, "prerequisites", return_value={"ok": True, "items": []}):
            old = template.status()["templates"][0]
        self.assertEqual(old["freshness"]["hosts_behind"], ["lab.ws"])


NEW_PIN = {"branch": "nixos-26.05", "rev": "e" * 40, "narHash": "sha256-" + "B" * 43 + "=", "date": "2026-12-21"}


class UpdatePin(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.calls = []
        self.new = NewTemplates(self.repo, Networks(self.repo), FakeProxmox(),
                                pin=lambda branch: self.calls.append(branch) or dict(NEW_PIN))

    def test_pin_then_save(self):
        got = self.new.new_pin("nixos-2605")
        self.assertEqual(self.calls, ["nixos-26.05"])
        self.assertFalse(got["unchanged"])
        self.assertEqual(got["old"]["rev"], "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49")
        self.assertIn(f"compare/cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49...{'e' * 40}", got["compare_url"])
        path, old, new, block = self.new.pin_text("nixos-2605")
        self.assertEqual(yaml.safe_load(new)["templates"]["nixos-2605"]["nixpkgs"], NEW_PIN)
        self.assertTrue(new.startswith(old.split("default:")[0]))  # its comments
        self.assertEqual(self.new.check_saved(new), [])

    def test_needs_a_pin_first(self):
        with self.assertRaises(TemplateFormError):
            self.new.pin_text("nixos-2605")
        with self.assertRaises(TemplateFormError) as caught:
            self.new.new_pin("nixos-9905")
        self.assertEqual(caught.exception.status, 404)

    def test_unchanged(self):
        new = NewTemplates(self.repo, Networks(self.repo), FakeProxmox(), pin=lambda branch: dict(
            NEW_PIN, rev="cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49"))
        self.assertTrue(new.new_pin("nixos-2605")["unchanged"])
        with self.assertRaises(TemplateFormError):
            new.pin_text("nixos-2605")

    def test_through_the_api(self):
        web = self.repo / "web"
        web.mkdir()
        (web / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(self.repo)
        app = create_app(accounts, local_hosts(PORT), root=self.repo, web_dist=web, proxmox=FakeProxmox())
        client = TestClient(app, base_url=BASE)
        log_in(client, accounts)
        # The app's NewTemplates took its pin function when it was made: stand in for new_pin.
        with unittest.mock.patch.object(NewTemplates, "new_pin", lambda self, name: (
                self.pending_pins.__setitem__(name, dict(NEW_PIN)) or {"new": NEW_PIN})):
            self.assertEqual(client.post("/api/templates/nixos-2605/pin", headers=ORIGIN).status_code, 200)
        response = client.put("/api/templates/nixos-2605/pin", headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("e" * 40, (self.repo / "networks" / "site" / "templates.yaml").read_text())
        self.assertEqual(client.put("/api/templates/nixos-2605/pin", headers=ORIGIN).status_code, 409)
        # The badge, without reaching GitHub.
        with unittest.mock.patch.object(Freshness, "compare", return_value={"ahead_by": 0}) as compare:
            badge = client.get("/api/templates-attention")
        self.assertEqual(badge.status_code, 200)
        self.assertTrue(compare.called)


OLD_PIN = {"branch": "nixos-26.05", "rev": "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49",
           "narHash": "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk=", "date": "2026-09-18"}


def pin_draft(**changes):
    draft = {"template": "nixos-2605", "from": dict(OLD_PIN), "to": dict(NEW_PIN),
             "compare_url": "https://example.invalid/not-used", "found": "2026-12-22T06:30:00+00:00",
             "checked": "2026-12-22T06:30:00+00:00", "ahead_by": 6162}
    draft.update(changes)
    return draft


class PinDraftReview(unittest.TestCase):
    """F17.4: the daily check's drafts on the cards; Review fills in Update
    pin... from one; saving or dismissing removes it."""

    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.drafts_dir = self.repo / "pin-drafts"
        self.new = NewTemplates(self.repo, Networks(self.repo), FakeProxmox(), pin=lambda branch: self.fail("no Nix"))

    def write(self, draft, name="nixos-2605"):
        self.drafts_dir.mkdir(exist_ok=True)
        (self.drafts_dir / f"{name}.json").write_text(json.dumps(draft))

    def test_review_fills_in_the_pin(self):
        got = self.new.draft_pin("nixos-2605", pin_draft())
        self.assertEqual((got["old"], got["new"], got["unchanged"]), (OLD_PIN, NEW_PIN, False))
        self.assertEqual(got["compare_url"], f"https://github.com/NixOS/nixpkgs/compare/{OLD_PIN['rev']}...{'e' * 40}")
        self.assertEqual(got["draft"]["ahead_by"], 6162)
        path, old, new, block = self.new.pin_text("nixos-2605")
        self.assertEqual(block, NEW_PIN)
        self.assertEqual(self.new.check_saved(new), [])

    def test_review_refuses(self):
        cases = [("nixos-2605", None, 404), ("nixos-9905", pin_draft(), 404),
                 ("nixos-2605", pin_draft(to={"branch": "nixos-26.05", "rev": "e" * 40}), 409),
                 ("nixos-2605", pin_draft(to=dict(NEW_PIN, branch="nixos-26.11")), 409),
                 ("nixos-2605", pin_draft(to=dict(NEW_PIN, rev="../x")), 409)]
        for name, draft, status in cases:
            with self.subTest(name=name, draft=draft), self.assertRaises(TemplateFormError) as caught:
                self.new.draft_pin(name, draft)
            self.assertEqual(caught.exception.status, status)
        self.assertEqual(self.new.pending_pins, {})

    def client(self, role="admin"):
        web = self.repo / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(self.repo)
        if role != "admin":
            accounts.add(role, "a long password here", role, SECRET)
        drafts = PinDrafts(self.repo, directory=self.drafts_dir)
        client = TestClient(create_app(accounts, local_hosts(PORT), root=self.repo, web_dist=web,
                                       proxmox=FakeProxmox(), pin_drafts=drafts), base_url=BASE)
        log_in(client, accounts, **({} if role == "admin" else {"name": role, "password": "a long password here"}))
        return client

    def cards(self, client):
        with unittest.mock.patch.object(Freshness, "compare", return_value={"ahead_by": 0}):
            response = client.get("/api/templates")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        return data, {c["name"]: c for c in data["templates"]}

    def test_on_the_card_then_reviewed_and_saved(self):
        self.write(pin_draft())
        client = self.client()
        data, cards = self.cards(client)
        self.assertIsNone(data["pin_draft_error"])
        self.assertEqual(cards["nixos-2605"]["pin_draft"]["to"], NEW_PIN)
        self.assertEqual(cards["nixos-2605"]["pin_draft"]["ahead_by"], 6162)
        self.assertNotIn("template", cards["nixos-2605"]["pin_draft"])
        self.assertTrue(all(c["pin_draft"] is None for n, c in cards.items() if n != "nixos-2605"))
        review = client.post("/api/templates/nixos-2605/pin-draft", headers=ORIGIN)
        self.assertEqual(review.status_code, 200, review.text)
        self.assertEqual(review.json()["new"], NEW_PIN)
        saved = client.put("/api/templates/nixos-2605/pin", headers=ORIGIN)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertIn("e" * 40, (self.repo / "networks" / "site" / "templates.yaml").read_text())
        self.assertFalse((self.drafts_dir / "nixos-2605.json").exists())
        self.assertIsNone(self.cards(client)[1]["nixos-2605"]["pin_draft"])

    def test_saving_another_pin_removes_the_draft(self):
        self.write(pin_draft())
        client = self.client()
        with unittest.mock.patch.object(NewTemplates, "new_pin", lambda self, name: (
                self.pending_pins.__setitem__(name, dict(NEW_PIN, rev="f" * 40)) or {"new": NEW_PIN})):
            self.assertEqual(client.post("/api/templates/nixos-2605/pin", headers=ORIGIN).status_code, 200)
        self.assertEqual(client.put("/api/templates/nixos-2605/pin", headers=ORIGIN).status_code, 200)
        self.assertFalse((self.drafts_dir / "nixos-2605.json").exists())

    def test_dismiss(self):
        self.write(pin_draft())
        client = self.client()
        response = client.delete("/api/templates/nixos-2605/pin-draft", headers=ORIGIN)
        self.assertEqual(response.json(), {"name": "nixos-2605", "removed": True})
        self.assertFalse((self.drafts_dir / "nixos-2605.json").exists())
        self.assertEqual(client.delete("/api/templates/nixos-2605/pin-draft", headers=ORIGIN).json()["removed"], False)
        self.assertEqual(client.post("/api/templates/nixos-2605/pin-draft", headers=ORIGIN).status_code, 404)
        self.assertEqual(client.delete("/api/templates/Bad..Name/pin-draft", headers=ORIGIN).status_code, 400)

    def test_a_draft_whose_pin_moved_isnt_shown(self):
        self.write(pin_draft(**{"from": dict(OLD_PIN, rev="d" * 40)}))
        client = self.client()
        self.assertIsNone(self.cards(client)[1]["nixos-2605"]["pin_draft"])
        self.assertFalse((self.drafts_dir / "nixos-2605.json").exists())
        self.assertEqual(client.post("/api/templates/nixos-2605/pin-draft", headers=ORIGIN).status_code, 404)

    def test_admin_only(self):
        self.write(pin_draft())
        for role in ("operator", "viewer"):
            client = self.client(role)
            with self.subTest(role=role):
                self.assertIsNotNone(self.cards(client)[1]["nixos-2605"]["pin_draft"])  # seen, not acted on
                self.assertEqual(client.post("/api/templates/nixos-2605/pin-draft", headers=ORIGIN).status_code, 403)
                self.assertEqual(client.delete("/api/templates/nixos-2605/pin-draft", headers=ORIGIN).status_code, 403)
        self.assertTrue((self.drafts_dir / "nixos-2605.json").exists())


if __name__ == "__main__":
    unittest.main()
