"""What changed between two versions of a network file, path by path
(docs/plans/DRAFT-DIFF-AND-COMMANDS.md, 3.2).

structure_diff(old, new) compares the files' data and gives one entry per
change:

    {"path": ["hosts", {"name": "postgres"}, "settings", "port"],
     "kind": "change", "old": 5432, "new": 5433,
     "label": "postgres: settings.port 5432 → 5433"}

kind is add, remove, change or move. Lists of mappings whose items have an
identity (LIST_KEYS: hosts by name, proxy routes by name, …) are matched by
it, so reordering hosts or inserting a route doesn't show as every later
item changed; their items are named in paths by a selector, a mapping of
the identity's keys, which editor.apply resolves too. Other lists are
matched by their items' values, and named by index: an added or changed
item by its index in the new list, a removed one by its index in the old.

An added or removed mapping is one entry with the whole value. An item
whose identity is in both but in another order is a move, and its changes
are entries of their own. Comments and layout aren't data, so an edit of
only those has no entries.
"""

import difflib
import json

# How the items of a list of mappings are told apart, by the list's place
# in the file: its path with "[]" for every list item on the way. Each is a
# list of alternatives, tried in order: the first whose first key the item
# has names it, by those keys (missing ones take DEFAULTS). A list whose
# items can't all be named, or are named twice, is matched by value.
LIST_KEYS = {
    "hosts": [("name",)],
    "hosts[].proxy": [("name",)],
    "hosts[].expose": [("name",), ("port", "proto")],
    "hosts[].reach": [("host", "port", "proto")],
    "hosts[].uses": [("host", "port", "proto")],
    "hosts[].uses_ignore": [("host",)],
    "hosts[].data_disks": [("mount",)],
    "hosts[].settings.vpn.peers": [("name",)],
    "hosts[].settings.tools": [("npm",), ("uv",), ("curl",), ("github",), ("gitea",)],
}

DEFAULTS = {"proto": "tcp", "port": None}


def shape(path):
    """A path's place: its keys, with "[]" for list items."""
    out = ""
    for p in path:
        if isinstance(p, str):
            out += ("." if out else "") + p
        else:
            out += "[]"
    return out


def identity(item, alternatives):
    """The selector naming item, or None when none of the alternatives fits."""
    if not isinstance(item, dict):
        return None
    for keys in alternatives:
        if keys[0] in item:
            return {k: item.get(k, DEFAULTS.get(k)) for k in keys}
    return None


def matches(item, selector):
    """Whether a list item is the one a selector names."""
    return isinstance(item, dict) and all(item.get(k, DEFAULTS.get(k)) == v for k, v in selector.items())


def _key(selector):
    return json.dumps(selector, sort_keys=True)


def structure_diff(old, new):
    """The entries from old's data to new's (plain data, as editor.data
    gives it). None for either side is an empty file."""
    out = []
    _diff(old if old is not None else {}, new if new is not None else {}, [], out)
    for entry in out:
        entry["label"] = label(entry)
    return out


def _diff(a, b, path, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in a:
            if key not in b:
                out.append({"path": path + [key], "kind": "remove", "old": a[key], "new": None})
        for key in b:
            if key not in a:
                out.append({"path": path + [key], "kind": "add", "old": None, "new": b[key]})
            else:
                _diff(a[key], b[key], path + [key], out)
        return
    if isinstance(a, list) and isinstance(b, list):
        alternatives = LIST_KEYS.get(shape(path))
        if alternatives and _list_by_identity(a, b, path, alternatives, out):
            return
        _list_by_value(a, b, path, out)
        return
    if a != b:
        out.append({"path": path, "kind": "change", "old": a, "new": b})


def _list_by_identity(a, b, path, alternatives, out):
    """Matches items by identity; False, doing nothing, when some item has
    none or two items share one."""
    ids_a = [identity(x, alternatives) for x in a]
    ids_b = [identity(x, alternatives) for x in b]
    if None in ids_a or None in ids_b:
        return False
    keys_a, keys_b = [_key(i) for i in ids_a], [_key(i) for i in ids_b]
    if len(set(keys_a)) != len(keys_a) or len(set(keys_b)) != len(keys_b):
        return False
    # The items in both, in the order they keep: the rest of those in both moved.
    common_a = [k for k in keys_a if k in set(keys_b)]
    common_b = [k for k in keys_b if k in set(keys_a)]
    kept = set()
    for block in difflib.SequenceMatcher(None, common_a, common_b, autojunk=False).get_matching_blocks():
        kept.update(common_a[block.a:block.a + block.size])
    by_a = dict(zip(keys_a, a))
    in_b = set(keys_b)
    for k, item, sel in zip(keys_a, a, ids_a):
        if k not in in_b:
            out.append({"path": path + [sel], "kind": "remove", "old": item, "new": None})
    for k, item, sel in zip(keys_b, b, ids_b):
        if k not in by_a:
            out.append({"path": path + [sel], "kind": "add", "old": None, "new": item})
            continue
        if k not in kept:
            out.append({"path": path + [sel], "kind": "move", "old": keys_a.index(k), "new": keys_b.index(k)})
        _diff(by_a[k], item, path + [sel], out)
    return True


def _list_by_value(a, b, path, out):
    dumped_a = [json.dumps(x, sort_keys=True) for x in a]
    dumped_b = [json.dumps(x, sort_keys=True) for x in b]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, dumped_a, dumped_b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace" and i2 - i1 == j2 - j1:
            # Item for item: a change inside each, such as one of its keys.
            for i, j in zip(range(i1, i2), range(j1, j2)):
                _diff(a[i], b[j], path + [j], out)
            continue
        for i in range(i1, i2):
            out.append({"path": path + [i], "kind": "remove", "old": a[i], "new": None})
        for j in range(j1, j2):
            out.append({"path": path + [j], "kind": "add", "old": None, "new": b[j]})


def host_of(path):
    """The host an entry is about, by name, or None."""
    if len(path) >= 2 and path[0] == "hosts" and isinstance(path[1], dict) and "name" in path[1]:
        return path[1]["name"]
    return None


def path_text(path):
    """A path as text: settings.port, proxy[grafana], reserved[2]."""
    out = ""
    for p in path:
        if isinstance(p, dict):
            out += "[" + ", ".join(str(v) for v in p.values() if v is not None) + "]"
        elif isinstance(p, int):
            out += f"[{p}]"
        else:
            out += ("." if out else "") + str(p)
    return out


def short(value, limit=40):
    """A value as a short text: plain values as they are, the rest as compact JSON, cut."""
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, separators=(", ", ": "))
    return text if len(text) <= limit else text[:limit - 1] + "…"


def label(entry):
    """What an entry says, for the review, the host panel and commit messages."""
    path, kind = entry["path"], entry["kind"]
    host = host_of(path)
    if host is not None and len(path) == 2:
        verb = {"add": "add host", "remove": "remove host", "move": "move host"}.get(kind)
        if verb:
            return f"{verb} {host}"
    where = path_text(path[2:] if host is not None else path)
    prefix = f"{host}: " if host is not None else ""
    if kind == "add":
        return f"{prefix}+ {where} {short(entry['new'])}"
    if kind == "remove":
        return f"{prefix}- {where}"
    if kind == "move":
        return f"{prefix}{where} moved"
    return f"{prefix}{where} {short(entry['old'])} → {short(entry['new'])}"
