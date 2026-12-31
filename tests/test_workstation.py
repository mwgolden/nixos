"""Tests for plugins/filter/workstation.py: settings.tools,
settings.environment, and what the deploy installs, upgrades or removes.

    .venv/bin/python -m unittest discover -s tests
"""

import base64
import importlib.util
import json
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "workstation", ROOT / "plugins" / "filter" / "workstation.py")
ws = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ws)

HOME = "/home/dev"


def installed(npm=None, uv=None, curl=None, available=("npm", "uv")):
    return {"npm": npm or {}, "uv": uv or {}, "curl": curl or {},
            "available": {k: k in available for k in ("npm", "uv")}}


def plan(tools, record=None, inst=None, upgrade=False):
    return [(a["action"], a["entry"]["name"])
            for a in ws.workstation_tool_actions(tools, record or [], inst or installed(), upgrade, HOME)]


class ToolChecks(unittest.TestCase):
    def assertValid(self, tools):
        self.assertEqual(ws.workstation_tools_errors(tools), [])

    def assertInvalid(self, tools, text):
        errors = ws.workstation_tools_errors(tools)
        self.assertTrue(any(text in e for e in errors), errors)

    def test_valid_tools(self):
        self.assertValid([
            {"npm": "@anthropic-ai/claude-code"},
            {"npm": "typescript", "version": "5.6.3"},
            {"npm": "pkg", "version": "1.0.0-beta.2"},
            {"uv": "ruff", "version": "0.8.4"},
            {"uv": "llm", "with": ["llm-anthropic==0.12", "llm-gpt4all"], "python": "3.12"},
            {"uv": "httpie[socks]"},
            {"uv": "black", "version": "24.1.0rc1"},
            {"curl": "https://example.com/install.sh", "creates": "~/.local/bin/example"},
        ])

    def test_not_a_list(self):
        self.assertInvalid({"uv": "ruff"}, "must be a list")

    def test_one_kind_per_entry(self):
        self.assertInvalid([{"uv": "ruff", "npm": "ruff"}], "exactly one of")
        self.assertInvalid([{"pip": "ruff"}], "exactly one of")

    def test_injection_in_names(self):
        self.assertInvalid([{"npm": "x; rm -rf ~"}], "npm package name")
        self.assertInvalid([{"uv": "ruff && curl evil"}], "PyPI package name")
        self.assertInvalid([{"uv": "llm", "with": ["a b"]}], "with entry")
        self.assertInvalid([{"uv": "llm", "with": ["--index-url=http://x"]}], "with entry")

    def test_version_goes_in_version(self):
        self.assertInvalid([{"uv": "ruff==0.8"}], "PyPI package name")
        self.assertInvalid([{"npm": "typescript@5.6.3"}], "npm package name")

    def test_ranges_not_allowed(self):
        self.assertInvalid([{"npm": "typescript", "version": "^5.6"}], "one exact version")
        self.assertInvalid([{"uv": "ruff", "version": ">=0.8,<0.9"}], "one exact version")
        self.assertInvalid([{"npm": "typescript", "version": "5.6"}], "one exact version")

    def test_unquoted_version(self):
        self.assertInvalid([{"uv": "ruff", "version": 0.1}], "quoted text")

    def test_version_only_on_npm_and_uv(self):
        self.assertInvalid([{"curl": "https://x.dev/i.sh", "creates": "~/.local/bin/x",
                             "version": "1.0.0"}], "unknown setting version")
        self.assertInvalid([{"npm": "typescript", "with": ["x"]}], "unknown setting with")

    def test_curl(self):
        self.assertInvalid([{"curl": "http://example.com/i.sh", "creates": "~/x"}], "https://")
        self.assertInvalid([{"curl": "https://example.com/i.sh"}], "settings.tools[0].creates must be a path in the user's home")
        self.assertInvalid([{"curl": "https://example.com/i.sh", "creates": "/usr/bin/x"}], "settings.tools[0].creates must be a path in the user's home")
        self.assertInvalid([{"curl": "https://example.com/i.sh", "creates": "~/../root/x"}], "settings.tools[0].creates must be a path in the user's home")

    def test_python(self):
        self.assertInvalid([{"uv": "llm", "python": 3.12}], "python must be")
        self.assertInvalid([{"uv": "llm", "python": "2.7"}], "python must be")

    def test_source_installs(self):
        self.assertValid([
            {"uv": "mytool", "repo": "owner/mytool", "ref": "v0.3.0"},
            {"uv": "httpie[socks]", "repo": "httpie/cli"},
            {"npm": "@scope/thing", "repo": "owner/thing", "ref": "9f1c2e7"},
            {"npm": "n", "repo": "tj/n", "ref": "master"},
            {"uv": "x", "repo": "a-b/x.y_z", "ref": "2.0.0+build.1"},
        ])

    def test_repo_with_version(self):
        self.assertInvalid([{"uv": "mytool", "repo": "owner/mytool", "version": "0.3.0"}],
                           "version doesn't go with repo")

    def test_ref_without_repo(self):
        self.assertInvalid([{"npm": "typescript", "ref": "v5.6.3"}], "ref goes with repo")

    def test_bad_repos(self):
        for repo in ("owner", "owner/repo/extra", "-owner/repo", "owner/..", "owner/.",
                     "owner/re po", "https://github.com/owner/repo", "o;x/repo", 5):
            self.assertInvalid([{"uv": "x", "repo": repo}], "repo must be a GitHub repository")
        self.assertInvalid([{"uv": "x", "repo": "owner/repo.git"}], "without .git")

    def test_bad_refs(self):
        for ref in ("--upload-pack=x", "-x", "a b", "feature/x", "..", "a..b", ".hidden", "main.lock",
                    "v1.", "a;b", "$(x)", ""):
            self.assertInvalid([{"uv": "x", "repo": "owner/x", "ref": ref}], "ref must be a tag")
        self.assertInvalid([{"uv": "x", "repo": "owner/x", "ref": 1.2}], "ref must be quoted text")

    def test_repo_not_on_curl(self):
        self.assertInvalid([{"curl": "https://example.com/i.sh", "creates": "~/.local/bin/i",
                             "repo": "owner/x"}], "unknown setting repo")

    def test_messages_start_with_the_key_they_are_about(self):
        """The web UI puts each message at its field (docs/plans/GITHUB-TOOLS.md,
        "Problems at the fields"): "settings.tools[i].<key> ...", or the
        entry's own "settings.tools[i] (<kind>: <name>): ..." for the rest."""
        errors = ws.workstation_tools_errors([
            {"uv": "ruff", "version": "0.1"},
            {"github": "o/r", "ref": "main", "bin": ["-x"]},
            {"uv": "ruff", "pip": "x"},
            {"pip": "x"},
        ])
        self.assertEqual([e.split(" ", 1)[0] for e in errors], [
            "settings.tools[1].ref", "settings.tools[1].bin", "settings.tools[2]", "settings.tools[2]", "settings.tools[3]"])
        self.assertIn("settings.tools[2] (uv: ruff): unknown setting pip.", errors[2])
        self.assertIn("settings.tools[2] (uv: ruff): listed twice, also as settings.tools[0] (uv: ruff).", errors[3])

    def test_duplicates(self):
        self.assertInvalid([{"uv": "ruff"}, {"uv": "Ruff"}], "listed twice")
        self.assertInvalid([{"uv": "my_tool"}, {"uv": "my-tool"}], "listed twice")
        self.assertValid([{"uv": "ruff"}, {"npm": "ruff"}])


class EnvironmentChecks(unittest.TestCase):
    def errors(self, env, secrets=None, names=None):
        secrets = secrets or {}
        names = names if names is not None else ["WORKSTATION_ENV_" + n for n in secrets]
        return ws.workstation_env_errors(env, secrets, names)

    def test_valid(self):
        self.assertEqual(self.errors({"EDITOR": "vim", "DEBUG": 1, "ON": True},
                                     {"ANTHROPIC_API_KEY": "sk"}), [])

    def test_secret_prefix_removed(self):
        self.assertEqual(ws.workstation_secret_env(
            {"WORKSTATION_PASSWORD_HASH": "$6$x", "WORKSTATION_ENV_TOKEN": "t"}), {"TOKEN": "t"})

    def test_bad_names(self):
        self.assertTrue(self.errors({"MY-KEY": "x"}))
        self.assertTrue(self.errors({"1X": "x"}))
        self.assertTrue(self.errors({}, names=["WORKSTATION_ENV_MY-KEY"]))

    def test_reserved(self):
        for name in ("PATH", "HOME", "SHELL", "npm_config_prefix", "LD_PRELOAD", "NIX_PATH"):
            self.assertTrue(self.errors({name: "x"}), name)
        self.assertTrue(self.errors({}, {"PATH": "x"}))

    def test_not_a_single_value(self):
        self.assertTrue(self.errors({"X": None}))
        self.assertTrue(self.errors({"X": ["a"]}))

    def test_clash(self):
        errors = self.errors({"TOKEN": "a"}, {"TOKEN": "b"})
        self.assertTrue(any("both" in e for e in errors), errors)

    def test_errors_never_show_values(self):
        errors = self.errors({"PATH": "secret-value"}, {"HOME": "other-secret"})
        self.assertFalse(any("secret" in e and "value" in e for e in errors))
        self.assertFalse(any("other-secret" in e for e in errors))


class EnvFile(unittest.TestCase):
    def source(self, text):
        """The variables bash sees after sourcing the file the way
        configuration.nix does."""
        script = 'set -a; . /dev/stdin; set +a; env -0'
        out = subprocess.run(["bash", "-c", script], input=text, capture_output=True,
                             text=True, env={"HOME": HOME, "PATH": "/usr/bin:/bin"}, check=True).stdout
        return dict(item.split("=", 1) for item in out.split("\0") if "=" in item)

    def test_values_survive_quoting(self):
        tricky = {"A": "two words", "B": "it's", "C": "$HOME `id` $(id)", "D": 'a"b', "E": "line1\nline2",
                  "F": True, "G": 3, "H": ""}
        env = self.source(ws.workstation_env_file(tricky, {"KEY": "sk-ant-$x'y"}))
        self.assertEqual(env["A"], "two words")
        self.assertEqual(env["B"], "it's")
        self.assertEqual(env["C"], "$HOME `id` $(id)")
        self.assertEqual(env["D"], 'a"b')
        self.assertEqual(env["E"], "line1\nline2")
        self.assertEqual(env["F"], "true")
        self.assertEqual(env["G"], "3")
        self.assertEqual(env["H"], "")
        self.assertEqual(env["KEY"], "sk-ant-$x'y")

    def test_defaults(self):
        env = self.source(ws.workstation_env_file({}, {}))
        self.assertEqual(env["PATH"], f"{HOME}/.local/bin:{HOME}/.npm-global/bin:/usr/bin:/bin")
        self.assertEqual(env["NPM_CONFIG_PREFIX"], f"{HOME}/.npm-global")
        self.assertEqual(env["UV_PYTHON_PREFERENCE"], "only-managed")

    def test_settings_override_defaults(self):
        env = self.source(ws.workstation_env_file({"UV_PYTHON_PREFERENCE": "system"}, {}))
        self.assertEqual(env["UV_PYTHON_PREFERENCE"], "system")


class PackageManagers(unittest.TestCase):
    def errors(self, tools, packages):
        return ws.workstation_package_manager_errors(tools, packages)

    def test_required_in_packages(self):
        errors = self.errors([{"npm": "x"}, {"uv": "y"}], [])
        self.assertEqual(len(errors), 2)
        self.assertIn("'- nodejs_22'", errors[0])
        self.assertIn("'- uv'", errors[1])

    def test_accepted_packages(self):
        for package in ("uv", "python3Packages.uv", "python313Packages.uv"):
            self.assertEqual(self.errors([{"uv": "y"}], [package]), [], package)
        for package in ("nodejs", "nodejs_20", "nodejs_22"):
            self.assertEqual(self.errors([{"npm": "x"}], [package]), [], package)

    def test_rejected_packages(self):
        self.assertTrue(self.errors([{"npm": "x"}], ["nodejs-slim_22"]))
        self.assertTrue(self.errors([{"uv": "y"}], ["uvicorn"]))
        self.assertTrue(self.errors([{"uv": "y"}], ["python3Packages.uvloop"]))

    def test_not_needed(self):
        self.assertEqual(self.errors([{"curl": "https://x", "creates": "~/x"}], []), [])
        self.assertEqual(self.errors([], []), [])
        self.assertEqual(self.errors([], ["uv"]), [])


class Installed(unittest.TestCase):
    def test_npm_ls(self):
        out = json.dumps({"dependencies": {"typescript": {"version": "5.6.3"},
                                           "@anthropic-ai/claude-code": {"version": "2.0.1"}}})
        self.assertEqual(ws.workstation_npm_installed(out),
                         {"typescript": "5.6.3", "@anthropic-ai/claude-code": "2.0.1"})
        self.assertEqual(ws.workstation_npm_installed("{}"), {})
        self.assertEqual(ws.workstation_npm_installed(""), {})

    def test_uv_tool_list(self):
        out = "ruff v0.8.4\n- ruff\nMy_Tool v1.2.0rc1\n- my-tool\n"
        self.assertEqual(ws.workstation_uv_installed(out), {"ruff": "0.8.4", "my-tool": "1.2.0rc1"})
        self.assertEqual(ws.workstation_uv_installed("No tools installed"), {})


class Actions(unittest.TestCase):
    """The rows of the Versions table in docs/plans/completed/WORKSTATION-TOOLS.md."""

    def test_missing_tools_are_installed(self):
        self.assertEqual(plan([{"npm": "typescript"}, {"uv": "ruff", "version": "0.8.4"}]),
                         [("install", "typescript"), ("install", "ruff")])

    def test_unpinned_left_alone(self):
        self.assertEqual(plan([{"npm": "typescript"}, {"uv": "ruff"}],
                              inst=installed(npm={"typescript": "5.0.0"}, uv={"ruff": "0.1.0"})),
                         [("keep", "typescript"), ("keep", "ruff")])

    def test_unpinned_upgraded_with_flag(self):
        actions = ws.workstation_tool_actions(
            [{"npm": "typescript"}, {"uv": "ruff"}], [],
            installed(npm={"typescript": "5.0.0"}, uv={"ruff": "0.1.0"}), True, HOME)
        self.assertEqual([(a["action"], a["argv"]) for a in actions], [
            ("upgrade", ["npm", "install", "--global", "--no-fund", "--no-audit", "typescript@latest"]),
            ("upgrade", ["uv", "tool", "upgrade", "ruff"])])

    def test_pins_enforced(self):
        actions = ws.workstation_tool_actions(
            [{"npm": "typescript", "version": "5.6.3"}, {"uv": "ruff", "version": "0.8.4"}], [],
            installed(npm={"typescript": "5.7.0"}, uv={"ruff": "0.9.0"}), False, HOME)
        self.assertEqual([(a["action"], a["argv"]) for a in actions], [
            ("install", ["npm", "install", "--global", "--no-fund", "--no-audit", "typescript@5.6.3"]),
            ("reinstall", ["uv", "tool", "install", "--reinstall", "ruff==0.8.4"])])

    def test_pinned_not_upgraded(self):
        self.assertEqual(plan([{"uv": "ruff", "version": "0.8.4"}],
                              inst=installed(uv={"ruff": "0.8.4"}), upgrade=True),
                         [("keep", "ruff")])

    def test_changed_with_reinstalls(self):
        tools = [{"uv": "llm", "with": ["llm-anthropic==0.12"]}]
        record = [{"kind": "uv", "name": "llm", "version": None, "with": ["llm-anthropic"], "python": None}]
        actions = ws.workstation_tool_actions(tools, record, installed(uv={"llm": "0.19"}), False, HOME)
        self.assertEqual(actions[0]["action"], "reinstall")
        self.assertEqual(actions[0]["argv"],
                         ["uv", "tool", "install", "--reinstall", "--with", "llm-anthropic==0.12", "llm"])

    def test_unchanged_with_kept(self):
        tools = [{"uv": "llm", "with": ["llm-anthropic"], "python": "3.12"}]
        record = ws.workstation_tool_record(tools)
        self.assertEqual(plan(tools, record, installed(uv={"llm": "0.19"})), [("keep", "llm")])

    def test_hand_installed_tool_with_extras_reinstalled_once_listed(self):
        self.assertEqual(plan([{"uv": "llm", "with": ["llm-anthropic"]}],
                              inst=installed(uv={"llm": "0.19"})), [("reinstall", "llm")])

    def test_removed_tools_uninstalled_only_if_recorded(self):
        record = [{"kind": "uv", "name": "ruff", "version": None, "with": [], "python": None},
                  {"kind": "npm", "name": "typescript", "version": None}]
        inst = installed(npm={"typescript": "5.0.0", "prettier": "3.0.0"},
                         uv={"ruff": "0.1.0", "black": "24.1.0"})
        actions = ws.workstation_tool_actions([], record, inst, False, HOME)
        self.assertEqual([(a["action"], a["argv"]) for a in actions], [
            ("uninstall", ["uv", "tool", "uninstall", "ruff"]),
            ("uninstall", ["npm", "uninstall", "--global", "typescript"])])

    def test_removed_tool_already_gone(self):
        record = [{"kind": "uv", "name": "ruff", "version": None, "with": [], "python": None}]
        self.assertEqual(plan([], record), [])

    def test_removed_without_package_manager(self):
        record = [{"kind": "npm", "name": "typescript", "version": None}]
        self.assertEqual(plan([], record, installed(available=())), [("leave", "typescript")])

    def test_curl(self):
        tool = {"curl": "https://example.com/install.sh", "creates": "~/.local/bin/example"}
        actions = ws.workstation_tool_actions([tool], [], installed(), False, HOME)
        self.assertEqual(actions[0]["action"], "install")
        self.assertEqual(actions[0]["creates"], "/home/dev/.local/bin/example")
        self.assertTrue(actions[0]["script"].startswith("/home/dev/.cache/nixlab/"))
        self.assertEqual(actions[0]["argv"], ["bash", actions[0]["script"]])
        present = installed(curl={tool["curl"]: True})
        self.assertEqual(plan([tool], inst=present), [("keep", tool["curl"])])
        self.assertEqual(plan([tool], inst=present, upgrade=True), [("install", tool["curl"])])
        record = ws.workstation_tool_record([tool])
        self.assertEqual(plan([], record, present), [("leave", tool["curl"])])

    def test_pypi_names_compared_normalized(self):
        self.assertEqual(plan([{"uv": "My_Tool"}], inst=installed(uv={"my-tool": "1.0"})),
                         [("keep", "My_Tool")])

    def test_python_and_extras(self):
        actions = ws.workstation_tool_actions([{"uv": "httpie[socks]", "python": "3.12", "version": "3.2.4"}],
                                              [], installed(), False, HOME)
        self.assertEqual(actions[0]["argv"],
                         ["uv", "tool", "install", "--python", "3.12", "httpie[socks]==3.2.4"])


class SourceInstalls(unittest.TestCase):
    """repo: and ref: on npm and uv tools (docs/plans/GITHUB-TOOLS.md, "Source installs")."""

    UV_TAG = {"uv": "mytool", "repo": "owner/mytool", "ref": "v0.3.0"}
    UV_BRANCH = {"uv": "mytool", "repo": "owner/mytool", "ref": "main"}
    NPM_HASH = {"npm": "@scope/thing", "repo": "owner/thing", "ref": "9f1c2e7d" * 5}
    NPM_DEFAULT = {"npm": "n", "repo": "tj/n"}

    def actions(self, tools, record=None, inst=None, upgrade=False):
        return [(a["action"], a["argv"])
                for a in ws.workstation_tool_actions(tools, record or [], inst or installed(), upgrade, HOME)]

    def test_commands(self):
        self.assertEqual(self.actions([self.UV_TAG, self.NPM_HASH, self.NPM_DEFAULT]), [
            ("install", ["uv", "tool", "install", "--from",
                         "mytool @ git+https://github.com/owner/mytool@v0.3.0", "mytool"]),
            ("install", ["npm", "install", "--global", "--no-fund", "--no-audit",
                         "github:owner/thing#" + "9f1c2e7d" * 5]),
            ("install", ["npm", "install", "--global", "--no-fund", "--no-audit", "github:tj/n"])])

    def test_uv_extras_with_and_python(self):
        tool = {"uv": "httpie[socks]", "repo": "httpie/cli", "with": ["rich"], "python": "3.12"}
        self.assertEqual(self.actions([tool])[0][1], [
            "uv", "tool", "install", "--python", "3.12", "--with", "rich",
            "--from", "httpie[socks] @ git+https://github.com/httpie/cli", "httpie"])

    def test_installed_by_the_deploy_kept(self):
        tools = [self.UV_TAG, self.NPM_DEFAULT]
        inst = installed(uv={"mytool": "0.3.0"}, npm={"n": "10.1.0"})
        self.assertEqual(plan(tools, ws.workstation_tool_record(tools), inst), [("keep", "mytool"), ("keep", "n")])

    def test_hand_installed_reinstalled_from_repo_once_listed(self):
        actions = self.actions([self.UV_TAG], inst=installed(uv={"mytool": "0.2.0"}))
        self.assertEqual(actions, [("reinstall", ["uv", "tool", "install", "--reinstall", "--from",
                                                  "mytool @ git+https://github.com/owner/mytool@v0.3.0", "mytool"])])

    def test_changed_ref_reinstalls(self):
        record = ws.workstation_tool_record([self.UV_BRANCH, self.NPM_DEFAULT])
        tools = [self.UV_TAG, dict(self.NPM_DEFAULT, ref="v10.1.0")]
        inst = installed(uv={"mytool": "0.3.0"}, npm={"n": "10.1.0"})
        self.assertEqual(self.actions(tools, record, inst), [
            ("reinstall", ["uv", "tool", "install", "--reinstall", "--from",
                           "mytool @ git+https://github.com/owner/mytool@v0.3.0", "mytool"]),
            ("reinstall", ["npm", "install", "--global", "--no-fund", "--no-audit", "github:tj/n#v10.1.0"])])

    def test_changed_repo_reinstalls(self):
        record = ws.workstation_tool_record([self.UV_TAG])
        tools = [dict(self.UV_TAG, repo="fork/mytool")]
        self.assertEqual(plan(tools, record, installed(uv={"mytool": "0.3.0"})), [("reinstall", "mytool")])

    def test_repo_removed_reinstalls_from_registry(self):
        record = ws.workstation_tool_record([self.UV_TAG, self.NPM_DEFAULT])
        inst = installed(uv={"mytool": "0.3.0"}, npm={"n": "10.1.0"})
        self.assertEqual(self.actions([{"uv": "mytool"}, {"npm": "n"}], record, inst), [
            ("reinstall", ["uv", "tool", "install", "--reinstall", "mytool"]),
            ("reinstall", ["npm", "install", "--global", "--no-fund", "--no-audit", "n"])])

    def test_record_before_repo_existed(self):
        """A record written before repo: existed has no repo or ref keys."""
        record = [{"kind": "uv", "name": "ruff", "version": None, "with": [], "python": None}]
        inst = installed(uv={"ruff": "0.8.4", "mytool": "0.3.0"})
        self.assertEqual(plan([{"uv": "ruff"}], record, inst), [("keep", "ruff")])
        self.assertEqual(plan([{"uv": "ruff", "repo": "astral-sh/ruff"}], record, inst), [("reinstall", "ruff")])

    def test_fixed_refs_not_upgraded(self):
        tools = [self.UV_TAG, self.NPM_HASH, {"uv": "other", "repo": "o/other", "ref": "1.2.3-rc1"}]
        inst = installed(uv={"mytool": "0.3.0", "other": "1.2.3rc1"}, npm={"@scope/thing": "1.0.0"})
        self.assertEqual([a for a, _ in self.actions(tools, ws.workstation_tool_record(tools), inst, upgrade=True)],
                         ["keep", "keep", "keep"])

    def test_branches_left_alone_then_upgraded(self):
        tools = [self.UV_BRANCH, self.NPM_DEFAULT, {"uv": "short", "repo": "o/short", "ref": "9f1c2e7"}]
        record = ws.workstation_tool_record(tools)
        inst = installed(uv={"mytool": "0.3.0", "short": "1.0"}, npm={"n": "10.1.0"})
        self.assertEqual([a for a, _ in self.actions(tools, record, inst)], ["keep", "keep", "keep"])
        self.assertEqual(self.actions(tools, record, inst, upgrade=True), [
            ("upgrade", ["uv", "tool", "upgrade", "mytool"]),
            ("upgrade", ["npm", "install", "--global", "--no-fund", "--no-audit", "github:tj/n"]),
            ("upgrade", ["uv", "tool", "upgrade", "short"])])

    def test_removed_uninstalled_by_name(self):
        record = ws.workstation_tool_record([self.UV_TAG, self.NPM_DEFAULT])
        inst = installed(uv={"mytool": "0.3.0"}, npm={"n": "10.1.0"})
        self.assertEqual(self.actions([], record, inst), [
            ("uninstall", ["uv", "tool", "uninstall", "mytool"]),
            ("uninstall", ["npm", "uninstall", "--global", "n"])])

    def test_hand_installed_same_name_not_uninstalled(self):
        inst = installed(uv={"mytool": "0.3.0"}, npm={"n": "10.1.0"})
        self.assertEqual(plan([], [], inst), [])

    def test_installed_under_another_name(self):
        tools = [{"npm": "notn", "repo": "tj/n"}, {"npm": "typescript"}]
        before = installed(npm={"prettier": "3.0.0"})
        after = installed(npm={"prettier": "3.0.0", "n": "10.1.0", "typescript": "5.6.3"})
        self.assertEqual(ws.workstation_source_errors(tools, before, after),
                         ["npm: notn from tj/n installed as n. Set npm: to that, the repo's package name."])
        self.assertEqual(len(ws.workstation_source_errors(tools, before, before)), 1)
        good = [{"npm": "n", "repo": "tj/n"}]
        self.assertEqual(ws.workstation_source_errors(good, before, after), [])

    def test_versions_and_pins(self):
        tools = [self.UV_TAG, self.NPM_DEFAULT]
        inst = installed(uv={"mytool": "0.3.0"}, npm={"n": "10.1.0"})
        self.assertEqual(ws.workstation_tool_versions(tools, inst),
                         ["uv: mytool 0.3.0 (from owner/mytool@v0.3.0)", "npm: n 10.1.0 (from tj/n)"])
        self.assertEqual(ws.workstation_pin_errors(tools, inst), [])


RELEASES = ROOT / "tests" / "fixtures" / "github-releases"


def release(name):
    return json.loads((RELEASES / f"{name}.json").read_text())


class GithubChecks(unittest.TestCase):
    def errors(self, tools):
        return ws.workstation_tools_errors(tools)

    def assertInvalid(self, tools, text):
        errors = self.errors(tools)
        self.assertTrue(any(text in e for e in errors), errors)

    def test_valid(self):
        self.assertEqual(self.errors([
            {"github": "BurntSushi/ripgrep", "version": "14.1.1", "bin": ["rg"]},
            {"github": "junegunn/fzf"},
            {"github": "owner/tool", "asset": "*linux_amd64.tar.gz"},
            {"github": "jqlang/jq", "version": "jq-1.7.1", "bin": ["jq"]},
        ]), [])

    def test_bad_repos(self):
        for repo in ("ripgrep", "a/b/c", "owner/..", "https://github.com/a/b", "-a/b"):
            self.assertInvalid([{"github": repo}], "github must be a repository")

    def test_bad_versions(self):
        for version in ("--x", "a b", "v1/2", "..", ""):
            self.assertInvalid([{"github": "o/r", "version": version}], "version must be a release tag")
        self.assertInvalid([{"github": "o/r", "version": 14.1}], "version must be quoted text")

    def test_bad_assets(self):
        for asset in ("a b", "x;y", "[a]*", "../x", 5):
            self.assertInvalid([{"github": "o/r", "asset": asset}], "asset must be a pattern")

    def test_bad_bins(self):
        self.assertInvalid([{"github": "o/r", "bin": "rg"}], "bin must be a list")
        self.assertInvalid([{"github": "o/r", "bin": []}], "bin must be a list")
        for name in ("-rg", "a/b", "../x", ".hidden", "a b"):
            self.assertInvalid([{"github": "o/r", "bin": [name]}], "can't be a command")
        self.assertInvalid([{"github": "o/.dotfiles"}], "Set bin: to the commands it has")

    def test_keys(self):
        self.assertInvalid([{"github": "o/r", "ref": "main"}], "ref goes with source: true")
        self.assertInvalid([{"github": "o/r", "run": ["make"]}], "run goes with source: true")
        self.assertInvalid([{"github": "o/r", "creates": "~/x"}], "unknown setting creates")

    def test_two_tools_same_command(self):
        self.assertInvalid([{"github": "BurntSushi/ripgrep", "bin": ["rg"]}, {"github": "fork/rg"}],
                           "puts rg on PATH, as settings.tools[0] (github: BurntSushi/ripgrep) does already")
        self.assertInvalid([{"github": "o/r", "bin": ["x", "x"]}], "puts x on PATH")

    def test_listed_twice(self):
        self.assertInvalid([{"github": "junegunn/fzf"}, {"github": "JuneGunn/FZF", "bin": ["fzf2"]}],
                           "listed twice")


class GithubAssets(unittest.TestCase):
    """The asset choice, on real releases (tests/fixtures/github-releases)."""

    def choose(self, name, tool, arch="x86_64"):
        return ws.workstation_github_asset(release(name), tool, arch)

    def test_ripgrep_musl_only_for_x86_64(self):
        found = self.choose("BurntSushi_ripgrep", {"github": "BurntSushi/ripgrep"})
        self.assertEqual((found["name"], found["type"], found["sha256"], found["error"]),
                         ("ripgrep-14.1.1-x86_64-unknown-linux-musl.tar.gz", "archive", None, None))
        self.assertTrue(found["url"].startswith("https://github.com/BurntSushi/ripgrep/releases/download/"))
        self.assertEqual(self.choose("BurntSushi_ripgrep", {"github": "BurntSushi/ripgrep"}, "aarch64")["name"],
                         "ripgrep-14.1.1-aarch64-unknown-linux-gnu.tar.gz")

    def test_fzf(self):
        self.assertEqual(self.choose("junegunn_fzf", {"github": "junegunn/fzf"})["name"],
                         "fzf-0.57.0-linux_amd64.tar.gz")
        self.assertEqual(self.choose("junegunn_fzf", {"github": "junegunn/fzf"}, "aarch64")["name"],
                         "fzf-0.57.0-linux_arm64.tar.gz")

    def test_gh_skips_deb_and_rpm(self):
        self.assertEqual(self.choose("cli_cli", {"github": "cli/cli", "bin": ["gh"]})["name"],
                         "gh_2.63.0_linux_amd64.tar.gz")

    def test_uv_prefers_musl_and_has_digests(self):
        found = self.choose("astral-sh_uv", {"github": "astral-sh/uv"})
        self.assertEqual(found["name"], "uv-x86_64-unknown-linux-musl.tar.gz")
        self.assertRegex(found["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(self.choose("astral-sh_uv", {"github": "astral-sh/uv"}, "aarch64")["name"],
                         "uv-aarch64-unknown-linux-musl.tar.gz")

    def test_jq_bare_binary(self):
        found = self.choose("jqlang_jq", {"github": "jqlang/jq", "bin": ["jq"]})
        self.assertEqual((found["name"], found["type"]), ("jq-linux-amd64", "binary"))
        self.assertEqual(self.choose("jqlang_jq", {"github": "jqlang/jq"}, "aarch64")["name"], "jq-linux-arm64")

    def test_asset_pattern(self):
        found = self.choose("astral-sh_uv", {"github": "astral-sh/uv", "asset": "uv-x86_64-*-gnu.tar.gz"})
        self.assertEqual((found["name"], found["error"]), ("uv-x86_64-unknown-linux-gnu.tar.gz", None))

    def test_asset_matching_none_or_two(self):
        none = self.choose("junegunn_fzf", {"github": "junegunn/fzf", "asset": "*mips*"})
        self.assertIsNone(none["name"])
        self.assertIn("asset: *mips* matches none of the release's assets", none["error"])
        self.assertIn("fzf-0.57.0-linux_amd64.tar.gz", none["error"])
        two = self.choose("astral-sh_uv", {"github": "astral-sh/uv", "asset": "uv-x86_64-unknown-linux-*.tar.gz"})
        self.assertIn("matches 2 of the release's assets (uv-x86_64-unknown-linux-gnu.tar.gz, "
                      "uv-x86_64-unknown-linux-musl.tar.gz)", two["error"])

    def test_asset_that_isnt_a_program(self):
        found = self.choose("cli_cli", {"github": "cli/cli", "asset": "*linux_amd64.deb"})
        self.assertIn("isn't a program or an archive", found["error"])

    def test_only_a_deb(self):
        only_deb = {"tag_name": "v1.0", "assets": [
            {"name": "tool_1.0_amd64.deb", "browser_download_url": "https://x/a.deb"},
            {"name": "tool_1.0_linux_amd64.deb", "browser_download_url": "https://x/b.deb"},
            {"name": "tool_1.0_linux_amd64.deb.sha256", "browser_download_url": "https://x/c"},
            {"name": "tool_1.0_darwin_amd64.tar.gz", "browser_download_url": "https://x/d"}]}
        found = ws.workstation_github_asset(only_deb, {"github": "o/tool"}, "x86_64")
        self.assertIn("o/tool v1.0: no Linux x86_64 asset it can install. Set asset:", found["error"])

    def test_several_without_musl(self):
        several = {"tag_name": "v1", "assets": [{"name": "t-linux-amd64.tar.gz"}, {"name": "t-linux-amd64.zip"}]}
        found = ws.workstation_github_asset(several, {"github": "o/t"}, "x86_64")
        self.assertIn("several Linux x86_64 assets (t-linux-amd64.tar.gz, t-linux-amd64.zip)", found["error"])

    def test_unknown_arch(self):
        self.assertIn("doesn't know how release assets name the riscv64 architecture",
                      self.choose("junegunn_fzf", {"github": "junegunn/fzf"}, "riscv64")["error"])

    def test_no_assets(self):
        self.assertIn("It has no assets", ws.workstation_github_asset({"tag_name": "v1", "assets": []},
                                                                      {"github": "o/t"}, "x86_64")["error"])

    def test_arch_names_need_boundaries(self):
        rel = {"tag_name": "v1", "assets": [{"name": "t-linux64.tar.gz"}, {"name": "t-linux-ppc64.tar.gz"},
                                             {"name": "t-linux-x64.tar.gz"}]}
        self.assertEqual(ws.workstation_github_asset(rel, {"github": "o/t"}, "x86_64")["name"], "t-linux-x64.tar.gz")


class GithubVersions(unittest.TestCase):
    def test_leading_v(self):
        m = ws.workstation_github_version_matches
        self.assertTrue(m("v14.1.1", "14.1.1"))
        self.assertTrue(m("14.1.1", "v14.1.1"))
        self.assertTrue(m("14.1.1", "14.1.1"))
        self.assertTrue(m("jq-1.7.1", "jq-1.7.1"))
        self.assertFalse(m("v14.1.0", "14.1.1"))
        self.assertFalse(m("jq-1.7.1", "1.7.1"))
        self.assertFalse(m("version", "ersion"))
        self.assertFalse(m(None, "1.0"))

    def test_release_paths(self):
        def paths(tool):
            return ws.workstation_tool_actions([tool], [], installed(), False, HOME)[0]["github"]["releases"]
        self.assertEqual(paths({"github": "o/r"}), ["releases/latest"])
        self.assertEqual(paths({"github": "o/r", "version": "14.1.1"}),
                         ["releases/tags/14.1.1", "releases/tags/v14.1.1"])
        self.assertEqual(paths({"github": "o/r", "version": "v2.63.0"}),
                         ["releases/tags/v2.63.0", "releases/tags/2.63.0"])


def gh_installed(**tags):
    inst = installed()
    inst["github"] = {k.replace("__", "/"): v for k, v in tags.items()}
    return inst


class GithubActions(unittest.TestCase):
    """The versions table in docs/plans/GITHUB-TOOLS.md, "Release binaries"."""

    RG = {"github": "BurntSushi/ripgrep", "version": "14.1.1", "bin": ["rg"]}
    FZF = {"github": "junegunn/fzf"}

    def test_first_deploy(self):
        actions = ws.workstation_tool_actions([self.RG, self.FZF], [], installed(), False, HOME)
        self.assertEqual([(a["action"], a["argv"]) for a in actions], [("install", None), ("install", None)])
        self.assertEqual(actions[0]["github"], {
            "repo": "BurntSushi/ripgrep", "dir": "/home/dev/.local/share/nixlab/github/burntsushi/ripgrep",
            "releases": ["releases/tags/14.1.1", "releases/tags/v14.1.1"], "bin": ["rg"], "commands": ["rg"],
            "source": False, "kind": "github", "server": None, "api": "https://api.github.com",
            "web": "https://github.com", "ca_path": None, "token_name": "WORKSTATION_GITHUB_TOKEN",
            "headers": {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}})
        self.assertEqual(actions[1]["github"]["bin"], ["fzf"])

    def test_later_deploys(self):
        tools = [self.RG, self.FZF]
        record = ws.workstation_tool_record(tools)
        inst = gh_installed(burntsushi__ripgrep="14.1.1", junegunn__fzf="v0.57.0")
        self.assertEqual(plan(tools, record, inst), [("keep", "BurntSushi/ripgrep"), ("keep", "junegunn/fzf")])
        # A pin that differs from what's installed puts it back.
        moved = gh_installed(burntsushi__ripgrep="14.1.0", junegunn__fzf="v0.57.0")
        self.assertEqual(plan(tools, record, moved)[0], ("install", "BurntSushi/ripgrep"))

    def test_upgrade(self):
        tools = [self.RG, self.FZF]
        record = ws.workstation_tool_record(tools)
        inst = gh_installed(burntsushi__ripgrep="14.1.1", junegunn__fzf="v0.57.0")
        self.assertEqual(plan(tools, record, inst, upgrade=True),
                         [("keep", "BurntSushi/ripgrep"), ("upgrade", "junegunn/fzf")])

    def test_changed_asset_or_bin_reinstalls(self):
        record = ws.workstation_tool_record([self.RG, self.FZF])
        inst = gh_installed(burntsushi__ripgrep="v14.1.1", junegunn__fzf="v0.57.0")
        tools = [dict(self.RG, bin=["rg", "rg2"]), dict(self.FZF, asset="*linux_amd64.tar.gz")]
        self.assertEqual(plan(tools, record, inst),
                         [("reinstall", "BurntSushi/ripgrep"), ("reinstall", "junegunn/fzf")])

    def test_default_bin_same_as_written(self):
        record = ws.workstation_tool_record([self.FZF])
        inst = gh_installed(junegunn__fzf="v0.57.0")
        self.assertEqual(plan([dict(self.FZF, bin=["fzf"])], record, inst), [("keep", "junegunn/fzf")])

    def test_no_record(self):
        self.assertEqual(plan([self.FZF], [], gh_installed(junegunn__fzf="v0.57.0")), [("reinstall", "junegunn/fzf")])

    def test_removed(self):
        record = ws.workstation_tool_record([self.RG, self.FZF])
        inst = gh_installed(junegunn__fzf="v0.57.0")
        actions = ws.workstation_tool_actions([], record, inst, False, HOME)
        self.assertEqual([(a["action"], a["entry"]["name"], a["argv"]) for a in actions],
                         [("uninstall", "junegunn/fzf", None)])
        self.assertEqual(actions[0]["github"]["dir"], "/home/dev/.local/share/nixlab/github/junegunn/fzf")

    def test_names_compared_without_case(self):
        record = ws.workstation_tool_record([self.FZF])
        self.assertEqual(plan([{"github": "JuneGunn/fzf"}], record, gh_installed(junegunn__fzf="v0.57.0")),
                         [("keep", "JuneGunn/fzf")])

    def test_pins_and_versions(self):
        tools = [self.RG, self.FZF]
        inst = gh_installed(burntsushi__ripgrep="v14.1.1", junegunn__fzf="v0.57.0")
        self.assertEqual(ws.workstation_pin_errors(tools, inst), [])
        self.assertEqual(len(ws.workstation_pin_errors(tools, gh_installed(burntsushi__ripgrep="14.1.0"))), 1)
        self.assertEqual(ws.workstation_tool_versions(tools, inst),
                         ["github: BurntSushi/ripgrep v14.1.1 (pinned)", "github: junegunn/fzf v0.57.0"])
        self.assertEqual(ws.workstation_source_errors(tools, inst, inst), [])


def slurped(path, data):
    content = data if isinstance(data, str) else json.dumps(data)
    return {"source": path, "content": base64.b64encode(content.encode()).decode()}


class GithubInstalling(unittest.TestCase):
    """The filters roles/workstation/tasks/github.yml and tools-installed.yml use."""

    BASE = "/home/dev/.local/share/nixlab/github"

    def item(self, tool, action="install", installed=None):
        record = ws.workstation_tool_record([tool]) if installed else []
        inst = gh_installed(**{k.replace("/", "__"): v for k, v in (installed or {}).items()})
        actions = ws.workstation_tool_actions([tool], record, inst, action == "upgrade", HOME)
        return actions[0]

    def test_installed_files(self):
        results = [
            slurped(f"{self.BASE}/burntsushi/ripgrep/installed", {"tag": "14.1.1", "folder": "14.1.1", "bin": ["rg"]}),
            slurped(f"{self.BASE}/junegunn/fzf/installed", "not json"),
            slurped(f"{self.BASE}/a/b/c/installed", {"tag": "x"}),
            slurped(f"{self.BASE}/x/y/installed", {"folder": "no tag"}),
            slurped("/elsewhere/o/r/installed", {"tag": "1"}),
        ]
        self.assertEqual(ws.workstation_github_installed(results, self.BASE), {"burntsushi/ripgrep": "14.1.1"})
        self.assertEqual(ws.workstation_github_installed_data(results, self.BASE + "/")["burntsushi/ripgrep"]["bin"],
                         ["rg"])
        self.assertEqual(ws.workstation_github_installed([], self.BASE), {})

    def answer(self, status, body=None):
        return {"status": status, "json": body}

    def test_release_found(self):
        item = self.item({"github": "BurntSushi/ripgrep", "version": "14.1.1", "bin": ["rg"]})
        out = ws.workstation_github_release([self.answer(200, release("BurntSushi_ripgrep")), {"skipped": True}],
                                            item, "x86_64", None, HOME)
        self.assertIsNone(out["error"])
        self.assertEqual((out["tag"], out["folder"], out["skip"], out["unchecked"]), ("14.1.1", "14.1.1", False, True))
        self.assertEqual(out["asset"]["name"], "ripgrep-14.1.1-x86_64-unknown-linux-musl.tar.gz")
        self.assertRegex(out["download"],
                         r"^/home/dev/\.cache/nixlab/github-[0-9a-f]{16}-ripgrep-14\.1\.1-x86_64-unknown-linux-musl\.tar\.gz$")

    def test_release_with_v_on_second_try(self):
        item = self.item({"github": "junegunn/fzf", "version": "0.57.0"})
        out = ws.workstation_github_release([self.answer(404, {"message": "Not Found"}),
                                             self.answer(200, release("junegunn_fzf"))], item, "x86_64", None, HOME)
        self.assertEqual((out["tag"], out["error"]), ("v0.57.0", None))

    def test_no_such_release(self):
        item = self.item({"github": "junegunn/fzf", "version": "0.99.0"})
        out = ws.workstation_github_release([self.answer(404), self.answer(404)], item, "x86_64", None, HOME)
        self.assertEqual(out["error"], "junegunn/fzf: no release tagged 0.99.0, v0.99.0 (GitHub answered 404, 404). "
                                       "Check version: against the repo's releases.")
        latest = ws.workstation_github_release([self.answer(404), {"skipped": True}],
                                               self.item({"github": "o/none"}), "x86_64", None, HOME)
        self.assertIn("o/none: no latest release (GitHub answered 404)", latest["error"])

    def test_rate_limited(self):
        out = ws.workstation_github_release([self.answer(403, {"message": "API rate limit exceeded for 1.2.3.4."})],
                                            self.item({"github": "junegunn/fzf"}), "x86_64", None, HOME)
        self.assertIn("GitHub refused the request (403: API rate limit exceeded", out["error"])
        self.assertIn("WORKSTATION_GITHUB_TOKEN", out["error"])

    def test_asset_problem_passed_on(self):
        out = ws.workstation_github_release([self.answer(200, release("junegunn_fzf"))],
                                            self.item({"github": "junegunn/fzf", "asset": "*.deb"}), "x86_64", None, HOME)
        self.assertIn("asset: *.deb matches none", out["error"])

    def test_upgrade_to_the_same_release_skipped(self):
        item = self.item({"github": "junegunn/fzf"}, "upgrade", installed={"junegunn/fzf": "v0.57.0"})
        self.assertEqual(item["action"], "upgrade")
        out = ws.workstation_github_release([self.answer(200, release("junegunn_fzf"))], item, "x86_64", "v0.57.0", HOME)
        self.assertTrue(out["skip"])
        newer = ws.workstation_github_release([self.answer(200, release("junegunn_fzf"))], item, "x86_64", "v0.56.0", HOME)
        self.assertFalse(newer["skip"])

    def test_digest_checked(self):
        out = ws.workstation_github_release([self.answer(200, release("astral-sh_uv"))],
                                            self.item({"github": "astral-sh/uv", "bin": ["uv", "uvx"]}), "x86_64", None, HOME)
        self.assertFalse(out["unchecked"])

    def test_odd_tags_get_a_safe_folder(self):
        odd = dict(release("junegunn_fzf"), tag_name="release/2024 v1")
        out = ws.workstation_github_release([self.answer(200, odd)], self.item({"github": "junegunn/fzf"}), "x86_64",
                                            None, HOME)
        self.assertRegex(out["folder"], r"^tag-[0-9a-f]{16}$")

    def test_links(self):
        new, final = "/h/.unpacking", "/h/14.1.1"
        found = [
            {"item": "rg", "files": [{"path": f"{new}/ripgrep-14.1.1/rg", "mode": "0755"}]},
            {"item": "gh", "files": [{"path": f"{new}/a/gh", "mode": "0755"}, {"path": f"{new}/b/gh", "mode": "0775"}]},
            {"item": "doc", "files": [{"path": f"{new}/doc", "mode": "0644"}]},
            {"item": "none", "files": []},
        ]
        out = ws.workstation_github_links(found, new + "/", final)
        self.assertEqual(out["links"], [{"name": "rg", "target": "/h/14.1.1/ripgrep-14.1.1/rg"}])
        self.assertEqual(out["errors"], [
            "gh: several programs of that name in the release (a/gh, b/gh). The deploy can't tell which to put on PATH.",
            "doc: no program of that name in the release (doc isn't executable). Set bin: to the commands it has.",
            "none: no program of that name in the release. Set bin: to the commands it has."])

    def test_clashes(self):
        stats = [
            {"item": "rg", "stat": {"exists": False}},
            {"item": "fzf", "stat": {"exists": True, "islnk": True, "path": "/h/.local/bin/fzf",
                                     "lnk_target": self.BASE + "/junegunn/fzf/v0.57.0/fzf"}},
            {"item": "ruff", "stat": {"exists": True, "islnk": True, "path": "/h/.local/bin/ruff",
                                      "lnk_target": "/h/.local/share/uv/tools/ruff/bin/ruff"}},
            {"item": "jq", "stat": {"exists": True, "islnk": False, "path": "/h/.local/bin/jq"}},
        ]
        self.assertEqual(ws.workstation_github_clashes(stats, self.BASE), [
            "/h/.local/bin/ruff is a symlink to /h/.local/share/uv/tools/ruff/bin/ruff, which this deploy didn't make. "
            "Remove or rename it, or leave the command out of bin:.",
            "/h/.local/bin/jq is a file, which this deploy didn't make. Remove or rename it, or leave the command "
            "out of bin:."])
        # Another github tool's folder only shares the prefix: not ours.
        self.assertEqual(len(ws.workstation_github_clashes(
            [{"item": "x", "stat": {"exists": True, "islnk": True, "path": "/p",
                                    "lnk_target": self.BASE + "-other/x"}}], self.BASE)), 1)

    def test_own_links(self):
        tool_dir = self.BASE + "/junegunn/fzf"
        stats = [
            {"stat": {"exists": True, "islnk": True, "path": "/h/.local/bin/fzf", "lnk_target": tool_dir + "/v1/fzf"}},
            {"stat": {"exists": True, "islnk": True, "path": "/h/.local/bin/fz", "lnk_target": tool_dir + "-fork/fz"}},
            {"stat": {"exists": True, "islnk": False, "path": "/h/.local/bin/x"}},
            {"stat": {"exists": False}},
            {"skipped": True},
        ]
        self.assertEqual(ws.workstation_github_own_links(stats, tool_dir), ["/h/.local/bin/fzf"])


class GithubSource(unittest.TestCase):
    """Source checkouts (docs/plans/GITHUB-TOOLS.md, "Source checkouts")."""

    SCRIPTS = {"github": "owner/shell-tools", "source": True, "ref": "v2.0.0", "bin": ["shell-tool", "bin/other"]}
    BUILT = {"github": "antirez/kilo", "source": True, "ref": "master", "run": ["make"], "bin": ["kilo"]}
    COMMIT = "9f1c2e7d" * 5

    def errors(self, tools):
        return ws.workstation_tools_errors(tools)

    def assertInvalid(self, tools, text):
        errors = self.errors(tools)
        self.assertTrue(any(text in e for e in errors), errors)

    def test_valid(self):
        self.assertEqual(self.errors([
            self.SCRIPTS, self.BUILT,
            {"github": "o/a", "source": True, "bin": ["a.sh"]},
            {"github": "o/b", "source": True, "ref": self.COMMIT, "run": ["./build.sh", "--prefix", "."],
             "bin": ["out/b"]},
            {"github": "o/c", "source": False, "version": "1.0", "bin": ["c"]},
        ]), [])

    def test_bin_required(self):
        self.assertInvalid([{"github": "o/a", "source": True}], "settings.tools[0].bin is needed for a source checkout")
        self.assertInvalid([{"github": "o/a", "source": True, "bin": []}], "settings.tools[0].bin is needed for a source checkout")

    def test_release_keys_not_with_source(self):
        self.assertInvalid([dict(self.SCRIPTS, version="2.0.0")], "version is for release binaries")
        self.assertInvalid([dict(self.SCRIPTS, asset="*.tar.gz")], "asset is for release binaries")

    def test_source_must_be_a_boolean(self):
        self.assertInvalid([dict(self.SCRIPTS, source="yes")], "source must be true or false")

    def test_run_must_be_a_list(self):
        self.assertInvalid([dict(self.BUILT, run="make build")], "run must be a list")
        self.assertInvalid([dict(self.BUILT, run=[])], "run must be a list")
        self.assertInvalid([dict(self.BUILT, run=["make", 5])], "run must be a list")

    def test_run_command(self):
        for first in ("../x", "/bin/sh", "-x", "make build", "$(x)", "a;b"):
            self.assertInvalid([dict(self.BUILT, run=[first])], "settings.tools[0].run must start with a command")
        for first in ("./../x", "./", "./a/../b", "./a//b"):
            self.assertInvalid([dict(self.BUILT, run=[first])], "settings.tools[0].run starts with")
        self.assertInvalid([dict(self.BUILT, run=["make", "a\nb"])], "settings.tools[0].run can't have NUL or line breaks")
        self.assertEqual(self.errors([dict(self.BUILT, run=["bash", "-c", "make && echo ok", "a b"])]), [])

    def test_bin_paths(self):
        for path in ("../x", "/etc/passwd", "a/../b", "./a", "a//b", "a/", "a b", ".."):
            self.assertInvalid([dict(self.SCRIPTS, bin=[path])], "bin entry")
        self.assertInvalid([dict(self.SCRIPTS, bin=["bin/.hidden"])], "can't be a command")

    def test_same_base_name_twice(self):
        self.assertInvalid([dict(self.SCRIPTS, bin=["tool", "bin/tool"])], "puts tool on PATH")
        self.assertInvalid([self.SCRIPTS, {"github": "o/x", "bin": ["other"]}], "puts other on PATH")

    def test_ref(self):
        for ref in ("feature/x", "--upload-pack=x", "a b", ".."):
            self.assertInvalid([dict(self.SCRIPTS, ref=ref)], "ref must be a tag, branch or full commit hash")

    def test_commands_and_record(self):
        record = ws.workstation_tool_record([self.SCRIPTS])[0]
        self.assertEqual(record, {"kind": "github", "name": "owner/shell-tools", "source": True, "ref": "v2.0.0",
                                  "run": [], "version": None, "asset": None, "bin": ["shell-tool", "bin/other"]})
        item = ws.workstation_tool_actions([self.BUILT], [], installed(), False, HOME)[0]["github"]
        self.assertEqual((item["source"], item["url"], item["ref"], item["run"], item["commands"], item["releases"]),
                         (True, "https://github.com/antirez/kilo", "master", ["make"], ["kilo"], []))
        scripts = ws.workstation_tool_actions([self.SCRIPTS], [], installed(), False, HOME)[0]["github"]
        self.assertEqual(scripts["commands"], ["shell-tool", "other"])
        quoted = ws.workstation_tool_actions([dict(self.BUILT, run=["make", "a b"])], [], installed(), False, HOME)
        self.assertEqual(quoted[0]["github"]["run_line"], "make 'a b'")

    def actions(self, tools, record, commits, upgrade=False):
        inst = gh_installed(**{k.replace("/", "__"): v for k, v in commits.items()})
        return [(a["action"], a["entry"]["name"]) for a in ws.workstation_tool_actions(tools, record, inst, upgrade, HOME)]

    def test_versions_table(self):
        tools = [self.SCRIPTS, self.BUILT]
        record = ws.workstation_tool_record(tools)
        commits = {"owner/shell-tools": self.COMMIT, "antirez/kilo": "a" * 40}
        self.assertEqual(self.actions(tools, [], {}), [("install", "owner/shell-tools"), ("install", "antirez/kilo")])
        self.assertEqual(self.actions(tools, record, commits), [("keep", "owner/shell-tools"), ("keep", "antirez/kilo")])
        # A tag doesn't move; a branch is fetched again.
        self.assertEqual(self.actions(tools, record, commits, upgrade=True),
                         [("keep", "owner/shell-tools"), ("upgrade", "antirez/kilo")])
        default_branch = [dict(self.SCRIPTS, ref=None)]
        self.assertEqual(self.actions(default_branch, ws.workstation_tool_record(default_branch), commits, True),
                         [("upgrade", "owner/shell-tools")])

    def test_changes_reinstall(self):
        record = ws.workstation_tool_record([self.BUILT])
        commits = {"antirez/kilo": "a" * 40}
        for changed in (dict(self.BUILT, run=["make", "kilo"]), dict(self.BUILT, ref="v1"),
                        dict(self.BUILT, bin=["kilo", "kilo2"])):
            self.assertEqual(self.actions([changed], record, commits), [("reinstall", "antirez/kilo")])
        self.assertEqual(self.actions([self.BUILT], [], commits), [("reinstall", "antirez/kilo")])

    def test_full_hash_must_match(self):
        tool = [dict(self.SCRIPTS, ref=self.COMMIT)]
        record = ws.workstation_tool_record(tool)
        self.assertEqual(self.actions(tool, record, {"owner/shell-tools": self.COMMIT}), [("keep", "owner/shell-tools")])
        self.assertEqual(self.actions(tool, record, {"owner/shell-tools": "b" * 40}),
                         [("reinstall", "owner/shell-tools")])
        self.assertEqual(self.actions(tool, record, {"owner/shell-tools": self.COMMIT}, True),
                         [("keep", "owner/shell-tools")])

    def test_release_and_source_swap(self):
        release = {"github": "antirez/kilo", "bin": ["kilo"]}
        commits = {"antirez/kilo": "a" * 40}
        self.assertEqual(self.actions([release], ws.workstation_tool_record([self.BUILT]), commits),
                         [("reinstall", "antirez/kilo")])
        self.assertEqual(self.actions([self.BUILT], ws.workstation_tool_record([release]), commits),
                         [("reinstall", "antirez/kilo")])

    def test_removed(self):
        record = ws.workstation_tool_record([self.BUILT])
        self.assertEqual(self.actions([], record, {"antirez/kilo": "a" * 40}), [("uninstall", "antirez/kilo")])

    def test_installed_files(self):
        base = "/home/dev/.local/share/nixlab/github"
        results = [slurped(f"{base}/antirez/kilo/installed", {"source": True, "ref": "master", "commit": "c" * 40}),
                   slurped(f"{base}/o/bad/installed", {"source": True, "tag": "v1"})]
        self.assertEqual(ws.workstation_github_installed(results, base), {"antirez/kilo": "c" * 40})

    def test_versions_line(self):
        inst = gh_installed(antirez__kilo="c" * 40)
        self.assertEqual(ws.workstation_tool_versions([self.BUILT], inst),
                         ["github: antirez/kilo cccccccccccc (source, master)"])
        self.assertEqual(ws.workstation_pin_errors([self.BUILT], inst), [])

    def item(self, tool):
        return ws.workstation_tool_actions([tool], [], installed(), False, HOME)[0]

    def test_checkout_folder(self):
        self.assertEqual(ws.workstation_github_checkout(self.COMMIT, self.item(self.SCRIPTS)), self.COMMIT)
        built = ws.workstation_github_checkout(self.COMMIT, self.item(self.BUILT))
        self.assertRegex(built, rf"^{self.COMMIT}-[0-9a-f]{{8}}$")
        self.assertNotEqual(built, ws.workstation_github_checkout(self.COMMIT, self.item(dict(self.BUILT, run=["make", "x"]))))

    def test_source_links(self):
        item = self.item(dict(self.SCRIPTS, bin=["shell-tool", "bin/other", "README", "lib/x", "gone"]))
        stats = [{"stat": {"exists": True, "isreg": True, "xusr": True}},
                 {"stat": {"exists": True, "isreg": True, "xusr": True}},
                 {"stat": {"exists": True, "isreg": True, "xusr": False}},
                 {"stat": {"exists": True, "isreg": False, "isdir": True}},
                 {"stat": {"exists": False}}]
        out = ws.workstation_github_source_links(stats, item, "/h/c/abc/")
        self.assertEqual(out["links"], [{"name": "shell-tool", "target": "/h/c/abc/shell-tool"},
                                        {"name": "other", "target": "/h/c/abc/bin/other"}])
        self.assertEqual(out["errors"], ["README isn't executable. Make it so in the repo, or with run:.",
                                         "lib/x isn't a file.", "gone isn't in the checkout. Check bin: against the repo."])
        built = ws.workstation_github_source_links([{"stat": {"exists": False}}], self.item(self.BUILT), "/f")
        self.assertEqual(built["errors"], ["kilo isn't in the checkout after run:. Check bin: against the repo."])


class AfterInstall(unittest.TestCase):
    def test_pin_errors(self):
        tools = [{"npm": "typescript", "version": "5.6.3"}, {"uv": "ruff"}]
        self.assertEqual(ws.workstation_pin_errors(tools, installed(npm={"typescript": "5.6.3"})), [])
        self.assertEqual(len(ws.workstation_pin_errors(tools, installed(npm={"typescript": "5.7.0"}))), 1)

    def test_versions(self):
        tools = [{"npm": "typescript", "version": "5.6.3"}, {"uv": "ruff"}]
        self.assertEqual(ws.workstation_tool_versions(tools, installed(npm={"typescript": "5.6.3"})),
                         ["npm: typescript 5.6.3 (pinned)", "uv: ruff not installed"])


if __name__ == "__main__":
    unittest.main()
