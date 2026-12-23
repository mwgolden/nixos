"""Releases of the network repository (docs/plans/HOME-CORE.md, 3.4).

A release is an annotated tag named by date and a counter, 2026-12-12.1,
with a code name in its message. This module holds the names; making,
listing and selecting releases build on it.
"""

import datetime
import json
import pathlib
import random
import re

TAG_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.([1-9]\d*)$")
CODE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

# Code names are made the way Docker names containers: an adjective and the
# surname of a notable scientist or engineer.
ADJECTIVES = """
admiring adoring agitated amazing angry awesome blissful bold boring brave busy charming clever compassionate
competent condescending confident cool cranky crazy dazzling determined distracted dreamy eager ecstatic elastic
elated elegant eloquent epic exciting fervent festive flamboyant focused friendly frosty funny gallant gifted goofy
gracious great happy hardcore heuristic hopeful hungry infallible inspiring intelligent interesting jolly jovial
keen kind laughing loving lucid magical modest musing mystifying naughty nervous nice nifty nostalgic objective
optimistic peaceful pedantic pensive practical priceless quirky quizzical recursing relaxed reverent romantic sad
serene sharp silly sleepy stoic strange stupefied suspicious sweet tender thirsty trusting unruffled upbeat vibrant
vigilant vigorous wizardly wonderful xenodochial youthful zealous zen
""".split()

SURNAMES = """
agnesi albattani allen almeida archimedes ardinghelli aryabhata austin babbage banach bardeen bartik bassi beaver
bell benz bhabha bhaskara blackburn blackwell bohr booth borg bose bouman boyd brahmagupta brattain brown buck
burnell cannon carson cartwright carver cerf chandrasekhar chaplygin chatelet chatterjee chebyshev cohen chaum
clarke colden cori cray curie curran darwin davinci dewdney dhawan diffie dijkstra dirac driscoll dubinsky easley
edison einstein elbakyan elgamal elion ellis engelbart euclid euler faraday feistel fermat fermi feynman franklin
gagarin galileo galois ganguly gates gauss germain goldberg goldstine goldwasser golick goodall gould greider
grothendieck haibt hamilton haslett hawking heisenberg hellman hermann herschel hertz heyrovsky hodgkin hofstadter
hoover hopper hugle hypatia ishizaka jackson jang jemison jennings jepsen johnson joliot jones kalam kapitsa kare
keldysh keller kepler khayyam khorana kilby kirch knuth kowalevski lalande lamarr lamport leakey leavitt lederberg
lehmann lewin lichterman liskov lovelace lumiere mahavira margulis matsumoto maxwell mayer mccarthy mcclintock
mclaren mclean mcnulty meitner mendel mendeleev meninsky merkle mestorf mirzakhani montalcini moore morse moser
murdock napier nash neumann newton nightingale nobel noether northcutt noyce panini pare pascal pasteur payne
perlman pike poincare poitras proskuriakova ptolemy raman ramanujan rhodes ride ritchie robinson roentgen rosalind
rubin saha sammet sanderson satoshi shamir shannon shaw shirley shockley shtern sinoussi snyder solomon spence
stonebraker sutherland swanson swartz swirles taussig tesla tharp thompson torvalds tu turing varahamihira
vaughan villani visvesvaraya volhard wescoff wilbur wiles williams williamson wilson wing wozniak wright wu yalow
yonath zhukovsky
""".split()


class ReleaseError(ValueError):
    """A release problem to show as it is: the message says why."""


def tag_name(existing, today=None):
    """The next tag for today: <date>.<n>, one more than today's highest."""
    today = today or datetime.date.today()
    day = today.isoformat()
    counters = [int(m.group(2)) for m in map(TAG_RE.match, existing) if m and m.group(1) == day]
    return f"{day}.{max(counters, default=0) + 1}"


def check_code_name(name, used):
    """The code name, checked: lowercase letters, digits, _ and -, at most
    40 characters, not used by another release. Raises ReleaseError."""
    name = (name or "").strip()
    if not CODE_NAME_RE.match(name):
        raise ReleaseError("A code name is lowercase letters, digits, '_' and '-', starting with a letter or "
                         "digit, at most 40 characters, such as eager_turing.")
    if name in set(used):
        raise ReleaseError(f"{name} is already the code name of another release.")
    return name


def make_code_name(used, rng=random):
    """An unused adjective_surname. After many tries (all but impossible
    with these lists), adds a number, as Docker does."""
    used = set(used)
    for _ in range(200):
        name = f"{rng.choice(ADJECTIVES)}_{rng.choice(SURNAMES)}"
        if name not in used:
            return name
    base = f"{rng.choice(ADJECTIVES)}_{rng.choice(SURNAMES)}"
    n = 2
    while f"{base}{n}" in used:
        n += 1
    return f"{base}{n}"


def _message(tag, code_name, made_by, code_commit, notes):
    lines = [f"Release {tag} {code_name}", "", f"Code name: {code_name}", f"Made by: {made_by}",
             f"Code commit: {code_commit}"]
    if notes.strip():
        lines += ["", notes.strip()]
    return "\n".join(lines) + "\n"


def _field(contents, name):
    for line in contents.splitlines():
        if line.startswith(f"{name}: "):
            return line[len(name) + 2:].strip()
    return ""


def _notes(contents):
    """The notes: whatever follows the fields' block."""
    parts = contents.split("\n\n", 2)
    return parts[2].strip() if len(parts) > 2 else ""


class Releases:
    """Making releases of the network repository.

    repo: ui.server.repo.Repo of the network folder. networks:
    ui.server.networks.Networks, whose checks are used on the files as
    committed. code: Repo of this code repository, whose commit each
    release records."""

    def __init__(self, repo, networks, code, ledger=None):
        self.repo = repo
        self.networks = networks
        self.code = code
        # Each tag's commit when first seen, so a tag that moves is noticed.
        self.ledger = pathlib.Path(ledger) if ledger else pathlib.Path(code.path) / "ui-state" / "releases.json"

    # Listing

    def _read_ledger(self):
        try:
            data = json.loads(self.ledger.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_ledger(self, data):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ledger.with_name(f".{self.ledger.name}.tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        tmp.replace(self.ledger)

    def remote_tags(self, remote):
        """tag -> commit on the remote, or None if it can't be read."""
        out = self.repo.git("ls-remote", "--tags", remote, check=False)
        if out is None:
            return None
        tags, peeled = {}, {}
        for line in out.splitlines():
            sha, _, ref = line.partition("\t")
            name = ref.removeprefix("refs/tags/")
            if name.endswith("^{}"):
                peeled[name[:-3]] = sha
            else:
                tags[name] = sha
        return {**tags, **peeled}

    def listing(self, fetch=True):
        """Every release, newest first, each with "moved": why it can't be
        trusted (its commit here or on the remote differs from the one
        recorded when first seen), or None. With fetch, new tags are
        fetched first. Records tags seen for the first time. Returns
        {"releases", "error"}."""
        error = None
        state = self.repo.state()
        remote = state.get("remote") if state.get("git") else None
        remote_tags = None
        if fetch and remote:
            # No --force: a tag that moved on the remote isn't changed here.
            self.repo.git("fetch", "--quiet", "--tags", remote["name"], check=False)
            remote_tags = self.remote_tags(remote["name"])
            if remote_tags is None:
                error = f"Couldn't read the tags on {remote['url']}; listing this copy's."
        ledger = self._read_ledger()
        seen = dict(ledger)
        items = []
        for release in self.existing():
            tag, commit = release["tag"], release["commit"]
            recorded = seen.setdefault(tag, commit)
            moved = None
            if commit != recorded:
                moved = f"{tag} now names {commit[:12]} here, not {recorded[:12]} as when first seen."
            elif remote_tags is not None and tag in remote_tags and remote_tags[tag] != recorded:
                moved = f"{tag} names {remote_tags[tag][:12]} on the remote, not {recorded[:12]} as when first seen."
            on_remote = None if remote_tags is None else tag in remote_tags
            items.append({**release, "moved": moved, "on_remote": on_remote})
        if seen != ledger:
            self._write_ledger(seen)
        return {"releases": items, "error": error}

    def existing(self):
        """Every release tag, newest first: {tag, commit, code_name,
        made_by, code_commit, notes, date}."""
        out = self.repo.git("for-each-ref", "--sort=-creatordate", "refs/tags",
                            "--format=%(refname:short)%00%(objecttype)%00%(*objectname)%00%(objectname)%00"
                            "%(creatordate:iso-strict)%00%(contents)%01", check=False) or ""
        items = []
        for record in out.split("\x01"):
            fields = record.strip("\n").split("\0")
            if len(fields) != 6 or not TAG_RE.match(fields[0]):
                continue
            tag, kind, target, obj, date, contents = fields
            items.append({"tag": tag, "commit": target if kind == "tag" else obj,
                          "code_name": _field(contents, "Code name"), "made_by": _field(contents, "Made by"),
                          "code_commit": _field(contents, "Code commit"), "notes": _notes(contents),
                          "date": date})
        return items

    def committed_texts(self, commit="HEAD"):
        """name -> text of each network file at commit: the top-level *.yaml."""
        names = self.repo.git("ls-tree", "--name-only", commit) or ""
        return {n[:-5]: self.repo.git("show", f"{commit}:{n}", strip=False)
                for n in names.splitlines() if n.endswith(".yaml")}

    def committed_app_texts(self, commit="HEAD"):
        """path under app-settings/ -> text of each application settings
        file at commit (docs/plans/completed/APP-SETTINGS.md)."""
        prefix = self.networks.nc.APP_SETTINGS_DIR + "/"
        names = self.repo.git("ls-tree", "-r", "--name-only", commit, "--", prefix) or ""
        return {n[len(prefix):]: self.repo.git("show", f"{commit}:{n}", strip=False)
                for n in names.splitlines() if n.startswith(prefix)}

    def committed_site_texts(self, commit="HEAD"):
        """name -> text of the site files at commit, site/proxmox.yaml and
        site/templates.yaml (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1); None for
        one the commit doesn't have."""
        names = set((self.repo.git("ls-tree", "--name-only", commit, "--", "site/") or "").splitlines())
        return {n: self.repo.git("show", f"{commit}:site/{n}", strip=False) if f"site/{n}" in names else None
                for n in ("proxmox.yaml", "templates.yaml")}

    def check(self, commit="HEAD"):
        """The checks on the files at commit, with the site files at commit,
        as validate-network does them on a release: (errors, warnings)."""
        texts = self.committed_texts(commit)
        if not texts:
            return ["There are no network files in this commit."], []
        _, parse_errors, errors, warnings = self.networks._check(texts, self.committed_app_texts(commit),
                                                                 self.committed_site_texts(commit))
        return list(parse_errors.values()) + errors, warnings

    def make(self, code_name="", notes="", author=None):
        """Tags the branch's head as a new release and pushes the tag.
        author: (name, email), else the repository's identity, else the
        app's. Raises ReleaseError, saying why, when it can't. Returns the
        release, with push_error."""
        reason = self.repo.why_not()
        if reason:
            raise ReleaseError(reason)
        state = self.repo.state()
        if not state["head"]:
            raise ReleaseError("The network repository has no commits yet.")
        if state["changed"]:
            raise ReleaseError("Commit or remove the changes first: " +
                               ", ".join(c["path"] for c in state["changed"]) + ".")
        if state["behind"]:
            raise ReleaseError(f"{state['upstream']} has {state['behind']} commit(s) this copy doesn't. Sync first.")
        errors, _ = self.check()
        if errors:
            raise ReleaseError("The network files as committed have problems, so they can't be released: "
                               + " ".join(errors))
        existing = self.existing()
        name = check_code_name(code_name, [r["code_name"] for r in existing]) if (code_name or "").strip() \
            else make_code_name({r["code_name"] for r in existing})
        tag = tag_name([r["tag"] for r in existing] + (self.repo.git("tag", "--list", check=False) or "").split())
        identity = list(author) if author else self._identity()
        code_commit = self.code.git("rev-parse", "HEAD", check=False) or "unknown"
        if self.code.git("status", "--porcelain", "--untracked-files=no", check=False):
            code_commit += " (with uncommitted changes)"
        message = _message(tag, name, f"{identity[0]} <{identity[1]}>", code_commit, notes or "")
        self.repo.git("-c", f"user.name={identity[0]}", "-c", f"user.email={identity[1]}",
                      "tag", "--annotate", "--no-sign", "--file=-", tag, "HEAD", input_text=message)
        push_error = None
        if state["remote"]:
            try:
                self.repo.git("push", "--quiet", state["remote"]["name"], f"refs/tags/{tag}")
            except Exception as err:  # GitError: the tag stays here, pushed on a later sync
                push_error = f"Released, but the tag wasn't pushed: {err}"
        release = next(r for r in self.existing() if r["tag"] == tag)
        return {**release, "push_error": push_error}

    def _identity(self):
        name = self.repo.git("config", "user.name", check=False)
        email = self.repo.git("config", "user.email", check=False)
        return [name, email] if name and email else list(self.repo.FALLBACK_IDENTITY)


def _hosts(texts):
    """network -> set of host names, from file texts that may be broken."""
    import yaml
    out = {}
    for name, text in texts.items():
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError:
            continue
        hosts = doc.get("hosts") if isinstance(doc, dict) else None
        out[name] = {h["name"] for h in hosts or [] if isinstance(h, dict) and isinstance(h.get("name"), str)}
    return out


class Selection:
    """Which release deploys use, checked out read-only as a worktree.

    The worktrees are in <code>/releases/<tag>/, and <code>/releases/selected
    points at the selected one: deploys read the network files there
    (S3.3.1, S3.3.2). Who selected what, and when, is in
    <code>/ui-state/selected.json."""

    KEEP = 5  # worktrees kept besides the selected one

    def __init__(self, releases):
        self.releases = releases
        self.repo = releases.repo
        base = pathlib.Path(releases.code.path)
        self.dir = base / "releases"
        self.link = self.dir / "selected"
        self.record = base / "ui-state" / "selected.json"

    def current(self):
        """{"tag", "commit", "code_name", "by", "at", "path"} of the selected
        release, or None."""
        try:
            data = json.loads(self.record.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not self.link.is_symlink():
            return None
        return {**data, "path": str(self.dir / data["tag"])}

    def status(self):
        """The selection, and how many commits the branch has that it
        doesn't (None when nothing is selected or there's no branch)."""
        current = self.current()
        ahead = None
        if current:
            count = self.repo.git("rev-list", "--count", f"{current['commit']}..HEAD", check=False)
            ahead = int(count) if count is not None else None
        return {"selected": current, "branch_ahead": ahead}

    def _find(self, tag):
        listed = self.releases.listing(fetch=False)["releases"]
        release = next((r for r in listed if r["tag"] == tag), None)
        if release is None:
            raise ReleaseError(f"There is no release {tag}.")
        if release["moved"]:
            raise ReleaseError(f"{release['moved']} It can't be selected: a release must always mean the same files.")
        return release

    def preview(self, tag):
        """What selecting tag would do: the release, its checks against
        today's code, its diff from the selected one, whether it's older
        (a rollback), and hosts it lacks that the selected one has."""
        release = self._find(tag)
        errors, warnings = self.releases.check(release["commit"])
        current = self.current()
        diff, older, dropped, app_hosts = "", False, [], []
        if current and current["commit"] != release["commit"]:
            diff = self.repo.git("diff", current["commit"], release["commit"], "--", "*.yaml", strip=False) or ""
            older = self.repo.git("merge-base", "--is-ancestor", release["commit"], current["commit"],
                                  check=False) is not None
            before = _hosts(self.releases.committed_texts(current["commit"]))
            after = _hosts(self.releases.committed_texts(release["commit"]))
            dropped = sorted(f"{net}.{host}" for net, hosts in before.items()
                             for host in hosts - after.get(net, set()))
            # Hosts whose application settings it changes (docs/plans/completed/APP-SETTINGS.md),
            # applied when each is next deployed.
            prefix = self.releases.networks.nc.APP_SETTINGS_DIR + "/"
            names = self.repo.git("diff", "--name-only", current["commit"], release["commit"], "--", prefix,
                                  check=False) or ""
            app_hosts = sorted(".".join(n[len(prefix):-5].split("/")) for n in names.splitlines()
                               if n.startswith(prefix) and n.endswith(".yaml") and n.count("/") == 2)
        return {"release": release, "errors": errors, "warnings": warnings, "current": current,
                "diff": diff, "older": older, "dropped_hosts": dropped, "app_settings_hosts": app_hosts}

    def select(self, tag, by=""):
        """Checks out tag read-only and points releases/selected at it.
        Refused when its files fail today's checks. Returns the preview
        and the new selection."""
        preview = self.preview(tag)
        if preview["errors"]:
            raise ReleaseError(f"{tag} doesn't pass the checks with this code, so it can't be selected: "
                               + " ".join(preview["errors"]))
        release = preview["release"]
        self.dir.mkdir(exist_ok=True)
        path = self.dir / tag
        if not path.exists():
            self.repo.git("worktree", "prune")
            self.repo.git("worktree", "add", "--quiet", "--detach", str(path), release["commit"])
            for f in path.rglob("*"):
                if f.is_file() and ".git" not in f.relative_to(path).parts and f.name != ".git":
                    f.chmod(0o444)
        tmp = self.dir / ".selected.tmp"
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        tmp.symlink_to(tag)
        tmp.replace(self.link)
        record = {"tag": tag, "commit": release["commit"], "code_name": release["code_name"], "by": by,
                  "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
        self.record.parent.mkdir(parents=True, exist_ok=True)
        tmp_record = self.record.with_name(".selected.json.tmp")
        tmp_record.write_text(json.dumps(record, indent=1) + "\n")
        tmp_record.replace(self.record)
        self._tidy(tag)
        return {**preview, "selected": self.current()}

    def _tidy(self, keep_tag):
        """Removes all but the newest KEEP worktrees besides the selected."""
        worktrees = sorted((p for p in self.dir.iterdir() if p.is_dir() and not p.is_symlink()
                            and TAG_RE.match(p.name) and p.name != keep_tag),
                           key=lambda p: p.stat().st_mtime, reverse=True)
        for old in worktrees[self.KEEP:]:
            for f in old.rglob("*"):
                if f.is_file():
                    f.chmod(0o644)
            self.repo.git("worktree", "remove", "--force", str(old), check=False)


def main(argv=None, root=None, out=print):
    """The command line, for a terminal on the UI machine (nixlab-ui release
    ...) and ./install-home-core.sh, which makes the first release there
    (roadmap S13.1b). The network folder is $NIXLAB_NETWORKS_DIR, as for the
    UI; releases are checked out under <root>/releases, as the UI does."""
    import argparse
    import sys

    from .networks import Networks
    from .repo import GitError, Repo

    parser = argparse.ArgumentParser(prog="nixlab-ui release", description="The network repository's releases.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="the releases, newest first, and the one selected")
    make = sub.add_parser("make", help="tag the branch's head as a new release")
    make.add_argument("--code-name", default="", help="lowercase letters, digits, _ and -; made up when not given")
    make.add_argument("--notes", default="")
    make.add_argument("--select", action="store_true", help="and select it for deploys")
    make.add_argument("--by", default="", help="the account it's recorded as made and selected by")
    select = sub.add_parser("select", help="select a release for deploys")
    select.add_argument("tag")
    select.add_argument("--by", default="")
    args = parser.parse_args(argv)

    root = pathlib.Path(root or pathlib.Path(__file__).resolve().parents[2])
    networks = Networks(root)
    releases = Releases(Repo(networks.dir), networks, Repo(root))
    selection = Selection(releases)
    author = (args.by, f"{args.by}@nixlab-ui") if getattr(args, "by", "") else None
    try:
        if args.command == "list":
            listed = releases.listing(fetch=False)
            current = selection.current()
            for r in listed["releases"]:
                mark = "*" if current and current["tag"] == r["tag"] else " "
                out(f"{mark} {r['tag']} {r['code_name']}{'  (moved: ' + r['moved'] + ')' if r['moved'] else ''}")
            if not listed["releases"]:
                out("No releases yet: nixlab-ui release make")
        elif args.command == "make":
            made = releases.make(args.code_name, args.notes, author=author)
            out(f"Made {made['tag']} {made['code_name']} at {made['commit'][:12]}.")
            if made.get("push_error"):
                out(made["push_error"])
            if args.select:
                selection.select(made["tag"], by=args.by)
                out(f"Selected {made['tag']}: deploys use it.")
        elif args.command == "select":
            selection.select(args.tag, by=args.by)
            out(f"Selected {args.tag}: deploys use it.")
    except (ReleaseError, GitError) as err:
        print(str(err), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
