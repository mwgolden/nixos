"""The UI's accounts (docs/plans/HOME-CORE.md, 2.2), and the command that
manages them:

    python -m ui.server.users add <name> [--role admin|operator|viewer]
    python -m ui.server.users reset <name> [--password-only | --totp-only]
    python -m ui.server.users list
    python -m ui.server.users remove <name>

(./ui.sh user ... runs the same.) Accounts are the UI's own: not OpenBao
logins, not in git. They're kept in one JSON file, $NIXLAB_UI_USERS or
ui-state/users.json, readable only by its owner: names, roles, scrypt
password hashes and TOTP secrets.
"""

import argparse
import base64
import datetime
import fcntl
import getpass
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import sys

from . import totp

ROLES = ("admin", "operator", "viewer")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
MIN_PASSWORD = 12
# scrypt's cost: about 0.1 s and 32 MiB per check.
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


class AccountError(ValueError):
    """A problem to show as it is."""


def hash_password(password, salt=None, **params):
    params = {**SCRYPT, **params}
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=128 * 1024 * 1024, **params)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${params['n']}${params['r']}${params['p']}${b64(salt)}${b64(digest)}"


def check_password(password, stored):
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        again = hash_password(password, base64.b64decode(salt), n=int(n), r=int(r), p=int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(again.rsplit("$", 1)[1], digest)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def default_path(root):
    chosen = os.environ.get("NIXLAB_UI_USERS")
    return pathlib.Path(chosen) if chosen else pathlib.Path(root) / "ui-state" / "users.json"


class Accounts:
    def __init__(self, path):
        self.path = pathlib.Path(path)

    # The file

    def _load(self):
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {"version": 1, "users": {}}
        except ValueError as err:
            raise AccountError(f"{self.path} isn't valid JSON: {err}")
        if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
            raise AccountError(f"{self.path} isn't an accounts file.")
        return data

    def _change(self, change):
        """Runs change(data) with the file locked, then writes it back in one
        step, readable only by its owner."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.path.with_name(f".{self.path.name}.lock")
        with open(lock, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            data = self._load()
            result = change(data)
            tmp = self.path.with_name(f".{self.path.name}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as out:
                json.dump(data, out, indent=1, sort_keys=True)
                out.write("\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        return result

    # Reading

    def names(self):
        return sorted(self._load()["users"])

    def get(self, name):
        return self._load()["users"].get(name)

    def summary(self):
        """[{name, role, created, password_changed}], nothing secret."""
        return [{"name": n, **{k: u.get(k) for k in ("role", "created", "password_changed")}}
                for n, u in sorted(self._load()["users"].items())]

    # Changing

    @staticmethod
    def check_name(name):
        if not NAME_RE.match(name or ""):
            raise AccountError("An account name is lowercase letters, digits, '_' and '-', starting with a letter, "
                               "at most 32 characters.")
        return name

    @staticmethod
    def check_password_text(password, name=""):
        if len(password or "") < MIN_PASSWORD:
            raise AccountError(f"A password is at least {MIN_PASSWORD} characters.")
        if name and name in password.lower():
            raise AccountError("A password can't contain the account's name.")
        return password

    def add(self, name, password, role, secret):
        self.check_name(name)
        self.check_password_text(password, name)
        if role not in ROLES:
            raise AccountError(f"A role is one of {', '.join(ROLES)}.")

        def change(data):
            if name in data["users"]:
                raise AccountError(f"There is already an account {name}.")
            data["users"][name] = {"role": role, "password": hash_password(password), "totp": secret,
                                   "totp_last_step": -1, "created": _now(), "password_changed": _now()}
        self._change(change)

    def reset(self, name, password=None, secret=None):
        if password is not None:
            self.check_password_text(password, name)

        def change(data):
            user = data["users"].get(name)
            if user is None:
                raise AccountError(f"There is no account {name}.")
            if password is not None:
                user["password"] = hash_password(password)
                user["password_changed"] = _now()
            if secret is not None:
                user["totp"] = secret
                user["totp_last_step"] = -1
        self._change(change)

    def remove(self, name):
        def change(data):
            if name not in data["users"]:
                raise AccountError(f"There is no account {name}.")
            del data["users"][name]
        self._change(change)

    def set_role(self, name, role):
        if role not in ROLES:
            raise AccountError(f"A role is one of {', '.join(ROLES)}.")

        def change(data):
            if name not in data["users"]:
                raise AccountError(f"There is no account {name}.")
            data["users"][name]["role"] = role
        self._change(change)

    def use_code(self, name, code, when=None):
        """Checks a TOTP code and records its step, so it can't be used
        again. True when it matched."""
        def change(data):
            user = data["users"].get(name)
            if user is None:
                return False
            step = totp.verify(user["totp"], code, when, after_step=user.get("totp_last_step", -1))
            if step is None:
                return False
            user["totp_last_step"] = step
            return True
        return self._change(change)

    def check_login(self, name, password):
        """True when the password is the account's. Takes as long for an
        unknown account, so names can't be found by timing."""
        user = self.get(name) if NAME_RE.match(name or "") else None
        stored = user["password"] if user else hash_password("not an account", b"0" * 16)
        return check_password(password or "", stored) and user is not None


# The command

def _ask_password(name):
    for _ in range(3):
        first = getpass.getpass(f"New password for {name}: ")
        try:
            Accounts.check_password_text(first, name)
        except AccountError as err:
            print(err, file=sys.stderr)
            continue
        if getpass.getpass("Again: ") == first:
            return first
        print("They don't match.", file=sys.stderr)
    raise AccountError("No password set.")


def _enrol(name):
    """A new TOTP secret, shown, and confirmed with a code from the app
    before it's used."""
    secret = totp.new_secret()
    link = totp.uri(secret, name)
    picture = totp.qr(link)
    print()
    if picture:
        print(picture)
        print("Scan this with your authenticator app, or enter the secret below.")
    else:
        print("Add this to your authenticator app (qrencode isn't installed, so there's no QR code):")
    print(f"  secret: {' '.join(secret[i:i + 4] for i in range(0, len(secret), 4))}")
    print(f"  link:   {link}")
    print()
    for _ in range(3):
        if totp.verify(secret, input("Code from the app, to check it worked: ")) is not None:
            return secret
        print("That code doesn't match. Check the app's clock, and try the next code.", file=sys.stderr)
    raise AccountError("The app's codes didn't match: nothing was changed.")


def user_command(environ=os.environ):
    """How to run this command where the UI runs: ./ui.sh user on a
    workstation, nixlab-ui user on the UI machine (its service and its
    wrapper set NIXLAB_UI_USER_COMMAND)."""
    return environ.get("NIXLAB_UI_USER_COMMAND") or "./ui.sh user"


def main(argv=None, root=None):
    root = root or pathlib.Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(prog=user_command().removeprefix("./"), description="Manage the web UI's accounts.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="make an account: asks for a password and enrols a TOTP app")
    add.add_argument("name")
    add.add_argument("--role", choices=ROLES, default="admin")
    reset = sub.add_parser("reset", help="a new password and a new TOTP secret")
    reset.add_argument("name")
    which = reset.add_mutually_exclusive_group()
    which.add_argument("--password-only", action="store_true")
    which.add_argument("--totp-only", action="store_true")
    sub.add_parser("list", help="the accounts and their roles")
    remove = sub.add_parser("remove", help="delete an account")
    remove.add_argument("name")
    args = parser.parse_args(argv)
    accounts = Accounts(default_path(root))
    try:
        if args.command == "list":
            rows = accounts.summary()
            if not rows:
                print(f"No accounts yet: {user_command()} add <name>")
            for row in rows:
                print(f"{row['name']:<20} {row['role']:<9} made {row['created']}, password {row['password_changed']}")
        elif args.command == "add":
            Accounts.check_name(args.name)
            if args.name in accounts.names():
                raise AccountError(f"There is already an account {args.name}.")
            password = _ask_password(args.name)
            secret = _enrol(args.name)
            accounts.add(args.name, password, args.role, secret)
            print(f"Made {args.role} account {args.name}.")
        elif args.command == "reset":
            if accounts.get(args.name) is None:
                raise AccountError(f"There is no account {args.name}.")
            password = None if args.totp_only else _ask_password(args.name)
            secret = None if args.password_only else _enrol(args.name)
            accounts.reset(args.name, password, secret)
            print(f"Reset {args.name}.")
        elif args.command == "remove":
            if accounts.get(args.name) is None:
                raise AccountError(f"There is no account {args.name}.")
            if input(f"Type {args.name} to delete it: ").strip() != args.name:
                raise AccountError("Not deleted.")
            accounts.remove(args.name)
            print(f"Deleted {args.name}.")
    except AccountError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nNothing changed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
