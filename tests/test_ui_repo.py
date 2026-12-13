"""Tests for the network repository's state (ui/server/repo.py).

    .venv/bin/python -m unittest tests.test_ui_repo

Each test makes throwaway git repositories in a temporary folder.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server.repo import Repo, _without_password  # noqa: E402

IDENTITY = ["-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", "-c", "init.defaultBranch=main",
            "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]


def git(path, *args):
    return subprocess.run(["git", *IDENTITY, *args], cwd=path, check=True, capture_output=True, text=True).stdout


def commit(path, name, text, message):
    (pathlib.Path(path) / name).write_text(text)
    git(path, "add", name)
    git(path, "commit", "-q", "-m", message)


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir = self.tmp / "networks"
        self.dir.mkdir()


class TestNotARepository(RepoTestCase):
    def test_plain_folder(self):
        state = Repo(self.dir).state()
        self.assertFalse(state["git"])
        self.assertIn("isn't a git repository", state["reason"])

    def test_inside_another_repository(self):
        # networks/ inside the code repository, as on a workstation today.
        git(self.tmp, "init", "-q")
        state = Repo(self.dir).state()
        self.assertFalse(state["git"])
        self.assertIn("not a repository of its own", state["reason"])

    def test_missing_folder(self):
        self.assertIn("doesn't exist", Repo(self.tmp / "nope").state()["reason"])


class TestState(RepoTestCase):
    def setUp(self):
        super().setUp()
        git(self.dir, "init", "-q")

    def test_no_commits_yet(self):
        state = Repo(self.dir).state()
        self.assertTrue(state["git"])
        self.assertEqual(state["branch"], "main")
        self.assertIsNone(state["head"])
        self.assertIsNone(state["remote"])

    def test_head_and_changes(self):
        commit(self.dir, "lab.yaml", "a: 1\n", "Add lab")
        (self.dir / "lab.yaml").write_text("a: 2\n")
        (self.dir / "new.yaml").write_text("b: 1\n")
        state = Repo(self.dir).state()
        self.assertEqual(state["head"]["subject"], "Add lab")
        self.assertEqual(state["head"]["author"], "Tester")
        self.assertEqual(len(state["head"]["commit"]), 40)
        self.assertEqual(sorted((c["status"], c["path"]) for c in state["changed"]),
                         [("??", "new.yaml"), ("M", "lab.yaml")])
        self.assertIsNone(state["ahead"])

    def test_ahead_and_behind_a_remote(self):
        remote = self.tmp / "remote.git"
        git(self.tmp, "init", "-q", "--bare", str(remote))
        commit(self.dir, "lab.yaml", "a: 1\n", "Add lab")
        git(self.dir, "remote", "add", "origin", str(remote))
        git(self.dir, "push", "-q", "-u", "origin", "main")
        self.assertEqual((Repo(self.dir).state()["ahead"], Repo(self.dir).state()["behind"]), (0, 0))

        # Someone else pushes one commit; we make two.
        other = self.tmp / "other"
        git(self.tmp, "clone", "-q", str(remote), str(other))
        commit(other, "home.yaml", "h: 1\n", "Add home")
        git(other, "push", "-q")
        commit(self.dir, "lab.yaml", "a: 2\n", "Change lab")
        commit(self.dir, "lab.yaml", "a: 3\n", "Change lab again")
        git(self.dir, "fetch", "-q")
        state = Repo(self.dir).state()
        self.assertEqual((state["ahead"], state["behind"]), (2, 1))
        self.assertEqual(state["upstream"], "origin/main")
        self.assertEqual(state["remote"], {"name": "origin", "url": str(remote)})


class TestUrls(unittest.TestCase):
    def test_password_hidden(self):
        self.assertEqual(_without_password("https://me:secret@git.example/x.git"), "https://me:…@git.example/x.git")
        self.assertEqual(_without_password("https://me@git.example/x.git"), "https://me@git.example/x.git")
        self.assertEqual(_without_password("git@git.example:x.git"), "git@git.example:x.git")


if __name__ == "__main__":
    unittest.main()
