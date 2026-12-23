"""How far each template's pin is behind its branch, from GitHub's public
API (docs/plans/completed/NIXOS-TEMPLATES.md, 3.10): GET /repos/NixOS/nixpkgs/
compare/<rev>...<branch>, read-only and unauthenticated, cached for a day
in ui-state/freshness.json. The count is the response's ahead_by (its
commits list stops at 250); behind_since is the date of the first commit
the pin doesn't have, when the whole list came (else the pin's date is
used).

When GitHub can't be reached, the last result is kept and returned with
the error, so the page says what it last knew and when. Nothing here
reaches a VM."""

import datetime
import json
import pathlib
import re
import threading
import urllib.request

API = "https://api.github.com/repos/NixOS/nixpkgs/compare/{rev}...{branch}"
PAGE = "https://github.com/NixOS/nixpkgs/compare/{rev}...{branch}"
CACHE = pathlib.Path("ui-state") / "freshness.json"
MAX_AGE = datetime.timedelta(days=1)
RETRY = datetime.timedelta(minutes=15)  # after a failure, before GitHub is asked again
REV_RE = re.compile(r"^[0-9a-f]{40}$")
BRANCH_RE = re.compile(r"^nixos-[0-9]{2}\.(05|11)$")


def fetch_json(url):
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "nixlab-ui"})
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - a fixed https URL
        return json.loads(response.read())


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


class Freshness:
    def __init__(self, root, fetch=fetch_json, now=_now):
        self.path = pathlib.Path(root) / CACHE
        self.fetch = fetch
        self.now = now
        self.mutex = threading.Lock()

    def _read(self):
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        tmp.replace(self.path)

    def compare(self, branch, rev, refresh=False):
        """{ahead_by, behind_since, url, checked, error}; ahead_by is None
        when it has never been read."""
        if not BRANCH_RE.match(str(branch)) or not REV_RE.match(str(rev)):
            return {"ahead_by": None, "behind_since": None, "url": None, "checked": None,
                    "error": "The pin has no branch and commit to compare."}
        key = f"{branch}@{rev}"
        url = PAGE.format(rev=rev, branch=branch)
        with self.mutex:
            cache = self._read()
            last = cache.get(key)
            now = self.now()
            if last and not refresh:
                try:
                    if last.get("error"):
                        fresh = now - datetime.datetime.fromisoformat(last["tried"]) < RETRY
                    else:
                        fresh = now - datetime.datetime.fromisoformat(last["checked"]) < MAX_AGE
                except (KeyError, TypeError, ValueError):
                    fresh = False
                if fresh:
                    return last
            try:
                data = self.fetch(API.format(rev=rev, branch=branch))
                commits = data.get("commits") or []
                ahead = int(data.get("ahead_by") or 0)
                # The list stops at 250 commits, the newest: only a whole list's
                # first is the first the pin doesn't have. Otherwise none is
                # given, and the pin's own date stands in (template_freshness).
                since = (((commits[0].get("commit") or {}).get("committer") or {}).get("date") or "")[:10] \
                    if commits and len(commits) >= ahead else None
                result = {"ahead_by": ahead, "behind_since": since or None, "url": url,
                          "checked": now.isoformat(timespec="seconds"), "error": None}
            except Exception as err:  # noqa: BLE001 - kept with the last result, shown on the page
                kept = dict(last or {"ahead_by": None, "behind_since": None, "url": url, "checked": None})
                kept.update(url=url, error=f"GitHub couldn't be read: {err}",
                            tried=now.isoformat(timespec="seconds"))
                result = kept
            cache[key] = result
            self._write(cache)
            return result
