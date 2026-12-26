"""Makes roles/<type>/app-settings-keys.<release>.json, the catalogue of
an application's settings that validation warns against, for one NixOS
release (docs/plans/completed/APP-SETTINGS.md, decision 11;
docs/plans/completed/NIXOS-TEMPLATES.md, 3.9). Run through scripts/app-settings-keys,
which finds the application's reference file in a template's pinned
nixpkgs.

    python3 scripts/app_settings_keys.py <type> <format> <reference file> <package> <version> <release>

Formats:
  ini-example  an example app.ini whose settings are commented out, as
               gitea's custom/conf/app.example.ini: ";[section]" (or
               "; [section]") and ";KEY = default" lines, ";;" comments.
               Grafana's conf/defaults.ini, with its keys not commented
               out and "#" comments, reads the same way.
  pg-describe  postgres --describe-config: one parameter a line, tab
               separated, its type fourth. A flat catalogue (depth 1).
  cuttlefish   RabbitMQ's priv/schema/*.schema files, one after another:
               each {mapping, "key", ...} is a rabbitmq.conf key, with
               $name for a segment of the user's choosing. Flat (depth 1).
  kafka-configdef  the HTML kafka.server.KafkaConfig prints: each broker
               config's <a id="brokerconfigs_<key>"> and its Type row.
               Flat (depth 1).
"""

import json
import pathlib
import re
import sys

SECTION_RE = re.compile(r"^;?\s*\[([^\]]+)\]\s*$")
KEY_RE = re.compile(r"^;?\s*([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*=\s*(.*?)\s*$")


def value_type(default):
    if default.lower() in ("true", "false"):
        return "bool"
    if re.match(r"^-?\d+$", default):
        return "int"
    return "string"


def parse_ini_example(text):
    """{section: {KEY: type}}. Keys before the first section (APP_NAME,
    RUN_USER, …) and templated sections ([log.%(WriterMode)]) are left out:
    application settings can't set them."""
    keys, section = {}, None
    for line in text.splitlines():
        if line.startswith(";;"):
            continue
        match = SECTION_RE.match(line)
        if match:
            name = match.group(1).strip()
            section = None if "%(" in name or "<" in name else name
            if section:
                keys.setdefault(section, {})
            continue
        match = KEY_RE.match(line)
        if match and section:
            key, kind = match.group(1), value_type(match.group(2))
            known = keys[section].get(key)
            keys[section][key] = kind if known in (None, kind) else "string"
    return {s: k for s, k in keys.items() if k}


def parse_pg_describe(text):
    """{name: type} from postgres --describe-config. Its integer and real
    parameters take units ("64MB"), so they're "num", which validation
    only checks isn't true or false."""
    kinds = {"boolean": "bool", "integer": "num", "real": "num", "string": "string", "enum": "string"}
    keys = {}
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) >= 4 and fields[0]:
            keys[fields[0]] = kinds.get(fields[3].lower(), "string")  # BOOLEAN, INTEGER, …
    return keys


def parse_cuttlefish(text):
    """{key: type} from cuttlefish schemas: each mapping's key, "bool" for
    {enum, [true, false]}, "num" for integers and bytes, else "string"."""
    keys = {}
    blocks = re.split(r"\{mapping,\s*", text)[1:]
    for block in blocks:
        match = re.match(r'"([^"]+)"', block)
        if not match:
            continue
        key = match.group(1)
        datatype = re.search(r"\{datatype,\s*(.+?)\}\s*[,\]]", block, re.S)
        kind = "string"
        if datatype:
            dt = datatype.group(1)
            if re.search(r"enum,\s*\[\s*true,\s*false\s*\]", dt) or re.search(r"enum,\s*\[\s*false,\s*true\s*\]", dt):
                kind = "bool"
            elif re.match(r"^(integer|bytesize|\[integer)", dt.strip()):
                kind = "num"
        keys[key] = kind if keys.get(key) in (None, kind) else "string"
    return keys


def parse_kafka_configdef(text):
    """{key: type} from Kafka's broker config documentation: "bool" for
    boolean, "num" for int, long, short and double, else "string"."""
    kinds = {"boolean": "bool", "int": "num", "long": "num", "short": "num", "double": "num"}
    keys = {}
    for block in text.split("<li>")[1:]:
        name = re.search(r'id="brokerconfigs_([^"]+)"', block)
        if not name:
            continue
        kind = re.search(r"<th>Type:</th><td>([^<]*)</td>", block)
        keys[name.group(1)] = kinds.get(kind.group(1).strip() if kind else "", "string")
    return keys


FORMATS = {"ini-example": parse_ini_example, "pg-describe": parse_pg_describe, "cuttlefish": parse_cuttlefish,
           "kafka-configdef": parse_kafka_configdef}
DEPTH = {"pg-describe": 1, "cuttlefish": 1, "kafka-configdef": 1}


def main(argv):
    if len(argv) != 7 or argv[2] not in FORMATS or not re.match(r"^[0-9]{2}\.(05|11)$", argv[6]):
        sys.exit(__doc__)
    kind, fmt, reference, package, version, release = argv[1:]
    keys = FORMATS[fmt](pathlib.Path(reference).read_text())
    out = pathlib.Path(__file__).resolve().parents[1] / "roles" / kind / f"app-settings-keys.{release}.json"
    depth = DEPTH.get(fmt, 2)
    data = {"application": package, "package": package, "version": version, "release": release, "depth": depth,
            "made_by": "scripts/app-settings-keys", "keys": keys}
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    count = len(keys) if depth == 1 else f"{sum(len(k) for k in keys.values())} keys in {len(keys)} sections"
    print(f"{out.relative_to(out.parents[2])}: {count}, {package} {version}")


if __name__ == "__main__":
    main(sys.argv)
