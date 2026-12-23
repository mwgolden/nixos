"""Tests for releases of the network repository (ui/server/releases.py).

    .venv/bin/python -m unittest tests.test_ui_releases
"""

import datetime
import json
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server import releases  # noqa: E402
from ui.server.runs import RunError  # noqa: E402
from ui.server.releases import ReleaseError, Releases, check_code_name, make_code_name, tag_name  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "networks"

DAY = datetime.date(2026, 12, 12)


class TestTagNames(unittest.TestCase):
    def test_first_of_the_day(self):
        self.assertEqual(tag_name([], DAY), "2026-12-12.1")

    def test_counts_per_day(self):
        tags = ["2026-12-12.1", "2026-12-12.2", "2026-12-11.7", "2026-12-12.10"]
        self.assertEqual(tag_name(tags, DAY), "2026-12-12.11")
        self.assertEqual(tag_name(tags, datetime.date(2026, 12, 13)), "2026-12-13.1")

    def test_other_tags_are_ignored(self):
        self.assertEqual(tag_name(["v1.0", "2026-12-12", "2026-12-12.x", "2026-12-12.0"], DAY), "2026-12-12.1")


class TestCodeNames(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(check_code_name(" eager_turing ", []), "eager_turing")
        self.assertEqual(check_code_name("winter-2026", []), "winter-2026")

    def test_invalid(self):
        for name in ["", "Eager", "_x", "has space", "a" * 41, "dots.no"]:
            with self.assertRaises(ReleaseError):
                check_code_name(name, [])

    def test_unique(self):
        with self.assertRaises(ReleaseError) as caught:
            check_code_name("eager_turing", ["eager_turing"])
        self.assertIn("already", str(caught.exception))

    def test_generated_names_are_valid_and_unused(self):
        rng = random.Random(1)
        used = set()
        for _ in range(500):
            name = make_code_name(used, rng)
            self.assertEqual(check_code_name(name, used), name)
            used.add(name)

    def test_lists_have_no_duplicates_or_bad_words(self):
        for words in (releases.ADJECTIVES, releases.SURNAMES):
            self.assertEqual(len(words), len(set(words)))
            self.assertTrue(all(w.isalpha() and w.islower() for w in words))

    def test_falls_back_to_a_number(self):
        class Fixed:
            def choice(self, items):
                return items[0]
        first = f"{releases.ADJECTIVES[0]}_{releases.SURNAMES[0]}"
        self.assertEqual(make_code_name({first}, Fixed()), f"{first}2")
        self.assertEqual(make_code_name({first, f"{first}2"}, Fixed()), f"{first}3")


IDENTITY = ["-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]


def git(path, *args):
    return subprocess.run(["git", *IDENTITY, *args], cwd=path, check=True, capture_output=True, text=True).stdout


class ReleaseTestCase(unittest.TestCase):
    """A code repository (root) with the network folder inside it as a
    repository of its own, and a bare remote for the network files."""

    def setUp(self):
        from ui.server.networks import Networks
        from ui.server.repo import Repo
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "proxmox").mkdir()
        shutil.copy(ROOT / "proxmox" / "defaults.yaml", self.root / "proxmox" / "defaults.yaml")
        (self.root / "plugins").symlink_to(ROOT / "plugins")
        git(self.root, "init", "-q")
        for key, value in (("user.name", "Coder"), ("user.email", "coder@example.invalid")):
            git(self.root, "config", key, value)
        git(self.root, "add", "proxmox")
        git(self.root, "commit", "-q", "-m", "Code")
        self.nets = self.root / "networks"
        shutil.copytree(FIXTURES, self.nets)
        git(self.nets, "init", "-q")
        for key, value in (("user.name", "Me"), ("user.email", "me@example.invalid")):
            git(self.nets, "config", key, value)
        git(self.nets, "add", ".")
        git(self.nets, "commit", "-q", "-m", "Start")
        self.repo = Repo(self.nets)
        self.releases = Releases(self.repo, Networks(self.root, directory=self.nets), Repo(self.root))


class TestMakeRelease(ReleaseTestCase):
    def test_makes_an_annotated_tag(self):
        release = self.releases.make(notes="First one.")
        self.assertRegex(release["tag"], r"^\d{4}-\d{2}-\d{2}\.1$")
        self.assertRegex(release["code_name"], r"^[a-z]+_[a-z]+$")
        self.assertEqual(release["made_by"], "Me <me@example.invalid>")
        self.assertEqual(release["code_commit"], git(self.root, "rev-parse", "HEAD").strip())
        self.assertEqual(release["notes"], "First one.")
        self.assertEqual(release["commit"], git(self.nets, "rev-parse", "HEAD").strip())
        self.assertEqual(git(self.nets, "cat-file", "-t", release["tag"]).strip(), "tag")
        self.assertIsNone(release["push_error"])
        self.assertEqual([r["tag"] for r in self.releases.existing()], [release["tag"]])

    def test_counts_and_typed_code_names(self):
        first = self.releases.make(code_name="winter")
        (self.nets / "lab.yaml").write_text((self.nets / "lab.yaml").read_text() + "# more\n")
        git(self.nets, "commit", "-q", "-am", "More")
        second = self.releases.make()
        self.assertEqual(first["code_name"], "winter")
        self.assertEqual(second["tag"], first["tag"][:-1] + "2")
        with self.assertRaises(ReleaseError):
            self.releases.make(code_name="winter")

    def test_refuses_uncommitted_changes(self):
        (self.nets / "lab.yaml").write_text("changed: true\n")
        with self.assertRaises(ReleaseError) as caught:
            self.releases.make()
        self.assertIn("lab.yaml", str(caught.exception))
        self.assertEqual(self.releases.existing(), [])

    def test_checks_the_commits_own_site_files(self):
        """A release is checked with its own site/ files, not the folder's
        (docs/plans/completed/NIXOS-TEMPLATES.md, F4.2)."""
        site = self.nets / "site"
        templates = (site / "templates.yaml").read_text()
        (site / "proxmox.yaml").write_text("api_host: pve.example\nnode: pve1\n")
        git(self.nets, "rm", "-q", "site/templates.yaml")
        git(self.nets, "commit", "-q", "-am", "Site settings, without the templates")
        # The folder's copy, put back but not committed, doesn't count.
        (site / "templates.yaml").write_text(templates)
        self.assertEqual(self.releases.committed_site_texts()["templates.yaml"], None)
        self.assertIn("api_host: pve.example", self.releases.committed_site_texts()["proxmox.yaml"])
        errors, _ = self.releases.check()
        self.assertTrue(any("site/templates.yaml is missing" in e for e in errors), errors)
        self.assertTrue(any("template_build.address is required" in e for e in errors), errors)

    def test_a_commit_without_site_files_isnt_released(self):
        self.assertEqual(self.releases.check()[0], [])  # the fixture's site files are committed
        git(self.nets, "rm", "-q", "-r", "site")
        git(self.nets, "commit", "-q", "-m", "No site files")
        self.assertEqual(self.releases.committed_site_texts(), {"proxmox.yaml": None, "templates.yaml": None})
        with self.assertRaises(ReleaseError) as caught:
            self.releases.make()
        self.assertIn("site/proxmox.yaml is missing", str(caught.exception))

    def test_refuses_committed_problems(self):
        text = (self.nets / "lab.yaml").read_text().replace("vm_id: 113", "vm_id: 111", 1)  # home.webserver's
        (self.nets / "lab.yaml").write_text(text)
        git(self.nets, "commit", "-q", "-am", "Clash")
        with self.assertRaises(ReleaseError) as caught:
            self.releases.make()
        self.assertIn("have problems", str(caught.exception))
        self.assertEqual(self.releases.existing(), [])

    def test_checks_read_the_commit_not_the_disk(self):
        (self.nets / "lab.yaml").write_text("network: [broken\n")
        self.assertEqual(self.releases.check()[0], [])
        git(self.nets, "checkout", "--", "lab.yaml")

    def test_pushes_the_tag(self):
        remote = self.root / "remote.git"
        git(self.root, "init", "-q", "--bare", str(remote))
        git(self.nets, "remote", "add", "origin", str(remote))
        git(self.nets, "push", "-q", "-u", "origin", "main")
        release = self.releases.make()
        self.assertIsNone(release["push_error"])
        self.assertIn(release["tag"], git(remote, "tag", "--list"))

    def test_unpushed_tag_is_kept(self):
        git(self.nets, "remote", "add", "origin", str(self.root / "gone.git"))
        release = self.releases.make()
        self.assertIn("wasn't pushed", release["push_error"])
        self.assertEqual(len(self.releases.existing()), 1)

    def test_not_a_repository(self):
        shutil.rmtree(self.nets / ".git")
        with self.assertRaises(ReleaseError):
            self.releases.make()


class TestListing(ReleaseTestCase):
    def setUp(self):
        super().setUp()
        self.remote = self.root / "remote.git"
        git(self.root, "init", "-q", "--bare", str(self.remote))
        git(self.nets, "remote", "add", "origin", str(self.remote))
        git(self.nets, "push", "-q", "-u", "origin", "main")

    def commit_more(self, path, text="# more\n"):
        (path / "lab.yaml").write_text((path / "lab.yaml").read_text() + text)
        git(path, "-c", "user.name=O", "-c", "user.email=o@x", "commit", "-q", "-am", "More")

    def test_lists_and_records(self):
        release = self.releases.make(code_name="one")
        listed = self.releases.listing()
        self.assertIsNone(listed["error"])
        (item,) = listed["releases"]
        self.assertEqual((item["code_name"], item["moved"], item["on_remote"]), ("one", None, True))
        ledger = json.loads((self.root / "ui-state" / "releases.json").read_text())
        self.assertEqual(ledger, {release["tag"]: release["commit"]})

    def test_tag_moved_here(self):
        release = self.releases.make(code_name="one")
        self.releases.listing()
        self.commit_more(self.nets)
        git(self.nets, "-c", "user.name=O", "-c", "user.email=o@x", "tag", "-f", "-a", "-m", "moved",
            release["tag"], "HEAD")
        (item,) = self.releases.listing(fetch=False)["releases"]
        self.assertIn("not " + release["commit"][:12], item["moved"])

    def test_tag_moved_on_the_remote(self):
        release = self.releases.make(code_name="one")
        self.releases.listing()
        other = self.root / "other"
        git(self.root, "clone", "-q", str(self.remote), str(other))
        self.commit_more(other)
        git(other, "-c", "user.name=O", "-c", "user.email=o@x", "tag", "-f", "-a", "-m", "moved",
            release["tag"], "HEAD")
        git(other, "push", "-q", "--force", "origin", "main", release["tag"])
        (item,) = self.releases.listing()["releases"]
        self.assertIn("on the remote", item["moved"])
        # This copy's tag wasn't changed by the fetch.
        self.assertEqual(git(self.nets, "rev-parse", release["tag"] + "^{}").strip(), release["commit"])

    def test_new_tag_from_elsewhere(self):
        other = self.root / "other"
        git(self.root, "clone", "-q", str(self.remote), str(other))
        git(other, "-c", "user.name=O", "-c", "user.email=o@x", "tag", "-a", "-m",
            "Release 2026-01-01.1 elsewhere\n\nCode name: elsewhere\nMade by: O <o@x>\nCode commit: abc", "2026-01-01.1")
        git(other, "push", "-q", "origin", "2026-01-01.1")
        (item,) = self.releases.listing()["releases"]
        self.assertEqual((item["tag"], item["code_name"], item["on_remote"]), ("2026-01-01.1", "elsewhere", True))

    def test_unreachable_remote(self):
        self.releases.make(code_name="one")
        git(self.nets, "remote", "set-url", "origin", str(self.root / "gone.git"))
        listed = self.releases.listing()
        self.assertIn("Couldn't read the tags", listed["error"])
        self.assertEqual(len(listed["releases"]), 1)
        self.assertIsNone(listed["releases"][0]["on_remote"])


class TestSelection(ReleaseTestCase):
    def setUp(self):
        super().setUp()
        from ui.server.releases import Selection
        self.selection = Selection(self.releases)

    def change(self, old, new, message="Change"):
        path = self.nets / "lab.yaml"
        path.write_text(path.read_text().replace(old, new, 1))
        git(self.nets, "commit", "-q", "-am", message)

    def test_nothing_selected(self):
        self.assertIsNone(self.selection.current())

    def test_select_checks_out_read_only(self):
        release = self.releases.make(code_name="one")
        result = self.selection.select(release["tag"])
        current = result["selected"]
        self.assertEqual((current["tag"], current["commit"], current["code_name"]),
                         (release["tag"], release["commit"], "one"))
        link = self.root / "releases" / "selected"
        self.assertEqual(link.resolve(), (self.root / "releases" / release["tag"]).resolve())
        lab = link / "lab.yaml"
        self.assertEqual(lab.read_text(), (self.nets / "lab.yaml").read_text())
        self.assertEqual(lab.stat().st_mode & 0o777, 0o444)
        # Editing the branch afterwards doesn't change the release's files.
        self.change("vm_id: 113", "vm_id: 120")
        self.assertIn("vm_id: 113", lab.read_text())

    def test_diff_rollback_and_dropped_hosts(self):
        first = self.releases.make(code_name="one")
        self.selection.select(first["tag"])
        text = (self.nets / "lab.yaml").read_text()
        # Remove lab's last host in the second release.
        lines = text.rstrip("\n").split("\n")
        last = max(i for i, l in enumerate(lines) if l.startswith("  - name: "))
        (self.nets / "lab.yaml").write_text("\n".join(lines[:last]) + "\n")
        removed = lines[last].split("name: ", 1)[1].strip()
        git(self.nets, "commit", "-q", "-am", "Remove a host")
        second = self.releases.make(code_name="two")

        preview = self.selection.preview(second["tag"])
        self.assertEqual(preview["errors"], [])
        self.assertIn(f"-  - name: {removed}", preview["diff"])
        self.assertFalse(preview["older"])
        self.assertEqual(preview["dropped_hosts"], [f"lab.{removed}"])

        self.selection.select(second["tag"])
        back = self.selection.preview(first["tag"])
        self.assertTrue(back["older"])
        self.assertEqual(back["dropped_hosts"], [])

    def test_names_hosts_whose_application_settings_change(self):
        first = self.releases.make(code_name="one")
        self.selection.select(first["tag"])
        folder = self.nets / "app-settings" / "home"
        folder.mkdir(parents=True)
        (folder / "gitea.yaml").write_text("ui:\n  DEFAULT_THEME: gitea-dark\n")
        git(self.nets, "add", "-A")
        git(self.nets, "commit", "-q", "-m", "Theme")
        second = self.releases.make(code_name="two")
        preview = self.selection.preview(second["tag"])
        self.assertEqual(preview["errors"], [])
        self.assertEqual(preview["app_settings_hosts"], ["home.gitea"])
        self.assertEqual(self.selection.preview(first["tag"])["app_settings_hosts"], [])

    def test_refuses_what_fails_todays_checks(self):
        release = self.releases.make(code_name="one")
        # Today's code is stricter: a release that passed then fails now.
        original = self.releases.networks._check
        def stricter(texts, app_texts=None, site_texts=None):
            files, parse_errors, errors, warnings = original(texts, app_texts, site_texts)
            return files, parse_errors, errors + ["network lab: a new rule fails"], warnings
        self.releases.networks._check = stricter
        with self.assertRaises(ReleaseError) as caught:
            self.selection.select(release["tag"])
        self.assertIn("a new rule fails", str(caught.exception))
        self.assertIsNone(self.selection.current())

    def test_refuses_a_moved_tag(self):
        release = self.releases.make(code_name="one")
        self.releases.listing(fetch=False)
        self.change("vm_id: 113", "vm_id: 120")
        git(self.nets, "-c", "user.name=O", "-c", "user.email=o@x", "tag", "-f", "-a", "-m", "moved",
            release["tag"], "HEAD")
        with self.assertRaises(ReleaseError) as caught:
            self.selection.select(release["tag"])
        self.assertIn("can't be selected", str(caught.exception))

    def test_status_counts_unreleased_commits(self):
        self.assertEqual(self.selection.status(), {"selected": None, "branch_ahead": None})
        release = self.releases.make(code_name="one")
        self.selection.select(release["tag"])
        self.assertEqual(self.selection.status()["branch_ahead"], 0)
        self.change("vm_id: 113", "vm_id: 120")
        self.assertEqual(self.selection.status()["branch_ahead"], 1)

    def test_unknown_tag(self):
        with self.assertRaises(ReleaseError):
            self.selection.select("2026-01-01.9")

    def test_old_worktrees_are_removed(self):
        from ui.server.releases import Selection
        Selection.KEEP, keep = 1, Selection.KEEP
        self.addCleanup(setattr, Selection, "KEEP", keep)
        tags = []
        for i in range(4):
            self.change("vm_id: 113" if i == 0 else f"vm_id: {120 + i - 1}", f"vm_id: {120 + i}")
            tags.append(self.releases.make(code_name=f"r{i}")["tag"])
            self.selection.select(tags[-1])
        left = sorted(p.name for p in (self.root / "releases").iterdir() if not p.is_symlink())
        self.assertEqual(left, sorted(tags[-2:]))


class TestRunsUseTheRelease(ReleaseTestCase):
    """Runs started by the app read the selected release's files. A stand-in
    for ansible-playbook prints the folder it was given and lab's router
    vm_id from the files there."""

    def setUp(self):
        super().setUp()
        import os
        import time
        from ui.server.locks import Locks
        from ui.server.releases import Selection
        from ui.server.runs import Runs
        self.time = time
        fake = self.root / "fake-ansible-playbook"
        fake.write_text('#!/bin/sh\necho "DIR=$NIXLAB_NETWORKS_DIR"\necho "ARGS=$*"\n'
                        'grep -m1 "vm_id" "$NIXLAB_NETWORKS_DIR/lab.yaml"\n')
        fake.chmod(0o755)
        (self.root / "build.sh").write_text("#!/bin/sh\necho built\n")
        (self.root / "build.sh").chmod(0o755)
        actions = {"show": ("playbooks/show.yaml", ("network",), {}, None),
                   "show-host": ("playbooks/show.yaml", ("network", "host"), {}, None),
                   "build": ("build.sh", (), {}, None)}
        self.runs = Runs(self.root, self.releases.networks, Locks(self.root), ansible_playbook=str(fake),
                         actions=actions, env_file="none.env")
        self.selection = Selection(self.releases)

    def finish(self, run):
        for _ in range(200):
            done = self.runs.get(run["id"])
            if done["finished"]:
                return done, (self.root / "ui-runs" / run["id"] / "output.log").read_text()
            self.time.sleep(0.05)
        self.fail("run didn't finish")

    def test_refused_without_a_selection(self):
        with self.assertRaises(RunError) as caught:
            self.runs.start("show", network="lab")
        self.assertIn("No release is selected", str(caught.exception))
        self.assertEqual(caught.exception.status, 409)

    def test_reads_the_release_not_the_branch(self):
        release = self.releases.make(code_name="one")
        self.selection.select(release["tag"])
        lab = self.nets / "lab.yaml"
        lab.write_text(lab.read_text().replace("vm_id: 113", "vm_id: 199", 1))
        git(self.nets, "commit", "-q", "-am", "Unreleased change")
        run, output = self.finish(self.runs.start("show", network="lab"))
        self.assertIn(f"DIR={(self.root / 'releases' / release['tag']).resolve()}", output)
        self.assertIn("vm_id: 113", output)
        self.assertIn(f"-e network_config_dir={(self.root / 'releases' / release['tag']).resolve()}", output)
        self.assertEqual(run["release"], {"tag": release["tag"], "commit": release["commit"], "code_name": "one"})
        self.assertEqual(run["code_commit"], git(self.root, "rev-parse", "HEAD").strip())
        self.assertEqual(run["warnings"], [])

    def test_hosts_are_checked_in_the_release(self):
        release = self.releases.make(code_name="one")
        self.selection.select(release["tag"])
        lab = self.nets / "lab.yaml"
        lab.write_text(lab.read_text().replace("- name: router", "- name: router2", 1))
        git(self.nets, "commit", "-q", "-am", "Rename on the branch")
        with self.assertRaises(RunError) as caught:
            self.runs.start("show-host", network="lab", host="router2")
        self.assertIn("releases/", str(caught.exception))
        self.finish(self.runs.start("show-host", network="lab", host="router"))

    def test_warns_when_the_code_changed(self):
        release = self.releases.make(code_name="one")
        self.selection.select(release["tag"])
        (self.root / "proxmox" / "defaults.yaml").write_text((self.root / "proxmox" / "defaults.yaml").read_text() + "# x\n")
        git(self.root, "commit", "-q", "-am", "Code change")
        run, _ = self.finish(self.runs.start("show", network="lab"))
        self.assertIn("The code has changed since", run["warnings"][0])

    def test_scripts_dont_need_a_release(self):
        run, output = self.finish(self.runs.start("build"))
        self.assertEqual(run["status"], "succeeded")
        self.assertIn("built", output)


if __name__ == "__main__":
    unittest.main()


class TestCommandLine(ReleaseTestCase):
    """nixlab-ui release (ui.server.releases.main), as ./install-home-core.sh
    uses it on the UI machine for the first release (roadmap S13.1b)."""

    def run_main(self, *argv):
        import contextlib
        import io
        import unittest.mock
        from ui.server import releases as module
        lines, err = [], io.StringIO()
        with unittest.mock.patch.dict("os.environ", {}, clear=False), contextlib.redirect_stderr(err):
            import os
            os.environ.pop("NIXLAB_NETWORKS_DIR", None)
            code = module.main(list(argv), root=self.root, out=lines.append)
        return code, lines, err.getvalue()

    def test_make_select_list(self):
        code, lines, _ = self.run_main("list")
        self.assertEqual((code, lines), (0, ["No releases yet: nixlab-ui release make"]))
        code, lines, err = self.run_main("make", "--code-name", "first_light", "--select", "--by", "admin")
        self.assertEqual(code, 0, err)
        self.assertRegex(lines[0], r"^Made \d{4}-\d{2}-\d{2}\.1 first_light at [0-9a-f]{12}\.$")
        self.assertRegex(lines[1], r"^Selected \d{4}-\d{2}-\d{2}\.1: deploys use it\.$")
        self.assertTrue((self.root / "releases" / "selected" / "lab.yaml").is_file())
        tag = lines[0].split()[1]
        self.assertIn("admin <admin@nixlab-ui>", git(self.nets, "cat-file", "-p", tag))
        code, lines, _ = self.run_main("list")
        self.assertEqual(lines, [f"* {tag} first_light"])

    def test_refusals(self):
        (self.nets / "lab.yaml").write_text("broken: [")
        code, _, err = self.run_main("make")
        self.assertEqual(code, 1)
        self.assertIn("Commit or remove the changes first", err)
        code, _, err = self.run_main("select", "2000-01-01.1")
        self.assertEqual(code, 1)
        self.assertIn("There is no release 2000-01-01.1.", err)
