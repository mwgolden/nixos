"""The network files' git repository (docs/plans/HOME-CORE.md, section 3).

The network folder counts as a repository only when it is the top of one
of its own: networks/ inside this code repository is not, since its files
are ignored there. Everything here runs git in that folder, with prompts
off, so a remote that wants a password fails instead of waiting.
"""

import os
import pathlib
import subprocess


class GitError(Exception):
    """git failed: the message is its own, for showing as it is."""


class Repo:
    def __init__(self, path, git="git", timeout=30):
        self.path = pathlib.Path(path)
        self.gitbin = git
        self.timeout = timeout

    def git(self, *args, check=True, env=None, strip=True):
        """git's output, stripped unless strip is false. Raises GitError with git's message if it
        fails and check is set."""
        full = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true", SSH_ASKPASS="true",
                    LC_ALL="C", **(env or {}))
        full.pop("GIT_DIR", None)
        full.pop("GIT_WORK_TREE", None)
        try:
            result = subprocess.run([self.gitbin, *args], cwd=self.path, env=full, capture_output=True,
                                    text=True, timeout=self.timeout, check=False, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise GitError(f"git {args[0]} took longer than {self.timeout} seconds.")
        except FileNotFoundError:
            raise GitError("git isn't installed.")
        if check and result.returncode != 0:
            raise GitError((result.stderr or result.stdout).strip() or f"git {args[0]} failed.")
        if result.returncode != 0:
            return None
        return result.stdout.strip() if strip else result.stdout

    def why_not(self):
        """None when the folder is a repository of its own, else why not."""
        if not self.path.is_dir():
            return f"{self.path} doesn't exist."
        top = self.git("rev-parse", "--show-toplevel", check=False)
        if top is None:
            return "The network folder isn't a git repository."
        if pathlib.Path(top).resolve() != self.path.resolve():
            return (f"The network folder is inside the repository at {top}, not a repository of its own. "
                    "Network files are kept in a repository of their own; see NIXLAB_NETWORKS_DIR.")
        return None

    def state(self):
        """{"git": False, "reason"} or {"git": True, branch, head, changed,
        remote, upstream, ahead, behind}. Reads local refs only: ahead and
        behind are against the remote as last fetched."""
        reason = self.why_not()
        if reason:
            return {"git": False, "reason": reason}
        branch = self.git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        head = None
        log = self.git("log", "-1", "--format=%H%x00%h%x00%s%x00%an%x00%aI", check=False)
        if log:
            commit, short, subject, author, date = log.split("\0")
            head = {"commit": commit, "short": short, "subject": subject, "author": author, "date": date}
        changed = []
        status = self.git("status", "--porcelain=v1", "-z", "--untracked-files=all", strip=False) or ""
        for line in status.split("\0"):
            if len(line) > 3:
                changed.append({"status": line[:2].strip() or "?", "path": line[3:]})
        upstream = self.git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False)
        ahead = behind = None
        if upstream and head:
            counts = self.git("rev-list", "--left-right", "--count", f"HEAD...{upstream}", check=False)
            if counts:
                ahead, behind = (int(n) for n in counts.split())
        remote = None
        name = upstream.split("/", 1)[0] if upstream else (self.git("remote", check=False) or "").split("\n")[0]
        if name:
            url = self.git("remote", "get-url", name, check=False)
            remote = {"name": name, "url": _without_password(url)} if url else None
        return {"git": True, "branch": branch, "head": head, "changed": changed, "remote": remote,
                "upstream": upstream, "ahead": ahead, "behind": behind}


    # Changing

    FALLBACK_IDENTITY = ("nixlab web UI", "nixlab-ui@localhost")

    def commit_file(self, filename, message, author=None):
        """Commits one file of the folder, and nothing else staged with it.
        author: (name, email), else the repository's git identity, else the
        app's own. Returns the commit's short ID, or None when the file
        hadn't changed."""
        self.git("add", "--", filename)
        if not self.git("diff", "--cached", "--name-only", "--", filename):
            return None
        identity = []
        if author:
            identity = ["-c", f"user.name={author[0]}", "-c", f"user.email={author[1]}"]
        elif not self.git("config", "user.name", check=False) or not self.git("config", "user.email", check=False):
            name, email = self.FALLBACK_IDENTITY
            identity = ["-c", f"user.name={name}", "-c", f"user.email={email}"]
        self.git(*identity, "commit", "--quiet", "-m", message, "--only", "--", filename)
        return self.git("rev-parse", "--short", "HEAD")


def _without_password(url):
    """A remote URL as shown: any password in it replaced."""
    scheme, sep, rest = url.partition("://")
    if not sep or "@" not in rest.split("/", 1)[0]:
        return url
    creds, _, host = rest.partition("@")
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:…@{host}" if ":" in creds else url
