"""NixOS templates: resolving one with every layer, comparing releases, the
end-of-life rule and the checks on the templates themselves
(docs/plans/NIXOS-TEMPLATES.md, 3.1, 3.3 and 3.7). The playbooks, the
validator and the UI share this one copy.

    nixlab_template(settings, name=None)  a template with the site's and the
                                          code's defaults filled in
    template_errors(templates, host_vm_ids, host_vm_names, scratch_vm_ids)
    release_steps(older, newer)           how many releases a move crosses
    release_eol(release, override=None)   when a release stops getting fixes

settings: what nixlab_settings returns ({values, templates, ...}).
"""

import datetime
import re

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
RELEASE_RE = re.compile(r"^([0-9]{2})\.(05|11)$")
# A template's build and first-clone settings, overriding the site's
# values (site/proxmox.yaml, then proxmox/defaults.yaml).
BUILD_KEYS = ("cores", "memory_mb", "disk_size_gb", "disk_storage", "cloudinit_storage", "cpu_type")


class TemplateError(ValueError):
    """A template that isn't declared, or settings without templates."""


def release_key(release):
    """A release's place in order: "26.05" -> 52, "26.11" -> 53. Raises
    ValueError for anything that isn't YY.05 or YY.11."""
    match = RELEASE_RE.match(str(release))
    if not match:
        raise ValueError(f"'{release}' isn't a NixOS release (YY.05 or YY.11).")
    return int(match.group(1)) * 2 + (0 if match.group(2) == "05" else 1)


def release_steps(older, newer):
    """How many releases a move from older to newer crosses: 1 for the
    next release, 0 for the same, negative for a move backwards."""
    return release_key(newer) - release_key(older)


def release_eol(release, override=None):
    """The date a release stops getting security fixes, as YYYY-MM-DD:
    override when given, else the rule. A YY.05 release ends on 31 December
    of that year, a YY.11 one on 30 June of the next. The real date has
    varied by a few weeks, so the UI calls this the expected end of life."""
    if override:
        return str(override)
    match = RELEASE_RE.match(str(release))
    if not match:
        raise ValueError(f"'{release}' isn't a NixOS release (YY.05 or YY.11).")
    year = 2000 + int(match.group(1))
    return f"{year}-12-31" if match.group(2) == "05" else f"{year + 1}-06-30"


def release_eol_days(release, today, override=None):
    """Days from today (a date) until the release's end of life; negative
    once it has passed."""
    end = datetime.date.fromisoformat(release_eol(release, override))
    return (end - today).days


def resolve(templates, values, name=None):
    """The template called name (the default when None), with every layer
    merged in: {name, release, nixpkgs, vm_id, vm_name, eol, cores,
    memory_mb, disk_size_gb, disk_storage, cloudinit_storage, cpu_type}.
    templates: site/templates.yaml's data. values: the merged site and
    default settings. Raises TemplateError for a name that isn't declared."""
    if not isinstance(templates, dict) or not isinstance(templates.get("templates"), dict):
        raise TemplateError("There are no templates: site/templates.yaml is missing or empty.")
    declared = templates["templates"]
    name = name or templates.get("default")
    entry = declared.get(name)
    if not isinstance(entry, dict):
        raise TemplateError(f"There is no template '{name}'. Declared: {', '.join(sorted(declared)) or 'none'}.")
    out = {"name": name, "release": entry.get("release"), "nixpkgs": dict(entry.get("nixpkgs") or {}),
           "vm_id": entry.get("vm_id"), "vm_name": entry.get("vm_name") or name}
    for key in BUILD_KEYS:
        out[key] = entry[key] if key in entry else values.get(key)
    try:
        out["eol"] = release_eol(out["release"], entry.get("eol"))
    except ValueError:
        out["eol"] = entry.get("eol")
    return out


def nixlab_template(settings, name=None):
    """Ansible filter: resolve() from nixlab_settings' result."""
    return resolve(settings.get("templates"), settings.get("values") or {}, name)


def template_names(settings):
    """The declared templates' names, sorted, and the default's."""
    templates = settings.get("templates") or {}
    return sorted((templates.get("templates") or {})), templates.get("default")


def scratch_errors(scratch_vm_ids):
    """The scratch IDs must differ from each other. scratch_vm_ids:
    {setting name: VM ID}, such as {"template_build_vm_id": 998}."""
    seen, errors = {}, []
    for key, vm_id in sorted(dict(scratch_vm_ids).items()):
        if not isinstance(vm_id, int):
            continue
        if vm_id in seen:
            errors.append(f"site/proxmox.yaml: {seen[vm_id]} and {key} are both {vm_id}; "
                          "a template build and its check need two VMs.")
        seen.setdefault(vm_id, key)
    return errors


def template_errors(templates, host_vm_ids=(), host_vm_names=(), scratch_vm_ids=()):
    """What's wrong with site/templates.yaml's data beyond its schema, as
    messages: names, the default, VM IDs and names unique among templates,
    and no template on a host's VM ID or name, or on a scratch ID.
    host_vm_ids, host_vm_names: {vm_id or name: host ID} of every host in
    the network files. scratch_vm_ids: {setting name: VM ID}."""
    where = "site/templates.yaml"
    if not isinstance(templates, dict) or not isinstance(templates.get("templates"), dict):
        return [f"{where}: templates must be a mapping of templates by name."]
    declared = templates["templates"]
    errors = []
    scratch = {v: k for k, v in sorted(dict(scratch_vm_ids).items(), reverse=True) if isinstance(v, int)}
    if templates.get("default") not in declared:
        errors.append(f"{where}: default '{templates.get('default')}' isn't one of its templates "
                      f"({', '.join(sorted(declared)) or 'none'}).")
    ids, names = {}, {}
    host_ids = {int(k): v for k, v in dict(host_vm_ids).items()}
    host_names = dict(host_vm_names)
    for name, entry in sorted(declared.items()):
        if not NAME_RE.match(str(name)):
            errors.append(f"{where}: template name '{name}' must be lower case letters, digits and '-'.")
        if not isinstance(entry, dict):
            continue
        try:
            release_key(entry.get("release"))
        except ValueError as e:
            errors.append(f"{where}: {name}: {e}")
        branch = (entry.get("nixpkgs") or {}).get("branch")
        if branch and entry.get("release") and branch != f"nixos-{entry['release']}":
            errors.append(f"{where}: {name}: nixpkgs.branch {branch} isn't release {entry['release']}'s "
                          f"(nixos-{entry['release']}).")
        vm_id, vm_name = entry.get("vm_id"), entry.get("vm_name") or name
        if isinstance(vm_id, int):
            if vm_id in ids:
                errors.append(f"{where}: {name} and {ids[vm_id]} have the same vm_id {vm_id}.")
            ids[vm_id] = name
            if vm_id in host_ids:
                errors.append(f"{where}: {name}'s vm_id {vm_id} is host {host_ids[vm_id]}'s.")
            if vm_id in scratch:
                errors.append(f"{where}: {name}'s vm_id {vm_id} is the scratch ID {scratch[vm_id]} "
                              "(site/proxmox.yaml), which builds and checks reuse.")
        if vm_name in names:
            errors.append(f"{where}: {name} and {names[vm_name]} have the same VM name {vm_name}.")
        names[vm_name] = name
        if vm_name in host_names:
            errors.append(f"{where}: {name}'s VM name {vm_name} is host {host_names[vm_name]}'s.")
    return errors


# The release every VM built before state-version.nix existed was
# installed with (docs/plans/NIXOS-TEMPLATES.md, 3.4; phase 0 confirmed it).
LEGACY_STATE_VERSION = "26.05"


def state_version_nix(release):
    """The text of /etc/nixos/state-version.nix for release, which
    common.nix imports. Written once, never overwritten."""
    release_key(release)
    return ("# The NixOS release this machine was first installed with. Written once\n"
            "# (roles/nixos_base/tasks/state-version.yml) and never changed: it decides\n"
            "# data formats, such as the PostgreSQL major version, not what the VM runs.\n"
            f'{{ system.stateVersion = "{release}"; }}\n')


def state_version_action(exists, nixos_version=""):
    """What to do about /etc/nixos/state-version.nix: {action, value,
    message}. action is "keep" when it exists; "write" (value: the
    release) when it's missing on a VM running LEGACY_STATE_VERSION, the
    only release a VM from before the file can have been installed with;
    else "stop", since guessing could change data formats."""
    if exists:
        return {"action": "keep", "value": "", "message": ""}
    release = ".".join(str(nixos_version or "").split(".")[:2])
    if release == LEGACY_STATE_VERSION:
        return {"action": "write", "value": LEGACY_STATE_VERSION, "message": ""}
    return {"action": "stop", "value": "",
            "message": f"/etc/nixos/state-version.nix is missing and the VM runs NixOS "
                       f"'{nixos_version or 'unknown'}', not {LEGACY_STATE_VERSION}, so its stateVersion "
                       "can't be known. Find the release it was first installed with (nixos-option "
                       "system.stateVersion under the old configuration) and write the file by hand, "
                       "then deploy again. Nothing was changed."}


def template_env(template):
    """A resolved template as shell lines exporting NIXLAB_TEMPLATE_NAME,
    _RELEASE, _VM_ID, _REV and _NARHASH (bootstrap.sh evaluates them)."""
    pin = template.get("nixpkgs") or {}
    values = {"NIXLAB_TEMPLATE_NAME": template["name"], "NIXLAB_TEMPLATE_RELEASE": template.get("release"),
              "NIXLAB_TEMPLATE_VM_ID": template.get("vm_id"), "NIXLAB_TEMPLATE_REV": pin.get("rev"),
              "NIXLAB_TEMPLATE_NARHASH": pin.get("narHash")}
    return "".join(f"export {k}={v}\n" for k, v in values.items())


def main(argv, environ=None):
    """python3 plugins/filter/nixos_templates.py template-env [<name>] prints
    the template (the default when no name is given) as shell exports, from
    the settings the playbooks read. Problems go to stderr, with status 1."""
    import os
    import sys
    environ = os.environ if environ is None else environ
    if len(argv) not in (2, 3) or argv[1] != "template-env":
        print("usage: nixos_templates.py template-env [<name>]", file=sys.stderr)
        return 2
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import nixlab_settings
    root = nixlab_settings.OWN_ROOT
    loaded = nixlab_settings.load(root, os.path.realpath(nixlab_settings.site_dir(root, environ)))
    if loaded["errors"]:
        print("The settings have problems:\n  " + "\n  ".join(loaded["errors"]), file=sys.stderr)
        return 1
    try:
        template = nixlab_template(loaded, argv[2] if len(argv) == 3 else None)
    except TemplateError as e:
        print(str(e), file=sys.stderr)
        return 1
    if not (template.get("nixpkgs") or {}).get("rev"):
        print(f"Template {template['name']} has no nixpkgs pin.", file=sys.stderr)
        return 1
    sys.stdout.write(template_env(template))
    return 0


class FilterModule:
    def filters(self):
        return {"nixlab_template": nixlab_template, "template_errors": template_errors,
                "scratch_errors": scratch_errors,
                "state_version_nix": state_version_nix, "state_version_action": state_version_action,
                "release_steps": release_steps, "release_eol": release_eol}


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
