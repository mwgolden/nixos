"""Tests for the web app's server (ui/server).

    .venv/bin/python -m unittest discover -s tests

Each test runs against a temporary copy of a repository, with the fixture
networks, so the real networks/ are never read or changed.
"""

import ipaddress
import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient
    from ui.server import totp
    from ui.server.access import Logins, Sessions, local_hosts
    from ui.server.users import Accounts
    from ui.server.app import create_app
    from ui.server.networks import Networks
    from ui.server.proxmox import Proxmox, read_env_file, token_secret
except ImportError as err:  # the UI's libraries aren't installed
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

PASSWORD = "a long test password"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PORT = 8470
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": BASE}


def ask_again(test):
    """Sessions whose login code doesn't count (access.LOGIN_STEPS_UP off),
    for the tests of asking again."""
    patcher = unittest.mock.patch("ui.server.access.LOGIN_STEPS_UP", False)
    patcher.start()
    test.addCleanup(patcher.stop)


def make_accounts(repo):
    """An admin account, admin / PASSWORD, with TOTP secret SECRET."""
    accounts = Accounts(pathlib.Path(repo) / "ui-state" / "users.json")
    if "admin" not in accounts.names():
        accounts.add("admin", PASSWORD, "admin", SECRET)
    return accounts


def log_in(client, accounts, name="admin", password=PASSWORD, code=None):
    """Logs in with the current code. Each code can be used once, so the
    account's record of the last one is cleared first."""
    accounts._change(lambda data: data["users"].get(name, {}).__setitem__("totp_last_step", -1))
    code = code or totp.code_at(SECRET, totp.step_at())
    return client.post("/api/login", json={"name": name, "password": password, "code": code}, headers=ORIGIN)


def make_repo():
    tmp = pathlib.Path(tempfile.mkdtemp())
    shutil.copytree(FIXTURES, tmp / "networks")
    (tmp / "proxmox").mkdir()
    (tmp / "plugins").symlink_to(ROOT / "plugins")
    return tmp


class SettingsTest(unittest.TestCase):
    """The UI reads the playbooks' settings through nixlab_settings (F3.4)."""

    def setUp(self):
        self.root = make_repo()
        self.addCleanup(shutil.rmtree, self.root)

    def test_the_site_files_give_the_proxmox_names(self):
        from ui.server.networks import settings
        got = settings(self.root, self.root / "networks")
        self.assertEqual(got["errors"], [])
        self.assertEqual((got["names"]["proxmox_api_host"], got["names"]["proxmox_node"]), ("proxmox.home.lan", "com"))
        self.assertEqual(got["values"]["template_build"]["address"], "192.168.1.10")

    def test_no_site_files_is_a_problem(self):
        from ui.server.networks import Networks
        shutil.rmtree(self.root / "networks" / "site")
        problems = " ".join(Networks(self.root).vars.errors)
        self.assertIn("site/proxmox.yaml is missing", problems)

    def test_site_files_win_and_problems_reach_the_editor(self):
        from ui.server.networks import Networks
        site = self.root / "networks" / "site"
        (site / "templates.yaml").unlink()
        (site / "proxmox.yaml").write_text("api_host: pve.example\nnode: pve1\n")
        networks = Networks(self.root)
        self.assertEqual(networks.vars["proxmox_api_host"], "pve.example")
        problems = " ".join(networks.vars.errors)
        self.assertIn("site/proxmox.yaml: template_build.address is required", problems)
        self.assertIn("site/templates.yaml is missing", problems)


class LiveSettingsTest(unittest.TestCase):
    """The UI's settings follow the selected release and saved site files (F4.2)."""

    def setUp(self):
        self.root = make_repo()
        self.addCleanup(shutil.rmtree, self.root)

    def site(self, folder, host):
        (folder / "site").mkdir(parents=True, exist_ok=True)
        (folder / "site" / "proxmox.yaml").write_text(
            f"api_host: {host}\nnode: pve1\ntemplate_build: {{address: 10.0.0.10, gateway: 10.0.0.1}}\n")
        (folder / "site" / "templates.yaml").write_text(yaml.safe_dump({"default": "t", "templates": {"t": {
            "release": "26.05", "vm_id": 110, "nixpkgs": {
                "branch": "nixos-26.05", "rev": "cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49",
                "narHash": "sha256-cFTsMQz8Hzn8MT49oaeLSHg62tE86NykugCWkeM2ypk=", "date": "2026-09-18"}}}}))

    def test_follows_the_selected_release(self):
        from ui.server.networks import LiveSettings, selected_dir
        live = LiveSettings(self.root, lambda: selected_dir(self.root))
        self.assertEqual(live["proxmox_api_host"], "proxmox.home.lan")  # the branch's site files
        release = self.root / "releases" / "r1"
        shutil.copytree(self.root / "networks", release)
        self.site(release, "pve-release.example")
        (self.root / "releases" / "selected").symlink_to("r1")
        self.assertEqual(live["proxmox_api_host"], "pve-release.example")
        self.assertEqual(live.errors, [])
        self.assertEqual(live.default_template()["vm_id"], 110)

    def test_default_template_for_the_template_page(self):
        from ui.server.networks import LiveSettings, selected_dir
        from ui.server.template import Template
        live = LiveSettings(self.root, lambda: selected_dir(self.root))
        template = Template(self.root, live, proxmox=None, locks=None)

        def default():
            name, known = template.declared()
            return known[name]["vm_id"], known[name]["vm_name"]

        self.assertEqual(default(), (110, "nixos-template"))  # the fixture's site files
        self.site(self.root / "networks", "pve.example")
        tpl = yaml.safe_load((self.root / "networks" / "site" / "templates.yaml").read_text())
        tpl["templates"]["t"]["vm_id"] = 9000
        (self.root / "networks" / "site" / "templates.yaml").write_text(yaml.safe_dump(tpl))
        self.assertEqual(default(), (9000, "t"))

    def test_follows_a_saved_site_file(self):
        from ui.server.networks import Networks
        networks = Networks(self.root)
        self.assertEqual(networks.vars["proxmox_api_host"], "proxmox.home.lan")
        self.site(self.root / "networks", "pve-branch.example")
        self.assertEqual(networks.vars["proxmox_api_host"], "pve-branch.example")


class FakeProxmox:
    """Stands in for ui.server.proxmox.Proxmox, so no test reaches a real
    Proxmox. Fixture VMs: home.webserver (111) and lab.router (113)."""

    def __init__(self):
        self.available = True
        self.calls = []

    def vms(self, refresh=False):
        self.calls.append(refresh)
        if not self.available:
            return {"available": False, "error": "Couldn't read Proxmox: down", "age": 0, "vms": []}
        return {"available": True, "error": None, "age": 0, "vms": [
            {"vmid": 111, "name": "webserver", "status": "running"},
            {"vmid": 113, "name": "router", "status": "stopped", "tags": "nixlab;net-lab;tpl-nixos-2605;type-router"},
            {"vmid": 112, "name": "someone-else", "status": "running"},  # ID matches, name doesn't
        ]}


class UiTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        self.web = self.repo / "web"
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html><title>nixlab</title>")
        self.proxmox = FakeProxmox()
        self.accounts = make_accounts(self.repo)
        app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=self.web, proxmox=self.proxmox)
        self.client = TestClient(app, base_url=BASE)

    def sign_in(self):
        response = log_in(self.client, self.accounts)
        self.assertEqual(response.status_code, 200, response.text)
        return response


class Access(UiTestCase):
    def test_signed_out(self):
        self.assertEqual(self.client.get("/api/networks").status_code, 401)
        self.assertEqual(self.client.get("/").status_code, 200)  # the page, with its login form
        self.assertEqual(self.client.get("/api/session").json(), {"signed_in": False, "accounts": True})

    def test_login_sets_a_session_cookie(self):
        response = self.sign_in()
        cookie = response.headers["set-cookie"]
        self.assertIn(f"nixlab_session_{PORT}=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertNotIn("Secure", cookie)
        self.assertEqual(self.client.get("/api/networks").status_code, 200)
        state = self.client.get("/api/session").json()
        self.assertEqual((state["signed_in"], state["user"], state["role"]), (True, "admin", "admin"))

    def test_wrong_password_or_code(self):
        self.assertEqual(log_in(self.client, self.accounts, password="not the password").status_code, 401)
        self.assertEqual(log_in(self.client, self.accounts, code="000000").status_code, 401)
        self.assertEqual(log_in(self.client, self.accounts, name="nobody").status_code, 401)
        self.assertEqual(self.client.get("/api/networks").status_code, 401)

    def test_a_code_works_once(self):
        self.sign_in()
        code = totp.code_at(SECRET, totp.step_at())
        again = self.client.post("/api/login", json={"name": "admin", "password": PASSWORD, "code": code},
                                 headers=ORIGIN)
        self.assertEqual(again.status_code, 401)

    def test_logout(self):
        self.sign_in()
        self.assertEqual(self.client.post("/api/logout", headers=ORIGIN).status_code, 200)
        self.assertEqual(self.client.get("/api/networks").status_code, 401)

    def test_no_accounts_yet(self):
        self.accounts.remove("admin")
        self.assertEqual(self.client.get("/api/session").json(), {"signed_in": False, "accounts": False})

    def test_logins_are_logged_without_secrets(self):
        log_in(self.client, self.accounts, password="not the password")
        self.sign_in()
        lines = (self.repo / "ui-state" / "logins.log").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn('"why": "password"', lines[0])
        self.assertIn('"ok": true', lines[1])
        self.assertNotIn(PASSWORD, "".join(lines))

    def test_login_needs_our_origin(self):
        code = totp.code_at(SECRET, totp.step_at())
        response = self.client.post("/api/login", json={"name": "admin", "password": PASSWORD, "code": code})
        self.assertEqual(response.status_code, 403)

    def test_foreign_host_is_refused(self):
        # DNS rebinding: the browser sends the attacker's name as Host.
        self.sign_in()
        response = self.client.get("/api/networks", headers={"Host": f"evil.example:{PORT}"})
        self.assertEqual(response.status_code, 421)
        response = self.client.get("/api/networks", headers={"Host": "127.0.0.1:9999"})
        self.assertEqual(response.status_code, 421)

    def test_localhost_name_is_accepted(self):
        self.sign_in()
        response = self.client.get("/api/networks", headers={"Host": f"localhost:{PORT}"})
        self.assertEqual(response.status_code, 200)

    def test_changes_need_our_origin(self):
        self.sign_in()
        body = {"name": "lab", "text": "network: {}\n"}
        self.assertEqual(self.client.post("/api/validate", json=body).status_code, 403)
        response = self.client.post("/api/validate", json=body,
                                    headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.post("/api/validate", json=body, headers=ORIGIN).status_code, 200)


class SessionsAndDelays(unittest.TestCase):
    def test_idle_and_longest(self):
        now = [1000.0]
        sessions = Sessions(idle=60, longest=300, clock=lambda: now[0])
        sid = sessions.create("admin", "admin")
        now[0] += 50
        self.assertIsNotNone(sessions.get(sid))      # seen again: idle restarts
        now[0] += 50
        self.assertIsNotNone(sessions.get(sid))
        now[0] += 61
        self.assertIsNone(sessions.get(sid))         # idle too long
        sid = sessions.create("admin", "admin")
        for _ in range(7):
            now[0] += 50
            sessions.get(sid)
        self.assertIsNone(sessions.get(sid))         # past the longest, however busy

    def test_end_user(self):
        sessions = Sessions()
        a, b = sessions.create("admin", "admin"), sessions.create("bob", "viewer")
        sessions.end_user("admin")
        self.assertIsNone(sessions.get(a))
        self.assertIsNotNone(sessions.get(b))
        self.assertEqual([s["user"] for s in sessions.of()], ["bob"])

    def test_growing_delays(self):
        now = [1000.0]
        logins = Logins(clock=lambda: now[0])
        for _ in range(3):
            self.assertEqual(logins.wait("admin", "1.2.3.4"), 0)
            logins.failed("admin", "1.2.3.4", "password")
        self.assertEqual(logins.wait("admin", "1.2.3.4"), 1)
        self.assertEqual(logins.wait("admin", "5.6.7.8"), 1)    # per name
        self.assertEqual(logins.wait("bob", "1.2.3.4"), 1)      # per address
        self.assertEqual(logins.wait("bob", "5.6.7.8"), 0)
        now[0] += 2
        logins.failed("admin", "1.2.3.4", "password")
        self.assertEqual(logins.wait("admin", "1.2.3.4"), 2)
        for _ in range(20):
            logins.failed("admin", "1.2.3.4", "password")
        self.assertEqual(logins.wait("admin", "1.2.3.4"), Logins.LONGEST_WAIT)
        logins.succeeded("admin", "1.2.3.4")
        self.assertEqual(logins.wait("admin", "1.2.3.4"), 0)

    def test_login_is_refused_while_waiting(self):
        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo)
        (repo / "web").mkdir()
        (repo / "web" / "index.html").write_text("<!doctype html>")
        accounts = make_accounts(repo)
        app = create_app(accounts, local_hosts(PORT), root=repo, web_dist=repo / "web", proxmox=FakeProxmox())
        client = TestClient(app, base_url=BASE)
        for _ in range(3):
            log_in(client, accounts, password="not the password")
        response = log_in(client, accounts)
        self.assertEqual(response.status_code, 429)
        self.assertIn("Try again in", response.json()["detail"])

class NetworksApi(UiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_lists_fixture_networks(self):
        data = self.client.get("/api/networks").json()
        self.assertTrue(data["valid"])
        self.assertEqual([n["name"] for n in data["networks"]], ["home", "lab"])
        lab = data["networks"][1]
        self.assertEqual(lab["type"], "isolated")
        self.assertEqual(lab["upstream"], "home")
        self.assertIn({"name": "router", "type": "router", "vm_id": 113, "ip": "10.1.0.1"}, lab["hosts"])
        self.assertEqual(lab["errors"], [])

    def test_errors_go_to_their_file(self):
        path = self.repo / "networks" / "lab.yaml"
        path.write_text(path.read_text().replace("name: lab", "name: wrong", 1))
        data = self.client.get("/api/networks").json()
        by = {n["name"]: n for n in data["networks"]}
        self.assertFalse(data["valid"])
        self.assertFalse(by["lab"]["valid"])
        self.assertTrue(any("network.name must be 'lab'" in e for e in by["lab"]["errors"]))
        self.assertTrue(by["home"]["valid"])

    def test_broken_yaml_is_reported_not_raised(self):
        (self.repo / "networks" / "broken.yaml").write_text("network: [\n")
        data = self.client.get("/api/networks").json()
        broken = next(n for n in data["networks"] if n["name"] == "broken")
        self.assertIn("is not valid YAML", broken["errors"][0])
        self.assertEqual(broken["hosts"], [])

    def test_read_network(self):
        data = self.client.get("/api/networks/lab").json()
        self.assertEqual(data["text"], (self.repo / "networks" / "lab.yaml").read_text())
        self.assertTrue(data["valid"])

    def test_read_missing_and_bad_names(self):
        self.assertEqual(self.client.get("/api/networks/nope").status_code, 404)
        for path in ("/api/networks/..%2Fproxmox%2Fvars", "/api/networks/..", "/api/networks/.hidden"):
            response = self.client.get(path)
            self.assertIn(response.status_code, (400, 404), path)
            self.assertNotIn("template_vm_id", response.text)
        self.assertEqual(self.client.get("/api/networks/Lab").status_code, 400)

    def test_validate_unsaved_text_writes_nothing(self):
        path = self.repo / "networks" / "lab.yaml"
        before = path.read_text()
        text = before.replace("vm_id: 113", "vm_id: 111", 1)  # home.webserver's ID
        data = self.client.post("/api/validate", json={"name": "lab", "text": text},
                                headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertTrue(any("111" in e for e in data["errors"] + data["other_errors"]))
        self.assertEqual(path.read_text(), before)

    def test_validate_checks_template_names_against_the_site(self):
        # docs/plans/completed/NIXOS-TEMPLATES.md, 3.3: template: names one in site/templates.yaml.
        path = self.repo / "networks" / "lab.yaml"
        text = path.read_text().replace("network:\n", "network:\n  template: nixos-2611\n", 1)
        data = self.client.post("/api/validate", json={"name": "lab", "text": text}, headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertTrue(any("'nixos-2611' isn't a template in site/templates.yaml" in e and "nixos-2605" in e
                            for e in data["errors"]), data["errors"])
        text = text.replace("template: nixos-2611", "template: nixos-2605")
        data = self.client.post("/api/validate", json={"name": "lab", "text": text}, headers=ORIGIN).json()
        self.assertTrue(data["valid"], data["errors"])

    def test_validate_warns_when_a_hosts_template_changes(self):
        # F6.3: the editor says a host needs a move before the save.
        site = self.repo / "networks" / "site" / "templates.yaml"
        data = yaml.safe_load(site.read_text())
        data["templates"]["nixos-2611"] = dict(data["templates"]["nixos-2605"], release="26.11", vm_id=9011,
                                               vm_name="nixos-2611",
                                               nixpkgs=dict(data["templates"]["nixos-2605"]["nixpkgs"],
                                                            branch="nixos-26.11"))
        site.write_text(yaml.safe_dump(data))
        path = self.repo / "networks" / "lab.yaml"
        text = path.read_text().replace("network:\n", "network:\n  template: nixos-2611\n", 1)
        result = self.client.post("/api/validate", json={"name": "lab", "text": text}, headers=ORIGIN).json()
        self.assertTrue(result["valid"], result)
        moved = [w for w in result["warnings"] if "its template changes from nixos-2605 to nixos-2611" in w]
        self.assertTrue(moved, result["warnings"])
        self.assertTrue(all(w.startswith("host lab.") for w in moved))
        # F15.2: the same, as data for the review; the review hides the
        # warnings that start "host <id>: its template changes".
        changes = result["template_changes"]
        self.assertEqual(len(changes), len(moved))
        self.assertTrue(all(c["old"] == "nixos-2605" and c["new"] == "nixos-2611" for c in changes))
        self.assertTrue(all(any(w.startswith(f"host {c['host']}: its template changes") for w in moved)
                            for c in changes))
        # A host naming its own template keeps it, so it isn't listed.
        kept = text.replace("  - name: router\n", "  - name: router\n    template: nixos-2605\n", 1)
        self.assertIn("template: nixos-2605", kept)
        again = self.client.post("/api/validate", json={"name": "lab", "text": kept}, headers=ORIGIN).json()
        self.assertEqual([c["host"] for c in again["template_changes"]],
                         [c["host"] for c in changes if c["host"] != "lab.router"])
        self.assertEqual(self.client.get("/api/schema").json()["templates"],
                         [{"name": "nixos-2605", "release": "26.05"}, {"name": "nixos-2611", "release": "26.11"}])

    def test_schema_has_network_blocks(self):
        # The DMZ's form (docs/plans/NETWORK-FEATURES-UI.md, N1.1); the VPN's is the router's settings.
        schema = self.client.get("/api/schema").json()
        self.assertEqual(set(schema["network"]["dmz"]["properties"]), {"bridge", "cidr", "gateway", "dhcp", "reserved"})
        self.assertIn("peers", schema["settings"]["router"]["properties"]["vpn"]["properties"])

    OTHER = """network:
  name: other
  type: isolated
  bridge: vmbr2
  cidr: 10.7.0.0/24
  dmz: {bridge: vmbr3, cidr: 10.1.1.0/24, gateway: 10.1.1.1}
hosts:
  - name: other-router
    type: router
    wan_ip: 192.168.1.77
    expose: []
    settings:
      vpn:
        cidr: 10.201.0.0/24
        port: 51821
        peers:
          - {name: laptop, ip: 10.201.0.2}
  - name: game
    type: webserver
    expose:
      - {port: 51820, proto: udp}
"""

    def test_suggest_dmz(self):
        # docs/plans/NETWORK-FEATURES-UI.md, N1.2: a bridge and a /24 no file
        # uses, the /24 after the LAN's first. Another network has vmbr2, vmbr3
        # and 10.1.1.0/24.
        (self.repo / "networks" / "other.yaml").write_text(self.OTHER)
        got = self.client.post("/api/networks/lab/dmz/suggest", json={}, headers=ORIGIN).json()
        self.assertEqual(got, {"bridge": "vmbr4", "cidr": "10.1.2.0/24", "gateway": "10.1.2.1",
                               "dhcp_start": "10.1.2.100", "dhcp_end": "10.1.2.199"})
        # The page's draft counts instead of the file: here it already has a DMZ there.
        text = (self.repo / "networks" / "lab.yaml").read_text()
        draft = text.replace("  upstream: home\n", "  upstream: home\n  dmz: {bridge: vmbr4, cidr: 10.1.2.0/24, gateway: 10.1.2.1}\n", 1)
        self.assertNotEqual(draft, text)
        got = self.client.post("/api/networks/lab/dmz/suggest", json={"text": draft}, headers=ORIGIN).json()
        self.assertEqual((got["bridge"], got["cidr"]), ("vmbr5", "10.1.3.0/24"))
        # Home networks have no DMZ.
        self.assertEqual(self.client.post("/api/networks/home/dmz/suggest", json={}, headers=ORIGIN).status_code, 404)
        self.assertEqual(self.client.post("/api/networks/nothere/dmz/suggest", json={}, headers=ORIGIN).status_code, 404)

    def test_suggest_vpn(self):
        (self.repo / "networks" / "other.yaml").write_text(self.OTHER)
        # lab is in 10.1, but 10.201.0.0/24 is other's VPN.
        got = self.client.post("/api/networks/lab/vpn/suggest", json={}, headers=ORIGIN).json()
        self.assertEqual(got, {"cidr": "10.200.0.0/24", "port": 51820, "endpoint": "192.168.1.13",
                               "peer_ip": "10.200.0.2", "exists": False})
        # A router with a VPN: its own subnet and port, and the next free peer address.
        got = self.client.post("/api/networks/other/vpn/suggest", json={}, headers=ORIGIN).json()
        self.assertEqual(got, {"cidr": "10.201.0.0/24", "port": 51821, "endpoint": "192.168.1.77",
                               "peer_ip": "10.201.0.3", "exists": True})
        # Without its VPN, other's router forwards UDP 51820 already: the next port.
        draft = self.OTHER.replace("      vpn:", "      old_vpn:")
        got = self.client.post("/api/networks/other/vpn/suggest", json={"text": draft}, headers=ORIGIN).json()
        self.assertEqual((got["port"], got["exists"]), (51821, False))
        self.assertEqual(self.client.post("/api/networks/home/vpn/suggest", json={}, headers=ORIGIN).status_code, 404)

    def test_new_network_with_a_dmz(self):
        # N5.2: the suggestion has a DMZ apart from everything, and the file it makes passes the checks.
        self.sign_in()
        s = self.client.get("/api/new-network/suggest?type=isolated").json()
        self.assertEqual((s["cidr"], s["dmz_cidr"], s["dmz_gateway"]), ("10.2.0.0/24", "10.2.1.0/24", "10.2.1.1"))
        self.assertNotEqual(s["dmz_bridge"], s["bridge"])
        body = {"name": "spare", **{k: s[k] for k in ("type", "bridge", "cidr", "gateway", "nameserver", "upstream", "dhcp_start",
                                                      "dhcp_end", "wan_ip", "router_vm_id", "dmz_bridge", "dmz_cidr", "dmz_gateway")}}
        check = self.client.post("/api/new-network", json={**body, "dry_run": True}, headers=ORIGIN).json()
        self.assertTrue(check["valid"], check)
        self.assertIn(f"  dmz:\n    bridge: {s['dmz_bridge']}\n    cidr: 10.2.1.0/24\n    gateway: 10.2.1.1\n", check["text"])
        # Without one, no dmz: block.
        plain = self.client.post("/api/new-network", json={**body, "dmz_bridge": "", "dmz_cidr": "", "dmz_gateway": "",
                                                            "dry_run": True}, headers=ORIGIN).json()
        self.assertNotIn("dmz", plain["text"])

    def test_new_network_avoids_vpn_subnets(self):
        from ui.server.networks import Networks
        (self.repo / "networks" / "other.yaml").write_text(self.OTHER)
        nets = Networks(self.repo)
        self.assertIn(ipaddress.ip_network("10.201.0.0/24"), nets._used_subnets(nets._configs()))
        self.assertIn(ipaddress.ip_network("10.1.1.0/24"), nets._used_subnets(nets._configs()))

    def test_unchanged_file_has_no_template_changes(self):
        text = (self.repo / "networks" / "lab.yaml").read_text()
        result = self.client.post("/api/validate", json={"name": "lab", "text": text}, headers=ORIGIN).json()
        self.assertEqual(result["template_changes"], [])

    def test_validate_new_file(self):
        data = self.client.post("/api/validate", json={"name": "fresh", "text": "network:\n  name: fresh\n"},
                                headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertFalse((self.repo / "networks" / "fresh.yaml").exists())

    def test_unknown_api_path(self):
        self.assertEqual(self.client.get("/api/nothing").status_code, 404)


class DiagramApi(UiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_hosts_with_state(self):
        data = self.client.get("/api/networks/lab/diagram").json()
        self.assertTrue(data["deployed_known"])
        self.assertTrue(data["proxmox"]["available"])
        hosts = {h["name"]: h for h in data["hosts"]}
        self.assertEqual(hosts["router"]["deployed"], True)
        self.assertEqual(hosts["router"]["status"], "stopped")
        self.assertEqual(hosts["router"]["zone"], "router")
        self.assertEqual(hosts["postgres"]["deployed"], False)
        self.assertIsNone(hosts["postgres"]["status"])

    def test_hosts_with_their_templates(self):
        # F15.3: what the file asks for, and what the VM's tpl- tag says it runs.
        hosts = {h["name"]: h for h in self.client.get("/api/networks/lab/diagram").json()["hosts"]}
        self.assertEqual({k: hosts["router"][k] for k in ("template", "release", "runs", "runs_release")},
                         {"template": "nixos-2605", "release": "26.05", "runs": "nixos-2605", "runs_release": "26.05"})
        self.assertEqual((hosts["postgres"]["template"], hosts["postgres"]["runs"]), ("nixos-2605", None))
        self.proxmox.available = False
        hosts = {h["name"]: h for h in self.client.get("/api/networks/lab/diagram").json()["hosts"]}
        self.assertIsNone(hosts["router"]["runs"])

    def test_model(self):
        model = self.client.get("/api/networks/lab/diagram").json()["model"]
        self.assertEqual(model["type"], "isolated")
        self.assertEqual([g["id"] for g in model["groups"]], ["lan"])
        ids = {n["id"]: n for n in model["nodes"]}
        self.assertEqual(ids["h_postgres"]["group"], "lan")
        self.assertTrue(ids["h_postgres"]["pending"])
        self.assertFalse(ids["h_router"]["pending"])
        self.assertIn({"from": "h_router", "to": "lan", "kind": "link", "lines": ["ens19 LAN 10.1.0.1"]},
                      model["edges"])

    def test_relations_and_suggestions(self):
        # docs/plans/completed/HOST-DEPENDENCIES.md: the panel's Uses and Suggestions.
        from ui.server import editor
        text = (self.repo / "networks" / "lab.yaml").read_text()
        draft = editor.apply(text, [{"op": "append", "path": ["hosts"], "value": {
            "name": "web2", "type": "workstation", "vm_id": 140, "ip": "10.1.0.40",
            "uses": [{"host": "home.gitea", "port": 3000}],
            "settings": {"environment": {"PG": "10.1.0.12:5432"}}}}])
        data = self.client.post("/api/networks/lab/diagram/preview", json={"text": draft}, headers=ORIGIN).json()
        uses = [e for e in data["relations"] if e["source"] == "uses"]
        self.assertEqual([(e["from"], e["to"], e["opened"]) for e in uses], [("lab.web2", "home.gitea", "")])
        self.assertTrue(all(e["from"].startswith("lab.") or e["to"].startswith("lab.") for e in data["relations"]))
        self.assertEqual([(f["from"], f["to"], f["ignored"]) for f in data["suggestions"]],
                         [("lab.web2", "lab.postgres", False)])
        node = next(n for n in data["model"]["nodes"] if n.get("host") == "lab.web2")
        self.assertEqual(len(node["deploy_blocked"]), 1)

    def test_panel_edits(self):
        # The edits the panel's buttons send (ui/web/src/diagram/Uses.tsx):
        # Add the reach: entry, Declare and Ignore, through the preview.
        from ui.server import editor
        text = (self.repo / "networks" / "lab.yaml").read_text()
        text = editor.apply(text, [{"op": "append", "path": ["hosts"], "value": {
            "name": "web2", "type": "workstation", "vm_id": 140, "ip": "10.1.0.40",
            "uses": [{"host": "home.gitea", "port": 3000}],
            "settings": {"environment": {"PG": "10.1.0.12:5432", "WEB": "http://192.168.1.11/"}}}}])
        i = 2  # router, postgres, web2
        preview = self.client.post("/api/networks/lab/preview", headers=ORIGIN, json={"text": text, "changes": [
            {"op": "append", "path": ["hosts", i, "reach"], "value": {"host": "home.gitea", "port": 3000}},
            {"op": "append", "path": ["hosts", i, "uses"], "value": {"host": "postgres", "port": 5432}},
            {"op": "append", "path": ["hosts", i, "uses_ignore"], "value": {"host": "home.webserver", "why": "a link"}},
        ]}).json()
        self.assertEqual(preview["errors"], [])
        data = self.client.post("/api/networks/lab/diagram/preview", json={"text": preview["text"]}, headers=ORIGIN).json()
        self.assertEqual(sorted((e["to"], e["opened"]) for e in data["relations"] if e["source"] == "uses"),
                         [("home.gitea", "reach"), ("lab.postgres", "none needed")])
        self.assertEqual([(f["to"], f["ignored"]) for f in data["suggestions"]], [("home.webserver", True)])
        node = next(n for n in data["model"]["nodes"] if n.get("host") == "lab.web2")
        self.assertNotIn("deploy_blocked", node)

    def test_proxmox_unavailable(self):
        self.proxmox.available = False
        data = self.client.get("/api/networks/lab/diagram").json()
        self.assertFalse(data["deployed_known"])
        self.assertEqual(data["proxmox"]["error"], "Couldn't read Proxmox: down")
        self.assertTrue(all(h["deployed"] is None for h in data["hosts"]))
        self.assertFalse(any(n["pending"] for n in data["model"]["nodes"]))

    def test_preview_of_a_draft(self):
        from ui.server import editor
        text = (self.repo / "networks" / "lab.yaml").read_text()
        draft = editor.apply(text, [{"op": "append", "path": ["hosts"], "value": {
            "name": "web2", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40"}}])
        data = self.client.post("/api/networks/lab/diagram/preview", json={"text": draft}, headers=ORIGIN).json()
        hosts = {h["name"]: h for h in data["hosts"]}
        self.assertEqual(hosts["web2"]["deployed"], False)
        self.assertIn("lab.web2", [n.get("host") for n in data["model"]["nodes"]])
        self.assertEqual((self.repo / "networks" / "lab.yaml").read_text(), text)  # nothing written

    def test_preview_of_a_draft_with_problems(self):
        response = self.client.post("/api/networks/lab/diagram/preview", json={"text": "network: {name: wrong}\n"},
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["errors"])
        response = self.client.post("/api/networks/lab/diagram/preview", json={"text": "hosts: [\n"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 409)

    def draft_with(self, *hosts):
        from ui.server import editor
        text = (self.repo / "networks" / "lab.yaml").read_text()
        return editor.apply(text, [{"op": "append", "path": ["hosts"], "value": h} for h in hosts])

    def test_a_host_with_a_problem_is_drawn(self):
        # DRAFT-DIFF-AND-COMMANDS.md D0.2: a spark_worker added without its
        # cluster is on the draft's map, with its problem.
        draft = self.draft_with(
            {"name": "spark", "type": "spark_master", "vm_id": 140, "ip": "10.1.0.40"},
            {"name": "spark-w1", "type": "spark_worker", "vm_id": 141, "ip": "10.1.0.41",
             "data_disk": {"size_gb": 20, "storage": "local-lvm"}})
        response = self.client.post("/api/networks/lab/diagram/preview", json={"text": draft}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("lab.spark-w1", [n.get("host") for n in data["model"]["nodes"]])
        self.assertIn("lab.spark-w1", [h["id"] for h in data["hosts"]])
        self.assertEqual(list(data["problems"]), ["lab.spark-w1"])
        self.assertIn("settings.cluster", data["problems"]["lab.spark-w1"][0])
        self.assertEqual(data["left_out"], [])
        self.assertTrue(data["errors"])

    def test_a_host_the_model_cant_take_is_left_out(self):
        # A data disk without its storage stops the inventory: the host is
        # left out, and named, and the rest is drawn.
        draft = self.draft_with({"name": "web2", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40",
                                 "data_disk": {"size_gb": 20}})
        data = self.client.post("/api/networks/lab/diagram/preview", json={"text": draft}, headers=ORIGIN).json()
        self.assertEqual(data["left_out"], ["web2"])
        self.assertIn("lab.web2", data["problems"])
        nodes = [n.get("host") for n in data["model"]["nodes"]]
        self.assertIn("lab.postgres", nodes)
        self.assertNotIn("lab.web2", nodes)

    def test_a_valid_draft_has_no_problems(self):
        data = self.client.post("/api/networks/lab/diagram/preview", json={"text": self.draft_with(
            {"name": "web2", "type": "webserver", "vm_id": 140, "ip": "10.1.0.40"})}, headers=ORIGIN).json()
        self.assertNotIn("problems", data)

    def test_refresh_is_passed_on(self):
        self.client.get("/api/networks/lab/diagram?refresh=true")
        self.assertEqual(self.proxmox.calls, [True])

    def test_invalid_files(self):
        path = self.repo / "networks" / "lab.yaml"
        path.write_text(path.read_text().replace("name: lab", "name: wrong", 1))
        response = self.client.get("/api/networks/home/diagram")
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["errors"])

    def test_missing_network(self):
        self.assertEqual(self.client.get("/api/networks/nope/diagram").status_code, 404)

    def test_proxmox_summary(self):
        data = self.client.get("/api/proxmox").json()
        self.assertEqual(data, {"available": True, "error": None, "age": 0, "vm_count": 3})


class ProxmoxReader(unittest.TestCase):
    SETTINGS = {"proxmox_api_host": "pve.example", "proxmox_api_user": "ansible@pve",
                "proxmox_api_token_id": "automation", "proxmox_node": "com",
                "proxmox_validate_certs": False}

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "proxmox").mkdir()
        (self.repo / "proxmox" / ".env").write_text("export PROXMOX_TOKEN_SECRET='s3cret'\n")
        self.now = 100.0
        self.requests = []

    def client(self, settings, secret):
        test = self

        class Node:
            def __init__(self, node):
                self.node = node

            @property
            def qemu(self):
                return self

            def get(self):
                test.requests.append((settings["proxmox_api_host"], secret, self.node))
                if getattr(test, "refuse", False):
                    raise ConnectionError(f"refused for token {secret}")
                return [{"vmid": "113", "name": "router", "status": "running", "tags": "nixlab;net-lab"},
                        {"vmid": 110, "name": "nixos-template", "template": 1}]

        class Api:
            def nodes(self, node):
                return Node(node)

        return Api()

    def reader(self, **kw):
        return Proxmox(self.repo, self.SETTINGS, client=self.client, clock=lambda: self.now, **kw)

    def test_reads_and_caches(self):
        proxmox = self.reader(max_age=15)
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            first = proxmox.vms()
            self.now += 10
            proxmox.vms()
            self.now += 10
            proxmox.vms()
        self.assertEqual(self.requests, [("pve.example", "s3cret", "com")] * 2)
        self.assertTrue(first["available"])
        self.assertEqual(first["vms"][0], {"vmid": 110, "name": "nixos-template", "status": None,
                                           "template": True, "tags": ""})
        self.assertEqual(first["vms"][1]["vmid"], 113)

    def test_refresh(self):
        proxmox = self.reader()
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            proxmox.vms()
            proxmox.vms(refresh=True)
        self.assertEqual(len(self.requests), 2)

    def test_environment_wins_over_env_file(self):
        with unittest.mock.patch.dict("os.environ", {"PROXMOX_TOKEN_SECRET": "from-env"}):
            self.reader().vms()
        self.assertEqual(self.requests[0][1], "from-env")

    def test_no_secret(self):
        (self.repo / "proxmox" / ".env").unlink()
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            state = self.reader().vms()
        self.assertFalse(state["available"])
        self.assertIn("PROXMOX_TOKEN_SECRET", state["error"])
        self.assertEqual(self.requests, [])

    def test_error_hides_the_secret(self):
        self.refuse = True
        with unittest.mock.patch.dict("os.environ", {}, clear=True):
            state = self.reader().vms()
        self.assertFalse(state["available"])
        self.assertNotIn("s3cret", state["error"])

    def test_read_env_file(self):
        path = self.repo / "x.env"
        path.write_text("# comment\nexport A=1\nB='two words'\nC=\"$HOME/x\" # note\n"
                        "if true; then\nexport D\n=bad\n")
        self.assertEqual(read_env_file(path), {"A": "1", "B": "two words", "C": "$HOME/x"})
        self.assertEqual(read_env_file(self.repo / "missing"), {})

    def test_token_secret(self):
        self.assertEqual(token_secret(self.repo, environ={}), "s3cret")
        self.assertEqual(token_secret(self.repo, environ={"PROXMOX_TOKEN_SECRET": "e"}), "e")


class SplitMessages(unittest.TestCase):
    def test_messages_without_a_file(self):
        by = Networks._split(["networks/lab.yaml: x", "vm_cpu_type in proxmox/vars.yaml: y",
                              "networks/gone.yaml: z"], ["lab"])
        self.assertEqual(by["lab"], ["networks/lab.yaml: x"])
        self.assertEqual(by[None], ["vm_cpu_type in proxmox/vars.yaml: y", "networks/gone.yaml: z"])

    def test_the_checkers_forms_of_where(self):
        messages = ["network lab: a", "network lab security: b",
                    "host postgres (network lab): c", "host x (network home): d",
                    "network laboratory: e"]
        by = Networks._split(messages, ["lab", "home"])
        self.assertEqual(by["lab"], messages[:3])
        self.assertEqual(by["home"], [messages[3]])
        self.assertEqual(by[None], [messages[4]])


class WebCaching(UiTestCase):
    """The page revalidates on every load, so a redeploy's new bundle is
    picked up; the hashed assets are kept."""

    def test_page_and_assets(self):
        (self.web / "assets").mkdir()
        (self.web / "assets" / "index-abc.js").write_text("x")
        for path in ("/", "/index.html"):
            self.assertEqual(self.client.get(path).headers["cache-control"], "no-cache", path)
        self.assertIn("immutable", self.client.get("/assets/index-abc.js").headers["cache-control"])


class MoveApi(UiTestCase):
    """F15.3: the template-move run kind."""

    def setUp(self):
        ask_again(self)
        super().setUp()
        self.sign_in()
        site = self.repo / "networks" / "site" / "templates.yaml"
        data = yaml.safe_load(site.read_text())
        data["templates"]["nixos-2611"] = dict(data["templates"]["nixos-2605"], release="26.11", vm_id=9011,
                                               vm_name="nixos-2611",
                                               nixpkgs=dict(data["templates"]["nixos-2605"]["nixpkgs"],
                                                            branch="nixos-26.11"))
        site.write_text(yaml.safe_dump(data))

    def post(self, host="router", confirm="router", step=1):
        code = totp.code_at(SECRET, totp.step_at() + step)
        return self.client.post("/api/runs", json={"action": "template-move", "network": "lab", "host": host,
                                                   "confirm": confirm, "code": code}, headers=ORIGIN)

    def test_needs_the_typed_name(self):
        response = self.post(confirm="lab")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Type 'router'", response.json()["detail"])

    def test_needs_a_fresh_code(self):
        response = self.client.post("/api/runs", json={"action": "template-move", "network": "lab", "host": "router",
                                                       "confirm": "router"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 403)

    def test_refused_when_it_runs_its_template_already(self):
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertIn("which it runs already", response.json()["detail"])

    def test_refused_for_a_host_not_deployed(self):
        response = self.post(host="postgres", confirm="postgres")
        self.assertEqual(response.status_code, 409)
        self.assertIn("isn't deployed", response.json()["detail"])

    def test_starts_when_the_files_ask_for_another(self):
        path = self.repo / "networks" / "lab.yaml"
        path.write_text(path.read_text().replace("network:\n", "network:\n  template: nixos-2611\n", 1))
        with unittest.mock.patch("ui.server.runs.Runs.start", return_value={"id": "x"}) as start:
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(start.call_args.args[:4], ("template-move", "lab", "router", "router"))

    def test_the_command(self):
        from ui.server.locks import Locks
        from ui.server.networks import Networks
        from ui.server.runs import Runs
        runs = Runs(self.repo, Networks(self.repo), Locks(self.repo))
        self.assertEqual(runs.check("template-move", "lab", "router", "router"),
                         ("playbooks/move-template.yaml", {"network": "lab", "host": "router"}, []))


if __name__ == "__main__":
    unittest.main()


class NetworksDir(UiTestCase):
    """NIXLAB_NETWORKS_DIR: the app reads and saves the network files in the
    folder it names, and its runs read the same folder."""

    def setUp(self):
        super().setUp()
        self.elsewhere = self.repo / "elsewhere"
        shutil.move(self.repo / "networks", self.elsewhere)
        (self.repo / "networks").mkdir()
        with unittest.mock.patch.dict("os.environ", {"NIXLAB_NETWORKS_DIR": "elsewhere"}):
            app = create_app(self.accounts, local_hosts(PORT), root=self.repo, web_dist=self.web, proxmox=self.proxmox)
        self.client = TestClient(app, base_url=BASE)
        self.sign_in()

    def test_networks_dir(self):
        from ui.server.networks import networks_dir
        root = self.repo.resolve()
        self.assertEqual(networks_dir(root, {}), root / "networks")
        self.assertEqual(networks_dir(root, {"NIXLAB_NETWORKS_DIR": "elsewhere"}), root / "elsewhere")
        self.assertEqual(networks_dir(root, {"NIXLAB_NETWORKS_DIR": "/srv/n"}), pathlib.Path("/srv/n"))
        self.assertEqual(networks_dir(root, {"NIXLAB_NETWORKS_DIR": ""}), root / "networks")

    def test_lists_and_reads_the_folder_named(self):
        overview = self.client.get("/api/networks").json()
        self.assertEqual(overview["folder"], "elsewhere/")
        self.assertEqual(sorted(n["name"] for n in overview["networks"]), ["home", "lab"])
        self.assertEqual(overview["networks"][0]["file"], "elsewhere/home.yaml")
        self.assertEqual(self.client.get("/api/networks/lab").json()["file"], "elsewhere/lab.yaml")

    def test_saves_in_the_folder_named(self):
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"] + "# saved\n"
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text},
                                   headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((self.elsewhere / "lab.yaml").read_text(), text)
        self.assertEqual(list((self.repo / "networks").iterdir()), [])

    def test_runs_read_the_same_folder(self):
        from ui.server.locks import Locks
        from ui.server.runs import Runs
        runs = Runs(self.repo, Networks(self.repo, environ={"NIXLAB_NETWORKS_DIR": "elsewhere"}), Locks(self.repo))
        env = runs._env(self.repo / "ui-runs" / "x")
        self.assertEqual(env["NIXLAB_NETWORKS_DIR"], str(self.elsewhere.resolve()))


class RepoEndpoint(UiTestCase):
    def test_folder_that_isnt_a_repository(self):
        self.sign_in()
        state = self.client.get("/api/repo").json()
        self.assertFalse(state["git"])
        self.assertIn("isn't a git repository", state["reason"])

    def test_repository(self):
        import subprocess
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q"], cwd=self.repo / "networks", check=True)
        self.sign_in()
        state = self.client.get("/api/repo").json()
        self.assertTrue(state["git"])
        self.assertEqual(state["branch"], "main")
        # home.yaml, lab.yaml and the two site files: not committed yet
        self.assertEqual(sorted(c["path"] for c in state["changed"]),
                         ["home.yaml", "lab.yaml", "site/proxmox.yaml", "site/templates.yaml"])

    def test_saving_commits(self):
        import subprocess
        nets = self.repo / "networks"
        def g(*a):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=nets, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"].replace("vm_id: 113", "vm_id: 120", 1)
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["commit_error"])
        self.assertEqual(body["commit"], g("rev-parse", "--short", "HEAD").strip())
        self.assertEqual(g("log", "-1", "--format=%s").strip(), "lab: change router")
        self.assertEqual(g("log", "-1", "--format=%an <%ae>").strip(), "admin <admin@nixlab-ui>")
        # DRAFT-DIFF-AND-COMMANDS.md S1.3: the body says what changed, path by path.
        self.assertEqual(g("log", "-1", "--format=%b").strip(), "router: vm_id 113 → 120")
        preview = self.client.post("/api/networks/lab/preview", json={"text": text.replace(
            "vm_id: 120", "vm_id: 121", 1)}, headers=ORIGIN).json()
        self.assertEqual(preview["message"], "lab: change router\n\nrouter: vm_id 120 → 121")

    def test_history_names_the_hosts_each_commit_changed(self):
        import subprocess
        nets = self.repo / "networks"
        def g(*a):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=nets, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"].replace("vm_id: 113", "vm_id: 120", 1)
        self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text}, headers=ORIGIN)
        body = self.client.get("/api/networks/lab/history").json()
        self.assertTrue(body["repository"])
        newest, first = body["commits"]
        self.assertEqual(newest["subject"], "lab: change router")
        self.assertEqual(newest["hosts"], {"change": ["router"]})
        self.assertFalse(newest["network"])
        self.assertEqual(first["subject"], "Start")
        self.assertIn("router", first["hosts"]["add"])
        self.assertNotIn("text", newest)

    def test_history_outside_a_repository(self):
        self.sign_in()
        self.assertEqual(self.client.get("/api/networks/lab/history").json(), {"commits": [], "repository": False})
        self.assertEqual(self.client.get("/api/networks/nope/history").status_code, 404)

    def test_layout_is_saved_and_committed(self):
        import subprocess
        nets = self.repo / "networks"
        def g(*a):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=nets, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        self.sign_in()
        self.assertEqual(self.client.get("/api/networks/lab/layout").json(), {"positions": {}})
        body = self.client.put("/api/networks/lab/layout", headers=ORIGIN, json={"positions": {
            "h_postgres": {"x": 10.4, "y": 20}, "../bad": {"x": 1, "y": 1}}}).json()
        self.assertEqual(body["positions"], {"h_postgres": {"x": 10, "y": 20}})
        self.assertEqual(self.client.get("/api/networks/lab/layout").json()["positions"], body["positions"])
        self.assertEqual(g("log", "-1", "--format=%s").strip(), "lab: arrange the diagram")
        self.client.put("/api/networks/lab/layout", headers=ORIGIN, json={"positions": {}})
        self.assertFalse((nets / "lab.layout.json").exists())
        self.assertEqual(g("log", "-1", "--format=%s").strip(), "lab: reset the diagram")
        self.assertEqual(g("status", "--porcelain").strip(), "")
        # The layout file isn't a network.
        self.assertEqual(sorted(n["name"] for n in self.client.get("/api/networks").json()["networks"]), ["home", "lab"])

    def test_saving_outside_a_repository_doesnt_commit(self):
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        response = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": opened["text"] + "# x\n"},
                                   headers=ORIGIN)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()["commit"], response.json()["commit_error"]), (None, None))


    def test_saving_pushes_and_sync_pulls(self):
        import subprocess
        nets = self.repo / "networks"
        remote = self.repo / "remote.git"
        def g(*a, cwd=nets):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=cwd, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q", "--bare", str(remote), cwd=self.repo)
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        g("remote", "add", "origin", str(remote)); g("push", "-q", "-u", "origin", "main")
        self.sign_in()
        opened = self.client.get("/api/networks/lab").json()
        text = opened["text"] + "# pushed\n"
        body = self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": text},
                               headers=ORIGIN).json()
        self.assertIsNone(body["push_error"])
        self.assertEqual(g("log", "-1", "--format=%s", "main", cwd=remote).strip(), "Edit lab")

        other = self.repo / "other"
        g("clone", "-q", str(remote), str(other), cwd=self.repo)
        (other / "home.yaml").write_text((other / "home.yaml").read_text() + "# from elsewhere\n")
        g("commit", "-q", "-am", "Elsewhere", cwd=other); g("push", "-q", cwd=other)
        synced = self.client.post("/api/repo/sync", headers=ORIGIN).json()
        self.assertEqual((synced["pulled"], synced["error"]), (1, None))
        self.assertIn("# from elsewhere", (nets / "home.yaml").read_text())

    def test_making_a_release(self):
        import subprocess
        nets = self.repo / "networks"
        def g(*a):
            return subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "user.name=T", "-c", "user.email=t@x",
                                   "-c", "commit.gpgsign=false", *a], cwd=nets, check=True,
                                  capture_output=True, text=True).stdout
        g("init", "-q"); g("add", "."); g("commit", "-q", "-m", "Start")
        self.sign_in()
        response = self.client.post("/api/releases", json={"code_name": "first_light", "notes": "x"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["code_name"], "first_light")
        self.assertEqual(response.json()["made_by"], "admin <admin@nixlab-ui>")
        selected = self.client.post(f"/api/releases/{response.json()['tag']}/select", headers=ORIGIN)
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertEqual(selected.json()["selected"]["by"], "admin")
        listed = self.client.get("/api/releases").json()["releases"]
        self.assertEqual([r["code_name"] for r in listed], ["first_light"])
        again = self.client.post("/api/releases", json={"code_name": "first_light"}, headers=ORIGIN)
        self.assertEqual(again.status_code, 409)
        self.assertIn("already", again.json()["detail"])


class NamesAndHttps(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "web").mkdir()
        (self.repo / "web" / "index.html").write_text("<!doctype html>")
        self.accounts = make_accounts(self.repo)

    def client(self, port, names, secure, base):
        app = create_app(self.accounts, local_hosts(port, names), root=self.repo, web_dist=self.repo / "web",
                         proxmox=FakeProxmox(), secure=secure)
        return TestClient(app, base_url=base)

    def test_https_on_443_with_a_name(self):
        base = "https://nixlab.home.arpa"
        client = self.client(443, ["nixlab.home.arpa", "192.168.1.40"], True, base)
        code = totp.code_at(SECRET, totp.step_at())
        response = client.post("/api/login", json={"name": "admin", "password": PASSWORD, "code": code},
                               headers={"Origin": base})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("Secure", response.headers["set-cookie"])
        self.assertEqual(response.headers["strict-transport-security"], "max-age=31536000")
        self.assertEqual(client.get("/api/networks").status_code, 200)
        # The address works as a name; plain http origins and other names don't.
        self.assertEqual(client.get("/api/networks", headers={"Host": "192.168.1.40"}).status_code, 200)
        self.assertEqual(client.get("/api/networks", headers={"Host": "other.home.arpa"}).status_code, 421)
        refused = client.post("/api/logout", headers={"Origin": "http://nixlab.home.arpa"})
        self.assertEqual(refused.status_code, 403)

    def test_headers_on_every_response(self):
        client = self.client(PORT, [], False, BASE)
        for response in (client.get("/"), client.get("/api/networks"), client.get("/api/session")):
            self.assertEqual(response.headers["x-frame-options"], "DENY")
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")
            self.assertEqual(response.headers["referrer-policy"], "no-referrer")
            self.assertNotIn("strict-transport-security", response.headers)

    def test_options(self):
        from ui.server.__main__ import options
        args = options([], environ={})
        self.assertEqual((args.port, args.listen, args.names, args.tls_cert), (8470, "127.0.0.1", [], None))
        args = options(["--name", "a.home.arpa"], environ={"NIXLAB_UI_NAMES": "nixlab.home.arpa, 10.0.0.5",
                                                           "NIXLAB_UI_TLS_CERT": "c", "NIXLAB_UI_TLS_KEY": "k",
                                                           "NIXLAB_UI_LISTEN": "0.0.0.0", "NIXLAB_UI_PORT": "443"})
        self.assertEqual(args.names, ["nixlab.home.arpa", "10.0.0.5", "a.home.arpa"])
        self.assertEqual((args.port, args.listen, args.tls_cert, args.tls_key), (443, "0.0.0.0", "c", "k"))
        import contextlib
        import io
        for argv in (["--tls-cert", "c"], ["--listen", "0.0.0.0"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                options(argv, environ={})


class Roles(UiTestCase):
    def setUp(self):
        super().setUp()
        self.accounts.add("olivia", PASSWORD, "operator", SECRET)
        self.accounts.add("victor", PASSWORD, "viewer", SECRET)

    def as_(self, name):
        self.client.cookies.clear()
        self.assertEqual(log_in(self.client, self.accounts, name=name).status_code, 200)

    def save(self):
        opened = self.client.get("/api/networks/lab").json()
        return self.client.put("/api/networks/lab", json={"base_hash": opened["hash"], "text": opened["text"]},
                               headers=ORIGIN)

    def start(self, **body):
        return self.client.post("/api/runs", json=body, headers=ORIGIN)

    def test_viewer_reads_only(self):
        self.as_("victor")
        self.assertEqual(self.client.get("/api/networks").status_code, 200)
        self.assertEqual(self.client.post("/api/validate", json={"name": "lab", "text": ""}, headers=ORIGIN).status_code, 200)
        self.assertEqual(self.client.post("/api/networks/lab/preview", json={}, headers=ORIGIN).status_code, 200)
        self.assertEqual(self.save().status_code, 403)
        self.assertIn("needs the operator role", self.save().json()["detail"])
        self.assertEqual(self.client.post("/api/repo/sync", headers=ORIGIN).status_code, 403)
        self.assertEqual(self.client.post("/api/releases", json={}, headers=ORIGIN).status_code, 403)
        self.assertEqual(self.start(action="verify", network="lab").status_code, 403)
        # Signing an SSH certificate changes nothing here; OpenBao decides.
        self.assertNotEqual(self.client.post("/api/ssh/sign", json={}, headers=ORIGIN).status_code, 403)
        self.assertEqual(self.client.post("/api/logout", headers=ORIGIN).status_code, 200)

    def test_operator_deploys_but_doesnt_destroy(self):
        self.as_("olivia")
        self.assertEqual(self.save().status_code, 200)
        # Arguments that fail their checks: not refused for the role.
        self.assertEqual(self.start(action="deploy-network", network="nope").status_code, 400)
        for action in ("destroy-network", "destroy-host", "remove-data-disk", "template-build"):
            response = self.start(action=action, network="lab", host="router", confirm="x")
            self.assertEqual(response.status_code, 403, action)
            self.assertIn("needs the admin role", response.json()["detail"])

    def test_admin_does_everything(self):
        self.as_("admin")
        self.assertEqual(self.save().status_code, 200)
        code = totp.code_at(SECRET, totp.step_at() + 1)  # a fresh one: the login used this step's
        self.assertEqual(self.start(action="destroy-network", network="lab", confirm="wrong", code=code).status_code, 400)

    def test_needed_roles(self):
        from ui.server.access import needed_role
        self.assertEqual(needed_role("GET", "/api/anything"), "viewer")
        self.assertEqual(needed_role("POST", "/api/networks/lab/preview"), "viewer")
        self.assertEqual(needed_role("POST", "/api/networks/lab/diagram/preview"), "viewer")
        self.assertEqual(needed_role("PUT", "/api/networks/lab/layout"), "operator")
        self.assertEqual(needed_role("POST", "/api/networks/lab/delete"), "admin")
        self.assertEqual(needed_role("POST", "/api/new-network"), "viewer")  # a real one checks for operator
        self.assertEqual(needed_role("PUT", "/api/networks/lab"), "operator")
        self.assertEqual(needed_role("POST", "/api/accounts"), "admin")
        self.assertEqual(needed_role("DELETE", "/api/accounts/bob"), "admin")


class LoginCodeCounts(UiTestCase):
    """By default the code given at login counts for the whole session."""

    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_destroy_asks_no_code(self):
        # A wrong confirmation: past the code check it stops there (400), not at it (403).
        response = self.client.post("/api/runs", json={"action": "destroy-network", "network": "lab", "confirm": "x"},
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 400, response.text)

    def test_still_after_the_window(self):
        from ui.server import access
        with unittest.mock.patch.object(access, "STEP_UP_WINDOW", -1):
            response = self.client.post("/api/runs", json={"action": "destroy-network", "network": "lab", "confirm": "x"},
                                        headers=ORIGIN)
        self.assertEqual(response.status_code, 400, response.text)

    def test_session_says_so(self):
        self.assertFalse(self.client.get("/api/session").json()["asks_code"])

    def test_off_the_session_asks(self):
        ask_again(self)  # read when a session starts
        self.client.post("/api/logout", headers=ORIGIN)
        self.sign_in_again()
        self.assertTrue(self.client.get("/api/session").json()["asks_code"])

    def sign_in_again(self):
        # The login before used this step's code; the next step's is fresh.
        code = totp.code_at(SECRET, totp.step_at() + 1)
        response = self.client.post("/api/login", json={"name": "admin", "password": PASSWORD, "code": code},
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)


class AskingAgain(UiTestCase):
    """Destroys and a template rebuild need a fresh code, good for a while."""

    def setUp(self):
        ask_again(self)
        super().setUp()
        self.sign_in()

    def destroy(self, code=""):
        # A wrong confirmation, so a destroy that gets past the code stops there (400).
        return self.client.post("/api/runs", json={"action": "destroy-network", "network": "lab", "confirm": "x",
                                                   "code": code}, headers=ORIGIN)

    def next_code(self):
        # The login used this step's code; the next step's is fresh and still accepted.
        return totp.code_at(SECRET, totp.step_at() + 1)

    def test_needs_a_code(self):
        response = self.destroy()
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["step_up"])
        self.assertIn("fresh code", response.json()["detail"])

    def test_wrong_or_reused_code(self):
        self.assertEqual(self.destroy("000000").status_code, 403)
        self.assertEqual(self.destroy(totp.code_at(SECRET, totp.step_at())).status_code, 403)  # the login's

    def test_a_fresh_code_is_good_for_a_while(self):
        self.assertEqual(self.destroy(self.next_code()).status_code, 400)
        self.assertEqual(self.destroy().status_code, 400)  # within the window, no code needed

    def test_window_ends(self):
        from ui.server import access
        self.assertEqual(self.destroy(self.next_code()).status_code, 400)
        with unittest.mock.patch.object(access, "STEP_UP_WINDOW", -1):
            self.assertEqual(self.destroy().status_code, 403)

    def test_run_options_keep_their_types(self):
        # true stays a bool and 3 an int, so runs.check can tell an on/off
        # option from a number (deploy-network's parallel).
        from ui.server.app import RunRequest
        got = RunRequest(action="deploy-network", options={"restart": True, "parallel": 3, "force": 1}).options
        self.assertEqual([(k, type(v)) for k, v in got.items()],
                         [("restart", bool), ("parallel", int), ("force", int)])

    def test_only_rebuilds_ask(self):
        # An unknown option stops a build at the argument check (400), after the code check.
        build = self.client.post("/api/runs", json={"action": "template-build", "confirm": "",
                                                    "options": {"bogus": True}}, headers=ORIGIN)
        self.assertEqual(build.status_code, 400)
        rebuild = self.client.post("/api/runs", json={"action": "template-build", "confirm": "",
                                                      "options": {"force": True}}, headers=ORIGIN)
        self.assertEqual(rebuild.status_code, 403)
        self.assertTrue(rebuild.json()["step_up"])


class AccountsApi(UiTestCase):
    def setUp(self):
        ask_again(self)
        super().setUp()
        self.sign_in()
        self.fresh = totp.code_at(SECRET, totp.step_at() + 1)  # the admin's, for asking again

    def add(self, name="bob", role="operator", app_code=None, code=None):
        enrol = self.client.post("/api/accounts/enrol", headers=ORIGIN).json()
        app_code = app_code or totp.code_at(enrol["secret"], totp.step_at())
        body = {"name": name, "role": role, "password": "a different long password", "secret": enrol["secret"],
                "app_code": app_code, "code": self.fresh if code is None else code}
        return self.client.post("/api/accounts", json=body, headers=ORIGIN), enrol["secret"]

    def test_add_an_account(self):
        response, secret = self.add()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("bob", [a["name"] for a in response.json()["accounts"]])
        self.assertEqual(self.accounts.get("bob")["totp"], secret)
        other = TestClient(self.client.app, base_url=BASE)
        code = totp.code_at(secret, totp.step_at())
        login = other.post("/api/login", json={"name": "bob", "password": "a different long password", "code": code},
                           headers=ORIGIN)
        self.assertEqual(login.status_code, 200)

    def test_needs_the_new_apps_code_and_the_admins(self):
        self.assertEqual(self.add(code="")[0].status_code, 403)
        self.assertEqual(self.add(app_code="000000")[0].status_code, 400)
        self.assertNotIn("bob", self.accounts.names())

    def test_admins_only(self):
        self.accounts.add("victor", PASSWORD, "viewer", SECRET)
        other = TestClient(self.client.app, base_url=BASE)
        self.assertEqual(log_in(other, self.accounts, name="victor").status_code, 200)
        self.assertEqual(other.get("/api/accounts").status_code, 403)
        self.assertEqual(other.post("/api/accounts/enrol", headers=ORIGIN).status_code, 403)

    def test_the_last_admin_stays(self):
        remove = self.client.post("/api/accounts/admin/remove", json={"code": self.fresh}, headers=ORIGIN)
        self.assertEqual(remove.status_code, 409)
        demote = self.client.post("/api/accounts/admin/role", json={"role": "viewer"}, headers=ORIGIN)
        self.assertEqual(demote.status_code, 409)
        self.assertEqual(self.accounts.get("admin")["role"], "admin")

    def test_role_change_and_removal_end_sessions(self):
        self.add()
        secret = self.accounts.get("bob")["totp"]
        other = TestClient(self.client.app, base_url=BASE)
        code = totp.code_at(secret, totp.step_at())
        other.post("/api/login", json={"name": "bob", "password": "a different long password", "code": code}, headers=ORIGIN)
        self.assertEqual(other.get("/api/networks").status_code, 200)
        changed = self.client.post("/api/accounts/bob/role", json={"role": "viewer"}, headers=ORIGIN)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.accounts.get("bob")["role"], "viewer")
        self.assertEqual(other.get("/api/networks").status_code, 401)
        removed = self.client.post("/api/accounts/bob/remove", json={}, headers=ORIGIN)
        self.assertEqual(removed.status_code, 200)
        self.assertNotIn("bob", self.accounts.names())

    def test_sessions_listed_and_ended(self):
        listed = self.client.get("/api/accounts").json()
        (mine,) = listed["sessions"]
        self.assertEqual(mine["user"], "admin")
        self.assertEqual(len(mine["id"]), 8)
        self.assertEqual(self.client.post(f"/api/accounts/sessions/{mine['id']}/end", headers=ORIGIN).status_code, 200)
        self.assertEqual(self.client.get("/api/networks").status_code, 401)
        self.assertNotIn(self.accounts.get("admin")["totp"], str(listed))
