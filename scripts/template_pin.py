"""Prints the nixpkgs: block of a template (docs/plans/completed/NIXOS-TEMPLATES.md,
3.2 and story F5.2): the release branch, a commit on it (its head by
default), the source's NAR hash and the commit's UTC date.

    scripts/template-pin nixos-26.11
    scripts/template-pin nixos-26.05 cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49

The hash needs Nix: `nix flake prefetch`, with this machine's Nix when it
has one (NIXLAB_NATIVE_NIX=1, or nix on PATH), else in the project's Nix
image (nixos-lab:nix, which bootstrap.sh builds). TEMPLATE_PIN_NIX names
another command to run in its place (tests use a stub). Run by
scripts/template-pin.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugins", "filter"))
import nixlab_settings  # noqa: E402

BRANCH_RE = re.compile(r"^nixos-[0-9]{2}\.(05|11)$")
REV_RE = re.compile(r"^[0-9a-f]{40}$")
REPO = "https://github.com/NixOS/nixpkgs"


class PinError(Exception):
    pass


def branch_head(branch, run=subprocess.run):
    """The commit at the head of branch, from GitHub (git ls-remote)."""
    got = run(["git", "ls-remote", REPO, f"refs/heads/{branch}"], capture_output=True, text=True, timeout=120)
    line = (got.stdout or "").split()
    if got.returncode != 0 or not line or not REV_RE.match(line[0]):
        raise PinError(f"Couldn't read the head of {branch} from {REPO}: {(got.stderr or '').strip() or 'no such branch'}")
    return line[0]


def nix_command(environ=os.environ):
    """The command that runs nix: TEMPLATE_PIN_NIX, this machine's Nix, or
    the project's Nix image."""
    if environ.get("TEMPLATE_PIN_NIX"):
        return [environ["TEMPLATE_PIN_NIX"]]
    if environ.get("NIXLAB_NATIVE_NIX") == "1" or shutil.which("nix"):
        return ["nix"]
    return ["docker", "run", "--rm", "nixos-lab:nix", "nix"]


def prefetch(rev, run=subprocess.run, environ=os.environ):
    """{hash, lastModified} of github:NixOS/nixpkgs/<rev>, from nix flake prefetch."""
    argv = nix_command(environ) + ["--extra-experimental-features", "nix-command flakes",
                                   "flake", "prefetch", "--json", f"github:NixOS/nixpkgs/{rev}"]
    got = run(argv, capture_output=True, text=True, timeout=900)
    if got.returncode != 0:
        raise PinError(f"nix flake prefetch failed: {(got.stderr or '').strip()[-600:]}")
    data = json.loads(got.stdout)
    locked = data.get("locked") or {}
    if locked.get("rev") not in (None, rev):
        raise PinError(f"nix fetched {locked.get('rev')}, not {rev}.")
    return {"hash": data["hash"], "lastModified": locked["lastModified"]}


def pin(branch, rev=None, run=subprocess.run, environ=os.environ):
    """The nixpkgs block: {branch, rev, narHash, date}."""
    if not BRANCH_RE.match(branch):
        raise PinError(f"'{branch}' isn't a NixOS release branch (nixos-YY.05 or nixos-YY.11; not -small or unstable).")
    if rev is not None and not REV_RE.match(rev):
        raise PinError(f"'{rev}' isn't a full commit (40 hexadecimal characters).")
    rev = rev or branch_head(branch, run)
    got = prefetch(rev, run, environ)
    date = datetime.datetime.fromtimestamp(got["lastModified"], datetime.timezone.utc).date().isoformat()
    block = {"branch": branch, "rev": rev, "narHash": got["hash"], "date": date}
    schema = nixlab_settings._schema(ROOT, nixlab_settings.TEMPLATES_SCHEMA_FILE)
    nixpkgs = schema["properties"]["templates"]["additionalProperties"]["properties"]["nixpkgs"]
    problems = nixlab_settings.schema_problems(nixpkgs, block, "nixpkgs:")
    if problems:
        raise PinError("The pin doesn't check out: " + " ".join(problems))
    return block


def main(argv, run=subprocess.run, environ=os.environ, out=sys.stdout, err=sys.stderr):
    if len(argv) not in (2, 3) or argv[1] in ("-h", "--help"):
        print("usage: scripts/template-pin <branch> [<rev>]   (branch: nixos-YY.05 or nixos-YY.11)", file=err)
        return 2
    try:
        block = pin(argv[1], argv[2] if len(argv) == 3 else None, run, environ)
    except PinError as e:
        print(f"error: {e}", file=err)
        return 1
    out.write(yaml.safe_dump({"nixpkgs": block}, sort_keys=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
