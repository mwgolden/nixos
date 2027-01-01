"""Tests for application settings (docs/plans/completed/APP-SETTINGS.md): reading
app-settings/<network>/<host>.yaml, checking it against its type's
roles/<type>/app-settings.yml and catalogue, and the inventory it gives.

    .venv/bin/python -m unittest discover -s tests
"""

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_network_config import FIXTURES, TEMPLATE_IP, TEMPLATE_VM_ID, load_networks, network_config as nc
from site_fixture import TEMPLATES, write_site

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import app_settings_keys  # noqa: E402


def app(files=None, errors=None):
    return {"files": files or {}, "errors": errors or []}


def gitea(values):
    return app({"home": {"gitea": values}})


class Parse(unittest.TestCase):
    def test_a_file_per_host(self):
        got = nc.app_settings_parse({"home/gitea.yaml": "migrations:\n  ALLOW_LOCALNETWORKS: true\n",
                                     "home/webserver.yaml": ""})
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["files"], {"home": {"gitea": {"migrations": {"ALLOW_LOCALNETWORKS": True}},
                                                 "webserver": {}}})

    def test_bad_places_and_files(self):
        got = nc.app_settings_parse({"gitea.yaml": "", "home/x/gitea.yaml": "", "home/gitea.yml": "",
                                     "Home/gitea.yaml": "", "home/bad.yaml": "a: [", "home/list.yaml": "- a\n"})
        self.assertEqual(got["files"], {})
        joined = "\n".join(got["errors"])
        for fragment in ("app-settings/gitea.yaml: application settings files go at",
                         "app-settings/home/x/gitea.yaml: application settings files go at",
                         "app-settings/home/gitea.yml: application settings files go at",
                         "app-settings/Home/gitea.yaml: app-settings/<network>/<host>.yaml must use",
                         "app-settings/home/bad.yaml is not valid YAML",
                         "app-settings/home/list.yaml must be a mapping"):
            self.assertIn(fragment, joined)

    def test_load_from_the_folder(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        self.assertEqual(nc.app_settings_load(tmp), app())
        (tmp / "app-settings" / "home").mkdir(parents=True)
        (tmp / "app-settings" / "home" / "gitea.yaml").write_text("ui:\n  DEFAULT_THEME: gitea-dark\n")
        (tmp / "app-settings" / "home" / ".gitea.yaml.swp").write_text("x")
        self.assertEqual(nc.app_settings_load(tmp),
                         app({"home": {"gitea": {"ui": {"DEFAULT_THEME": "gitea-dark"}}}}))


class Validation(unittest.TestCase):
    # The site's templates, so each host's release, and so its catalogue,
    # is known: the fixture's hosts are all on nixos-2605 (26.05).
    templates = TEMPLATES

    def setUp(self):
        self.files = load_networks()

    def errors(self, settings):
        return nc.network_config_errors(self.files, self.templates, TEMPLATE_IP, settings)

    def warnings(self, settings):
        return nc.network_config_warnings(self.files, self.templates, TEMPLATE_IP, settings)

    def assertError(self, settings, fragment):
        found = self.errors(settings)
        self.assertTrue(any(fragment in e for e in found), f"no error containing {fragment!r} in {found}")

    def assertWarning(self, settings, fragment):
        found = self.warnings(settings)
        self.assertTrue(any(fragment in w for w in found), f"no warning containing {fragment!r} in {found}")

    def test_valid(self):
        settings = gitea({"migrations": {"ALLOW_LOCALNETWORKS": True, "ALLOWED_DOMAINS": "git.lab.home.arpa"},
                          "repository.pull-request": {"DEFAULT_MERGE_STYLE": "squash"},
                          "actions": {"ENABLED": False}, "ui": {"ISSUE_PAGING_NUM": 20},
                          "security": {"MIN_PASSWORD_LENGTH": 12}, "ui.meta": {"KEYWORDS": "x"}})
        self.assertEqual(self.errors(settings), [])
        self.assertEqual(self.warnings(settings), [])

    def test_no_settings(self):
        self.assertEqual(self.errors(None), [])
        self.assertEqual(self.errors(app()), [])
        self.assertEqual(self.errors(gitea({})), [])

    def test_parse_errors_are_errors(self):
        self.assertError(app(errors=["app-settings/home/bad.yaml is not valid YAML: x"]), "bad.yaml is not valid")

    def test_unknown_network_and_host(self):
        self.assertError(app({"nowhere": {"gitea": {}}}), "app-settings/nowhere/: there's no network nowhere")
        self.assertError(app({"home": {"gone": {}}}), "app-settings/home/gone.yaml: network home has no host gone")

    def test_type_without_application_settings(self):
        self.assertError(app({"home": {"webserver": {"a": {"B": 1}}}}),
                         "webserver is a webserver host, and webserver hosts take no application settings")

    def test_shape(self):
        self.assertError(gitea({"APP_NAME": "x"}), "app-settings/home/gitea.yaml: APP_NAME needs 1 more level")
        self.assertError(gitea({"ui": {"meta": {"AUTHOR": "x"}}}), "[ui] meta is one level too deep")
        self.assertError(gitea({"ui": {}}), "ui is empty; delete it instead")
        self.assertError(gitea({"ui": {"A B": 1}}), "'A B' isn't a name")

    def test_values(self):
        self.assertError(gitea({"ui": {"DEFAULT_THEME": None}}), "[ui] DEFAULT_THEME is empty. To unset it, delete it")
        self.assertError(gitea({"ui": {"THEMES": ["a", "b"]}}), "[ui] THEMES is a list")
        self.assertError(gitea({"ui": {"X": "a\nb"}}), "[ui] X can't contain a line break")
        self.assertError(gitea(yaml.safe_load("cron:\n  START: 2026-01-01\n")), "[cron] START is a date")

    def test_reserved(self):
        self.assertError(gitea({"server": {"HTTP_PORT": 3001}}),
                         "[server] HTTP_PORT is set by the gitea role; use settings.http_port in the host's entry")
        self.assertError(gitea({"server": {"START_SSH_SERVER": True}}),
                         "[server] START_SSH_SERVER is set by the gitea role, and can't be changed here")

    def test_reserved_section_reported_once(self):
        found = self.errors(gitea({"database": {"DB_TYPE": "postgres", "HOST": "x"}}))
        self.assertEqual([e for e in found if "[database]" in e],
                         ["app-settings/home/gitea.yaml: [database] is set by the gitea role, "
                          "and can't be changed here."])

    def test_other_keys_of_a_reserved_section_are_allowed(self):
        self.assertEqual(self.errors(gitea({"server": {"LANDING_PAGE": "explore"}})), [])

    def test_secrets(self):
        for section, key in (("security", "SECRET_KEY"), ("mailer", "PASSWD"), ("metrics", "TOKEN"),
                             ("oauth2", "JWT_SECRET"), ("service", "RECAPTCHA_SECRET"), ("x", "admin_password")):
            with self.subTest(key=key):
                self.assertError(gitea({section: {key: "abc"}}), f"[{section}] {key} looks like a secret")

    def test_not_secret(self):
        self.assertEqual(self.errors(gitea({"repository.signing": {"SIGNING_KEY": "none"}})), [])

    def test_secret_placeholders(self):
        self.assertError(gitea({"ui.meta": {"DESCRIPTION": "#secretkey#"}}),
                         "[ui.meta] DESCRIPTION can't contain #secretkey#: gitea's start-up replaces")

    def test_inline_in_a_network_file(self):
        next(f for f in self.files if f["file"] == "home")["config"]["app_settings"] = {}
        self.assertError(None, "app_settings: doesn't go in a network file")

    def test_catalogue_warnings(self):
        self.assertWarning(gitea({"migration": {"ALLOW_LOCALNETWORKS": True}}),
                           "[migration] isn't a section gitea")
        self.assertWarning(gitea({"migration": {"ALLOW_LOCALNETWORKS": True}}),
                           "ALLOW_LOCALNETWORKS is in [migrations]")
        self.assertWarning(gitea({"migrations": {"ALLOW_LOCALNETWORK": True}}),
                           "Did you mean [migrations] ALLOW_LOCALNETWORKS?")
        self.assertWarning(gitea({"migrations": {"ALLOW_LOCALNETWORKS": "yes"}}),
                           "[migrations] ALLOW_LOCALNETWORKS is true or false in gitea, not 'yes'")
        self.assertWarning(gitea({"migrations": {"MAX_ATTEMPTS": "three"}}),
                           "[migrations] MAX_ATTEMPTS is a whole number in gitea")
        self.assertEqual(self.errors(gitea({"migration": {"ALLOW_LOCALNETWORKS": True}})), [])


class Inventory(unittest.TestCase):
    def inventory(self, settings):
        configs = {f["file"]: f["config"] for f in load_networks()}
        return nc.network_config_inventory(nc.network_config_with_app_settings(configs, settings))

    def test_on_each_host(self):
        inv = self.inventory(gitea({"ui": {"DEFAULT_THEME": "gitea-dark"}}))
        self.assertEqual(inv["hosts"]["home.gitea"]["app_settings"], {"ui": {"DEFAULT_THEME": "gitea-dark"}})
        self.assertEqual(inv["hosts"]["home.gitea"]["app_settings_option"], "services.gitea.settings")
        self.assertEqual(inv["hosts"]["home.webserver"]["app_settings"], {})
        self.assertEqual(inv["hosts"]["home.webserver"]["app_settings_option"], "")

    def test_without_any(self):
        configs = {f["file"]: f["config"] for f in load_networks()}
        inv = nc.network_config_inventory(configs)
        self.assertEqual(inv["hosts"]["home.gitea"]["app_settings"], {})


class Catalogue(unittest.TestCase):
    EXAMPLE = """APP_NAME = Gitea
RUN_MODE = prod

[server]
;;;;
;; The protocol.
;PROTOCOL = http
;HTTP_PORT = 3000
;OFFLINE_MODE = true

;[migrations]
;; Allowed domains, comma separated.
;ALLOWED_DOMAINS =
;ALLOW_LOCALNETWORKS = false

;[log.%(WriterMode)]
;MODE = console

; [actions]
;ENABLED = true
"""

    def test_parse_ini_example(self):
        self.assertEqual(app_settings_keys.parse_ini_example(self.EXAMPLE), {
            "server": {"PROTOCOL": "string", "HTTP_PORT": "int", "OFFLINE_MODE": "bool"},
            "migrations": {"ALLOWED_DOMAINS": "string", "ALLOW_LOCALNETWORKS": "bool"},
            "actions": {"ENABLED": "bool"},
        })

    def test_gitea_catalogue(self):
        data = json.loads((ROOT / "roles" / "gitea" / "app-settings-keys.26.05.json").read_text())
        self.assertEqual(data["package"], "gitea")
        self.assertEqual(data["release"], "26.05")
        self.assertEqual(data["keys"]["migrations"]["ALLOW_LOCALNETWORKS"], "bool")
        self.assertNotIn("APP_NAME", json.dumps(data["keys"]))

    def test_every_reserved_section_is_known(self):
        """A reserved section gitea doesn't know is likely a typo in
        app-settings.yml. Keys aren't checked: the example file leaves out
        some the NixOS module sets, such as [packages] CHUNKED_UPLOAD_PATH."""
        spec = nc.app_settings_spec("gitea")
        keys = spec["catalogue"]["keys"]
        for r in spec["reserved"]:
            with self.subTest(path=r["path"]):
                self.assertIn(r["path"][0], keys)

    def test_the_roles_own_sections_are_known(self):
        self.assertIn("ENABLED", nc.app_settings_spec("gitea")["catalogue"]["keys"]["actions"])


class UiServer(unittest.TestCase):
    """ui/server/networks.py reads app-settings/ beside the network files."""

    def setUp(self):
        from ui.server.networks import Networks
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        for f in FIXTURES.glob("*.yaml"):
            shutil.copy(f, self.dir)
        write_site(self.dir)
        self.networks = Networks(ROOT, directory=self.dir)

    def write(self, rel, text):
        path = self.dir / "app-settings" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_errors_are_the_network_files(self):
        self.write("home/gitea.yaml", "server:\n  HTTP_PORT: 1\n")
        overview = self.networks.overview()
        home = next(n for n in overview["networks"] if n["name"] == "home")
        self.assertTrue(any("HTTP_PORT is set by the gitea role" in e for e in home["errors"]), home["errors"])

    def test_inventory(self):
        self.write("home/gitea.yaml", "ui:\n  DEFAULT_THEME: gitea-dark\n")
        inv = self.networks.inventory()
        self.assertEqual(inv["hosts"]["home.gitea"]["app_settings"], {"ui": {"DEFAULT_THEME": "gitea-dark"}})

    def test_release_checks_read_the_commit(self):
        from ui.server.releases import Releases
        from ui.server.repo import Repo
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.dir, check=True)
        self.write("home/gitea.yaml", "server:\n  HTTP_PORT: 1\n")
        subprocess.run(["git", "add", "-A"], cwd=self.dir, check=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], cwd=self.dir, check=True)
        # Fixed on disk but not committed: the commit still has the problem.
        (self.dir / "app-settings" / "home" / "gitea.yaml").write_text("")
        rel = Releases(Repo(self.dir), self.networks, code=None, ledger=self.dir / "ledger.json")
        self.assertEqual(rel.committed_app_texts(), {"home/gitea.yaml": "server:\n  HTTP_PORT: 1\n"})
        errors, _ = rel.check()
        self.assertTrue(any("HTTP_PORT is set by the gitea role" in e for e in errors), errors)



class Diff(unittest.TestCase):
    def test_changes(self):
        got = nc.app_settings_diff({"ui": {"A": 1, "B": "x"}, "old": {"C": True}},
                                   {"ui": {"A": 2, "B": "x", "D": False}, "new": {"E": "y"}})
        self.assertTrue(got["changed"])
        self.assertEqual(got["lines"], ["+ [new] E = y", "- [old] C (was true)", "~ [ui] A: 1 -> 2",
                                        "+ [ui] D = false"])
        self.assertEqual(got["changes"][0], {"op": "+", "path": ["new", "E"], "old": None, "new": "y"})

    def test_a_type_change_is_a_change(self):
        self.assertEqual(nc.app_settings_diff({"a": {"B": 1}}, {"a": {"B": "1"}})["lines"], ['~ [a] B: 1 -> 1'])
        self.assertEqual(nc.app_settings_diff({"a": {"B": True}}, {"a": {"B": 1}})["lines"], ["~ [a] B: true -> 1"])

    def test_nothing(self):
        self.assertEqual(nc.app_settings_diff({}, {}), {"changed": False, "lines": [], "changes": []})
        self.assertFalse(nc.app_settings_diff({"a": {"B": 1}}, {"a": {"B": 1}})["changed"])


class MovedSettings(unittest.TestCase):
    """gitea's migrations_* settings moved to application settings
    (decision 10): a file that still has one is refused, naming where it
    went, without the schema's unknown-setting warning as well."""

    def setUp(self):
        self.files = load_networks()
        self.host = next(h for f in self.files if f["file"] == "home"
                         for h in f["config"]["hosts"] if h["name"] == "gitea")

    def test_moved(self):
        for setting, value, key in (("migrations_allow_local_networks", False, "ALLOW_LOCALNETWORKS"),
                                    ("migrations_allowed_domains", ["192.168.1.31"], "ALLOWED_DOMAINS")):
            with self.subTest(setting):
                self.host.setdefault("settings", {})[setting] = value
                errors = nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)
                self.assertIn(f"host gitea (network home): settings.{setting} moved to application settings: "
                              f"set [migrations] {key} in app-settings/home/gitea.yaml instead, and remove it here.",
                              errors)
                warnings = nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)
                self.assertFalse([w for w in warnings if setting in w], warnings)
                del self.host["settings"][setting]

    def test_gone_from_schema(self):
        props = json.loads((ROOT / "networks" / "schema" / "gitea.json").read_text())["properties"]
        self.assertFalse([k for k in props if k.startswith("migrations_")])

    def test_none_without(self):
        errors = nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP)
        self.assertFalse([e for e in errors if "moved to application settings" in e], errors)


ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"


def run_play(directory, tasks, extra, env=None, check=False):
    import os
    play = directory / "play.yaml"
    play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "tasks": tasks}]))
    (directory / "extra.json").write_text(json.dumps(extra))
    full = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
    full.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"), **(env or {}))
    args = [str(ANSIBLE_PLAYBOOK), str(play), "-e", f"@{directory / 'extra.json'}"] + (["--check"] if check else [])
    return subprocess.run(args, cwd=ROOT, env=full, capture_output=True, text=True, timeout=300)


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class Install(unittest.TestCase):
    """roles/nixos_base/tasks/app-settings.yml, on localhost into a scratch
    folder in place of /etc/nixos."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.etc = self.dir / "etc"
        self.etc.mkdir()

    def install(self, values, option="services.gitea.settings", check=False):
        vm = {"id": "home.gitea", "name": "gitea", "network": {"name": "home"},
              "app_settings": values, "app_settings_option": option, "app_settings_depth": 2}
        tasks = [{"ansible.builtin.include_role": {"name": "nixos_base", "tasks_from": "app-settings"}},
                 {"ansible.builtin.copy": {"content": "{{ nixos_base_app_settings_change | to_json }}",
                                           "dest": str(self.dir / "change.json")}, "check_mode": False}]
        result = run_play(self.dir, tasks, {"vm": vm, "nixos_base_etc_dir": str(self.etc)}, check=check,
                          env={"NIXLAB_EVENTS_FILE": str(self.dir / "events.jsonl")})
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        return result.stdout, json.loads((self.dir / "change.json").read_text())

    def test_first_install_then_a_change(self):
        out, change = self.install({"ui": {"DEFAULT_THEME": "gitea-dark"}})
        self.assertEqual(change["lines"], ["+ [ui] DEFAULT_THEME = gitea-dark"])
        self.assertEqual(change["host"], "home.gitea")
        self.assertIn("home.gitea application settings:", out)
        self.assertEqual(json.loads((self.etc / "app-settings.json").read_text()), {"ui": {"DEFAULT_THEME": "gitea-dark"}})
        self.assertFalse((self.etc / "app-settings.json.prev").exists())
        nix = (self.etc / "app-settings.nix").read_text()
        self.assertIn('"services"."gitea"."settings" = settings;', nix)
        self.assertIn("settings = override 2 values;", nix)

        # The run's events carry the change, for the web UI (plugins/callback/nixlab_events.py).
        events = [json.loads(line) for line in (self.dir / "events.jsonl").read_text().splitlines()]
        carried = [e["app_settings"] for e in events if "app_settings" in e]
        self.assertEqual(carried[0]["lines"], ["+ [ui] DEFAULT_THEME = gitea-dark"])
        self.assertEqual(carried[0]["host"], "home.gitea")

        _, change = self.install({"ui": {"DEFAULT_THEME": "arc-green"}})
        self.assertEqual(change["lines"], ["~ [ui] DEFAULT_THEME: gitea-dark -> arc-green"])
        self.assertEqual(json.loads((self.etc / "app-settings.json.prev").read_text()),
                         {"ui": {"DEFAULT_THEME": "gitea-dark"}})

    def test_unchanged_is_ok(self):
        self.install({"ui": {"DEFAULT_THEME": "gitea-dark"}})
        out, change = self.install({"ui": {"DEFAULT_THEME": "gitea-dark"}})
        self.assertFalse(change["changed"])
        # The one change is this test's own copy of the result.
        self.assertIn("changed=1 ", out)

    def test_check_mode_writes_nothing(self):
        out, change = self.install({"ui": {"DEFAULT_THEME": "gitea-dark"}}, check=True)
        self.assertEqual(change["lines"], ["+ [ui] DEFAULT_THEME = gitea-dark"])
        self.assertIn("home.gitea application settings:", out)
        self.assertFalse((self.etc / "app-settings.json").exists())

    def test_a_type_without_application_settings(self):
        self.install({}, option="")
        self.assertIn("{ }", (self.etc / "app-settings.nix").read_text())
        self.assertEqual(json.loads((self.etc / "app-settings.json").read_text()), {})


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
class Rollback(unittest.TestCase):
    """roles/nixos_base/tasks/app-settings-health.yml, on localhost with a
    stand-in nixos-rebuild and a local health URL."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.etc = self.dir / "etc"
        self.etc.mkdir()
        (self.etc / "app-settings.json").write_text('{"ui": {"A": 2}}\n')
        (self.etc / "app-settings.json.prev").write_text('{"ui": {"A": 1}}\n')
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "nixos-rebuild"
        fake.write_text(f'#!/bin/sh\necho "$@" >> {self.dir}/rebuild.log\n')
        fake.chmod(0o755)
        self.path = f"{bin_dir}:" + __import__("os").environ["PATH"]

    def health(self, url, **extra):
        vm = {"id": "home.gitea", "name": "gitea", "network": {"name": "home"}}
        change = {"changed": True, "lines": ["~ [ui] A: 1 -> 2"]}
        tasks = [{"ansible.builtin.include_role": {"name": "nixos_base", "tasks_from": "app-settings-health"}}]
        # The local connection runs modules with the controller's PATH.
        return run_play(self.dir, tasks, {"vm": vm, "nixos_base_etc_dir": str(self.etc),
                                          "nixos_base_app_settings_change": change,
                                          "nixos_base_app_settings_health": url,
                                          "nixos_base_app_settings_health_retries": 1,
                                          "nixos_base_app_settings_health_delay": 0, **extra},
                        env={"PATH": self.path})

    def test_failed_switch_rolls_back(self):
        """A service that won't start fails the switch itself (k3s): rolled back
        as for a failed check, even while something answers the check."""
        import http.server
        import threading
        server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        result = self.health(f"http://127.0.0.1:{server.server_address[1]}/", nixos_base_switch_failed=True,
                             nixos_base_switch_error="k3s.service failed")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.dir / "rebuild.log").read_text(), "switch --rollback\n")
        self.assertEqual(json.loads((self.etc / "app-settings.json").read_text()), {"ui": {"A": 1}})
        out = " ".join(result.stdout.split())
        self.assertIn("home.gitea failed to start its services", out)
        self.assertIn("and the service is healthy again", out)

    def test_failing_check_rolls_back(self):
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        result = self.health(f"http://127.0.0.1:{port}/api/healthz")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.dir / "rebuild.log").read_text(), "switch --rollback\n")
        self.assertEqual(json.loads((self.etc / "app-settings.json").read_text()), {"ui": {"A": 1}})
        out = " ".join(result.stdout.split())
        self.assertIn("home.gitea didn't pass its health check", out)
        self.assertIn("~ [ui] A: 1 -> 2", out)
        self.assertIn("still fails its health check, so the cause may not be the settings", out)
        self.assertIn("app-settings/home/gitea.yaml", out)

    def test_passing_check_changes_nothing(self):
        import http.server
        import threading
        server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        result = self.health(f"http://127.0.0.1:{server.server_address[1]}/")
        self.assertEqual(result.returncode, 0, result.stdout[-2000:])
        self.assertFalse((self.dir / "rebuild.log").exists())
        self.assertEqual(json.loads((self.etc / "app-settings.json").read_text()), {"ui": {"A": 2}})


@unittest.skipUnless(__import__("os").environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
class NixEvaluation(unittest.TestCase):
    """app-settings.nix merged with what the gitea role sets, in the nixpkgs
    flake.nix pins: the file's values win key by key, and the role's other
    keys in the same section stay (decision 5)."""

    def test_gitea(self):
        import jinja2
        cfg = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cfg)
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["to_json"] = json.dumps
        vm = {"app_settings_option": "services.gitea.settings", "app_settings_depth": 2}
        (cfg / "app-settings.nix").write_text(
            env.from_string((ROOT / "roles/nixos_base/templates/app-settings.nix.j2").read_text()).render(vm=vm))
        (cfg / "app-settings.json").write_text(json.dumps(
            {"server": {"LANDING_PAGE": "explore"}, "actions": {"ENABLED": False},
             "migrations": {"ALLOW_LOCALNETWORKS": True, "ALLOWED_DOMAINS": "git.lab.home.arpa"}}))
        (cfg / "configuration.nix").write_text(
            '{ imports = [ ./app-settings.nix ]; services.gitea.enable = true;'
            ' services.gitea.settings = { server.HTTP_PORT = 3001; server.DOMAIN = "git.home.arpa";'
            ' actions.ENABLED = true; };'
            ' fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
            ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "26.05"; }\n')
        image = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", "nixos-lab:nix"],
                               capture_output=True, text=True).stdout.split(":")[-1][:12]
        expr = ('let f = builtins.getFlake "path:/repo"; c = (f.inputs.nixpkgs.lib.nixosSystem {'
                ' system = "x86_64-linux"; modules = [ /cfg/configuration.nix ]; }).config;'
                ' in { s = c.services.gitea.settings.server; a = c.services.gitea.settings.actions;'
                ' m = c.services.gitea.settings.migrations; }')
        result = subprocess.run(
            ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{cfg}:/cfg:ro",
             "-v", f"nixos-lab-nix-{image}:/nix", "nixos-lab:nix", "nix", "--extra-experimental-features",
             "nix-command flakes", "eval", "--json", "--impure", "--expr", expr],
            capture_output=True, text=True, timeout=1200)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        got = json.loads(result.stdout)
        self.assertEqual(got["s"]["LANDING_PAGE"], "explore")
        # Not the module's defaults (3000, localhost): the role's whole
        # [server] section must stay beside the file's key.
        self.assertEqual(got["s"]["HTTP_PORT"], 3001)
        self.assertEqual(got["s"]["DOMAIN"], "git.home.arpa")
        self.assertIs(got["a"]["ENABLED"], False)
        self.assertEqual(got["m"], {"ALLOW_LOCALNETWORKS": True, "ALLOWED_DOMAINS": "git.lab.home.arpa"})


try:
    from test_ui_server import ORIGIN, UiTestCase
except ImportError:  # the web UI's packages aren't installed
    UiTestCase = None


@unittest.skipIf(UiTestCase is None, "needs the web UI's packages")
class Endpoints(UiTestCase if UiTestCase else unittest.TestCase):
    """The web UI's preview, save, history, delete and diagram with
    application settings (phase 3)."""

    def setUp(self):
        super().setUp()
        self.sign_in()
        self.nets = self.repo / "networks"
        self.git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.nets, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.nets, check=True)
        subprocess.run(self.git + ["commit", "-q", "-m", "start"], cwd=self.nets, check=True)

    def write(self, host, text, network="home"):
        path = self.nets / "app-settings" / network / f"{host}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_schema_describes_gitea(self):
        spec = self.client.get("/api/schema").json()["app_settings"]
        self.assertEqual(sorted(spec), ["garage", "gitea", "jupyter", "k3s_agent", "k3s_server", "kafka", "ldap", "monitoring", "nats", "postgres", "rabbitmq", "spark_driver", "spark_master", "spark_worker"])
        self.assertEqual(spec["gitea"]["option"], "services.gitea.settings")
        self.assertIn("migrations", spec["gitea"]["catalogue"]["keys"])

    def test_open_lists_the_files(self):
        self.write("gitea", "ui:\n  DEFAULT_THEME: gitea-dark\n")
        files = self.client.get("/api/networks/home").json()["app_settings"]
        self.assertEqual(files["gitea"]["values"], {"ui": {"DEFAULT_THEME": "gitea-dark"}})
        self.assertEqual(files["gitea"]["file"], "app-settings/home/gitea.yaml")
        self.assertFalse(files["gitea"]["changed"])

    def test_preview_a_change(self):
        change = {"op": "set", "path": ["migrations", "ALLOW_LOCALNETWORKS"], "value": True}
        data = self.client.post("/api/networks/home/preview", json={"app_settings": {"gitea": {"changes": [change]}}},
                                headers=ORIGIN).json()
        gitea = data["app_settings"]["gitea"]
        self.assertTrue(gitea["changed"] and gitea["exists"])
        self.assertEqual(gitea["values"], {"migrations": {"ALLOW_LOCALNETWORKS": True}})
        self.assertIn("+++ app-settings/home/gitea.yaml (edited)", gitea["diff"])
        self.assertEqual(gitea["hash"], "")
        self.assertEqual(data["changes"]["app_settings"], ["gitea"])
        self.assertEqual(data["changes"]["structure"], [{
            "path": ["app_settings", "gitea", "migrations"], "kind": "add", "old": None,
            "new": {"ALLOW_LOCALNETWORKS": True},
            "label": 'gitea: application settings + migrations {"ALLOW_LOCALNETWORKS": true}'}])
        self.assertEqual(data["summary"], "home: change application settings of gitea")
        self.assertTrue(data["valid"])
        self.assertFalse((self.nets / "app-settings").exists())

    def test_preview_checks_the_draft(self):
        change = {"op": "set", "path": ["server", "HTTP_PORT"], "value": 1}
        data = self.client.post("/api/networks/home/preview", json={"app_settings": {"gitea": {"changes": [change]}}},
                                headers=ORIGIN).json()
        self.assertFalse(data["valid"])
        self.assertTrue(any("HTTP_PORT is set by the gitea role" in e for e in data["errors"]), data["errors"])

    def test_deleting_the_last_key_removes_its_section(self):
        self.write("gitea", "ui:\n  DEFAULT_THEME: gitea-dark\nmigrations:\n  MAX_ATTEMPTS: 3\n")
        change = {"op": "delete", "path": ["ui", "DEFAULT_THEME"]}
        data = self.client.post("/api/networks/home/preview", json={"app_settings": {"gitea": {"changes": [change]}}},
                                headers=ORIGIN).json()
        self.assertEqual(data["app_settings"]["gitea"]["text"], "migrations:\n  MAX_ATTEMPTS: 3\n")

    def test_save_commits_both_files_together(self):
        opened = self.client.get("/api/networks/home").json()
        body = {"base_hash": opened["hash"], "text": opened["text"],
                "app_settings": {"gitea": {"base_hash": "", "text": "ui:\n  DEFAULT_THEME: gitea-dark\n"}}}
        response = self.client.put("/api/networks/home", json=body, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((self.nets / "app-settings/home/gitea.yaml").read_text(), "ui:\n  DEFAULT_THEME: gitea-dark\n")
        self.assertTrue(response.json()["commit"])
        log = subprocess.run(["git", "log", "-1", "--format=%s", "--name-only"], cwd=self.nets,
                             capture_output=True, text=True).stdout
        self.assertIn("home: change application settings of gitea", log)
        self.assertIn("app-settings/home/gitea.yaml", log)

        history = self.client.get("/api/networks/home/history").json()["commits"]
        self.assertEqual(history[0]["app_settings"], ["gitea"])

        # Deleting it.
        opened = self.client.get("/api/networks/home").json()
        body = {"base_hash": opened["hash"], "text": opened["text"],
                "app_settings": {"gitea": {"base_hash": opened["app_settings"]["gitea"]["hash"], "text": None}}}
        response = self.client.put("/api/networks/home", json=body, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse((self.nets / "app-settings" / "home").exists())

    def test_save_refuses_a_stale_file_and_problems(self):
        opened = self.client.get("/api/networks/home").json()
        self.write("gitea", "ui:\n  DEFAULT_THEME: x\n")
        body = {"base_hash": opened["hash"], "text": opened["text"],
                "app_settings": {"gitea": {"base_hash": "", "text": "ui:\n  DEFAULT_THEME: y\n"}}}
        response = self.client.put("/api/networks/home", json=body, headers=ORIGIN)
        self.assertEqual(response.status_code, 409)
        self.assertIn("app-settings/home/gitea.yaml changed on disk", response.json()["detail"])

        (self.nets / "app-settings/home/gitea.yaml").unlink()
        body["app_settings"]["gitea"]["text"] = "security:\n  SECRET_KEY: abc\n"
        response = self.client.put("/api/networks/home", json=body, headers=ORIGIN)
        self.assertEqual(response.status_code, 422)
        self.assertFalse((self.nets / "app-settings/home/gitea.yaml").exists())

    def test_roles(self):
        """Decision 8: viewers read and preview; saving needs operator."""
        from ui.server.access import needed_role
        self.assertEqual(needed_role("GET", "/api/networks/home"), "viewer")
        self.assertEqual(needed_role("POST", "/api/networks/home/preview"), "viewer")
        self.assertEqual(needed_role("PUT", "/api/networks/home"), "operator")

    def test_pending_after_a_deploy(self):
        self.write("gitea", "ui:\n  DEFAULT_THEME: gitea-dark\n")
        run = self.repo / "ui-runs" / "20261217-080000-deploy-host-abcdef"
        run.mkdir(parents=True)
        (run / "run.json").write_text(json.dumps({"id": run.name, "status": "succeeded",
                                                  "finished": "2026-12-17T08:01:00"}))
        events = [{"type": "result", "status": "ok", "host": "home.gitea",
                   "app_settings": {"host": "home.gitea", "changed": True, "values": {"ui": {"DEFAULT_THEME": "auto"}}}},
                  {"type": "stats", "hosts": {"home.gitea": {"failures": 0, "unreachable": 0}}}]
        (run / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        self.assertEqual(self.client.get("/api/networks/home/diagram").json()["app_settings_pending"], ["gitea"])
        events[0]["app_settings"]["values"] = {"ui": {"DEFAULT_THEME": "gitea-dark"}}
        (run / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        self.assertEqual(self.client.get("/api/networks/home/diagram").json()["app_settings_pending"], [])


class MoreTypes(unittest.TestCase):
    """Phase 4: monitoring (Grafana), postgres, ldap (lldap), garage and nats."""

    def problems(self, kind, values):
        return nc.app_settings_problems(nc.app_settings_spec(kind), values, "f.yaml", kind)

    def assertOk(self, kind, values):
        self.assertEqual(self.problems(kind, values), ([], []))

    def assertError(self, kind, values, fragment):
        errors, _ = self.problems(kind, values)
        self.assertTrue(any(fragment in e for e in errors), f"no error containing {fragment!r} in {errors}")

    def assertWarning(self, kind, values, fragment):
        _, warnings = self.problems(kind, values)
        self.assertTrue(any(fragment in w for w in warnings), f"no warning containing {fragment!r} in {warnings}")

    def test_kafka(self):
        self.assertOk("kafka", {"log.retention.hours": 72, "num.partitions": 3, "auto.create.topics.enable": True,
                                "default.replication.factor": 1, "log.cleanup.policy": "compact"})
        self.assertError("kafka", {"listeners": "PLAINTEXT://:9092"}, "use settings.port")
        self.assertError("kafka", {"advertised.listeners": "CLIENT://x:9092"}, "use settings.port")
        self.assertError("kafka", {"node.id": 2}, "use settings.node_id")
        self.assertError("kafka", {"listener.name.client.ssl.client.auth": "required"}, "can't be changed here")
        self.assertError("kafka", {"sasl.enabled.mechanisms": "PLAIN"}, "can't be changed here")
        self.assertError("kafka", {"super.users": "User:x"}, "can't be changed here")
        self.assertError("kafka", {"allow.everyone.if.no.acl.found": True}, "can't be changed here")
        self.assertError("kafka", {"controller.quorum.voters": "1@x:9093"}, "can't be changed here")
        self.assertError("kafka", {"config.providers": "env"}, "can't be changed here")
        self.assertError("kafka", {"log.dirs": "/tmp"}, "can't be changed here")
        self.assertError("kafka", {"log.retention.hours": "${file:/run/credentials/apache-kafka.service/secrets.properties:admin_password}"},
                         "config providers")
        self.assertWarning("kafka", {"log.retention.hour": 72}, "Did you mean log.retention.hours?")

    def test_rabbitmq(self):
        self.assertOk("rabbitmq", {"vm_memory_high_watermark.relative": 0.6, "disk_free_limit.absolute": "2GB",
                                   "default_queue_type": "quorum", "log.console.level": "info"})
        self.assertError("rabbitmq", {"listeners.tcp.default": 5673}, "use settings.port")
        self.assertError("rabbitmq", {"management.tcp.port": 15673}, "use settings.management")
        self.assertError("rabbitmq", {"default_user": "x"}, "can't be changed here")
        self.assertError("rabbitmq", {"ssl_options.verify": "verify_peer"}, "can't be changed here")
        self.assertError("rabbitmq", {"cluster_formation.peer_discovery_backend": "classic_config"}, "can't be changed")
        self.assertWarning("rabbitmq", {"vm_memory_high_watermark.relativ": 0.6}, "Did you mean vm_memory_high_watermark.relative?")
        # A $name segment in the catalogue stands for any one segment.
        self.assertOk("rabbitmq", {"deprecated_features.permit.transient_nonexcl_queues": True})

    def test_every_type_with_a_spec(self):
        kinds = sorted(k for k in nc.HOST_TYPES if nc.app_settings_spec(k))
        self.assertEqual(kinds, ["garage", "gitea", "jupyter", "k3s_agent", "k3s_server", "kafka", "ldap", "monitoring", "nats", "postgres", "rabbitmq", "spark_driver", "spark_master", "spark_worker"])
        for k in ("router", "openbao"):
            self.assertIsNone(nc.app_settings_spec(k))

    def test_reserved_names_are_known(self):
        """A reserved section or key the catalogue doesn't know is likely a typo."""
        for kind in ("gitea", "monitoring", "postgres"):
            spec = nc.app_settings_spec(kind)
            keys = spec["catalogue"]["keys"]
            for r in spec["reserved"]:
                # postgresql.conf's include directives aren't parameters, and
                # config_file is set on the command line only.
                if kind == "postgres" and (r["path"][0].startswith("include") or r["path"][0] == "config_file"):
                    continue
                with self.subTest(kind=kind, path=r["path"]):
                    self.assertIn(r["path"][0], keys)

    def test_grafana(self):
        self.assertOk("monitoring", {"users": {"default_theme": "light"}, "auth.anonymous": {"enabled": True}})
        self.assertError("monitoring", {"server": {"http_port": 3001}}, "use settings.http_port")
        self.assertError("monitoring", {"paths": {"data": "/tmp"}}, "[paths] is set by the monitoring role")
        self.assertError("monitoring", {"smtp": {"password": "x"}}, "looks like a secret")
        self.assertError("monitoring", {"server": {"domain": "$__file{/run/credentials/grafana.service/secret_key}"}},
                         "can't contain $__file{: Grafana reads files")
        self.assertWarning("monitoring", {"users": {"default_them": "light"}}, "Did you mean [users] default_theme?")

    def test_postgres(self):
        self.assertOk("postgres", {"shared_buffers": "256MB", "work_mem": "16MB", "log_min_duration_statement": 500,
                                   "jit": "off"})
        self.assertError("postgres", {"port": 5433}, "port is set by the postgres role; use settings.port")
        self.assertError("postgres", {"listen_addresses": "*"}, "can't be changed here")
        self.assertError("postgres", {"shared": {"buffers": 1}}, "is one level too deep")
        self.assertWarning("postgres", {"shared_buffer": "256MB"}, "Did you mean shared_buffers?")
        self.assertWarning("postgres", {"jit": "sometimes"}, "jit is on or off")

    def test_lldap(self):
        self.assertOk("ldap", {"verbose": True, "smtp_options": {"enable_password_reset": True, "server": "mail"}})
        self.assertError("ldap", {"smtp_options": {"password": "x"}}, "smtp_options.password looks like a secret")
        self.assertError("ldap", {"ldap_port": 3891}, "use settings.ldap_port")
        self.assertError("ldap", {"ldaps_options": {"enabled": True}}, "ldaps_options is set by the ldap role")

    def test_garage(self):
        self.assertOk("garage", {"s3_api": {"root_domain": ".s3.lab"}, "block_size": "10M"})
        self.assertError("garage", {"s3_api": {"api_bind_addr": "[::]:3999"}}, "use settings.s3_port")
        self.assertError("garage", {"admin": {"api_bind_addr": "0.0.0.0:3903"}}, "admin is set by the garage role")

    def test_nats(self):
        self.assertOk("k3s_server", {"etcd-snapshot-retention": 10, "secrets-encryption": True})
        self.assertError("k3s_server", {"https-listen-port": 7443}, "use settings.api_port")
        self.assertError("k3s_server", {"cluster-cidr": "10.50.0.0/16"}, "use settings.cluster_cidr")
        self.assertError("k3s_server", {"tls-san": "x"}, "tls-san")
        self.assertError("k3s_agent", {"server": "https://x:6443"}, "server")
        self.assertOk("k3s_agent", {"protect-kernel-defaults": True})
        self.assertOk("jupyter", {"Spawner": {"default_url": "/lab", "http_timeout": 60},
                                  "JupyterHub": {"shutdown_on_logout": True}})
        self.assertError("jupyter", {"JupyterHub": {"port": 9000}}, "use settings.port")
        self.assertError("jupyter", {"Authenticator": {"admin_users": "x"}}, "use settings.admins")
        self.assertError("jupyter", {"PAMAuthenticator": {"service": "x"}}, "can't be changed here")
        self.assertError("jupyter", {"JupyterHub": {"cookie_secret": "abc"}}, "looks like a secret")
        self.assertOk("nats", {"max_payload": 2097152, "write_deadline": "10s"})
        self.assertError("nats", {"jetstream": {"max_file_store": 1}}, "use settings.jetstream")
        self.assertError("nats", {"port": 4223}, "use settings.port")


class HealthTcp(Rollback):
    """The health check as tcp://<host>:<port>, for postgres and garage."""

    def test_failing_check_rolls_back(self):
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        result = self.health(f"tcp://127.0.0.1:{port}")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.dir / "rebuild.log").read_text(), "switch --rollback\n")
        out = " ".join(result.stdout.split())
        self.assertIn("still fails its health check", out)

    def test_passing_check_changes_nothing(self):
        import socket
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen()
        self.addCleanup(server.close)
        result = self.health(f"tcp://127.0.0.1:{server.getsockname()[1]}")
        self.assertEqual(result.returncode, 0, result.stdout[-2000:])
        self.assertFalse((self.dir / "rebuild.log").exists())


@unittest.skipUnless(__import__("os").environ.get("NIXLAB_TEST_NIX") == "1", "set NIXLAB_TEST_NIX=1 to evaluate with Nix")
class NixMoreTypes(unittest.TestCase):
    """Each type's app-settings.nix merged with what its role sets, in the
    pinned nixpkgs: the file's value wins, the role's others stay."""

    def evaluate(self, option, depth, values, role, expr_tail, build=None):
        import jinja2
        cfg = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cfg)
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["to_json"] = json.dumps
        vm = {"app_settings_option": option, "app_settings_depth": depth}
        (cfg / "app-settings.nix").write_text(
            env.from_string((ROOT / "roles/nixos_base/templates/app-settings.nix.j2").read_text()).render(vm=vm))
        (cfg / "app-settings.json").write_text(json.dumps(values))
        (cfg / "configuration.nix").write_text(
            "{ config, pkgs, lib, ... }: { imports = [ ./app-settings.nix ] ++ (if builtins.pathExists ./role.nix then [ ./role.nix ] else []); "
            + role + ' fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
            ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "26.05"; }\n')
        if build:
            (cfg / "role.nix").write_text(build)
        image = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", "nixos-lab:nix"],
                               capture_output=True, text=True).stdout.split(":")[-1][:12]
        expr = ('let f = builtins.getFlake "path:/repo"; c = (f.inputs.nixpkgs.lib.nixosSystem {'
                ' system = "x86_64-linux"; modules = [ /cfg/configuration.nix ]; }).config; in ' + expr_tail)
        result = subprocess.run(
            ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{cfg}:/cfg:ro",
             "-v", f"nixos-lab-nix-{image}:/nix", "nixos-lab:nix", "nix", "--extra-experimental-features",
             "nix-command flakes", "eval", "--json", "--impure", "--expr", expr],
            capture_output=True, text=True, timeout=1800)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        return json.loads(result.stdout)

    def test_grafana(self):
        got = self.evaluate("services.grafana.settings", 2,
                            {"users": {"allow_sign_up": True, "default_theme": "light"}},
                            'services.grafana.enable = true; services.grafana.settings = { server.http_port = 3001;'
                            ' users.allow_sign_up = false; security.secret_key = "x"; };',
                            "c.services.grafana.settings")
        self.assertEqual(got["server"]["http_port"], 3001)
        self.assertEqual(got["users"]["allow_sign_up"], True)
        self.assertEqual(got["users"]["default_theme"], "light")

    def test_postgres(self):
        got = self.evaluate("services.postgresql.settings", 1, {"work_mem": "16MB", "password_encryption": "md5"},
                            'services.postgresql.enable = true; services.postgresql.settings.port = 5433;'
                            ' services.postgresql.settings.password_encryption = "scram-sha-256";',
                            "c.services.postgresql.settings")
        self.assertEqual(got["port"], 5433)
        self.assertEqual(got["work_mem"], "16MB")
        # Reserved, so validation refuses it; here it only shows the priority.
        self.assertEqual(got["password_encryption"], "md5")

    def test_lldap_and_garage(self):
        got = self.evaluate("services.lldap.settings", "any", {"smtp_options": {"server": "mail"}, "verbose": True},
                            'services.lldap.enable = true; services.lldap.settings = { ldap_port = 3891; ldap_base_dn = "dc=lab";'
                            ' smtp_options.port = 25; ldap_user_pass_file = "/x"; };',
                            "c.services.lldap.settings")
        self.assertEqual((got["ldap_port"], got["verbose"]), (3891, True))
        self.assertEqual(got["smtp_options"], {"server": "mail", "port": 25})
        got = self.evaluate("services.garage.settings", "any", {"s3_api": {"root_domain": ".s3"}},
                            'services.garage.enable = true; services.garage.package = pkgs.garage_2;'
                            ' services.garage.settings = { replication_factor = 1; s3_api.s3_region = "garage"; };',
                            "c.services.garage.settings")
        self.assertEqual(got["s3_api"], {"root_domain": ".s3", "s3_region": "garage"})

    def test_nats_conf_is_checked(self):
        """nats.nix's option, its lines in nats.conf, and nats-server -t on
        the whole file when the unit is built: good values build, a key
        nats-server doesn't know stops the build (decision 12)."""
        import jinja2
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        role = env.from_string((ROOT / "roles/nats/templates/nats.nix.j2").read_text()).render(
            nats_vm_name="nats", nats_port=4222, nats_monitor_port=8222, nats_max_memory="64MB", nats_max_file="1GB")
        image = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", "nixos-lab:nix"],
                               capture_output=True, text=True).stdout.split(":")[-1][:12]
        for values, ok in (({"max_payload": 2097152, "write_deadline": "10s"}, True), ({"no_such_setting": 1}, False)):
            with self.subTest(values=values):
                cfg = pathlib.Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, cfg)
                vm = {"app_settings_option": "nixlab.nats.settings", "app_settings_depth": "any"}
                tmpl = jinja2.Environment(undefined=jinja2.StrictUndefined)
                tmpl.filters["to_json"] = json.dumps
                (cfg / "app-settings.nix").write_text(tmpl.from_string(
                    (ROOT / "roles/nixos_base/templates/app-settings.nix.j2").read_text()).render(vm=vm))
                (cfg / "app-settings.json").write_text(json.dumps(values))
                (cfg / "nats.nix").write_text(role)
                (cfg / "configuration.nix").write_text(
                    '{ imports = [ ./app-settings.nix ./nats.nix ]; services.nats.enable = true;'
                    ' fileSystems."/" = { device = "/dev/sda1"; fsType = "ext4"; };'
                    ' boot.loader.grub.devices = [ "/dev/sda" ]; system.stateVersion = "26.05"; }\n')
                expr = ('let f = builtins.getFlake "path:/repo"; c = (f.inputs.nixpkgs.lib.nixosSystem {'
                        ' system = "x86_64-linux"; modules = [ /cfg/configuration.nix ]; }).config;'
                        ' in c.systemd.units."nats.service".unit')
                result = subprocess.run(
                    ["docker", "run", "--rm", "-v", f"{ROOT}:/repo:ro", "-v", f"{cfg}:/cfg:ro",
                     "-v", f"nixos-lab-nix-{image}:/nix", "nixos-lab:nix", "nix", "--extra-experimental-features",
                     "nix-command flakes", "build", "--no-link", "--print-build-logs", "--impure", "--expr", expr],
                    capture_output=True, text=True, timeout=1800)
                if ok:
                    self.assertEqual(result.returncode, 0, result.stderr[-3000:])
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("no_such_setting", result.stderr)


class CataloguePerRelease(unittest.TestCase):
    """F13.4: a host's application settings are checked against its
    template's release's catalogue, else the newest one, with a note."""

    def setUp(self):
        self.files = load_networks()
        self.settings = gitea({"migrations": {"ALLOWED_DOMAINS": "git.lab.home.arpa"}})

    def templates(self, release):
        templates = json.loads(json.dumps(TEMPLATES))
        templates["templates"]["nixos-2605"]["release"] = release
        return templates

    def warnings(self, release):
        return nc.network_config_warnings(self.files, self.templates(release), TEMPLATE_IP, self.settings)

    def test_catalogues_by_release(self):
        found = nc.app_settings_catalogues("gitea")
        self.assertIn("26.05", found)
        self.assertTrue(all(c["release"] == r for r, c in found.items()))
        self.assertEqual(nc.app_settings_catalogues("ldap"), {})
        self.assertEqual(nc.app_settings_catalogue("ldap", "26.05"), (None, None, True))

    def test_the_hosts_own_release(self):
        self.assertEqual(self.warnings("26.05"), [])
        catalogue, release, exact = nc.app_settings_catalogue("gitea", "26.05")
        self.assertEqual((catalogue["release"], release, exact), ("26.05", "26.05", True))

    def test_another_release_another_catalogue(self):
        # Upstream renamed it; the key gitea on 26.11 knows is ALLOWED_HOST_LIST.
        if "26.11" not in nc.app_settings_catalogues("gitea"):
            self.skipTest("no 26.11 catalogue")
        found = self.warnings("26.11")
        self.assertEqual(len(found), 1, found)
        self.assertIn("ALLOWED_DOMAINS isn't a setting gitea", found[0])

    def test_a_release_without_one_falls_back_to_the_newest(self):
        newest = max(nc.app_settings_catalogues("gitea"), key=nc._release_key)
        catalogue, release, exact = nc.app_settings_catalogue("gitea", "35.05")
        self.assertEqual((release, exact), (newest, False))
        found = [w for w in self.warnings("35.05") if "no catalogue" in w]
        self.assertEqual(len(found), 1, found)
        self.assertIn("there's no catalogue of gitea's settings for release 35.05 yet, so they were checked "
                      f"against release {newest}'s", found[0])
        self.assertIn("scripts/app-settings-keys --template <a 35.05 template> gitea", found[0])

    def test_unknown_release_takes_the_newest_without_a_note(self):
        catalogue, release, exact = nc.app_settings_catalogue("gitea")
        self.assertEqual(release, max(nc.app_settings_catalogues("gitea"), key=nc._release_key))
        self.assertTrue(exact)

    def test_the_spec_carries_the_newest(self):
        spec = nc.app_settings_spec("gitea")
        self.assertEqual(spec["catalogue_release"], max(nc.app_settings_catalogues("gitea"), key=nc._release_key))


if __name__ == "__main__":
    unittest.main()
