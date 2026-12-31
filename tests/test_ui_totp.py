"""Tests for the UI's one-time passwords (ui/server/totp.py).

    .venv/bin/python -m unittest tests.test_ui_totp
"""

import pathlib
import sys
import unittest
import unittest.mock
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server import totp  # noqa: E402

# RFC 6238, appendix B: SHA-1, the ASCII seed "12345678901234567890", 8 digits.
SEED = b"12345678901234567890"
VECTORS = {59: "94287082", 1111111109: "07081804", 1111111111: "14050471", 1234567890: "89005924",
           2000000000: "69279037", 20000000000: "65353130"}


class TestCodes(unittest.TestCase):
    def test_rfc_6238_vectors(self):
        for when, expected in VECTORS.items():
            self.assertEqual(totp.code_at(SEED, totp.step_at(when), digits=8), expected, when)

    def test_base32_secret_is_the_same_key(self):
        import base64
        secret = base64.b32encode(SEED).decode()
        self.assertEqual(totp.code_at(secret, totp.step_at(59), digits=8), "94287082")
        # Lowercase, spaces and missing padding are accepted, as apps show them.
        spaced = " ".join(secret.lower()[i:i + 4] for i in range(0, len(secret), 4))
        self.assertEqual(totp.code_at(spaced, 1), totp.code_at(secret, 1))

    def test_new_secrets(self):
        a, b = totp.new_secret(), totp.new_secret()
        self.assertNotEqual(a, b)
        self.assertEqual(len(a), 32)
        self.assertTrue(a.isalnum() and a.isupper())


class TestVerify(unittest.TestCase):
    def setUp(self):
        self.secret = totp.new_secret()
        self.now = 1_800_000_000

    def code(self, offset_steps=0):
        return totp.code_at(self.secret, totp.step_at(self.now) + offset_steps)

    def test_current_code(self):
        self.assertEqual(totp.verify(self.secret, self.code(), self.now), totp.step_at(self.now))

    def test_one_step_of_drift_either_way(self):
        self.assertIsNotNone(totp.verify(self.secret, self.code(-1), self.now))
        self.assertIsNotNone(totp.verify(self.secret, self.code(1), self.now))
        self.assertIsNone(totp.verify(self.secret, self.code(-2), self.now))
        self.assertIsNone(totp.verify(self.secret, self.code(2), self.now))

    def test_a_code_cant_be_used_twice(self):
        step = totp.verify(self.secret, self.code(), self.now)
        self.assertIsNone(totp.verify(self.secret, self.code(), self.now, after_step=step))
        self.assertIsNone(totp.verify(self.secret, self.code(-1), self.now, after_step=step))

    def test_bad_input(self):
        for code in ["", "12345", "1234567", "abcdef", None]:
            self.assertIsNone(totp.verify(self.secret, code, self.now))
        self.assertIsNotNone(totp.verify(self.secret, " " + self.code()[:3] + " " + self.code()[3:], self.now))


class TestUri(unittest.TestCase):
    def test_otpauth(self):
        link = totp.uri("ABCDEF", "admin")
        parsed = urllib.parse.urlparse(link)
        self.assertEqual((parsed.scheme, parsed.netloc), ("otpauth", "totp"))
        self.assertEqual(urllib.parse.unquote(parsed.path), "/nixlab:admin")
        query = dict(urllib.parse.parse_qsl(parsed.query))
        self.assertEqual(query, {"secret": "ABCDEF", "issuer": "nixlab", "algorithm": "SHA1",
                                 "digits": "6", "period": "30"})

    def test_qr_text_goes_on_stdin(self):
        # A VPN client file holds a private key: never on qrencode's command line.
        done = unittest.mock.Mock(returncode=0, stdout="<svg/>")
        with unittest.mock.patch("shutil.which", return_value="/usr/bin/qrencode"), \
                unittest.mock.patch("subprocess.run", return_value=done) as run:
            self.assertEqual(totp.qr("PrivateKey = secret", "SVG"), "<svg/>")
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["/usr/bin/qrencode", "-t", "SVG", "-o", "-"])
        self.assertEqual(kwargs["input"], "PrivateKey = secret")

    def test_qr_without_qrencode(self):
        with unittest.mock.patch("shutil.which", return_value=None):
            self.assertIsNone(totp.qr("otpauth://x"))


if __name__ == "__main__":
    unittest.main()
