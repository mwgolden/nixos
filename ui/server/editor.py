"""Editing network files without losing their comments.

Changes are made with ruamel.yaml in round-trip mode, which keeps
comments, key order and formatting, and lines the change didn't touch are
kept exactly as they were (ruamel drops trailing spaces, for one). So a
save changes only the lines that were edited.

Wherever ruamel reformats without changing anything (a flow-style list
over several lines put on one, blank lines at the top dropped, trailing
spaces), the original text is kept.

A change is {"op": "set" | "delete" | "append" | "yaml", "path": [...],
"value": ...}: path is the keys and list indexes from the top of the file,
such as ["hosts", 2, "settings", "port"]. A list item may also be named
by a selector, a mapping of some of its keys, such as ["hosts", {"name":
"postgres"}, "settings", "port"] (structure.py; missing keys take its
DEFAULTS, so {"port": 80, "proto": "tcp"} names an item without proto:).
It must name exactly one item, except for "delete", where none is a no-op.
"set" creates missing mappings on
the way, "delete" removes a key or list item (and is a no-op if it's
missing), and "append" adds value to the list at path. "yaml" replaces the
list item at path, a mapping such as ["hosts", 2], with value: YAML text,
as item_yaml gives it. Its comments are kept, and every other line of the
file stays as it was. With a path that ends in a key, such as
["network", "dmz"], "yaml" replaces that key's block mapping instead, as
value_yaml gives it.
"""

import difflib
import hashlib
import io
import json

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError

from . import structure


class EditError(Exception):
    pass


def _yaml():
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    # The project's style: lists indented under their key.
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def load(text):
    try:
        return _yaml().load(text)
    except YAMLError as err:
        raise EditError(f"Not valid YAML: {err}") from err


def dump(doc, original):
    out = io.StringIO()
    _yaml().dump(doc, out)
    return keep_untouched(original, out.getvalue())


def keep_untouched(original, new):
    """new, with each stretch that differs from original only in
    whitespace replaced by the original's text."""
    old_lines = original.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(None, [l.rstrip() for l in old_lines], [l.rstrip() for l in new_lines],
                                      autojunk=False)
    result = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        old, new_part = old_lines[i1:i2], new_lines[j1:j2]
        same = tag == "equal" or "".join("".join(old).split()) == "".join("".join(new_part).split())
        result += old if same else new_part
    text = "".join(result)
    # Keep the original's ending: with or without a final newline.
    if original and not original.endswith("\n") and text.endswith("\n"):
        text = text[:-1]
    return text


def _plain(value):
    """A JSON value for a form field: ruamel's types turned into plain ones."""
    return json.loads(json.dumps(value, default=str))


def _to_yaml(value):
    if isinstance(value, dict):
        m = CommentedMap()
        for k, v in value.items():
            m[k] = _to_yaml(v)
        return m
    if isinstance(value, list):
        return CommentedSeq([_to_yaml(v) for v in value])
    return value


def _walk(doc, path, create):
    node = doc
    for i, key in enumerate(path):
        if isinstance(node, list):
            if not isinstance(key, int) or not -len(node) <= key < len(node):
                raise EditError(f"No item {key} at {_where(path[:i])}.")
            node = node[key]
        elif isinstance(node, dict):
            if key not in node or node[key] is None:
                if not create:
                    return None
                node[key] = CommentedMap()
            node = node[key]
        else:
            raise EditError(f"{_where(path[:i])} isn't a mapping or a list.")
    return node


def _item_lines(lines, start, col):
    """The end (exclusive) of the list item whose content starts at line
    start, column col: up to the next line with content indented less.
    Blank lines and less indented comments at its end belong to what
    follows."""
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.strip() and not line.strip().startswith("#") and len(line) - len(line.lstrip(" ")) < col:
            break
        end += 1
    while end > start + 1:
        line = lines[end - 1]
        if not line.strip() or (line.strip().startswith("#") and len(line) - len(line.lstrip(" ")) < col):
            end -= 1
        else:
            break
    return end


def _item_place(doc, lines, path):
    """(start, end, col) of the block-style mapping at path, an item of a list."""
    if not path or not isinstance(path[-1], int):
        raise EditError(f"{_where(path)} isn't a list item.")
    seq = _walk(doc, path[:-1], create=False)
    if not isinstance(seq, CommentedSeq) or not -len(seq) <= path[-1] < len(seq):
        raise EditError(f"No item {path[-1]} at {_where(path[:-1])}.")
    index = path[-1] % len(seq)
    if not isinstance(seq[index], CommentedMap) or seq.fa.flow_style() or seq[index].fa.flow_style():
        raise EditError(f"{_where(path)} isn't written as a block mapping; edit it in the file's YAML.")
    start, col = seq.lc.item(index)
    return start, _item_lines(lines, start, col), col


def _value_place(doc, lines, path):
    """(start, end, col) of the block-style mapping at path, a key's value,
    such as ["network", "dmz"]: from its first key to its last line."""
    if not path or isinstance(path[-1], int):
        raise EditError(f"{_where(path)} isn't a mapping inside the file; edit it in the file's YAML.")
    parent = _walk(doc, path[:-1], create=False)
    if not isinstance(parent, CommentedMap) or path[-1] not in parent:
        raise EditError(f"There is no {_where(path)}.")
    value = parent[path[-1]]
    if not isinstance(value, CommentedMap) or not value or value.fa.flow_style():
        raise EditError(f"{_where(path)} isn't written as a block mapping; edit it in the file's YAML.")
    start, col = value.lc.key(next(iter(value)))
    return start, _item_lines(lines, start, col), col


def _place(doc, lines, path):
    return (_item_place if path and isinstance(path[-1], int) else _value_place)(doc, lines, path)


def value_yaml(text, path):
    """The mapping at path, a key's value (such as ["network", "dmz"]), as
    YAML text, exactly as the file has it, comments included, without its
    indent. None if there is none, or it isn't a block mapping."""
    try:
        doc = load(text)
        lines = text.splitlines()
        start, end, col = _value_place(doc, lines, path)
    except EditError:
        return None
    out = [line[col:] if len(line) - len(line.lstrip(" ")) >= col else line.lstrip() for line in lines[start:end]]
    return "\n".join(out) + "\n"


def blocks_yaml(text):
    """The network: block, the DMZ's and the router's VPN's blocks as
    value_yaml gives them, for the web UI's panels
    (docs/plans/NETWORK-FEATURES-UI.md): {"network", "dmz", "vpn"}, each
    None when the file has none."""
    out = {"network": None, "dmz": None, "vpn": None}
    try:
        doc = load(text)
    except EditError:
        return out
    if not isinstance(doc, dict):
        return out
    out["network"] = value_yaml(text, ["network"])
    out["dmz"] = value_yaml(text, ["network", "dmz"])
    hosts = doc.get("hosts") if isinstance(doc.get("hosts"), list) else []
    router = next((i for i, h in enumerate(hosts) if isinstance(h, dict) and h.get("type") == "router"), None)
    if router is not None:
        out["vpn"] = value_yaml(text, ["hosts", router, "settings", "vpn"])
    return out


def item_yaml(text, path):
    """The list item at path (such as ["hosts", 2]) as YAML text, exactly as
    the file has it, comments included, without its "- " and indent."""
    doc = load(text)
    lines = text.splitlines()
    start, end, col = _item_place(doc, lines, path)
    out = [lines[start][col:]] + [line[col:] if len(line) - len(line.lstrip(" ")) >= col else line.lstrip()
                                  for line in lines[start + 1:end]]
    return "\n".join(out) + "\n"


def hosts_yaml(text):
    """{host name: item_yaml} for each host in the file; {} when it doesn't
    parse, and hosts that can't be cut out are left out."""
    try:
        doc = load(text)
    except EditError:
        return {}
    hosts = doc.get("hosts") if isinstance(doc, dict) else None
    out = {}
    for i, host in enumerate(hosts if isinstance(hosts, list) else []):
        if isinstance(host, dict) and isinstance(host.get("name"), str):
            try:
                out[host["name"]] = item_yaml(text, ["hosts", i])
            except EditError:
                pass
    return out


def replace_item_yaml(text, path, snippet):
    """text with the list item at path (or the key's mapping at path)
    replaced by snippet, a mapping in YAML, indented as it was. Nothing
    else changes."""
    if not isinstance(snippet, str):
        raise EditError("The YAML must be text.")
    try:
        value = _yaml().load(snippet)
    except YAMLError as err:
        raise EditError(f"Not valid YAML: {err}") from err
    if not isinstance(value, dict) or not value:
        raise EditError("The YAML must be a mapping of settings, such as name: and type:."
                        if path and isinstance(path[-1], int) else "The YAML must be a mapping of settings.")
    lines = text.splitlines(keepends=True)
    start, end, col = _place(load(text), [l.rstrip("\n") for l in lines], path)
    prefix = lines[start][:col]
    body = snippet.strip("\n").split("\n")
    new = [prefix + body[0] + "\n"] + [(" " * col + line if line.strip() else "") + "\n" for line in body[1:]]
    result = "".join(lines[:start] + new + lines[end:])
    if not text.endswith("\n") and end == len(lines):
        result = result[:-1]
    load(result)  # it must still parse
    return result


def _where(path):
    return ".".join(structure.path_text([p]) if isinstance(p, dict) else str(p) for p in path) or "the top of the file"


def resolve(doc, path, missing_ok=False):
    """path with each selector replaced by its item's index in doc; None
    when missing_ok and a selector names no item."""
    out = []
    node = doc
    for key in path:
        if isinstance(key, dict):
            if not isinstance(node, list):
                raise EditError(f"{_where(out)} isn't a list, so {structure.path_text([key])} names nothing there.")
            found = [i for i, item in enumerate(node) if structure.matches(item, key)]
            if len(found) > 1:
                raise EditError(f"{structure.path_text([key])} names {len(found)} items at {_where(out)}.")
            if not found:
                if missing_ok:
                    return None
                raise EditError(f"No item {structure.path_text([key])} at {_where(out)}.")
            key = found[0]
        out.append(key)
        if isinstance(node, list) and isinstance(key, int) and -len(node) <= key < len(node):
            node = node[key]
        elif isinstance(node, dict) and isinstance(key, str):
            node = node.get(key)
        else:
            node = None
    return out


def apply(text, changes):
    """text with changes made, keeping everything else as it was."""
    doc = load(text)
    if doc is None:
        doc = CommentedMap()
    for change in changes:
        op, path = change.get("op"), list(change.get("path") or [])
        if op not in ("set", "delete", "append", "yaml") or (not path and op != "append"):
            raise EditError(f"Unknown change: {change}.")
        if any(isinstance(p, dict) for p in path):
            path = resolve(doc, path, missing_ok=(op == "delete"))
            if path is None:
                continue
        if op == "yaml":
            # By lines, so the item's comments are kept: on the text so far.
            text = replace_item_yaml(dump(doc, text), path, change.get("value"))
            doc = load(text)
            continue
        if op == "append":
            target = _walk(doc, path, create=True)
            if isinstance(target, CommentedMap) and not target and path:
                parent = _walk(doc, path[:-1], create=True)
                parent[path[-1]] = target = CommentedSeq()
            if not isinstance(target, list):
                raise EditError(f"{_where(path)} isn't a list.")
            target.append(_to_yaml(change.get("value")))
            continue
        parent = _walk(doc, path[:-1], create=(op == "set"))
        key = path[-1]
        if op == "set":
            if isinstance(parent, list):
                if not isinstance(key, int) or not -len(parent) <= key < len(parent):
                    raise EditError(f"No item {key} at {_where(path[:-1])}.")
            elif not isinstance(parent, dict):
                raise EditError(f"{_where(path[:-1])} isn't a mapping.")
            value = _to_yaml(change.get("value"))
            if isinstance(parent, dict) and key not in parent and not isinstance(value, (dict, list)):
                # A new plain value goes with its kind, before the first
                # key holding a mapping or list, rather than after them.
                nested = [i for i, k in enumerate(parent) if isinstance(parent[k], (dict, list))]
                if nested:
                    parent.insert(nested[0], key, value)
                    _move_trailing_comment(parent, nested[0], key)
                    continue
            parent[key] = value
        elif parent is not None:
            if isinstance(parent, list) and isinstance(key, int) and -len(parent) <= key < len(parent):
                del parent[key]
            elif isinstance(parent, dict) and key in parent:
                _keep_comment_lines(parent, key)
                del parent[key]
    return dump(doc, text)


def _move_trailing_comment(parent, index, key):
    """After inserting key at index: the comment lines that came before the
    key it was put in front of are kept by ruamel at the end of the key
    before it, so they'd now sit above the new key. Moves them (not that
    key's own end-of-line comment) to the new key, so they stay with the
    key they describe."""
    if index == 0:
        return
    keys = list(parent)
    before = keys[index - 1]
    entry = parent.ca.items.get(before)
    token = entry[2] if entry and len(entry) > 2 else None
    if token is None:
        return
    inline, sep, rest = token.value.partition("\n")
    if not sep or not rest.strip():
        return
    from ruamel.yaml.tokens import CommentToken
    if inline.strip():
        token.value = inline + "\n"
    else:
        entry[2] = None
        if not any(entry):
            del parent.ca.items[before]
    parent.ca.items[key] = [None, None, CommentToken("\n" + rest, token.start_mark, None), None]


def _keep_comment_lines(parent, key):
    """Before deleting key: the comment lines ruamel keeps at its end
    belong to the key after it, so they go to the end of the key before it
    (_move_trailing_comment's reverse). Its own end-of-line comment goes
    with it."""
    keys = list(parent)
    index = keys.index(key)
    entry = parent.ca.items.get(key)
    token = entry[2] if entry and len(entry) > 2 else None
    if token is None:
        # A mapping's comment lines sit at the end of its last key, however
        # deep: a dmz: block added last takes the lines that followed it.
        token = _trailing_comment(parent[key])
    if token is None or index == 0:
        return
    _, sep, rest = token.value.partition("\n")
    if not sep or not rest.strip():
        return
    from ruamel.yaml.tokens import CommentToken
    before = keys[index - 1]
    prev = parent.ca.items.setdefault(before, [None, None, None, None])
    if prev[2] is None:
        prev[2] = CommentToken("\n" + rest, token.start_mark, None)
    else:
        prev[2].value = prev[2].value.rstrip("\n") + "\n" + rest


def _trailing_comment(node):
    """The comment token at the end of a block mapping's last key, looking
    into nested mappings; None if there is none."""
    while isinstance(node, CommentedMap) and node:
        last = list(node)[-1]
        if isinstance(node[last], CommentedMap) and node[last]:
            node = node[last]
            continue
        entry = node.ca.items.get(last)
        return entry[2] if entry and len(entry) > 2 else None
    return None


def data(text):
    """The file as plain data, or None if it isn't valid YAML."""
    try:
        return _plain(load(text))
    except EditError:
        return None


def diff(old, new, name, label=None):
    """A unified diff; label is the file's name in it, networks/<name>.yaml by default."""
    label = label or f"networks/{name}.yaml"
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        fromfile=label, tofile=f"{label} (edited)"))


def prune_empty(text):
    """text without mappings left empty, such as an application settings
    section whose last key was deleted. Unchanged when there are none."""
    doc = load(text)

    def prune(node):
        found = False
        if isinstance(node, dict):
            for key in list(node):
                found = prune(node[key]) or found
                if isinstance(node[key], dict) and not node[key]:
                    del node[key]
                    found = True
        return found

    if doc is None or not prune(doc):
        return text
    return "" if not doc else dump(doc, text)


def hosts_changed(old, new):
    """What changed from old to new text: (network block changed, [(verb,
    [host names])]) with verbs add, remove and change, or None when either
    text isn't a mapping."""
    before, after = data(old), data(new)
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None

    def hosts(doc):
        items = doc.get("hosts") if isinstance(doc.get("hosts"), list) else []
        return {h.get("name"): h for h in items if isinstance(h, dict) and isinstance(h.get("name"), str)}

    old_hosts, new_hosts = hosts(before), hosts(after)
    return before.get("network") != after.get("network"), [
        ("add", [n for n in new_hosts if n not in old_hosts]),
        ("remove", [n for n in old_hosts if n not in new_hosts]),
        ("change", [n for n in new_hosts if n in old_hosts and new_hosts[n] != old_hosts[n]]),
    ]


def structure_changes(old, new, apps=None):
    """The structural diff (structure.structure_diff) from old to new text,
    then each application settings file's under ["app_settings", <host>,
    ...]: apps is {host: (text on disk or None, draft text or None)}. A file
    that doesn't parse gives no entries."""
    entries = structure.structure_diff(data(old), data(new)) if old != new else []
    for host, (before, after) in sorted((apps or {}).items()):
        if before == after:
            continue
        for entry in structure.structure_diff(data(before or "") or {}, data(after or "") or {}):
            entry["path"] = ["app_settings", host] + entry["path"]
            entry["label"] = f"{host}: application settings {entry['label']}"
            entries.append(entry)
    return entries


COMMIT_BODY_LINES = 30


def commit_body(entries, limit=COMMIT_BODY_LINES):
    """A commit message's body: the structural diff's labels, the network's
    first and then each host's together, in the order they come, at most
    limit lines. "" when there are none."""
    groups = {}
    for entry in entries:
        path = entry["path"]
        key = "" if path[0] == "network" else \
            (path[1] if path[0] == "app_settings" else structure.host_of(path)) or ""
        groups.setdefault(key, []).append(entry["label"])
    lines = [label for labels in groups.values() for label in labels]
    if len(lines) > limit:
        rest = len(lines) - (limit - 1)
        lines = lines[:limit - 1] + [f"… and {rest} more"]
    return "\n".join(lines)


def commit_message(summary, entries):
    """The summary line, then the body when there is one."""
    body = commit_body(entries)
    return f"{summary}\n\n{body}" if body else summary


def change_summary(name, old, new):
    """A commit message's first line for a change from old to new text:
    which hosts were added, removed or changed, and whether the network
    block was. old is None for a new file."""
    if old is None:
        return f"Add network {name}"
    found = hosts_changed(old, new)
    if found is None:
        return f"Edit {name}"
    network_changed, changes = found
    network = ["network settings"] if network_changed else []
    parts = network + [f"{verb} {', '.join(names)}" for verb, names in changes if names]
    if not parts:
        return f"Edit {name}"
    line = f"{name}: " + "; ".join(parts)
    if len(line) <= 72:
        return line
    # Too long to name every host: count them instead.
    counted = network + [f"{verb} {len(names)} host{'s' if len(names) > 1 else ''}"
                         for verb, names in changes if names]
    return f"{name}: " + "; ".join(counted)
