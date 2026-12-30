"""A host's move to another network, made to the files' texts
(docs/plans/completed/MOVE-HOST.md, 3.1): the plan from plugins/filter/network_move.py
applied through the editor, so the files keep their comments and layout,
and checked as a whole with every network file and the application
settings. Nothing is written here: the web UI's move endpoint and
scripts/move-host write what move_texts returns.
"""

import json

import yaml

from . import editor
from .networks import load_filter


class MoveError(Exception):
    pass


def _module(networks):
    return load_filter(networks.root, "network_move")


def _texts(networks):
    return {n: networks.read_text(n) for n in networks.names()}


def _configs(texts):
    out = {}
    for name, text in texts.items():
        try:
            out[name] = yaml.safe_load(text)
        except yaml.YAMLError as err:
            raise MoveError(f"{name}.yaml isn't valid YAML: {err}") from err
    return out


def _host_index(text, name):
    hosts = (editor.data(text) or {}).get("hosts") or []
    for i, h in enumerate(hosts):
        if isinstance(h, dict) and h.get("name") == name:
            return i
    raise MoveError(f"There is no host {name} in the file.")


def _cut_entry(text, index):
    """(text without hosts[index], the comment lines just above it). The
    entry's lines go, with the comments directly above it (they describe
    it) and one blank line before them."""
    lines = text.splitlines(keepends=True)
    start, end, col = editor._item_place(editor.load(text), [l.rstrip("\n") for l in lines], ["hosts", index])
    top = start
    while top > 0 and lines[top - 1].strip().startswith("#") and \
            len(lines[top - 1]) - len(lines[top - 1].lstrip(" ")) == col - 2:
        top -= 1
    comments = [l[col - 2:] for l in lines[top:start]]
    if top > 0 and not lines[top - 1].strip():
        top -= 1
    elif end < len(lines) and not lines[end].strip():
        end += 1
    result = "".join(lines[:top] + lines[end:])
    editor.load(result)  # it must still parse
    return result, comments


def _append_entry(text, snippet, comments=()):
    """text with snippet, a host entry as item_yaml gives it, appended to
    hosts: after a blank line, as the files are written, with its comment
    lines above it."""
    text = editor.apply(text, [{"op": "append", "path": ["hosts"], "value": {"name": "moving"}},
                               {"op": "yaml", "path": ["hosts", -1], "value": snippet}])
    doc = editor.load(text)
    start, col = doc["hosts"].lc.item(len(doc["hosts"]) - 1)
    lines = text.splitlines(keepends=True)
    lines[start:start] = [" " * (col - 2) + c for c in comments]
    if start > 0 and lines[start - 1].strip():
        lines.insert(start, "\n")
    return "".join(lines)


def _layout_without(networks, network, host):
    """(old text, new text) of network's layout without host's position,
    or None when it has no position there."""
    path = networks.dir / f"{network}.layout.json"
    try:
        old = path.read_text()
        data = json.loads(old)
    except (OSError, ValueError):
        return None
    positions = data.get("positions") if isinstance(data, dict) else None
    if not isinstance(positions, dict):
        return None
    keys = [k for k in positions if k in (host, f"{network}.{host}")]
    if not keys:
        return None
    for k in keys:
        del positions[k]
    return old, (json.dumps({"positions": positions}, indent=2) + "\n") if positions else None


def move_texts(networks, host, dst, ip=None, zone="lan", gitea=None, declined=()):
    """What moving host (a host ID) to dst does to the files: {plan,
    texts: {network: (old, new)}, app_settings: {from, to, text} or None,
    layout: {network, old, new (None: delete it)} or None, message, valid,
    errors, warnings (those the move adds), followups: what to redeploy
    after the run}. ip defaults to a free address. Nothing is written.
    texts is empty when the move is refused."""
    nm = _module(networks)
    texts = _texts(networks)
    configs = _configs(texts)
    zone = zone or "lan"
    if not ip and dst in configs:
        ip = nm.move_suggest_ip(configs, dst, zone)
    try:
        plan = nm.move_plan(configs, host, dst, ip, zone, gitea, declined)
    except nm.MoveError as err:
        raise MoveError(str(err)) from err
    out = {"plan": plan, "texts": {}, "app_settings": None, "layout": None, "message": None, "followups": [],
           "valid": False, "errors": [], "warnings": []}
    if plan["refused"]:
        return out
    src, name = plan["src"], plan["name"]
    new = dict(texts)
    try:
        for net, changes in plan["files"].items():
            new[net] = editor.apply(new[net], changes)
        index = _host_index(new[src], name)
        snippet = editor.apply(editor.item_yaml(new[src], ["hosts", index]), plan["entry"])
        new[src], comments = _cut_entry(new[src], index)
        new[dst] = _append_entry(new[dst], snippet, comments)
    except editor.EditError as err:
        raise MoveError(f"The files couldn't be edited: {err}") from err
    out["texts"] = {n: (texts[n], t) for n, t in new.items() if t != texts[n]}

    moved = networks.app_texts(src).get(name)
    if moved is not None:
        out["app_settings"] = {"from": plan["app_settings"]["from"], "to": plan["app_settings"]["to"], "text": moved}
    app_texts = networks.app_texts_with(src, {name: None} if moved is not None else {})
    if moved is not None:
        app_texts[plan["app_settings"]["to"]] = moved
    layout = _layout_without(networks, src, name)
    if layout:
        out["layout"] = {"network": src, "old": layout[0], "new": layout[1]}

    _, parse_errors, errors, warnings = networks._check(new, app_texts)
    out["errors"] = list(parse_errors.values()) + errors
    # Only what the move adds: the files' own warnings are on their pages.
    before = set(networks._check(texts)[3])
    out["warnings"] = [w for w in warnings if w not in before]
    out["valid"] = not out["errors"] and not plan["blockers"]
    out["message"] = move_message(plan, out)
    # What to redeploy afterwards (step 7), as the run lists it.
    try:
        after = networks.nc.network_config_inventory(nm.moved_configs(configs, plan))
        out["followups"] = nm.move_followups(after, plan["new_id"], src)
    except Exception:  # the result has problems; the checks above say which
        out["followups"] = []
    return out


def move_message(plan, result=None):
    """The commit message: Move <host> from <src> to <dst>, then a line per
    other change."""
    lines = [f"Move {plan['name']} from {plan['src']} to {plan['dst']}", ""]
    if result and result.get("app_settings"):
        app = result["app_settings"]
        lines.append(f"- moved: app-settings/{app['from']} to app-settings/{app['to']}")
    for c in plan["changes"]:
        if c["group"] in ("changed", "dropped", "offered"):
            lines.append(f"- {c['group']}: {c['where']}: {c['text']}")
    return "\n".join(lines).rstrip() + "\n"


def write(networks, result):
    """Writes what move_texts returned: the network files, the moved
    application settings file and the layout. Returns the paths written,
    relative to the networks folder, for a commit."""
    paths = []
    for name, (_, text) in result["texts"].items():
        networks.write_text(name, text)
        paths.append(f"{name}.yaml")
    app = result["app_settings"]
    if app:
        src_net, _, src_file = app["from"].partition("/")
        dst_net, _, dst_file = app["to"].partition("/")
        networks.write_app_text(dst_net, dst_file[:-5], app["text"])
        networks.write_app_text(src_net, src_file[:-5], None)
        paths += [networks.app_rel(src_net, src_file[:-5]), networks.app_rel(dst_net, dst_file[:-5])]
    layout = result["layout"]
    if layout:
        path = networks.dir / f"{layout['network']}.layout.json"
        if layout["new"] is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(layout["new"])
        paths.append(path.name)
    return paths
