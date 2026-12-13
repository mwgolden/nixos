"""Tests for releases of the network repository (ui/server/releases.py).

    .venv/bin/python -m unittest tests.test_ui_releases
"""

import datetime
import pathlib
import random
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server import releases  # noqa: E402
from ui.server.releases import ReleaseError, check_code_name, make_code_name, tag_name  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
