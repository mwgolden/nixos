"""Decides where a host's secrets come from when its network has an
OpenBao host: the secrets/<network>/<host>.env file, OpenBao, or both.

Used from roles/host_secrets:

    {{ file_values | host_secrets_decide(store_values, file_exists, store_exists, push) }}

The rules (docs/plans/completed/OPENBAO-SECRETS.md, section 1): once a secret is in
OpenBao, that is where it is read from. A file is imported when OpenBao
has nothing yet. A file that differs from OpenBao stops the deploy, unless
push is set (-e secrets_push=true); then the file overwrites OpenBao.

Nothing here returns a value: differences are reported by key name only,
so they can go into messages.
"""

import re


def host_secrets_diff(file_values, store_values):
    """Names of the keys whose values differ between the file and OpenBao,
    including keys only one of them has. Sorted, names only."""
    a, b = file_values or {}, store_values or {}
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def host_secrets_decide(file_values, store_values, file_exists, store_exists, push=False):
    """What the deploy does, given the file's values (if file_exists) and
    OpenBao's (if store_exists). Returns:
      action   missing   neither has the secrets
               read      use OpenBao's (the file is absent or the same)
               import    OpenBao has nothing: write the file's values there
               push      they differ and push is set: overwrite OpenBao
               conflict  they differ and push isn't set: stop
      source   where the values the deploy uses came from: openbao,
               imported or pushed (the file's values, now also in OpenBao);
               "" when missing
      write    whether to write the file's values to OpenBao
      differ   the keys that differ (conflict and push), names only
    """
    file_values = file_values if file_exists else None
    store_values = store_values if store_exists else None
    if file_values is None and store_values is None:
        return {"action": "missing", "source": "", "write": False, "differ": []}
    if file_values is None:
        return {"action": "read", "source": "openbao", "write": False, "differ": []}
    if store_values is None:
        return {"action": "import", "source": "imported", "write": True, "differ": []}
    differ = host_secrets_diff(file_values, store_values)
    if not differ:
        return {"action": "read", "source": "openbao", "write": False, "differ": []}
    if push:
        return {"action": "push", "source": "pushed", "write": True, "differ": differ}
    return {"action": "conflict", "source": "", "write": False, "differ": differ}


ALPHABETS = {"password": "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
             "hex": "0123456789abcdef"}


def host_secrets_generate(spec, existing, host="", network=""):
    """The secrets to make for a host (roadmap S12.3): {"values": {key:
    value}, "made": [{"key", "how"}]} for each key in spec (its type's
    secrets.yaml) that existing doesn't have, "how" being default or
    generated. existing: the values the host has now, wherever they are.
    Values never go into "made", which is for messages."""
    import secrets as random_source

    values, made = {}, []
    for key, rule in (spec or {}).items():
        if key in (existing or {}):
            continue
        rule = rule or {}
        if "hand" in rule:
            # Put in by hand, never made: host_secrets_hand_missing says
            # which are still missing (docs/plans/completed/HOST-SECRETS-SHARING.md, story 3).
            continue
        if "default" in rule:
            values[key] = str(rule["default"]).replace("{host}", host).replace("{network}", network)
            made.append({"key": key, "how": "default"})
        elif rule.get("generate") in ALPHABETS:
            alphabet = ALPHABETS[rule["generate"]]
            length = int(rule.get("length", 32))
            values[key] = str(rule.get("prefix", "")) + "".join(
                random_source.choice(alphabet) for _ in range(length))
            made.append({"key": key, "how": "generated"})
        else:
            raise ValueError(f"secrets.yaml: {key} needs default:, generate: password or hex, or hand:")
    return {"values": values, "made": made}


def host_secrets_lines(values):
    """KEY=value lines for a .env file, one per key."""
    return "".join(f"{k}={v}\n" for k, v in values.items())


def host_secrets_appended(existing, values, kind=""):
    """A .env file's text with values added at its end: existing as it is
    (None or "" for a new file, which gets a line saying where it came
    from), on a line of its own, then a KEY=value line per value."""
    if existing:
        head = existing if existing.endswith("\n") else existing + "\n"
    else:
        head = f"# Made by a deploy (roles/host_secrets); see roles/{kind}/secrets.yaml.\n"
    return head + host_secrets_lines(values)


def host_secrets_key(prefix, name, suffix="PASSWORD"):
    """The secret key for one declared entry (docs/plans/completed/HOST-SECRETS-SHARING.md,
    story 2): <PREFIX>_<NAME>_<SUFFIX>, the name upper-cased with anything
    but letters and digits as '_'."""
    return "_".join(part for part in (prefix, re.sub(r"[^A-Z0-9]", "_", str(name).upper()), suffix) if part)


def host_secrets_entries_spec(names, prefix, suffix="PASSWORD", length=32):
    """A host_secrets spec making one random password per declared entry,
    for a role to pass as host_secrets_spec with host_secrets_name
    <host>-users. Raises ValueError when two names give the same key."""
    spec, seen = {}, {}
    for name in names or []:
        key = host_secrets_key(prefix, name, suffix)
        if key in seen:
            raise ValueError(f"{seen[key]} and {name} would share the secret {key}; rename one.")
        seen[key] = name
        spec[key] = {"generate": "password", "length": int(length)}
    return spec


def host_secrets_hand_missing(spec, values):
    """The keys of a spec marked hand: that values doesn't have, with where
    their value comes from: [{key, hint}]."""
    return [{"key": key, "hint": rule["hand"]} for key, rule in (spec or {}).items()
            if isinstance(rule, dict) and "hand" in rule and not (values or {}).get(key)]


def host_secrets_entries(values, names, prefix, suffix="PASSWORD"):
    """Each declared entry's secret from a set read with host_secrets:
    {name: value}, "" for one that's missing."""
    return {name: (values or {}).get(host_secrets_key(prefix, name, suffix), "") for name in names or []}


class FilterModule:
    def filters(self):
        return {
            "host_secrets_key": host_secrets_key,
            "host_secrets_entries_spec": host_secrets_entries_spec,
            "host_secrets_entries": host_secrets_entries,
            "host_secrets_hand_missing": host_secrets_hand_missing,
            "host_secrets_diff": host_secrets_diff,
            "host_secrets_decide": host_secrets_decide,
            "host_secrets_generate": host_secrets_generate,
            "host_secrets_lines": host_secrets_lines,
            "host_secrets_appended": host_secrets_appended,
        }
