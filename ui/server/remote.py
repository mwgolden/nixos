"""Gitea on home as the network repository's remote (docs/plans/HOME-CORE.md,
3.2; roadmap S13.1d). Run once on the UI machine, by ./install-home-core.sh
after it deploys gitea, or by hand:

    nixlab-ui remote gitea [--host home.gitea] [--repo networks]

It makes, each only when missing:
- a private repository in gitea, owned by its admin (whose login is read
  where gitea's deploy keeps it: OpenBao or its .env file);
- an SSH key for this machine's nixlab user, added to that repository as
  a deploy key with write access;
- trust in gitea's SSH host key, through the SSH host CA that signs it
  (known_hosts: @cert-authority), so pushes don't ask;
- the remote, origin, with gitea's own clone address;
and pushes the branch (setting its upstream) and every release tag. From
then on the UI pushes after each commit and release, as for any remote.
"""

import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

from .repo import GitError, Repo, _without_password
from .secrets import SecretsError


class RemoteError(Exception):
    pass


class GiteaRemote:
    def __init__(self, root, networks, host_secrets, session=None, home=None, timeout=15):
        self.root = pathlib.Path(root)
        self.networks = networks
        self.host_secrets = host_secrets
        self.session = session
        self.home = pathlib.Path(home or os.environ.get("HOME", "~")).expanduser()
        self.timeout = timeout

    def _session(self):
        if self.session is None:
            import requests
            self.session = requests.Session()
        return self.session

    def _gitea(self, host_id):
        inventory = self.networks.inventory()
        vm = inventory["hosts"].get(host_id)
        if not vm or vm["type"] != "gitea":
            raise RemoteError(f"{host_id} isn't a gitea host in the network files.")
        from .networks import load_filter
        pki = load_filter(self.root, "pki")
        port = int((vm.get("settings") or {}).get("http_port", 3000))
        trust = pki.host_pki(inventory, vm)
        if pki.gitea_serves_https(vm) and trust:
            return vm, inventory, f"https://{vm['ip']}/", str(self.root / trust["root_file"])
        return vm, inventory, f"http://{vm['ip']}:{port}/", True

    def _api(self, base, verify, login, method, path, body=None, ok=(200, 201, 204)):
        try:
            response = self._session().request(method, f"{base}api/v1/{path}", json=body, auth=login,
                                               verify=verify, timeout=self.timeout)
        except Exception as err:
            raise RemoteError(f"No answer from gitea at {base}: {type(err).__name__}.")
        if response.status_code not in ok:
            try:
                message = response.json().get("message", "")
            except ValueError:
                message = ""
            raise RemoteError(f"gitea answered HTTP {response.status_code} to {method} {path}"
                              f"{': ' + message if message else ''}.")
        return response.json() if response.text else {}

    def _ssh_key(self):
        return ssh_key(self.home)

    def _trust(self, vm, inventory):
        """known_hosts: gitea's names, signed by the SSH host CA of its
        network's OpenBao. False when that CA isn't known here."""
        nc = self.networks.nc
        ai = vm["network"]["security"]["administrative_identity"]
        if ai.get("provider") != "openbao" or not ai.get("ssh_host_ca"):
            return False
        ca = self.root / "secrets" / f"{ai['instance'].replace('.', '/', 1)}-ssh-host-ca.pub"
        if not ca.is_file():
            return False
        names = ",".join(n for n in nc.ssh_host_principals(vm))
        line = f"@cert-authority {names} {ca.read_text().strip()}\n"
        known = self.home / ".ssh" / "known_hosts"
        known.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        text = known.read_text() if known.is_file() else ""
        if line not in text:
            known.write_text(text + ("" if not text or text.endswith("\n") else "\n") + line)
        return True

    def setup(self, host_id="home.gitea", repo_name="networks", remote_name="origin", out=print):
        repo = Repo(self.networks.dir)
        reason = repo.why_not()
        if reason:
            raise RemoteError(reason)
        vm, inventory, base, verify = self._gitea(host_id)
        try:
            values = self.host_secrets.read(host_id, "nixlab-ui remote")["values"]
        except SecretsError as err:
            raise RemoteError(f"Couldn't read {host_id}'s admin login: {err}")
        user, password = values.get("GITEA_ADMIN_USER"), values.get("GITEA_ADMIN_PASSWORD")
        if not user or not password:
            raise RemoteError(f"{host_id}'s secrets have no admin login (GITEA_ADMIN_USER, GITEA_ADMIN_PASSWORD).")
        login = (user, password)

        existing = self._api(base, verify, login, "GET", f"repos/{user}/{repo_name}", ok=(200, 404))
        if existing.get("id"):
            if not existing.get("private"):
                raise RemoteError(f"{user}/{repo_name} in gitea is public; network files show addresses and users. "
                                  "Make it private there, then run this again.")
            out(f"ok: {user}/{repo_name} exists in gitea.")
        else:
            existing = self._api(base, verify, login, "POST", "user/repos",
                                 {"name": repo_name, "private": True, "auto_init": False,
                                  "description": "nixlab network files"})
            out(f"Made {user}/{repo_name} in gitea, private.")

        public_key = self._ssh_key()
        keys = self._api(base, verify, login, "GET", f"repos/{user}/{repo_name}/keys")
        if not any((k.get("key") or "").split()[:2] == public_key.split()[:2] for k in keys or []):
            self._api(base, verify, login, "POST", f"repos/{user}/{repo_name}/keys",
                      {"title": "nixlab UI", "key": public_key, "read_only": False})
            out("Added this machine's key to it, with write access.")
        if not self._trust(vm, inventory):
            out("Gitea's SSH host key isn't covered by a host CA known here; the first push accepts it.")

        url = existing.get("ssh_url") or ""
        if not url:
            raise RemoteError("gitea didn't give the repository's SSH address.")
        current = repo.git("remote", "get-url", remote_name, check=False)
        if current is None:
            repo.git("remote", "add", remote_name, url)
        elif current != url:
            repo.git("remote", "set-url", remote_name, url)
        env = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new"}
        branch = repo.git("symbolic-ref", "--quiet", "--short", "HEAD")
        repo.git("push", "--quiet", "--set-upstream", remote_name, branch, env=env)
        repo.git("push", "--quiet", "--tags", remote_name, env=env)
        out(f"Pushed {branch} and the release tags to {url}. The UI pushes there from now on.")
        return {"url": url, "branch": branch}


def ssh_key(home, make=True):
    """This machine's public key for pushing (nixlab's id_ed25519), made
    when missing; None when it's missing and make is false."""
    key = pathlib.Path(home) / ".ssh" / "id_ed25519"
    if not key.is_file():
        if not make:
            return None
        key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "nixlab UI", "-f", str(key)],
                       check=True)
    return key.with_suffix(".pub").read_text().strip()


# Addresses accepted for "another remote": SSH (scp form or ssh://) or
# HTTPS. Plain http and local paths are refused: the files would travel
# in the clear, or the "remote" would sit on this same disk.
SSH_SCP = re.compile(r"^[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[^\s:][^\s]*$")
SSH_URL = re.compile(r"^ssh://([A-Za-z0-9._-]+@)?[A-Za-z0-9.\[\]:-]+(:\d+)?/[^\s]+$")
HTTPS_URL = re.compile(r"^https://[A-Za-z0-9.\[\]:-]+(:\d+)?/[^\s]+$")


def check_url(url):
    """None when url can be the remote, else why not."""
    url = (url or "").strip()
    if not url:
        return "Enter the repository's address."
    if url.startswith("https://") and "@" in url.split("://", 1)[1].split("/", 1)[0]:
        return ("Don't put a login in the address: it would be stored in plain text. "
                "Use an SSH address with this machine's key instead.")
    if SSH_SCP.match(url) or SSH_URL.match(url) or HTTPS_URL.match(url):
        return None
    if url.startswith("http://"):
        return "Use HTTPS or SSH: over plain http the network files travel unencrypted."
    return "That isn't an SSH address (user@host:path or ssh://…) or an HTTPS one (https://…)."


class Remotes:
    """The network repository's remote, for the web UI. The remote is
    always called origin."""

    NAME = "origin"
    # A host not seen before is accepted on first contact (gitea's is
    # trusted through its host CA instead, when there is one).
    SSH = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new"}

    def __init__(self, root, networks, host_secrets, session=None, home=None, clock=None):
        self.root = pathlib.Path(root)
        self.networks = networks
        self.host_secrets = host_secrets
        self.session = session
        self.home = pathlib.Path(home or os.environ.get("HOME", "~")).expanduser()
        self.clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.log_file = self.root / "ui-state" / "remote.log"

    def _repo(self):
        repo = Repo(self.networks.dir, env=self.SSH)
        reason = repo.why_not()
        if reason:
            raise RemoteError(reason)
        return repo

    def _log(self, user, action, url):
        self.log_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.log_file.open("a") as log:
            log.write(json.dumps({"at": self.clock().isoformat(timespec="seconds"), "user": user,
                                  "action": action, "url": _without_password(url) if url else None}) + "\n")

    def status(self):
        """The remote now, this machine's public key, and the gitea hosts
        that could be the remote."""
        repo = Repo(self.networks.dir)
        reason = repo.why_not()
        url = None if reason else repo.git("remote", "get-url", self.NAME, check=False)
        try:
            hosts = self.networks.inventory()["hosts"]
            gitea = sorted(h for h, vm in hosts.items() if vm["type"] == "gitea")
        except Exception:
            gitea = []
        return {"reason": reason, "name": self.NAME, "url": _without_password(url) if url else None,
                "public_key": ssh_key(self.home, make=False), "gitea_hosts": gitea}

    def use_gitea(self, host_id, repo_name, user):
        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo_name or "") or repo_name.startswith("."):
            raise RemoteError("A repository name is letters, digits, '.', '_' and '-'.")
        said = []
        result = GiteaRemote(self.root, self.networks, self.host_secrets, session=self.session,
                             home=self.home).setup(host_id, repo_name, self.NAME, out=said.append)
        self._log(user, f"gitea {host_id}", result["url"])
        return {**result, "said": said}

    def use_url(self, url, user):
        """origin set to url, fetched, then synced (fast-forward or push,
        never a merge) and the release tags pushed. The address stays set
        when the push fails, so it can be fixed on the other side and
        synced again."""
        url = (url or "").strip()
        reason = check_url(url)
        if reason:
            raise RemoteError(reason)
        repo = self._repo()
        ssh_key(self.home)  # so there's a key to show for an SSH remote
        current = repo.git("remote", "get-url", self.NAME, check=False)
        if current is None:
            repo.git("remote", "add", self.NAME, url)
        elif current != url:
            repo.git("remote", "set-url", self.NAME, url)
            branch = repo.git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
            if branch:  # the old upstream's commits don't belong to the new remote
                repo.git("branch", "--unset-upstream", check=False)
        self._log(user, "url", url)
        said = []
        warning = repo.public_warning(url)
        try:
            repo.git("fetch", "--quiet", "--prune", "--tags", self.NAME)
        except GitError as err:
            return {"url": _without_password(url), "said": said, "warning": warning,
                    "error": f"Set, but couldn't reach it: {err}"}
        branch = repo.git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        remote_branch = f"{self.NAME}/{branch}"
        if branch and repo.git("rev-parse", "--verify", "--quiet", remote_branch, check=False):
            repo.git("branch", "--set-upstream-to", remote_branch)
            said.append(f"It already has {branch}; this copy now follows it.")
        result = repo.sync()
        if not result.get("error"):
            try:
                repo.git("push", "--quiet", "--tags", self.NAME)
            except GitError as err:
                result["error"] = f"The branch went, but the release tags didn't: {err}"
        return {"url": _without_password(url), "said": said, "warning": warning, "error": result.get("error"),
                "diverged": result.get("diverged"), "pulled": result.get("pulled", 0),
                "pushed": result.get("pushed", 0)}

    def remove(self, user):
        """No remote: commits and releases stay here only."""
        repo = self._repo()
        current = repo.git("remote", "get-url", self.NAME, check=False)
        if current is None:
            return {"url": None}
        repo.git("remote", "remove", self.NAME)
        self._log(user, "remove", current)
        return {"url": None, "was": _without_password(current)}


def main(argv=None, root=None, out=print):
    import argparse

    from .networks import Networks
    from .secrets import HostSecrets

    parser = argparse.ArgumentParser(prog="nixlab-ui remote", description="The network repository's remote.")
    sub = parser.add_subparsers(dest="command", required=True)
    gitea = sub.add_parser("gitea", help="make gitea on home the remote, and push to it")
    gitea.add_argument("--host", default="home.gitea")
    gitea.add_argument("--repo", default="networks")
    args = parser.parse_args(argv)
    root = pathlib.Path(root or pathlib.Path(__file__).resolve().parents[2])
    networks = Networks(root)
    try:
        GiteaRemote(root, networks, HostSecrets(root, networks)).setup(args.host, args.repo, out=out)
    except (RemoteError, GitError) as err:
        print(str(err), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
