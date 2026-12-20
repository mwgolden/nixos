"""The project's settings, from three layers (docs/plans/NIXOS-TEMPLATES.md, 3.1):

    defaults  proxmox/defaults.yaml in the code: values that suit any Proxmox
    site      site/proxmox.yaml beside the network files: facts about this site
    host      network files (not read here)

A later layer overrides an earlier one key by key (one level down too, for
template_build). The site file is checked against proxmox/schema/
site-proxmox.json, and every problem names the file and the key.

Until story F5.6, a folder of network files without site/proxmox.yaml
falls back to the code's proxmox/vars.yaml as its site layer, read under
its old names, and every caller still gets the old variable names
(legacy). That lets playbooks and the UI move to this loader one at a
time. Both go away in F5.6.

    nixlab_settings(code_root, site_dir)  for Ansible: {values, sources, errors,
                                         legacy, files}
    load(code_root, site_dir)            the same, for Python callers
    load_texts(code_root, texts)         the same from the site files' texts,
                                         such as a commit's
"""

import ipaddress
import json
import os
import re

import yaml

SITE_FILE = os.path.join("site", "proxmox.yaml")
TEMPLATES_FILE = os.path.join("site", "templates.yaml")
DEFAULTS_FILE = os.path.join("proxmox", "defaults.yaml")
SCHEMA_FILE = os.path.join("proxmox", "schema", "site-proxmox.json")
VARS_FILE = os.path.join("proxmox", "vars.yaml")
# The checkout this file is in: the defaults and the schema are code, and
# come with it when a caller's root has none (a test's scratch root).
OWN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

# Today's proxmox/vars.yaml names, for the fallback and for legacy().
VARS_NAMES = {
    "api_host": "proxmox_api_host", "node": "proxmox_node", "api_user": "proxmox_api_user",
    "api_token_id": "proxmox_api_token_id", "validate_certs": "proxmox_validate_certs",
    "iso_storage": "iso_storage", "cores": "template_cores", "memory_mb": "template_memory_mb",
    "cpu_type": "vm_cpu_type", "disk_size_gb": "template_disk_size_gb",
    "disk_storage": "template_disk_storage", "cloudinit_storage": "template_cloudinit_storage",
    "home_bridge": "network_bridge", "isolated_bridge": "isolated_bridge", "install_disk": "install_disk",
}
TEMPLATE_BUILD_NAMES = {"address": "template_ip", "prefix_length": "network_prefix_length",
                        "gateway": "network_gateway", "nameserver": "network_nameserver"}


# ---- A JSON Schema subset: what proxmox/schema/ uses ----

_TYPES = {
    "string": (lambda v: isinstance(v, str), "text"),
    "integer": (lambda v: isinstance(v, int) and not isinstance(v, bool), "a whole number"),
    "number": (lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), "a number"),
    "boolean": (lambda v: isinstance(v, bool), "true or false"),
    "array": (lambda v: isinstance(v, list), "a list"),
    "object": (lambda v: isinstance(v, dict), "a mapping"),
    "null": (lambda v: v is None, "empty"),
}


def _child(where, key):
    """where's key: "site/proxmox.yaml: node", then "...: template_build.address"."""
    return f"{where} {key}" if where.endswith(":") else f"{where}.{key}"


def schema_problems(schema, value, where):
    """What in value doesn't match schema, as messages naming where. Knows
    type, enum, minimum, maximum, pattern, format: ipv4, properties,
    required, additionalProperties (false or a schema) and propertyNames."""
    kinds = schema.get("type")
    kinds = [kinds] if isinstance(kinds, str) else kinds or []
    if kinds and not any(_TYPES[k][0](value) for k in kinds):
        return [f"{where} should be {' or '.join(_TYPES[k][1] for k in kinds)}, not {value!r}."]
    problems = []
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where} should be one of {', '.join(map(str, schema['enum']))}, not {value!r}.")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{where} should be at least {schema['minimum']}, not {value}.")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{where} should be at most {schema['maximum']}, not {value}.")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            problems.append(f"{where} {value!r} isn't in the right form ({schema.get('description', schema['pattern'])}).")
        if schema.get("format") == "ipv4":
            try:
                ipaddress.IPv4Address(value)
            except ValueError:
                problems.append(f"{where} {value!r} isn't an IPv4 address.")
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                problems.append(f"{_child(where, key)} is required: {props.get(key, {}).get('description', '')}".rstrip(": "))
        extra = schema.get("additionalProperties", True)
        names = (schema.get("propertyNames") or {}).get("pattern")
        for key in sorted(value, key=str):
            if key in props:
                problems += schema_problems(props[key], value[key], _child(where, key))
            elif extra is False:
                problems.append(f"{_child(where, key)} isn't a known setting. Known: {', '.join(sorted(props)) or 'none'}.")
            elif isinstance(extra, dict):
                if names and not re.search(names, str(key)):
                    problems.append(f"{where}: the name {key!r} isn't in the right form ({schema.get('description', names)}).")
                problems += schema_problems(extra, value[key], _child(where, key))
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            problems += schema_problems(schema["items"], item, f"{where}[{i}]")
    return problems


# ---- Loading ----

def _read_yaml(path):
    """(data, error): the parsed file, or an error naming it."""
    try:
        with open(path) as f:
            data = yaml.safe_load(f)
    except OSError as e:
        return None, f"{path} can't be read: {e.strerror}."
    except yaml.YAMLError as e:
        return None, f"{path} isn't valid YAML: {e}"
    return ({} if data is None else data), None


def _from_vars(old):
    """The site layer from today's proxmox/vars.yaml, under the new names,
    and its template's VM ID and name."""
    site = {new: old[name] for new, name in VARS_NAMES.items() if name in old}
    build = {new: old[name] for new, name in TEMPLATE_BUILD_NAMES.items() if name in old}
    if build:
        site["template_build"] = build
    template = {"vm_id": old.get("template_vm_id"), "vm_name": old.get("template_vm_name")}
    return site, template


def pin_from_lock(lock):
    """A template's nixpkgs block from flake.lock's nixpkgs input: branch,
    rev, narHash and the commit's UTC date."""
    import datetime
    node = lock["nodes"]["nixpkgs"]
    locked, original = node["locked"], node["original"]
    date = datetime.datetime.fromtimestamp(locked["lastModified"], datetime.timezone.utc).date().isoformat()
    return {"branch": original["ref"], "rev": locked["rev"], "narHash": locked["narHash"], "date": date}


def templates_from_vars(old, lock):
    """site/templates.yaml's data for what VM template_vm_id runs today: one
    template named after flake.lock's release (nixos-2605), pinned to it."""
    pin = pin_from_lock(lock)
    release = pin["branch"].removeprefix("nixos-")
    name = "nixos-" + release.replace(".", "")
    template = {"release": release, "nixpkgs": pin, "vm_id": int(old["template_vm_id"])}
    if old.get("template_vm_name") and old["template_vm_name"] != name:
        template["vm_name"] = old["template_vm_name"]
    return {"default": name, "templates": {name: template}}


def merge(defaults, site):
    """defaults overridden by site, key by key and one level down.
    Returns (values, sources), sources saying "default" or "site" per key
    (template_build.address and the like for the level below)."""
    values, sources = {}, {}
    for key in sorted(set(defaults) | set(site)):
        low, high = defaults.get(key), site.get(key)
        if isinstance(low, dict) or isinstance(high, dict):
            low, high = low if isinstance(low, dict) else {}, high if isinstance(high, dict) else {}
            values[key] = {**low, **high}
            for sub in values[key]:
                sources[f"{key}.{sub}"] = "site" if sub in high else "default"
        else:
            values[key] = high if key in site else low
            sources[key] = "site" if key in site else "default"
    return values, sources


def legacy(values, template):
    """The old variable names (proxmox/vars.yaml's) from merged values and
    the default template's {vm_id, vm_name}, until F5.6."""
    old = {name: values[new] for new, name in VARS_NAMES.items() if new in values}
    build = values.get("template_build") or {}
    for new, name in TEMPLATE_BUILD_NAMES.items():
        if new in build:
            old[name] = build[new]
    if "network_nameserver" not in old and "network_gateway" in old:
        old["network_nameserver"] = old["network_gateway"]
    if template.get("vm_id") is not None:
        old["template_vm_id"] = template["vm_id"]
    if template.get("vm_name"):
        old["template_vm_name"] = template["vm_name"]
    return old


def _default_template(templates):
    """The default template's {vm_id, vm_name} from site/templates.yaml's data."""
    if not isinstance(templates, dict):
        return {}
    name = templates.get("default")
    entry = (templates.get("templates") or {}).get(name) if isinstance(templates.get("templates"), dict) else None
    if not isinstance(entry, dict):
        return {}
    return {"vm_id": entry.get("vm_id"), "vm_name": entry.get("vm_name") or name}


def _parse(text, label):
    """(data, error) from a file's text, naming it by label."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return None, f"{label} isn't valid YAML: {e}"
    return ({} if data is None else data), None


TEMPLATES_SCHEMA_FILE = os.path.join("proxmox", "schema", "site-templates.json")


def _schema(code_files, name):
    """A schema from code_files, else from the loader's own checkout."""
    path = os.path.join(code_files, name)
    with open(path if os.path.isfile(path) else os.path.join(OWN_ROOT, name)) as f:
        return json.load(f)


def load_texts(code_root, texts, site_label=""):
    """The merged settings from the site files' texts: {values, sources,
    errors, legacy, files}.

    texts: {"proxmox.yaml": text or None, "templates.yaml": text or None},
    the files in site/, such as a commit's (a release's) or a folder's.
    Without site/proxmox.yaml, the code's proxmox/vars.yaml is the site
    layer until F5.6. site_label: where site/ is, for files.
    """
    errors = []
    code_files = code_root if os.path.isfile(os.path.join(code_root, DEFAULTS_FILE)) else OWN_ROOT
    defaults_path = os.path.join(code_files, DEFAULTS_FILE)
    defaults, error = _read_yaml(defaults_path)
    if error:
        return {"values": {}, "sources": {}, "errors": [error], "legacy": {}, "templates": None, "files": {}}
    schema, templates_schema = (_schema(code_files, name) for name in (SCHEMA_FILE, TEMPLATES_SCHEMA_FILE))

    site_text, templates_text = texts.get("proxmox.yaml"), texts.get("templates.yaml")
    site_path = os.path.join(site_label, SITE_FILE) if site_label else SITE_FILE
    templates_path = os.path.join(site_label, TEMPLATES_FILE) if site_label else TEMPLATES_FILE
    shown = SITE_FILE
    template, templates = {}, None
    if site_text is not None:
        site, error = _parse(site_text, SITE_FILE)
        if error:
            errors.append(error)
            site = {}
        elif not isinstance(site, dict):
            errors.append(f"{SITE_FILE} must be a mapping of settings.")
            site = {}
        if templates_text is not None:
            templates, error = _parse(templates_text, TEMPLATES_FILE)
            if error:
                errors.append(error)
            else:
                errors += schema_problems(templates_schema, templates, f"{TEMPLATES_FILE}:")
                template = _default_template(templates)
                if not template and isinstance(templates, dict) and "default" in templates:
                    errors.append(f"{TEMPLATES_FILE}: default must name one of its templates.")
        else:
            templates_path = None
            errors.append(f"{TEMPLATES_FILE} is missing: with {SITE_FILE}, the templates are there "
                          "too. scripts/site-settings-init writes both.")
    else:
        # Until F5.6: today's vars.yaml in the code is the site layer.
        site_path = os.path.join(code_root, VARS_FILE)
        templates_path = None
        if not os.path.isfile(site_path):
            missing = os.path.join(site_label or "<the network folder>", SITE_FILE)
            return {"values": {}, "sources": {}, "legacy": {}, "templates": None, "files": {"defaults": defaults_path},
                    "errors": [f"{missing} is missing. scripts/site-settings-init writes it from "
                               "proxmox/vars.yaml, or install-home-core.sh from its questions."]}
        old, error = _read_yaml(site_path)
        if error:
            return {"values": {}, "sources": {}, "errors": [error], "legacy": {}, "templates": None, "files": {}}
        site, template = _from_vars(old)
        shown = VARS_FILE
        # The templates block site-settings-init would write, so templates
        # can be resolved before site/templates.yaml exists.
        lock_path = os.path.join(code_files, "flake.lock")
        if template.get("vm_id") is not None and os.path.isfile(lock_path):
            with open(lock_path) as f:
                templates = templates_from_vars(old, json.load(f))

    values, sources = merge(defaults, site)
    errors += schema_problems(schema, values, f"{shown}:")
    build = values.get("template_build")
    if isinstance(build, dict) and build.get("gateway") and not build.get("nameserver"):
        # The DNS server during a build is the gateway unless the site says otherwise.
        build["nameserver"] = build["gateway"]
        sources["template_build.nameserver"] = "default"
    if shown == VARS_FILE:
        sources = {k: ("vars.yaml" if v == "site" else v) for k, v in sources.items()}
    return {"values": values, "sources": sources, "errors": errors, "legacy": legacy(values, template),
            "templates": templates if isinstance(templates, dict) else None,
            "files": {"defaults": defaults_path, "site": site_path, "templates": templates_path}}


def load(code_root, site_dir):
    """The merged settings from the site files in site_dir (the folder of
    network files): load_texts with what is there. files says which files
    were read: {defaults, site, templates}, site being proxmox/vars.yaml
    during the fallback, and templates None when it wasn't read."""
    texts = {}
    for name in ("proxmox.yaml", "templates.yaml"):
        path = os.path.join(site_dir, "site", name) if site_dir else ""
        if path and os.path.isfile(path):
            try:
                with open(path) as f:
                    texts[name] = f.read()
            except OSError as e:
                return {"values": {}, "sources": {}, "legacy": {}, "templates": None, "files": {},
                        "errors": [f"{path} can't be read: {e.strerror}."]}
    return load_texts(code_root, texts, site_dir)


def nixlab_settings(code_root, site_dir):
    """Ansible filter: load(code_root, site_dir)."""
    return load(os.path.realpath(code_root), os.path.realpath(site_dir) if site_dir else "")


def template_ids(loaded):
    """Every declared template's VM ID, sorted."""
    templates = (loaded.get("templates") or {}).get("templates") or {}
    return sorted(t["vm_id"] for t in templates.values() if isinstance(t, dict) and isinstance(t.get("vm_id"), int))


def site_dir(code_root, environ=os.environ):
    """The folder of network files (and site/) the playbooks read, found as
    roles/network_config does: the release the web UI selected, else
    $NIXLAB_NETWORKS_DIR (relative to code_root), else networks/."""
    selected = os.path.join(code_root, "releases", "selected")
    if os.path.exists(selected):
        return selected
    chosen = environ.get("NIXLAB_NETWORKS_DIR")
    return os.path.join(code_root, chosen) if chosen else os.path.join(code_root, "networks")


def installer_env(loaded):
    """The template build's address for the installer ISO, as shell lines
    that export NIXOS_INSTALLER_ADDRESS, _PREFIX_LENGTH, _GATEWAY and
    _NAMESERVER (installer/configuration.nix reads them)."""
    old = loaded["legacy"]
    values = {"NIXOS_INSTALLER_ADDRESS": old.get("template_ip"),
              "NIXOS_INSTALLER_PREFIX_LENGTH": old.get("network_prefix_length"),
              "NIXOS_INSTALLER_GATEWAY": old.get("network_gateway"),
              "NIXOS_INSTALLER_NAMESERVER": old.get("network_nameserver")}
    return "".join(f"export {k}={v}\n" for k, v in values.items())


def main(argv, environ=os.environ):
    """python3 plugins/filter/nixlab_settings.py installer-env [<network folder>]
    prints the installer's address settings as shell exports (bootstrap.sh
    evaluates them). Problems go to stderr, with status 1."""
    import sys
    if len(argv) not in (2, 3) or argv[1] != "installer-env":
        print("usage: nixlab_settings.py installer-env [<network folder>]", file=sys.stderr)
        return 2
    code_root = OWN_ROOT
    folder = argv[2] if len(argv) == 3 else site_dir(code_root, environ)
    loaded = load(code_root, os.path.realpath(folder))
    if loaded["errors"]:
        print("The settings have problems:\n  " + "\n  ".join(loaded["errors"]), file=sys.stderr)
        return 1
    sys.stdout.write(installer_env(loaded))
    return 0


class FilterModule:
    def filters(self):
        return {"nixlab_settings": nixlab_settings, "nixlab_template_ids": template_ids}


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
