"""Filters for playbooks/template-inventory.yaml: what NixOS each VM runs.

Phase 0 of docs/plans/completed/NIXOS-TEMPLATES.md records, for every host, the
release and revision it runs, the revision and URL of its root channel, and
its stateVersion, before anything about templates changes.

    template_inventory_refusal(network, vm_ids)  why the run is refused, or ''
    template_inventory_row(raw)                  one host's facts from its commands
    template_inventory_table(rows)               the rows as a Markdown table
"""

import json

# The agent-developer network and its VMs are never touched from this
# work, not even read (docs/plans/completed/NIXOS-TEMPLATES.md, section 5).
REFUSED_NETWORKS = ("agent-developer",)
REFUSED_VM_IDS = range(301, 311)


def template_inventory_refusal(network, vm_ids):
    """Why a run over `network`, whose hosts have `vm_ids`, is refused; '' if it isn't."""
    if network in REFUSED_NETWORKS:
        return f"The {network} network is never inventoried from this work."
    refused = sorted(int(v) for v in vm_ids if int(v) in REFUSED_VM_IDS)
    if refused:
        return ("VMs 301-310 are never inventoried from this work; "
                f"network {network} has {', '.join(str(v) for v in refused)}.")
    return ""


def _out(raw, key):
    """The trimmed stdout of command `key`, or None if it failed or is missing."""
    result = raw.get(key) or {}
    if result.get("rc", 1) != 0:
        return None
    return (result.get("stdout") or "").strip() or None


def _channels(text):
    """`/root/.nix-channels` as {name: url}."""
    channels = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2:
            channels[parts[1]] = parts[0]
        elif len(parts) == 1:
            channels[parts[0].rstrip("/").rsplit("/", 1)[-1]] = parts[0]
    return channels


def _string(text):
    """A Nix string printed by nix-instantiate --eval, unquoted."""
    if text is None:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return value if isinstance(value, str) else text


def template_inventory_row(raw):
    """One host's row, from the results of its commands.

    raw: {'host', 'vm_id', and per command {'rc', 'stdout'}: version (nixos-version
    --json), channel_revision, channel_suffix, channel_version, channels
    (/root/.nix-channels), state_version, generation, nixpkgs_json, state_version_nix}.
    """
    version = {}
    text = _out(raw, "version")
    if text:
        try:
            version = json.loads(text)
        except ValueError:
            version = {"nixosVersion": text}
    nixos_version = version.get("nixosVersion")
    generation = _out(raw, "generation")
    return {
        "host": raw.get("host"),
        "vm_id": raw.get("vm_id"),
        "nixos_version": nixos_version,
        "release": ".".join(nixos_version.split(".")[:2]) if nixos_version else None,
        "revision": version.get("nixpkgsRevision"),
        "channel_version": _out(raw, "channel_version"),
        "channel_revision": _out(raw, "channel_revision"),
        "channel_suffix": _out(raw, "channel_suffix"),
        "channels": _channels(_out(raw, "channels")),
        "state_version": _string(_out(raw, "state_version")),
        "generation": generation.rsplit("/", 1)[-1] if generation else None,
        "has_nixpkgs_json": (raw.get("nixpkgs_json") or {}).get("rc") == 0,
        "has_state_version_nix": (raw.get("state_version_nix") or {}).get("rc") == 0,
    }


def _short(rev):
    return rev[:7] if rev else "?"


def template_inventory_table(rows):
    """The rows as a Markdown table, in host order."""
    lines = [
        "| Host | VM | NixOS | Revision | Channel revision | Channel URL | stateVersion | Generation |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in sorted(rows, key=lambda r: r.get("host") or ""):
        url = (row.get("channels") or {}).get("nixos") or "none"
        lines.append("| {} | {} | {} | `{}` | `{}` | {} | {} | {} |".format(
            row.get("host"), row.get("vm_id"), row.get("nixos_version") or "?",
            _short(row.get("revision")), _short(row.get("channel_revision")), url,
            row.get("state_version") or "?", row.get("generation") or "?"))
    return "\n".join(lines)


class FilterModule:
    def filters(self):
        return {
            "template_inventory_refusal": template_inventory_refusal,
            "template_inventory_row": template_inventory_row,
            "template_inventory_table": template_inventory_table,
        }
