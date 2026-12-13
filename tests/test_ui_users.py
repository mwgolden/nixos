"""Tests for the UI's accounts (ui/server/users.py).

    .venv/bin/python -m unittest tests.test_ui_users
"""

import contextlib
import io
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server import totp, users  # noqa: E402
from ui.server.users import AccountError, Accounts, check_password, hash_password  # noqa: E402

PASSWORD = "correct horse battery"


class FastScrypt(unittest.TestCase):
    """scrypt at a low cost, so the tests are quick; the format is the same."""

    def setUp(self):
        patcher = unittest.mock.patch.dict(users.SCRYPT, {"n": 2 ** 10})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.dir / "ui-state" / "users.json"
        self.accounts = Accounts(self.path)


class TestPasswords(FastScrypt):
    def test_round_trip(self):
        stored = hash_password(PASSWORD)
        self.assertTrue(stored.startswith("scrypt$1024$8$1$"))
        self.assertTrue(check_password(PASSWORD, stored))
        self.assertFalse(check_password(PASSWORD + "x", stored))

    def test_salted(self):
        self.assertNotEqual(hash_password(PASSWORD), hash_password(PASSWORD))

    def test_cost_is_read_from_the_hash(self):
        stored = hash_password(PASSWORD, n=2 ** 11)
        self.assertTrue(check_password(PASSWORD, stored))

    def test_malformed(self):
        for stored in ["", "plain", "md5$1$2$3$4$5", "scrypt$x$8$1$AA==$AA=="]:
            self.assertFalse(check_password(PASSWORD, stored))


class TestAccounts(FastScrypt):
    def test_add_and_read(self):
        secret = totp.new_secret()
        self.accounts.add("admin", PASSWORD, "admin", secret)
        self.assertEqual(self.accounts.names(), ["admin"])
        user = self.accounts.get("admin")
        self.assertEqual((user["role"], user["totp"]), ("admin", secret))
        self.assertNotIn(PASSWORD, self.path.read_text())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        (row,) = self.accounts.summary()
        self.assertEqual(set(row), {"name", "role", "created", "password_changed"})

    def test_refusals(self):
        self.accounts.add("admin", PASSWORD, "admin", "S")
        for args, words in [
            (("admin", PASSWORD, "admin", "S"), "already"),
            (("Admin", PASSWORD, "admin", "S"), "lowercase"),
            (("bob", "short", "admin", "S"), "at least 12"),
            (("bob", "bob is my password", "admin", "S"), "name"),
            (("bob", PASSWORD, "root", "S"), "role"),
        ]:
            with self.assertRaises(AccountError) as caught:
                self.accounts.add(*args)
            self.assertIn(words, str(caught.exception))

    def test_login(self):
        self.accounts.add("admin", PASSWORD, "admin", "S")
        self.assertTrue(self.accounts.check_login("admin", PASSWORD))
        self.assertFalse(self.accounts.check_login("admin", "wrong password here"))
        self.assertFalse(self.accounts.check_login("nobody", PASSWORD))
        self.assertFalse(self.accounts.check_login("../etc", PASSWORD))

    def test_codes_are_used_once(self):
        secret = totp.new_secret()
        self.accounts.add("admin", PASSWORD, "admin", secret)
        now = 1_800_000_000
        code = totp.code_at(secret, totp.step_at(now))
        self.assertTrue(self.accounts.use_code("admin", code, now))
        self.assertFalse(self.accounts.use_code("admin", code, now))
        self.assertFalse(self.accounts.use_code("nobody", code, now))

    def test_reset_remove_role(self):
        self.accounts.add("admin", PASSWORD, "admin", "OLD")
        self.accounts.reset("admin", password="another long password", secret="NEW")
        self.assertTrue(self.accounts.check_login("admin", "another long password"))
        self.assertEqual(self.accounts.get("admin")["totp"], "NEW")
        self.accounts.reset("admin", secret="NEWER")
        self.assertTrue(self.accounts.check_login("admin", "another long password"))
        self.accounts.set_role("admin", "viewer")
        self.assertEqual(self.accounts.get("admin")["role"], "viewer")
        self.accounts.remove("admin")
        self.assertEqual(self.accounts.names(), [])
        with self.assertRaises(AccountError):
            self.accounts.remove("admin")

    def test_damaged_file(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json")
        with self.assertRaises(AccountError):
            self.accounts.names()


class TestCommand(FastScrypt):
    SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"

    def run_cli(self, *argv, passwords=(), inputs=()):
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.dict("os.environ", {"NIXLAB_UI_USERS": str(self.path)}), \
                unittest.mock.patch("getpass.getpass", side_effect=list(passwords)), \
                unittest.mock.patch("builtins.input", side_effect=list(inputs)), \
                unittest.mock.patch.object(totp, "new_secret", return_value=self.SECRET), \
                unittest.mock.patch.object(totp, "qr", return_value=None), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = users.main(list(argv), root=self.dir)
        return rc, out.getvalue(), err.getvalue()

    def code(self):
        return totp.code_at(self.SECRET, totp.step_at())

    def test_add(self):
        rc, out, err = self.run_cli("add", "admin", passwords=[PASSWORD, PASSWORD], inputs=[self.code()])
        self.assertEqual(rc, 0, err)
        self.assertIn("JBSW Y3DP", out)
        self.assertIn("otpauth://totp/nixlab%3Aadmin", out)
        self.assertEqual(self.accounts.get("admin")["totp"], self.SECRET)

    def test_add_with_a_wrong_code_saves_nothing(self):
        rc, _, err = self.run_cli("add", "admin", passwords=[PASSWORD, PASSWORD], inputs=["000000"] * 3)
        self.assertEqual(rc, 1)
        self.assertIn("nothing was changed", err)
        self.assertFalse(self.path.exists())

    def test_add_asks_again_for_a_bad_password(self):
        rc, _, err = self.run_cli("add", "admin", passwords=["short", PASSWORD, PASSWORD], inputs=[self.code()])
        self.assertEqual(rc, 0)
        self.assertIn("at least 12", err)

    def test_reset_password_only(self):
        self.accounts.add("admin", PASSWORD, "admin", "KEEP")
        rc, _, _ = self.run_cli("reset", "admin", "--password-only", passwords=["a new long password"] * 2)
        self.assertEqual(rc, 0)
        self.assertEqual(self.accounts.get("admin")["totp"], "KEEP")
        self.assertTrue(self.accounts.check_login("admin", "a new long password"))

    def test_list_and_remove(self):
        self.accounts.add("admin", PASSWORD, "operator", "S")
        rc, out, _ = self.run_cli("list")
        self.assertIn("admin", out)
        self.assertIn("operator", out)
        self.assertEqual(self.run_cli("remove", "admin", inputs=["nope"])[0], 1)
        self.assertEqual(self.accounts.names(), ["admin"])
        self.assertEqual(self.run_cli("remove", "admin", inputs=["admin"])[0], 0)
        self.assertEqual(self.accounts.names(), [])




class TestUserCommand(unittest.TestCase):
    def test_named_for_where_it_runs(self):
        self.assertEqual(users.user_command({}), "./ui.sh user")
        self.assertEqual(users.user_command({"NIXLAB_UI_USER_COMMAND": "nixlab-ui user"}), "nixlab-ui user")

    def test_list_says_how_to_add(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(out), \
                unittest.mock.patch.dict("os.environ", {"NIXLAB_UI_USER_COMMAND": "nixlab-ui user",
                                                       "NIXLAB_UI_USERS": f"{root}/users.json"}):
            users.main(["list"], root=pathlib.Path(root))
        self.assertIn("No accounts yet: nixlab-ui user add <name>", out.getvalue())


if __name__ == "__main__":
    unittest.main()
