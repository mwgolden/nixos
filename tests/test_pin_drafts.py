"""The daily pin check and its drafts (ui/server/pindrafts.py;
docs/plans/completed/NIXOS-TEMPLATES.md, 3.10 and section 10: the scheduled check
writes a draft and never commits)."""

import datetime
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui.server import pindrafts  # noqa: E402
from ui.server.pindrafts import PinDrafts  # noqa: E402

OLD = "a" * 40
HEAD = "b" * 40
NEWER = "c" * 40
PIN = {"branch": "nixos-26.11", "rev": OLD, "narHash": "sha256-" + "A" * 43 + "=", "date": "2026-12-01"}


def block(rev, date="2026-12-20"):
    return {"branch": "nixos-26.11", "rev": rev, "narHash": "sha256-" + "B" * 43 + "=", "date": date}


class FakeFreshness:
    def __init__(self, ahead=5, error=None):
        self.ahead, self.error, self.calls = ahead, error, []

    def compare(self, branch, rev, refresh=False):
        self.calls.append((branch, rev, refresh))
        if self.error:
            return {"ahead_by": 3, "error": self.error}
        return {"ahead_by": self.ahead, "error": None}


class Clock:
    def __init__(self):
        self.t = datetime.datetime(2026, 12, 22, 6, 30, tzinfo=datetime.timezone.utc)

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.templates = {"nixos-2611": {"release": "26.11", "nixpkgs": dict(PIN)}}
        self.fresh = FakeFreshness()
        self.head = HEAD
        self.pins = []
        self.clock = Clock()

    def make(self, **kw):
        def pin(branch, rev):
            self.pins.append((branch, rev))
            return block(rev)
        args = dict(templates=lambda: self.templates, freshness=self.fresh, head=lambda b: self.head,
                    pin=pin, now=self.clock, directory=self.tmp / "drafts")
        args.update(kw)
        return PinDrafts(self.tmp, **args)

    def draft(self, name="nixos-2611"):
        path = self.tmp / "drafts" / f"{name}.json"
        return json.loads(path.read_text()) if path.exists() else None


class Drafting(Base):
    def test_a_pin_behind_gets_a_draft(self):
        report = self.make().check()
        self.assertEqual([r["outcome"] for r in report], ["drafted"])
        self.assertEqual(self.fresh.calls, [("nixos-26.11", OLD, True)])  # asked again, not the day's cache
        self.assertEqual(self.pins, [("nixos-26.11", HEAD)])
        self.assertEqual(self.draft(), {
            "template": "nixos-2611", "from": PIN, "to": block(HEAD),
            "compare_url": f"https://github.com/NixOS/nixpkgs/compare/{OLD}...{HEAD}",
            "found": "2026-12-22T06:30:00+00:00", "checked": "2026-12-22T06:30:00+00:00", "ahead_by": 5})

    def test_a_current_pin_has_no_draft(self):
        self.fresh.ahead = 0
        report = self.make().check()
        self.assertEqual(report[0]["outcome"], "current")
        self.assertIsNone(self.draft())
        self.assertEqual(self.pins, [])

    def test_a_draft_goes_once_the_branch_has_nothing_newer(self):
        drafts = self.make()
        drafts.check()
        self.fresh.ahead = 0
        self.assertEqual(drafts.check()[0]["outcome"], "dropped")
        self.assertIsNone(self.draft())

    def test_a_newer_check_replaces_the_draft(self):
        drafts = self.make()
        drafts.check()
        self.clock.t += datetime.timedelta(days=1)
        self.head = NEWER
        self.fresh.ahead = 9
        self.assertEqual(drafts.check()[0]["outcome"], "drafted")
        got = self.draft()
        self.assertEqual(got["to"]["rev"], NEWER)
        self.assertEqual(got["found"], "2026-12-23T06:30:00+00:00")
        self.assertEqual(got["compare_url"], f"https://github.com/NixOS/nixpkgs/compare/{OLD}...{NEWER}")

    def test_the_same_head_keeps_the_draft_without_nix(self):
        drafts = self.make()
        drafts.check()
        self.clock.t += datetime.timedelta(days=1)
        self.fresh.ahead = 6
        self.assertEqual(drafts.check()[0]["outcome"], "kept")
        self.assertEqual(self.pins, [("nixos-26.11", HEAD)])  # pinned once
        got = self.draft()
        self.assertEqual((got["found"], got["checked"], got["ahead_by"]),
                         ("2026-12-22T06:30:00+00:00", "2026-12-23T06:30:00+00:00", 6))

    def test_a_template_without_a_pin_is_skipped(self):
        self.templates["bare"] = {"release": "26.05"}
        report = {r["template"]: r["outcome"] for r in self.make().check()}
        self.assertEqual(report, {"bare": "skipped", "nixos-2611": "drafted"})
        self.assertIsNone(self.draft("bare"))

    def test_a_pin_that_doesnt_match_the_head_is_refused(self):
        drafts = self.make(pin=lambda branch, rev: block(NEWER))
        self.assertEqual(drafts.check()[0]["outcome"], "error")
        self.assertIsNone(self.draft())


class Failures(Base):
    def test_github_unreachable_keeps_the_draft(self):
        self.make().check()
        before = self.draft()
        self.fresh.error = "GitHub couldn't be read: timed out"
        report = self.make().check()
        self.assertEqual(report, [{"template": "nixos-2611", "outcome": "error",
                                   "detail": "GitHub couldn't be read: timed out"}])
        self.assertEqual(self.draft(), before)

    def test_head_or_pin_failing_writes_nothing(self):
        def broken(*_):
            raise RuntimeError("nix flake prefetch failed")
        for kw in ({"head": broken}, {"pin": broken}):
            report = self.make(**kw).check()
            self.assertEqual(report[0]["outcome"], "error")
            self.assertIn("failed", report[0]["detail"])
            self.assertIsNone(self.draft())


class Dropping(Base):
    def test_a_draft_whose_pin_moved_is_dropped(self):
        drafts = self.make()
        drafts.check()
        self.templates["nixos-2611"]["nixpkgs"] = block(NEWER)  # updated another way
        self.assertEqual(drafts.drafts(), {})
        self.assertIsNone(self.draft())

    def test_a_draft_whose_pin_moved_is_dropped_by_the_check(self):
        drafts = self.make()
        drafts.check()
        self.templates["nixos-2611"]["nixpkgs"] = block(NEWER)
        self.fresh.error = "GitHub couldn't be read: timed out"
        drafts.check()
        self.assertIsNone(self.draft())

    def test_a_draft_for_a_template_thats_gone_is_dropped(self):
        drafts = self.make()
        drafts.check()
        self.templates = {}
        self.assertEqual(drafts.check(), [])
        self.assertIsNone(self.draft())

    def test_drafts_lists_what_applies(self):
        drafts = self.make()
        drafts.check()
        (self.tmp / "drafts" / "broken.json").write_text("{not json")
        (self.tmp / "drafts" / "Bad Name.json").write_text("{}")
        got = drafts.drafts()
        self.assertEqual(list(got), ["nixos-2611"])
        self.assertFalse((self.tmp / "drafts" / "broken.json").exists())
        self.assertTrue((self.tmp / "drafts" / "Bad Name.json").exists())  # not ours to remove

    def test_no_folder_no_drafts(self):
        self.assertEqual(self.make().drafts(), {})

    def test_remove(self):
        drafts = self.make()
        drafts.check()
        self.assertTrue(drafts.remove("nixos-2611"))
        self.assertFalse(drafts.remove("nixos-2611"))
        with self.assertRaises(ValueError):
            drafts.remove("../networks/site/templates")


class Where(unittest.TestCase):
    def test_the_folder(self):
        root = pathlib.Path("/checkout")
        self.assertEqual(PinDrafts(root, freshness=FakeFreshness(), environ={}).dir,
                         root / "ui-state" / "pin-drafts")
        self.assertEqual(PinDrafts(root, freshness=FakeFreshness(),
                                   environ={"NIXLAB_PIN_DRAFTS": "/var/lib/nixlab/pin-drafts"}).dir,
                         pathlib.Path("/var/lib/nixlab/pin-drafts"))


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


class NeverCommits(Base):
    """The check reads the branch's site/templates.yaml through Networks, as
    the UI does, and leaves the network repository as it found it."""

    def test_the_network_repository_is_untouched(self):
        repo = self.tmp / "networks"
        (repo / "site").mkdir(parents=True)
        for name in ("templates.yaml", "proxmox.yaml"):
            shutil.copy(ROOT / "networks" / "site" / name, repo / "site" / name)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", ".")
        git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "site")
        head, status = git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain", "--ignored")
        with mock.patch.dict(os.environ, {"NIXLAB_NETWORKS_DIR": str(repo)}):
            drafts = PinDrafts(ROOT, freshness=self.fresh, head=lambda b: HEAD,
                               pin=lambda branch, rev: dict(block(rev), branch=branch),
                               now=self.clock, directory=self.tmp / "drafts")
            report = drafts.check()
        declared = sorted(drafts.templates())
        self.assertTrue(declared)
        self.assertEqual(sorted(r["template"] for r in report), declared)
        self.assertTrue(all(r["outcome"] == "drafted" for r in report), report)
        self.assertEqual(sorted(p.stem for p in (self.tmp / "drafts").glob("*.json")), declared)
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(repo, "status", "--porcelain", "--ignored"), status)


class Main(Base):
    def test_reports_and_exit_codes(self):
        out = io.StringIO()
        self.assertEqual(pindrafts.main([], out=out, drafts=self.make()), 0)
        text = out.getvalue()
        self.assertIn("nixos-2611: drafted. aaaaaaaaaaaa (2026-12-01) to bbbbbbbbbbbb (2026-12-20), 5 commits.", text)
        self.assertIn("Nothing was committed.", text)
        self.fresh.error = "GitHub couldn't be read: timed out"
        self.assertEqual(pindrafts.main([], out=io.StringIO(), drafts=self.make()), 1)

    def test_no_templates(self):
        self.templates = {}
        out = io.StringIO()
        self.assertEqual(pindrafts.main([], out=out, drafts=self.make()), 0)
        self.assertIn("No templates are declared.", out.getvalue())

    def test_takes_no_arguments(self):
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(pindrafts.main(["--now"], out=io.StringIO(), drafts=self.make()), 2)


if __name__ == "__main__":
    unittest.main()
