"""Run locks: one run at a time per network, and none during a template
build. See docs/plans/completed/WEB-UI.md, "Run locks".

A playbook asks for locks with a play variable on its first play:

    nixlab_lock: network         # .locks/<network>.lock alone, .locks/template.lock shared
    nixlab_lock: template        # .locks/template.lock alone
    nixlab_lock: template-build  # .locks/template.lock alone, .locks/iso.lock shared
    nixlab_lock: iso             # .locks/iso.lock alone: building ISOs, cleaning up
    nixlab_lock: iso-upload      # .locks/iso.lock shared: uploading one

An ISO in use (being uploaded, or a template being built from it) is never
removed by a clean-up, and an ISO build doesn't stop network runs
(docs/plans/completed/NIXOS-TEMPLATES.md, 3.11, "Building the ISO").

and includes playbooks/tasks/lock.yml as that play's first task.

The locks are flock locks taken here, in the ansible-playbook process,
so they last for the whole run and the kernel drops them when the process
ends, however it ends. A task couldn't hold them: each task runs in its
own short-lived process. A callback can't fail a play either (Ansible only
warns about callback errors), so this plugin writes what happened to
.locks/run-<id>.json and lock.yml fails the run when the locks weren't
taken. Each run also holds a lock on its own run file, which tells a live
run's file from one left by a crashed run.

-e nixlab_lock=false skips the locks.

A network run that also changes other networks' hosts (deploy-network of a
transit network with -e transit_routers=true redeploys its attached
networks' routers, docs/plans/completed/TRANSIT-GATEWAY.md) names them in
-e nixlab_lock_also=<network>,<network>, and takes their locks too.
"""

import datetime
import fcntl
import json
import os
import re
import secrets
import socket

from ansible import constants as C
from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
    name: nixlab_lock
    type: aggregate
    short_description: Run locks for this project's playbooks
    description:
      - Takes the locks a play asks for with the nixlab_lock variable.
      - See docs/plans/completed/WEB-UI.md.
"""

KINDS = ("network", "template", "template-build", "iso", "iso-upload")


def skipped(value):
    """Whether nixlab_lock was turned off (-e nixlab_lock=false)."""
    return value is False or str(value).strip().lower() in ("false", "no", "off", "0")


def lock_dir():
    """.locks/ beside the ansible.cfg in use (the repository root), or in
    the working directory if there's none."""
    base = os.path.dirname(C.CONFIG_FILE) if C.CONFIG_FILE else os.getcwd()
    return os.path.join(base, ".locks")


def _try_lock(path, mode):
    """An open file holding a flock on path, or None if another process
    holds a conflicting one."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def live_runs(directory):
    """The run files of runs still going, read; files left by runs that
    ended without removing theirs are deleted."""
    runs = []
    try:
        names = sorted(os.listdir(directory))
    except FileNotFoundError:
        return runs
    for name in names:
        if not (name.startswith("run-") and name.endswith(".json")):
            continue
        path = os.path.join(directory, name)
        fd = _try_lock(path, fcntl.LOCK_SH)
        if fd is not None:  # nobody holds it: its run is over
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            finally:
                os.close(fd)
            continue
        try:
            with open(path) as f:
                runs.append(json.load(f))
        except (OSError, ValueError):
            continue
    return runs


def describe(run):
    started = run.get("started", "")[11:16]
    return (f"{run.get('playbook', 'a playbook')}"
            f"{' for ' + run['network'] if run.get('network') else ''}, started {started} "
            f"from {run.get('source', 'a terminal')} (pid {run.get('pid')} on {run.get('host')})")


NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


def also_networks(value):
    """nixlab_lock_also as a sorted list of network names: a comma-separated
    string or a list. Raises ValueError for anything that isn't a name."""
    if value in (None, ""):
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    names = sorted({str(i).strip() for i in items if str(i).strip()})
    bad = [n for n in names if not NAME_RE.match(n)]
    if bad:
        raise ValueError(f"nixlab_lock_also must be network names separated by commas, not {', '.join(bad)}.")
    return names


def wanted(kind, network, also=()):
    """[(lock file name, flock mode)] for a kind of run; also: more networks
    a network run locks."""
    if kind == "template":
        return [("template.lock", fcntl.LOCK_EX)]
    if kind == "template-build":
        return [("template.lock", fcntl.LOCK_EX), ("iso.lock", fcntl.LOCK_SH)]
    if kind == "iso":
        return [("iso.lock", fcntl.LOCK_EX)]
    if kind == "iso-upload":
        return [("iso.lock", fcntl.LOCK_SH)]
    return [("template.lock", fcntl.LOCK_SH), (f"{network}.lock", fcntl.LOCK_EX)] + [
        (f"{n}.lock", fcntl.LOCK_EX) for n in sorted(set(also) - {network})]


def acquire(directory, kind, network, also=()):
    """Takes the locks for a run. Returns (open files, None) on success, or
    ([], a message naming what holds them)."""
    os.makedirs(directory, exist_ok=True)
    held = []
    for name, mode in wanted(kind, network, also):
        fd = _try_lock(os.path.join(directory, name), mode)
        if fd is None:
            for other in held:
                os.close(other)
            # Another network's lock: say that network is busy.
            busy = name[:-len(".lock")] if name not in ("template.lock", "iso.lock") else network
            return [], blocked_message(directory, kind, busy, name)
        held.append(fd)
    return held, None


def blocked_message(directory, kind, network, name):
    if name == "iso.lock":
        holders = [r for r in live_runs(directory) if r.get("locked")
                   and r.get("kind") in ("iso", "iso-upload", "template-build")]
        what = ("An ISO is being built or cleaned up" if kind != "iso"
                else "An ISO is being built, uploaded or used for a template build")
    else:
        holders = [r for r in live_runs(directory) if r.get("locked")
                   and (r.get("kind") in ("template", "template-build") or name == "template.lock"
                        or r.get("network") == network or network in (r.get("also") or []))]
    if name == "iso.lock":
        pass
    elif name == "template.lock" and kind == "network":
        what = "The template is being built"
    elif name == "template.lock":
        what = "Runs on networks are in progress, and the template can't be rebuilt during them"
    else:
        what = f"Network {network} is busy"
    lines = [f"{what}: {describe(r)}." for r in holders] or [f"{what} (.locks/{name} is held)."]
    return " ".join(lines) + " Wait for it to finish, or pass -e nixlab_lock=false if you're sure."


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "nixlab_lock"
    # Loaded whenever it's on the callback path, beside any stdout callback.
    CALLBACK_NEEDS_ENABLED = False

    def __init__(self):
        super().__init__()
        self.playbook = None
        self.run_fd = None
        self.run_path = None
        self.held = []
        self.info = {}
        self.done = False

    def v2_playbook_on_start(self, playbook):
        self.playbook = os.path.basename(getattr(playbook, "_file_name", "") or "")

    def v2_playbook_on_play_start(self, play):
        if self.done:
            return
        extra = getattr(getattr(play, "_variable_manager", None), "extra_vars", None) or {}
        kind = extra.get("nixlab_lock", (play.vars or {}).get("nixlab_lock"))
        if kind in (None, ""):
            return
        self.done = True  # only the first play that asks
        try:
            also = also_networks(extra.get("nixlab_lock_also"))
        except ValueError as err:
            self.write({"ok": False, "locked": False, "message": str(err)})
            return
        status = self.take(kind, extra.get("network"), also)
        self.write(status)

    def take(self, kind, network, also=()):
        if skipped(kind):
            return {"ok": True, "locked": False, "message": "Locks skipped (nixlab_lock=false)."}
        if kind not in KINDS:
            return {"ok": False, "locked": False,
                    "message": f"nixlab_lock must be one of {', '.join(KINDS)}, not '{kind}'."}
        if kind == "network" and not network:
            # The playbook's own check for -e network fails next.
            return {"ok": True, "locked": False, "message": "No network given."}
        directory = lock_dir()
        also = list(also) if kind == "network" else []
        self.held, problem = acquire(directory, kind, str(network), also)
        self.info = {"kind": kind, "network": network if kind == "network" else None, "also": also}
        if problem:
            return {"ok": False, "locked": False, "message": problem}
        shown = {"template": "the template", "template-build": "the template and the ISOs (shared)",
                 "iso": "the ISOs", "iso-upload": "the ISOs (shared)"}.get(
                     kind, f"network {network}" + (f" and {', '.join(also)}" if also else ""))
        return {"ok": True, "locked": True, "message": f"Locked {shown}."}

    def write(self, status):
        directory = lock_dir()
        os.makedirs(directory, exist_ok=True)
        run_id = secrets.token_hex(8)
        self.run_path = os.path.join(directory, f"run-{run_id}.json")
        self.run_fd = _try_lock(self.run_path, fcntl.LOCK_EX)
        info = self.info
        record = {
            "id": run_id, "pid": os.getpid(), "host": socket.gethostname(),
            "playbook": self.playbook, "kind": info.get("kind"), "network": info.get("network"),
            "also": info.get("also") or [],
            "source": os.environ.get("NIXLAB_RUN_SOURCE", "a terminal"),
            "started": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            **status,
        }
        with open(self.run_path, "w") as f:
            json.dump(record, f, indent=2)
        # Task processes are forked from this one, so lock.yml finds the
        # file through the environment.
        os.environ["NIXLAB_RUN_ID"] = run_id
        os.environ["NIXLAB_LOCK_STATUS"] = self.run_path

    def v2_playbook_on_stats(self, stats):
        self.release()

    def release(self):
        for fd in self.held:
            os.close(fd)
        self.held = []
        if self.run_path:
            try:
                os.unlink(self.run_path)
            except FileNotFoundError:
                pass
            self.run_path = None
        if self.run_fd is not None:
            os.close(self.run_fd)
            self.run_fd = None
