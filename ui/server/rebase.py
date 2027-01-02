"""Replaying a draft on a network file that changed on disk since the draft
was started (docs/plans/DRAFT-DIFF-AND-COMMANDS.md, 3.4 and C4.1).

A draft is a list of steps, each the commands that made it and the draft
as it was before it (the web UI's undo steps, ui/web/src/draft.tsx). They
are replayed in order on the file as it is now. A step's change conflicts
when what it touches is no longer what it saw: the value at its path (a
key, a host, a list item) differs between the draft before the step and
the text it's replayed on, unless the change would leave it the same. A
change whose path names nothing any more (its host was removed) conflicts
too, except a delete. A step typed as YAML is merged three ways (git
merge-file): its text before, its text after, and the text so far.

A change that conflicts is left out, so what's on disk stays; the answer
says why, with both sides' values, for the UI's Keep mine / Keep theirs.
Nothing is written.
"""

import json
import pathlib
import subprocess
import tempfile

from . import editor, structure

MISSING = object()


def value_at(data, path):
    """The value at path in plain data, or MISSING."""
    node = data
    for key in path:
        if isinstance(key, dict):
            if not isinstance(node, list):
                return MISSING
            found = [x for x in node if structure.matches(x, key)]
            if len(found) != 1:
                return MISSING
            node = found[0]
        elif isinstance(key, int):
            if not isinstance(node, list) or not -len(node) <= key < len(node):
                return MISSING
            node = node[key]
        elif isinstance(node, dict) and key in node:
            node = node[key]
        else:
            return MISSING
    return node


def _plain(value):
    return None if value is MISSING else value


def _same(a, b):
    return json.dumps(_plain(a), sort_keys=True) == json.dumps(_plain(b), sort_keys=True)


def replay_changes(current, before, changes):
    """changes, made one after another on text before, replayed on text
    current: (text, applied changes, conflicts)."""
    applied, conflicts = [], []
    for change in changes:
        found = _replay_one(current, before, change)
        if isinstance(found, dict):
            conflicts.append(found)
        else:
            current = found
            applied.append(change)
        try:
            before = editor.apply(before, [change])  # the next change was made after this one
        except editor.EditError:
            pass
    return current, applied, conflicts


def _replay_one(current, before, change):
    """current with change made, or the conflict that stops it."""
    path = list(change.get("path") or [])
    op = change.get("op")
    now = value_at(editor.data(current), path)
    then = value_at(editor.data(before), path)
    where = structure.path_text(path)
    if op == "append" and now is MISSING and then is not MISSING:
        # Adding to a list is kept whatever else was added to it; only a list that's gone conflicts.
        return {"change": change, "path": path, "reason": "gone", "mine": change.get("value"), "theirs": None,
                "message": f"{where} isn't on disk any more."}
    try:
        after = editor.apply(current, [change])
    except editor.EditError as err:
        if op == "delete":
            return current  # gone on disk already: the same outcome
        return {"change": change, "path": path, "reason": "gone", "mine": change.get("value"), "theirs": None,
                "message": str(err)}
    if op != "append":
        mine = value_at(editor.data(after), path)
        if not _same(now, then) and not _same(mine, now):
            return {"change": change, "path": path, "reason": "changed", "mine": _plain(mine), "theirs": _plain(now),
                    "message": f"{where} was changed on disk too."}
    return after


def merge_text(current, before, after):
    """after's change from before, made on current too: (text, clean)."""
    if before == after:
        return current, True
    if current == before:
        return after, True
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for label, text in (("current", current), ("before", before), ("after", after)):
            path = pathlib.Path(tmp) / label
            path.write_text(text)
            files.append(str(path))
        result = subprocess.run(["git", "merge-file", "-p", "-q", *files], capture_output=True, text=True)
    if result.returncode < 0 or result.returncode > 127:
        raise RuntimeError(f"git merge-file failed: {result.stderr.strip()}")
    return (result.stdout, True) if result.returncode == 0 else (current, False)


def rebase(disk_text, disk_apps, base_text, base_apps, steps):
    """steps ([{commands, before: {text, apps}}], oldest first) replayed on
    the files on disk: {text, apps ({host: text or None} where they differ
    from disk), replayed (how many steps had everything applied), conflicts
    (each with its step's index and the command's kind), theirs (what
    changed on disk since base, path by path)}."""
    text = disk_text
    apps = dict(disk_apps)
    conflicts = []
    replayed = 0
    for index, step in enumerate(steps):
        before = step.get("before") or {}
        before_text = before.get("text", base_text)
        before_apps = {**base_apps, **(before.get("apps") or {})}
        clean = True
        for command in step.get("commands") or []:
            kind = command.get("kind")
            found = []
            if kind == "changes":
                text, _, found = replay_changes(text, before_text, command.get("changes") or [])
            elif kind == "text":
                merged, ok = merge_text(text, command.get("from", before_text), command.get("to", ""))
                if ok:
                    text = merged
                else:
                    found = [{"path": [], "reason": "text", "mine": None, "theirs": None,
                              "message": "The YAML typed here doesn't merge with the changes on disk."}]
            elif kind == "app":
                host = command.get("host")
                mine_before = before_apps.get(host) or ""
                now = apps.get(host) or ""
                done, _, found = replay_changes(now, mine_before, command.get("changes") or [])
                apps[host] = editor.prune_empty(done) if done else done
                for c in found:
                    c["host"] = host
            elif kind == "app_text":
                host = command.get("host")
                if (apps.get(host) or "") == (before_apps.get(host) or ""):
                    apps[host] = command.get("text")
                else:
                    found = [{"path": [], "host": host, "reason": "text", "mine": command.get("text"),
                              "theirs": apps.get(host),
                              "message": f"{host}'s application settings were changed on disk too."}]
            elif kind == "move_app":
                src, dst = command.get("from"), command.get("to")
                if (apps.get(src) or "") == (before_apps.get(src) or "") and \
                        (apps.get(dst) or "") == (before_apps.get(dst) or ""):
                    apps[dst] = apps.get(src) or ""
                    apps[src] = None
                else:
                    found = [{"path": [], "host": src, "reason": "text", "mine": None, "theirs": None,
                              "message": f"{src}'s or {dst}'s application settings were changed on disk too."}]
            for c in found:
                c.update({"step": index, "kind": kind})
            conflicts += found
            clean = clean and not found
        replayed += clean
    changed_apps = {h: t for h, t in apps.items() if (t or None) != (disk_apps.get(h) or None)}
    theirs = editor.structure_changes(base_text, disk_text, {
        h: (base_apps.get(h), disk_apps.get(h)) for h in set(base_apps) | set(disk_apps)
        if (base_apps.get(h) or None) != (disk_apps.get(h) or None)})
    return {"text": text, "apps": changed_apps, "replayed": replayed, "steps": len(steps),
            "conflicts": conflicts, "theirs": theirs}
