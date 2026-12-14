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
import unittest.mock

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


class TestCommitFile(RepoTestCase):
    def setUp(self):
        super().setUp()
        git(self.dir, "init", "-q")
        git(self.dir, "config", "user.name", "Repo Owner")
        git(self.dir, "config", "user.email", "owner@example.invalid")
        git(self.dir, "config", "commit.gpgsign", "false")
        commit(self.dir, "lab.yaml", "a: 1\n", "Add lab")
        commit(self.dir, "home.yaml", "h: 1\n", "Add home")

    def log(self, *args):
        return git(self.dir, "log", "-1", *args).strip()

    def test_commits_that_file_only(self):
        (self.dir / "lab.yaml").write_text("a: 2\n")
        (self.dir / "home.yaml").write_text("h: 2\n")
        git(self.dir, "add", "home.yaml")  # staged by someone else: left staged, not committed
        short = Repo(self.dir).commit_file("lab.yaml", "lab: change x")
        self.assertEqual(short, self.log("--format=%h"))
        self.assertEqual(self.log("--format=%s"), "lab: change x")
        self.assertEqual(self.log("--format=%an"), "Repo Owner")
        self.assertEqual(git(self.dir, "show", "--name-only", "--format=", "HEAD").split(), ["lab.yaml"])
        self.assertEqual(git(self.dir, "diff", "--cached", "--name-only").split(), ["home.yaml"])

    def test_unchanged_file_makes_no_commit(self):
        before = self.log("--format=%H")
        self.assertIsNone(Repo(self.dir).commit_file("lab.yaml", "nothing"))
        self.assertEqual(self.log("--format=%H"), before)

    def test_author_given(self):
        (self.dir / "lab.yaml").write_text("a: 3\n")
        Repo(self.dir).commit_file("lab.yaml", "lab: change", author=("Alice", "alice@example.invalid"))
        self.assertEqual(self.log("--format=%an <%ae>"), "Alice <alice@example.invalid>")

    def test_no_identity_anywhere(self):
        git(self.dir, "config", "--unset", "user.name")
        git(self.dir, "config", "--unset", "user.email")
        (self.dir / "lab.yaml").write_text("a: 4\n")
        isolated = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.tmp)}
        with unittest.mock.patch.dict("os.environ", isolated):
            Repo(self.dir).commit_file("lab.yaml", "lab: change")
        self.assertEqual(self.log("--format=%an <%ae>"), "nixlab web UI <nixlab-ui@localhost>")


class TestSync(RepoTestCase):
    """A bare remote, this copy (self.dir) and someone else's clone."""

    def setUp(self):
        super().setUp()
        self.remote = self.tmp / "remote.git"
        git(self.tmp, "init", "-q", "--bare", str(self.remote))
        git(self.dir, "init", "-q")
        for key, value in (("user.name", "Me"), ("user.email", "me@example.invalid"), ("commit.gpgsign", "false")):
            git(self.dir, "config", key, value)
        commit(self.dir, "lab.yaml", "a: 1\n", "Add lab")
        git(self.dir, "remote", "add", "origin", str(self.remote))

    def other(self):
        other = self.tmp / "other"
        if not other.exists():
            git(self.tmp, "clone", "-q", str(self.remote), str(other))
        return other

    def test_no_remote(self):
        git(self.dir, "remote", "remove", "origin")
        result = Repo(self.dir).sync()
        self.assertEqual((result["pulled"], result["pushed"], result["error"]), (0, 0, None))

    def test_first_push_sets_the_upstream(self):
        result = Repo(self.dir).sync()
        self.assertIsNone(result["error"])
        self.assertEqual(result["pushed"], 1)
        self.assertEqual(result["state"]["upstream"], "origin/main")
        self.assertEqual(git(self.remote, "log", "--format=%s", "main").strip(), "Add lab")

    def test_pulls_fast_forward(self):
        Repo(self.dir).sync()
        commit(self.other(), "home.yaml", "h: 1\n", "Add home")
        git(self.other(), "push", "-q")
        result = Repo(self.dir).sync()
        self.assertEqual((result["pulled"], result["pushed"], result["error"]), (1, 0, None))
        self.assertTrue((self.dir / "home.yaml").exists())

    def test_pushes_after_commit(self):
        Repo(self.dir).sync()
        (self.dir / "lab.yaml").write_text("a: 2\n")
        repo = Repo(self.dir)
        repo.commit_file("lab.yaml", "lab: change")
        self.assertIsNone(repo.push())
        self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "main").strip(), "lab: change")

    def test_diverged_stops_and_shows_both(self):
        Repo(self.dir).sync()
        commit(self.other(), "home.yaml", "h: 1\n", "Theirs")
        git(self.other(), "push", "-q")
        commit(self.dir, "lab.yaml", "a: 9\n", "Ours")
        before = git(self.dir, "rev-parse", "HEAD")
        result = Repo(self.dir).sync()
        self.assertIn("Nothing was merged", result["error"])
        self.assertEqual([c["subject"] for c in result["diverged"]["ours"]], ["Ours"])
        self.assertEqual([c["subject"] for c in result["diverged"]["theirs"]], ["Theirs"])
        self.assertEqual(git(self.dir, "rev-parse", "HEAD"), before)
        self.assertFalse((self.dir / "home.yaml").exists())

    def test_unreachable_remote(self):
        Repo(self.dir).sync()
        git(self.dir, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        result = Repo(self.dir).sync()
        self.assertIn("Couldn't fetch", result["error"])
        (self.dir / "lab.yaml").write_text("a: 5\n")
        repo = Repo(self.dir)
        repo.commit_file("lab.yaml", "lab: offline change")
        self.assertIn("Not pushed", repo.push())
        self.assertEqual(repo.state()["ahead"], 1)  # waits, counted against the last fetch


class TestPublicRemote(RepoTestCase):
    """A bare repository served over HTTP as plain files (git's "dumb"
    protocol), once open to anyone and once behind a password."""

    def serve(self, folder, password_needed):
        import functools
        import http.server
        import threading

        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                if password_needed:
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="git"')
                    self.end_headers()
                    return
                super().do_GET()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(folder)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/remote.git"

    def setUp(self):
        super().setUp()
        remote = self.tmp / "served" / "remote.git"
        remote.parent.mkdir()
        git(self.tmp, "init", "-q", "--bare", str(remote))
        git(self.dir, "init", "-q")
        commit(self.dir, "lab.yaml", "a: 1\n", "Add lab")
        git(self.dir, "push", "-q", str(remote), "main")
        git(remote, "update-server-info")
        self.served = self.tmp / "served"

    def test_open_to_anyone(self):
        url = self.serve(self.served, password_needed=False)
        warning = Repo(self.dir).public_warning(url)
        self.assertIn("can be read without logging in", warning)

    def test_needs_a_password(self):
        url = self.serve(self.served, password_needed=True)
        self.assertIsNone(Repo(self.dir).public_warning(url))

    def test_ssh_and_file_remotes_arent_checked(self):
        self.assertIsNone(Repo(self.dir).public_warning("git@example.invalid:me/networks.git"))
        self.assertIsNone(Repo(self.dir).public_warning(str(self.served / "remote.git")))

    def test_sync_reports_it(self):
        url = self.serve(self.served, password_needed=False)
        git(self.dir, "remote", "add", "origin", url)
        result = Repo(self.dir).sync()
        self.assertIn("make the repository private", result["warning"])


class TestChangeSummary(unittest.TestCase):
    def test_summaries(self):
        from ui.server.editor import change_summary
        base = "network: {cidr: 10.0.0.0/24}\nhosts:\n  - {name: web, ip: 1}\n  - {name: db, ip: 2}\n"
        self.assertEqual(change_summary("lab", None, base), "Add network lab")
        self.assertEqual(change_summary("lab", base, base.replace("ip: 1", "ip: 9")), "lab: change web")
        self.assertEqual(change_summary("lab", base, base + "  - {name: new}\n"), "lab: add new")
        self.assertEqual(change_summary("lab", base, base.replace("  - {name: db, ip: 2}\n", "")), "lab: remove db")
        self.assertEqual(change_summary("lab", base, base.replace("10.0.0.0", "10.0.1.0")), "lab: network settings")
        self.assertEqual(change_summary("lab", base, base + "# a comment\n"), "Edit lab")
        many = base + "".join(f"  - {{name: host-with-a-long-name-{i}}}\n" for i in range(5))
        self.assertEqual(change_summary("lab", base, many), "lab: add 5 hosts")


class TestUrls(unittest.TestCase):
    def test_password_hidden(self):
        self.assertEqual(_without_password("https://me:secret@git.example/x.git"), "https://me:…@git.example/x.git")
        self.assertEqual(_without_password("https://me@git.example/x.git"), "https://me@git.example/x.git")
        self.assertEqual(_without_password("git@git.example:x.git"), "git@git.example:x.git")


if __name__ == "__main__":
    unittest.main()
