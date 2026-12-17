"""Tests for application settings (docs/plans/APP-SETTINGS.md): reading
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
    def setUp(self):
        self.files = load_networks()

    def errors(self, settings):
        return nc.network_config_errors(self.files, TEMPLATE_VM_ID, TEMPLATE_IP, settings)

    def warnings(self, settings):
        return nc.network_config_warnings(self.files, TEMPLATE_VM_ID, TEMPLATE_IP, settings)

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
        data = json.loads((ROOT / "roles" / "gitea" / "app-settings-keys.json").read_text())
        self.assertEqual(data["package"], "gitea")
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


if __name__ == "__main__":
    unittest.main()
