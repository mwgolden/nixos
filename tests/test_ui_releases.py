"""Tests for releases of the network repository (ui/server/releases.py).

    .venv/bin/python -m unittest tests.test_ui_releases
"""

import datetime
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
        shutil.copy(ROOT / "proxmox" / "vars.yaml", self.root / "proxmox" / "vars.yaml")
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


if __name__ == "__main__":
    unittest.main()
