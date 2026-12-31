"""Time-based one-time passwords (RFC 6238), the UI's second factor
(docs/plans/HOME-CORE.md, 2.2). Standard library only.

A secret is 20 random bytes, shown as base32 for authenticator apps. Codes
are 6 digits, HMAC-SHA1, 30-second steps, the defaults every app uses.
verify() returns the step a code matched, so the caller can refuse the
same code twice.
"""

import base64
import hashlib
import hmac
import secrets
import shutil
import struct
import subprocess
import time
import urllib.parse

DIGITS = 6
PERIOD = 30


def new_secret():
    """A new secret, base32 without padding, as apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret):
    clean = secret.replace(" ", "").upper()
    return base64.b32decode(clean + "=" * (-len(clean) % 8))


def code_at(secret, step, digits=DIGITS, digest=hashlib.sha1):
    """The code for a time step (RFC 4226's HOTP with the step as counter)."""
    mac = hmac.new(_key(secret) if isinstance(secret, str) else secret, struct.pack(">Q", step), digest).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** digits).zfill(digits)


def step_at(when=None):
    return int((time.time() if when is None else when) // PERIOD)


def verify(secret, code, when=None, window=1, after_step=-1):
    """The step the code matches, within window steps either side of now
    (clocks drift), or None. A step at or before after_step (the last one
    used) never matches, so a code can't be used twice."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != DIGITS:
        return None
    now = step_at(when)
    for step in range(now - window, now + window + 1):
        if step > after_step and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def uri(secret, account, issuer="nixlab"):
    """The otpauth:// link an authenticator app reads from a QR code."""
    label = urllib.parse.quote(f"{issuer}:{account}")
    query = urllib.parse.urlencode({"secret": secret, "issuer": issuer, "algorithm": "SHA1",
                                    "digits": DIGITS, "period": PERIOD})
    return f"otpauth://totp/{label}?{query}"


def qr(text, kind="ANSIUTF8"):
    """text as a QR code from the qrencode tool (ANSIUTF8 for a terminal,
    SVG for a page), or None when it isn't installed. Then the secret is
    typed into the app instead. The text goes to qrencode on its standard
    input, never its command line, which other users can list."""
    tool = shutil.which("qrencode")
    if not tool:
        return None
    result = subprocess.run([tool, "-t", kind, "-o", "-"], input=text, capture_output=True, text=True, timeout=10,
                            check=False)
    return result.stdout if result.returncode == 0 else None
