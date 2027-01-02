"""Checks the web UI runs by itself (docs/plans/SCHEDULED-CHECKS.md).

A check is a name, an interval and a function that looks at something and
returns what needs attention: items, each with a stable id, a severity
(bad, warn or info), a subject (a host ID, a network, proxmox, ui...), a
text saying what is wrong and what to do, and a link to the UI's page for
it. Checks change nothing; the only files they write are the record and
the settings here.

- ui-state/checks.json, the record: for each check when it last ran, how
  long it took, whether it could (error), its items with when each was
  first seen (since), and a state of its own that its next run is given
  (what it saw last time). A run that fails keeps the last good run's
  items, marked as from then.
- ui-state/checks-settings.json, the settings: each check's on/off and
  interval, the dismissed items, and what other epics add (the networks
  verify-network runs for). They belong to this UI machine.

A dismissed item is hidden while its text stays the same, and forgotten
once its check stops reporting it: a VM kept stopped on purpose stays
dismissed while it stays stopped, and shows again if it stops again later.
A check whose last run is older than twice its interval adds an item of
its own: it isn't running.

The Scheduler runs them inside the server (started from its lifespan) when
NIXLAB_CHECKS=on, which the UI machine's service sets: a workstation's dev
server doesn't read Proxmox every minute unless asked (decision 2). Each
run is a daemon thread, one at a time per check, so a slow check holds up
no other, and the server's shutdown doesn't wait for it.
"""

import asyncio
import dataclasses
import fcntl
import json
import logging
import os
import pathlib
import random
import threading
import time
from typing import Callable

log = logging.getLogger("nixlab.checks")

RECORD = pathlib.Path("ui-state") / "checks.json"
SETTINGS = pathlib.Path("ui-state") / "checks-settings.json"
SEVERITIES = ("bad", "warn", "info")
ITEM_KEYS = ("id", "severity", "subject", "text", "link")


@dataclasses.dataclass
class Check:
    """name: its key in the record and the API. run(state) looks and returns
    (items, state): the items (dicts of ITEM_KEYS, link optional) and a
    state for its next run, or None to keep none. enabled_here(): whether it
    can run on this machine at all (its files or settings exist)."""
    name: str
    title: str
    interval: int  # seconds
    run: Callable[[dict], tuple]
    enabled_here: Callable[[], bool] = lambda: True
    description: str = ""


def _item(raw, check):
    """An item as the record keeps it, checked: a check that returns a bad
    one is a bug in the check, said as its error rather than shown."""
    missing = [k for k in ("id", "severity", "subject", "text") if not raw.get(k)]
    if missing:
        raise ValueError(f"check {check} returned an item without {', '.join(missing)}")
    if raw["severity"] not in SEVERITIES:
        raise ValueError(f"check {check} returned severity {raw['severity']!r}")
    return {k: str(raw[k]) for k in ITEM_KEYS if raw.get(k)}


class Store:
    """The record and the settings, each read and changed under a lock so the
    scheduler's threads and the API's requests don't overwrite each other."""

    def __init__(self, root, clock=time.time):
        self.root = pathlib.Path(root)
        self.record_path = self.root / RECORD
        self.settings_path = self.root / SETTINGS
        self.clock = clock

    # Files

    @staticmethod
    def _load(path):
        try:
            data = json.loads(path.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _change(self, path, change):
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.with_name(f".{path.name}.lock")
        with open(lock, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            data = self._load(path)
            result = change(data)
            tmp = path.with_name(f".{path.name}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as out:
                json.dump(data, out, indent=1, sort_keys=True)
                out.write("\n")
            os.replace(tmp, path)
        return result

    def record(self):
        return self._load(self.record_path)

    def settings(self):
        return self._load(self.settings_path)

    # A run's outcome

    def save(self, name, items=None, state=None, error=None, took=0.0):
        """Records a run of check name: its items and state, or the error that
        stopped it (the last good run's items are kept). Forgets dismissals of
        items it no longer reports. Returns the check's entry."""
        now = self.clock()

        def change(data):
            entry = data.setdefault(name, {})
            entry.update({"ran_at": now, "took": round(took, 2)})
            if error is not None:
                entry["error"] = str(error)
                return dict(entry)
            before = {i["id"]: i for i in entry.get("items", [])}
            kept = []
            for raw in items or []:
                item = _item(raw, name)
                item["since"] = before.get(item["id"], {}).get("since", now)
                kept.append(item)
            entry.update({"items": kept, "ok_at": now})
            entry.pop("error", None)
            if state is None:
                entry.pop("state", None)
            else:
                entry["state"] = state
            return dict(entry)

        entry = self._change(self.record_path, change)
        if error is None:
            ids = {i["id"] for i in entry["items"]}

            def prune(settings):
                mine = settings.get("dismissed", {}).get(name, {})
                for gone in [i for i in mine if i not in ids]:
                    del mine[gone]

            if self.settings().get("dismissed", {}).get(name):
                self._change(self.settings_path, prune)
        return entry

    def state(self, name):
        """The state check name's last good run left for its next one."""
        return self.record().get(name, {}).get("state") or {}

    # Dismissals

    def dismiss(self, name, item_id, user):
        """Hides check name's item item_id while its text stays as it is now.
        False if the check doesn't report it."""
        item = next((i for i in self.record().get(name, {}).get("items", []) if i["id"] == item_id), None)
        if item is None:
            return False
        self._change(self.settings_path, lambda s: s.setdefault("dismissed", {}).setdefault(name, {}).update(
            {item_id: {"text": item["text"], "by": user, "at": self.clock()}}))
        return True

    def restore(self, name, item_id):
        """Shows a dismissed item again. False if it wasn't dismissed."""
        def change(s):
            mine = s.get("dismissed", {}).get(name, {})
            return mine.pop(item_id, None) is not None
        return self._change(self.settings_path, change)

    # Settings of each check

    def check_settings(self, check):
        """{enabled, interval} for a Check, the defaults filled in."""
        own = self.settings().get("checks", {}).get(check.name, {})
        interval = own.get("interval")
        return {"enabled": own.get("enabled", True) is not False,
                "interval": interval if isinstance(interval, int) and interval >= 60 else check.interval}

    def set_check(self, name, enabled=None, interval=None):
        def change(s):
            own = s.setdefault("checks", {}).setdefault(name, {})
            if enabled is not None:
                own["enabled"] = bool(enabled)
            if interval is not None:
                own["interval"] = int(interval)
        self._change(self.settings_path, change)

    # What the UI shows

    def view(self, checks, running_since=None, running=()):
        """Every check's state and its items, dismissals applied, with an item
        for each check that is overdue. running_since: when the scheduler
        started (None: it isn't running here); running: the checks running now."""
        now = self.clock()
        record, settings = self.record(), self.settings()
        dismissed = settings.get("dismissed", {})
        out = []
        for check in checks:
            entry = record.get(check.name, {})
            own = self.check_settings(check)
            mine = dismissed.get(check.name, {})
            items, hidden = [], []
            for item in entry.get("items", []):
                gone = mine.get(item["id"])
                if gone and gone.get("text") == item["text"]:
                    hidden.append({**item, "dismissed_by": gone.get("by"), "dismissed_at": gone.get("at")})
                else:
                    items.append({**item, "check": check.name,
                                  **({"stale_from": entry["ok_at"]} if entry.get("error") and entry.get("ok_at") else {})})
            here = check.enabled_here()
            last = entry.get("ran_at")
            overdue = (running_since is not None and here and own["enabled"]
                       and now - (last if last is not None else running_since) > 2 * own["interval"])
            if overdue:
                items.append({"id": f"{check.name}:overdue", "check": check.name, "severity": "warn", "subject": "ui",
                              "text": f"The {check.title} check hasn't run since "
                                      f"{'the server started' if last is None else 'its last run'}: "
                                      "see the Admin page's Checks tab.",
                              "link": "#/admin/checks", "since": last or running_since})
            out.append({"name": check.name, "title": check.title, "description": check.description,
                        "enabled_here": here, **own,
                        "ran_at": last, "ok_at": entry.get("ok_at"), "took": entry.get("took"),
                        "error": entry.get("error"), "running": check.name in running,
                        "items": items, "dismissed": hidden})
        return {"checks": out, "scheduler": running_since is not None, "now": now}


def enabled(environ=os.environ):
    """Whether this server runs the checks: NIXLAB_CHECKS=on."""
    return environ.get("NIXLAB_CHECKS", "").strip().lower() in ("on", "1", "true", "yes")


class Scheduler:
    """Runs each Check when it's due: interval seconds after its last run
    (from the record, so a restart doesn't run everything at once), with a
    little jitter. tick() starts what is due; loop() calls it every few
    seconds until cancelled. run_now() is the API's Check now."""

    TICK = 5
    FIRST = 20  # a check that never ran starts within this many seconds of the server

    def __init__(self, store, checks, clock=time.time, rand=random.random, spawn=None):
        self.store = store
        self.checks = {c.name: c for c in checks}
        self.clock = clock
        self.rand = rand
        self.spawn = spawn or self._thread
        self.running = set()
        self.lock = threading.Lock()
        self.started = None
        self.created = clock()
        self.first = {}  # when each never-run check is first due

    @staticmethod
    def _thread(target):
        threading.Thread(target=target, daemon=True, name="nixlab-check").start()

    def due(self, now=None):
        """The checks to start now, by name."""
        now = self.clock() if now is None else now
        record = self.store.record()
        out = []
        for name, check in self.checks.items():
            own = self.store.check_settings(check)
            if not own["enabled"] or name in self.running:
                continue
            try:
                if not check.enabled_here():
                    continue
            except Exception:  # noqa: BLE001 - a broken test of its files is its own error, said when it runs
                pass
            last = record.get(name, {}).get("ran_at")
            if last is None:
                at = self.first.setdefault(name, self.created + self.rand() * self.FIRST)
            else:
                at = last + own["interval"] + self.rand() * min(30, own["interval"] * 0.05)
            if now >= at:
                out.append(name)
        return out

    def run(self, name):
        """Runs check name here and now, and records its outcome."""
        check = self.checks[name]
        start = time.monotonic()
        try:
            items, state = check.run(self.store.state(name))
            self.store.save(name, items, state=state, took=time.monotonic() - start)
        except Exception as err:  # noqa: BLE001 - whatever stops a check is its error, shown in the UI
            log.warning("check %s failed: %s", name, err)
            self.store.save(name, error=str(err) or type(err).__name__, took=time.monotonic() - start)
        finally:
            with self.lock:
                self.running.discard(name)
                self.first.pop(name, None)

    def start(self, name):
        """Starts check name in its own thread. False if it's running already."""
        with self.lock:
            if name in self.running:
                return False
            self.running.add(name)
        self.spawn(lambda: self.run(name))
        return True

    def tick(self):
        for name in self.due():
            self.start(name)

    def run_now(self, name):
        """Check now: False if it's running already."""
        if name not in self.checks:
            raise KeyError(name)
        return self.start(name)

    async def loop(self):
        self.started = self.clock()
        try:
            while True:
                try:
                    await asyncio.to_thread(self.tick)
                except Exception as err:  # noqa: BLE001 - the loop itself must keep going
                    log.warning("checks: %s", err)
                await asyncio.sleep(self.TICK)
        finally:
            self.started = None
