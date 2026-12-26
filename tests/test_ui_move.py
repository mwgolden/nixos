"""Tests for a host's move made to the files' texts (ui/server/move.py) and
scripts/move-host (docs/plans/MOVE-HOST.md, 3.1).

    .venv/bin/python -m unittest discover -s tests -p test_ui_move.py
"""

import io
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "networks"
TRANSIT = ROOT / "networks" / "examples" / "test-transit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

try:
    from ui.server import editor, move
    from ui.server.networks import Networks
    import move_host
except ImportError as err:
    raise unittest.SkipTest(f"UI server libraries missing: {err}")

WEB = """
  # The web server, served by test-proxy.
  - name: test-web
    type: webserver   # a plain one
    vm_id: 902
    ip: 10.9.0.11
    proxy:
      - name: web
        port: 80
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        shutil.copy(FIXTURES / "home.yaml", self.dir)
        shutil.copytree(FIXTURES / "site", self.dir / "site")
        for p in TRANSIT.glob("*.yaml"):
            shutil.copy(p, self.dir)
        test = (self.dir / "test.yaml").read_text()
        start = test.index("\n  - name: test-web")
        (self.dir / "test.yaml").write_text(test[:start] + WEB)
        self.networks = Networks(ROOT, self.dir)

    def text(self, name):
        return (self.dir / f"{name}.yaml").read_text()


class Texts(Base):
    def test_entry_moves_with_its_comments(self):
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertTrue(result["valid"], result["errors"] + result["plan"]["blockers"])
        old, new = result["texts"]["test2"]
        self.assertTrue(new.startswith(old))
        added = new[len(old):]
        self.assertIn("type: webserver   # a plain one", added)
        self.assertIn("ip: 10.9.2.50", added)
        self.assertNotIn("proxy:", added)
        self.assertTrue(added.startswith("\n  # The web server, served by test-proxy.\n  - name: test-web"), added)
        self.assertNotIn("test-web", result["texts"]["test"][1])
        self.assertNotIn("The web server", result["texts"]["test"][1])
        self.assertTrue(result["texts"]["test"][1].endswith("ip: 10.9.0.10\n"))

    def test_other_files_keep_their_lines(self):
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        old, new = result["texts"]["test2"]
        self.assertEqual(new.splitlines()[:len(old.splitlines())], old.splitlines())

    def test_invalid_as_a_whole(self):
        # test2-web's address: every check runs on the files together.
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.11")
        self.assertFalse(result["valid"])
        self.assertTrue(any("10.9.2.11" in e for e in result["errors"]), result["errors"])

    def test_refused_changes_nothing(self):
        result = move.move_texts(self.networks, "test.test-router", "test2", "10.9.2.50")
        self.assertTrue(result["plan"]["refused"])
        self.assertEqual(result["texts"], {})

    def test_address_suggested(self):
        result = move.move_texts(self.networks, "test.test-web", "test2")
        self.assertEqual(result["plan"]["ip"], "10.9.2.10")

    def test_message(self):
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertTrue(result["message"].startswith("Move test-web from test to test2\n\n- changed:"))


class Beside(Base):
    def test_app_settings_moved_and_layout_dropped(self):
        (self.dir / "app-settings" / "test").mkdir(parents=True)
        (self.dir / "app-settings" / "test" / "test-web.yaml").write_text("# nginx\nworkers: 2\n")
        (self.dir / "test.layout.json").write_text(json.dumps(
            {"positions": {"test-web": {"x": 1, "y": 2}, "test-proxy": {"x": 3, "y": 4}}}))
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        self.assertEqual(result["app_settings"]["to"], "test2/test-web.yaml")
        self.assertEqual(json.loads(result["layout"]["new"]), {"positions": {"test-proxy": {"x": 3, "y": 4}}})
        paths = move.write(self.networks, result)
        self.assertFalse((self.dir / "app-settings" / "test" / "test-web.yaml").exists())
        self.assertEqual((self.dir / "app-settings" / "test2" / "test-web.yaml").read_text(), "# nginx\nworkers: 2\n")
        self.assertIn("app-settings/test2/test-web.yaml", paths)
        self.assertIn("test.layout.json", paths)
        self.assertIn("ip: 10.9.2.50", self.text("test2"))

    def test_layout_without_others_is_removed(self):
        (self.dir / "test.layout.json").write_text(json.dumps({"positions": {"test-web": {"x": 1, "y": 2}}}))
        result = move.move_texts(self.networks, "test.test-web", "test2", "10.9.2.50")
        move.write(self.networks, result)
        self.assertFalse((self.dir / "test.layout.json").exists())


class Script(Base):
    def run_script(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = move_host.main(list(args) + ["--networks", str(self.dir)])
        return code, out.getvalue() + err.getvalue()

    def test_dry_run_writes_nothing(self):
        before = self.text("test2")
        code, out = self.run_script("test.test-web", "test2", "--ip", "10.9.2.50", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("+  - name: test-web", out)
        self.assertEqual(self.text("test2"), before)

    def test_writes_and_says_what_next(self):
        code, out = self.run_script("test.test-web", "test2", "--ip", "10.9.2.50")
        self.assertEqual(code, 0, out)
        self.assertIn("playbooks/move-host.yaml -e from=test -e network=test2 -e host=test-web", out)
        self.assertIn("name: test-web", self.text("test2"))

    def test_invalid_writes_nothing(self):
        before = self.text("test2")
        code, out = self.run_script("test.test-web", "test2", "--ip", "10.9.2.11")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was written", out)
        self.assertEqual(self.text("test2"), before)

    def test_refused(self):
        code, out = self.run_script("test.test-router", "test2")
        self.assertEqual(code, 1)
        self.assertIn("Refused:", out)


if __name__ == "__main__":
    unittest.main()
