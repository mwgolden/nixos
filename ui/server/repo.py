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
    def __init__(self, path, git="git", timeout=30, env=None):
        self.path = pathlib.Path(path)
        self.gitbin = git
        self.timeout = timeout
        self.env = dict(env or {})  # for every git command, such as GIT_SSH_COMMAND

    def git(self, *args, check=True, env=None, strip=True, input_text=None):
        """git's output, stripped unless strip is false. Raises GitError with git's message if it
        fails and check is set."""
        full = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "SSH_ASKPASS": "true",
                "LC_ALL": "C", **self.env, **(env or {})}
        full.pop("GIT_DIR", None)
        full.pop("GIT_WORK_TREE", None)
        try:
            result = subprocess.run([self.gitbin, *args], cwd=self.path, env=full, capture_output=True,
                                    text=True, timeout=self.timeout, check=False,
                                    **({"input": input_text} if input_text is not None
                                       else {"stdin": subprocess.DEVNULL}))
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


    def file_log(self, filename, limit=30):
        """The newest commits that changed one file, newest first:
        [{"commit", "short", "subject", "author", "date", "text", "parent_text"}],
        with the file's text at that commit and before it (None where it
        didn't exist). Renames aren't followed."""
        out = self.git("log", f"-{int(limit)}", "--format=%H%x00%h%x00%s%x00%an%x00%aI", "--", filename, check=False) or ""
        commits = []
        for line in out.splitlines():
            commit, short, subject, author, date = line.split("\0")
            commits.append({"commit": commit, "short": short, "subject": subject, "author": author, "date": date,
                            "text": self.git("show", f"{commit}:./{filename}", check=False, strip=False),
                            "parent_text": self.git("show", f"{commit}^:./{filename}", check=False, strip=False)})
        return commits

    # Changing

    FALLBACK_IDENTITY = ("nixlab web UI", "nixlab-ui@localhost")

    def commit_file(self, filename, message, author=None):
        """Commits one file of the folder, and nothing else staged with it.
        author: (name, email), else the repository's git identity, else the
        app's own. Returns the commit's short ID, or None when the file
        hadn't changed."""
        return self.commit_files([filename], message, author)

    def commit_files(self, filenames, message, author=None):
        """commit_file for several files, added, changed or deleted, in one
        commit. Files git doesn't know and that don't exist are skipped."""
        filenames = [f for f in filenames if (self.path / f).exists()
                     or self.git("ls-files", "--error-unmatch", "--", f, check=False) is not None]
        if not filenames:
            return None
        self.git("add", "--", *filenames)
        if not self.git("diff", "--cached", "--name-only", "--", *filenames):
            return None
        identity = []
        if author:
            identity = ["-c", f"user.name={author[0]}", "-c", f"user.email={author[1]}"]
        elif not self.git("config", "user.name", check=False) or not self.git("config", "user.email", check=False):
            name, email = self.FALLBACK_IDENTITY
            identity = ["-c", f"user.name={name}", "-c", f"user.email={email}"]
        self.git(*identity, "commit", "--quiet", "-m", message, "--only", "--", *filenames)
        return self.git("rev-parse", "--short", "HEAD")


    # The remote

    def _commits(self, spec):
        out = self.git("log", "--format=%h%x00%s%x00%an", spec, check=False) or ""
        return [dict(zip(("short", "subject", "author"), line.split("\0"))) for line in out.splitlines() if line]

    def push(self):
        """Pushes the branch to its upstream, setting one on the first remote
        if there's none yet. Returns an error message, or None. Without a
        remote there's nothing to do."""
        state = self.state()
        if not state["git"] or not state["head"] or not state["branch"]:
            return None
        if state["upstream"]:
            if not state["ahead"]:
                return None
            args = ["push", "--quiet"]
        elif state["remote"]:
            args = ["push", "--quiet", "--set-upstream", state["remote"]["name"], state["branch"]]
        else:
            return None
        try:
            self.git(*args)
        except GitError as err:
            return f"Not pushed to {state['remote']['url'] if state['remote'] else 'the remote'}: {err}"
        return None

    def sync(self):
        """Fetches, fast-forwards when only the remote has new commits, and
        pushes when only this one does. Never merges: when both have, it
        stops and lists each side's commits. Returns {"state", "pulled",
        "pushed", "diverged", "error"}."""
        result = {"pulled": 0, "pushed": 0, "diverged": None, "error": None, "warning": None}
        reason = self.why_not()
        if reason:
            return {**result, "state": {"git": False, "reason": reason}}
        before = self.state()
        if before["remote"] is None:
            return {**result, "state": before}
        try:
            self.git("fetch", "--quiet", "--prune", "--tags", before["remote"]["name"])
        except GitError as err:
            return {**result, "state": before, "error": f"Couldn't fetch from {before['remote']['url']}: {err}"}
        result["warning"] = self.public_warning(self.git("remote", "get-url", before["remote"]["name"]))
        state = self.state()
        if state["upstream"] and state["ahead"] and state["behind"]:
            result["diverged"] = {"ours": self._commits(f"{state['upstream']}..HEAD"),
                                  "theirs": self._commits(f"HEAD..{state['upstream']}")}
            result["error"] = (f"This copy and {state['upstream']} both have commits the other doesn't. "
                               "Nothing was merged: sort it out with git on this machine, then sync again.")
            return {**result, "state": state}
        if state["upstream"] and state["behind"]:
            try:
                self.git("merge", "--ff-only", "--quiet", state["upstream"])
                result["pulled"] = state["behind"]
            except GitError as err:
                return {**result, "state": self.state(), "error": f"Couldn't fast-forward to {state['upstream']}: {err}"}
        result["error"], result["pushed"] = self._push_counted(state["remote"]["name"])
        return {**result, "state": self.state()}

    def public_warning(self, url):
        """A warning when an http(s) remote can be read with no credentials
        at all (helpers off, no password): network files show addresses,
        port forwards and users. None otherwise, and for SSH remotes, which
        always need a key."""
        if not url.startswith(("http://", "https://")) or "@" in url.split("://", 1)[1].split("/", 1)[0]:
            return None
        # git() already turns prompts off and answers any password request with nothing.
        if self.git("-c", "credential.helper=", "ls-remote", "--heads", url, check=False) is None:
            return None
        return (f"{_without_password(url)} can be read without logging in. Network files show your addresses, "
                "port forwards and users: make the repository private.")

    def _push_counted(self, remote):
        """(error or None, how many commits the push sent)."""
        waiting = int(self.git("rev-list", "--count", "HEAD", "--not", f"--remotes={remote}", check=False) or 0)
        error = self.push() if waiting else None
        return error, 0 if error else waiting


def _without_password(url):
    """A remote URL as shown: any password in it replaced."""
    scheme, sep, rest = url.partition("://")
    if not sep or "@" not in rest.split("/", 1)[0]:
        return url
    creds, _, host = rest.partition("@")
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:…@{host}" if ":" in creds else url
