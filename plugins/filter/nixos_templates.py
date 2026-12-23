"""NixOS templates: resolving one with every layer, comparing releases, the
end-of-life rule and the checks on the templates themselves
(docs/plans/completed/NIXOS-TEMPLATES.md, 3.1, 3.3 and 3.7). The playbooks, the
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


# Freshness (docs/plans/completed/NIXOS-TEMPLATES.md, 3.10, decision 11): a pin
# behind its branch for more than this many days, and a release within
# this many days of its end of life, need attention.
FRESH_BEHIND_DAYS = 14
EOL_WARN_DAYS = 60


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def template_freshness(template, today, compare=None, hosts=(), newer=None):
    """How current a template is, and why it needs attention, if it does.

    template: resolve()'s result. today: a date. compare: what GitHub's
    comparison of the pin with its branch gave ({ahead_by, behind_since,
    url, checked, error}), or None when not known. hosts: the hosts on it,
    [{name, rev}], rev from each VM's notes. newer: the name of a template
    of a newer release, for the end of life message.

    Returns {pin_date, pin_age_days, ahead_by, days_behind, compare_url,
    checked, error, eol, eol_days, hosts_behind, attention, reasons}."""
    pin = template.get("nixpkgs") or {}
    branch = pin.get("branch") or f"nixos-{template.get('release')}"
    pin_date = _date(pin.get("date"))
    out = {"pin_date": pin.get("date"), "pin_age_days": (today - pin_date).days if pin_date else None,
           "ahead_by": None, "days_behind": None, "compare_url": None, "checked": None, "error": None,
           "eol": None, "eol_days": None, "hosts_behind": [], "reasons": []}
    compare = compare or {}
    out.update({k: compare.get(k) for k in ("checked", "error")})
    out["compare_url"] = compare.get("url")
    if compare.get("ahead_by") is not None:
        out["ahead_by"] = int(compare["ahead_by"])
        if out["ahead_by"] > 0:
            since = _date(compare.get("behind_since")) or pin_date
            out["days_behind"] = (today - since).days if since else None
            if out["days_behind"] is not None and out["days_behind"] > FRESH_BEHIND_DAYS:
                out["reasons"].append(f"{out['ahead_by']} commit{'s' if out['ahead_by'] != 1 else ''} on {branch} "
                                      f"since its pin, for {out['days_behind']} days: update its pin.")
    try:
        out["eol"] = release_eol(template.get("release"), template.get("eol"))
        out["eol_days"] = release_eol_days(template.get("release"), today, template.get("eol"))
    except ValueError:
        pass
    if out["eol_days"] is not None and out["eol_days"] <= EOL_WARN_DAYS:
        when = (f"ended {-out['eol_days']} days ago, on {out['eol']}" if out["eol_days"] < 0 else
                f"is expected to end on {out['eol']}, in {out['eol_days']} days")
        then = f"; move its hosts to {newer}" if newer else "; declare a template for the next release"
        out["reasons"].append(f"NixOS {template.get('release')}'s support {when}{then}.")
    out["hosts_behind"] = sorted(h["name"] for h in hosts or [] if h.get("rev") != pin.get("rev"))
    if out["hosts_behind"]:
        out["reasons"].append(f"Not on its pin: {', '.join(out['hosts_behind'])}.")
    out["attention"] = bool(out["reasons"])
    return out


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


def nixlab_template_of(name, settings):
    """nixlab_template with the name first, for map()."""
    return nixlab_template(settings, name)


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
# installed with (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4; phase 0 confirmed it).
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


STATE_VERSION_RE = re.compile(r'system\.stateVersion\s*=\s*"([^"]*)"')


def state_version_problem(text, nixos_version):
    """What verify says about a VM's state-version.nix (its text, or None
    when missing) and nixos-version, or "" when nothing is wrong. Its
    stateVersion can't be newer than the release it runs: that can only
    mean the file was edited (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4)."""
    if text is None:
        return "/etc/nixos/state-version.nix is missing; the next deploy writes it."
    match = STATE_VERSION_RE.search(text)
    if not match:
        return "/etc/nixos/state-version.nix doesn't set system.stateVersion."
    value, runs = match.group(1), _release_of(nixos_version)
    try:
        newer = release_key(value) > release_key(runs)
    except ValueError:
        return f"stateVersion '{value}' or the release '{runs}' isn't a NixOS release."
    if newer:
        return (f"stateVersion {value} is newer than the release it runs, {runs}: state-version.nix was edited. "
                "Put back the release the machine was first installed with; never raise it.")
    return ""


def _release_of(nixos_version):
    """"26.05" from nixos-version's "26.05.20260918.cf9d2fb (Yarara)"."""
    return ".".join(str(nixos_version or "").split(".")[:2])


def template_deploy_action(recorded, wanted, nixos_version="", new_clone=False):
    """What a deploy does with a host, from what its VM runs and the pin of
    the template its file resolves to (docs/plans/completed/NIXOS-TEMPLATES.md, 3.6).

    recorded: /etc/nixos/nixpkgs.json on the VM ({template, release, rev,
    narHash, date}), or {} when it has none. wanted: the resolved template
    (resolve()). nixos_version: nixos-version on the VM, read when there's
    no record. new_clone: the VM was cloned by this run.

    Returns {action, reason, message}. action is one of
      deploy  as today: same release and revision
      retag   as today, then the tag and notes name the new template: same
              pin under another template's name
      pin     a new clone's first deploy: write nixpkgs.json from the template
      adopt   a VM from before the record, on the template's release: tag
              and note it, leave its nixpkgs alone
      stop    fail this host, unchanged. reason: "older" (an update within
              the release: -e nixos_update=true), "newer" (the VM is ahead of
              the pin), "release" (another release: a move), "adopt" (no
              record and another release), "unknown" (no record and no
              release to compare)
    """
    name = wanted.get("name")
    release = str(wanted.get("release") or "")
    pin = wanted.get("nixpkgs") or {}
    recorded = recorded or {}

    def stop(reason, message):
        return {"action": "stop", "reason": reason, "message": message + " Nothing was changed."}

    if not recorded.get("release"):
        runs = _release_of(nixos_version)
        if not runs:
            return stop("unknown", f"The VM has no /etc/nixos/nixpkgs.json and its NixOS release can't be read "
                                   f"('{nixos_version}').")
        if runs != release:
            return stop("adopt", f"The VM runs NixOS {runs} and has no record of its template, but its file asks "
                                 f"for {name} ({release}). Adopt it on a {runs} template first: set template: to "
                                 f"one on {runs}, deploy, then move it (move-template.yaml).")
        if new_clone:
            return {"action": "pin", "reason": "", "message": f"Pinning the new VM to {name} ({release}, "
                                                              f"{str(pin.get('rev', ''))[:7]})."}
        return {"action": "adopt", "reason": "", "message": f"Adopting the VM as {name}: it runs {runs}. Its "
                                                            "nixpkgs is left as it is until it is pinned "
                                                            "(-e nixos_update=true)."}
    if str(recorded["release"]) != release:
        try:
            backwards = release_steps(recorded["release"], release) < 0
        except ValueError:
            backwards = False
        if backwards:
            return stop("release", f"The VM runs {recorded['release']}, newer than {name} ({release}). Releases "
                                   "only go forward; choose a template on its release or later.")
        return stop("release", f"The VM runs {recorded['release']} ({recorded.get('template')}), and its file asks "
                               f"for {name} ({release}). That is a template move: run move-template.yaml.")
    if recorded.get("rev") == pin.get("rev"):
        if recorded.get("template") != name:
            return {"action": "retag", "reason": "", "message": f"Same pin as {recorded.get('template')}; the VM is "
                                                                f"now recorded as {name}."}
        return {"action": "deploy", "reason": "", "message": ""}
    have, want = str(recorded.get("date") or ""), str(pin.get("date") or "")
    if have and want and have > want:
        return stop("newer", f"The VM runs {release} at {str(recorded.get('rev'))[:7]} ({have}), newer than "
                             f"{name}'s pin ({str(pin.get('rev', ''))[:7]}, {want}). A revision never moves back: "
                             "update the template's pin, or choose another template.")
    return stop("older", f"The VM runs {release} at {str(recorded.get('rev'))[:7]} ({have or 'unknown date'}), and "
                         f"{name} is pinned to {str(pin.get('rev', ''))[:7]} ({want}). Updating is its own run: "
                         "deploy with -e nixos_update=true.")


def move_plan(recorded, wanted, nixos_version="", update=False, skip_release_check=False):
    """What a move-template.yaml run does to a host (docs/plans/NIXOS-
    TEMPLATES.md, 4.3, preflight), from what its VM records it runs and the
    template its file now resolves to. Decides from the VM, not its notes.

    recorded: /etc/nixos/nixpkgs.json on the VM, or {} when it has none
    (an adopted host on its channel). wanted: the resolved template.
    nixos_version: nixos-version on the VM. update: -e nixos_update=true, a
    move to the same release. skip_release_check: the host's own setting.

    Returns {kind, from_template, from_release, from_rev, to_template,
    to_release, errors}; from_rev is "" for a host on its channel. kind is "move" (another release), "update" (a newer pin on
    the same release), "pin" (an adopted host pinned to its template's
    revision, section 5), or "" when errors say why the run refuses.
    """
    name = wanted.get("name")
    release = str(wanted.get("release") or "")
    pin = wanted.get("nixpkgs") or {}
    recorded = recorded or {}
    out = {"kind": "", "from_template": recorded.get("template") or "", "to_template": name,
           "from_release": str(recorded.get("release") or _release_of(nixos_version)), "to_release": release,
           "from_rev": str(recorded.get("rev") or ""), "errors": []}
    runs = out["from_release"]

    def refuse(message):
        out["errors"].append(message)
        return out

    if not runs or not RELEASE_RE.match(runs):
        return refuse(f"The VM's NixOS release can't be read ('{nixos_version}'), so a move can't be judged.")
    try:
        steps = release_steps(runs, release)
    except ValueError as err:
        return refuse(str(err))

    if not recorded.get("release"):
        # An adopted host: pinned on its own release first (section 5).
        if steps != 0:
            return refuse(f"The VM runs NixOS {runs} on its channel, with no record of a template. Pin it on a "
                          f"{runs} template first (-e nixos_update=true with template: set to one), then move it "
                          f"to {name}.")
        if not update:
            return refuse(f"The VM runs NixOS {runs} on its channel and its file asks for {name} ({release}): "
                          "nothing to move. Pinning it to the template's revision is -e nixos_update=true.")
        out["kind"] = "pin"
        return out

    if steps == 0:
        if not update:
            return refuse(f"The VM already runs {release} ({recorded.get('template')}), the release of {name}: "
                          "that isn't a move. For a newer pin on the same release, run with -e nixos_update=true; "
                          "to move, set template: to a template on a later release first.")
        if recorded.get("rev") == pin.get("rev"):
            return refuse(f"The VM already runs {name}'s pin ({str(pin.get('rev', ''))[:7]}): nothing to update.")
        have, want = str(recorded.get("date") or ""), str(pin.get("date") or "")
        if have and want and have > want:
            return refuse(f"The VM runs {str(recorded.get('rev'))[:7]} ({have}), newer than {name}'s pin "
                          f"({str(pin.get('rev', ''))[:7]}, {want}). A revision never moves back.")
        out["kind"] = "update"
        return out

    if update:
        return refuse(f"The VM runs {runs} and its file asks for {name} ({release}): that is a move to another "
                      "release, not an update. Run without -e nixos_update=true.")
    if steps < 0:
        return refuse(f"The VM runs {runs}, newer than {name} ({release}). Releases only go forward: NixOS "
                      "doesn't support going back once services have moved their data.")
    if steps > 1 and not skip_release_check:
        return refuse(f"Moving from {runs} to {release} skips a release. NixOS keeps renamed options for about one "
                      "release, and services only promise migrations from the previous one: move through each "
                      "release in turn, or set skip_release_check: true on the host.")
    out["kind"] = "move"
    return out


# Proxmox's snapshot names: a letter, then letters, digits, - and _, up
# to 40 characters in all.
SNAPSHOT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,39}$")
MOVE_SNAPSHOT_PREFIX = "nixlab-pre-"


def move_snapshot_name(template_name, stamp):
    """The snapshot a move takes first: nixlab-pre-<template>-<stamp>, stamp
    being the UTC time as YYYYMMDDHHMM. The template's name is shortened to
    fit Proxmox's 40 characters."""
    stamp = str(stamp)
    if not re.match(r"^[0-9]{12}$", stamp):
        raise TemplateError(f"'{stamp}' isn't a time as YYYYMMDDHHMM.")
    room = 40 - len(MOVE_SNAPSHOT_PREFIX) - 1 - len(stamp)
    name = f"{MOVE_SNAPSHOT_PREFIX}{str(template_name)[:room].rstrip('-')}-{stamp}"
    if not SNAPSHOT_NAME_RE.match(name):
        raise TemplateError(f"'{name}' isn't a name Proxmox takes for a snapshot.")
    return name


# A move snapshot older than this many days is flagged: on LVM-thin it
# costs pool space as the VM writes (decision 8).
SNAPSHOT_OLD_DAYS = 14


def move_snapshots(listings, now, snapshot=None, older_than_days=None, host=None):
    """The move snapshots (nixlab-pre-*) in Proxmox snapshot listings, oldest
    first, optionally only one by name, those older than a number of days,
    or one host's. Never anything else: other snapshots are someone else's.

    listings: [{"vmid", "host", "snapshots": GET .../qemu/<vmid>/snapshot's
    data}]. now: seconds since the epoch. Returns [{"vmid", "host", "name",
    "taken" (epoch seconds), "age_days", "old", "description"}]."""
    out = []
    for listing in listings or []:
        if host is not None and listing.get("host") != host:
            continue
        for snap in listing.get("snapshots") or []:
            name = str(snap.get("name") or "")
            if not name.startswith(MOVE_SNAPSHOT_PREFIX):
                continue
            if snapshot is not None and name != snapshot:
                continue
            taken = int(snap.get("snaptime") or 0)
            age = max(0.0, (float(now) - taken) / 86400) if taken else None
            if older_than_days is not None and (age is None or age < float(older_than_days)):
                continue
            out.append({"vmid": int(listing["vmid"]), "host": listing.get("host"), "name": name, "taken": taken,
                        "age_days": round(age, 1) if age is not None else None,
                        "old": age is not None and age > SNAPSHOT_OLD_DAYS,
                        "description": str(snap.get("description") or "").strip()})
    return sorted(out, key=lambda s: (s["taken"], s["vmid"], s["name"]))


def move_snapshot_hosts(hosts, vms, host=None):
    """The declared hosts ({name, vm_id}) whose VM exists with that ID and
    that name, or only the one named host. vms: proxmox_vm_info's VMs."""
    existing = {(int(v["vmid"]), v.get("name")) for v in vms or []}
    return [h for h in hosts or [] if (host is None or h.get("name") == host)
            and (int(h.get("vm_id") or -1), h.get("name")) in existing]


def move_snapshot_listings(results):
    """move_snapshots' listings from a uri loop over hosts ({name, vm_id})
    that read each VM's GET .../qemu/<vmid>/snapshot."""
    return [{"vmid": r["item"]["vm_id"], "host": r["item"]["name"],
             "snapshots": ((r.get("json") or {}).get("data") or [])} for r in results or []]


# Proxmox storage types whose disks can be snapshotted in place
# (decision 5). Directory storage can't, for raw disks: a move then stops.
SNAPSHOT_STORAGE_TYPES = {"lvmthin", "zfspool", "rbd"}
DISK_KEY_RE = re.compile(r"^(scsi|virtio|sata|ide)\d+$|^(efidisk|tpmstate)0$")
SIZE_RE = re.compile(r"(?:^|,)size=(\d+(?:\.\d+)?)([KMGT]?)(?:,|$)")


def vm_disks(config):
    """A VM's disks from its Proxmox configuration: [{key, storage, volume,
    size_gb}], leaving out CD-ROMs and cloud-init drives."""
    disks = []
    for key, value in sorted((config or {}).items()):
        if not DISK_KEY_RE.match(key) or not isinstance(value, str):
            continue
        if "media=cdrom" in value or "cloudinit" in value or value.startswith("none"):
            continue
        volume = value.split(",")[0]
        if ":" not in volume:
            continue
        size = SIZE_RE.search(value)
        gb = 0.0
        if size:
            factor = {"K": 1 / 2 ** 20, "M": 1 / 2 ** 10, "G": 1, "T": 2 ** 10, "": 1 / 2 ** 30}[size.group(2)]
            gb = float(size.group(1)) * factor
        disks.append({"key": key, "storage": volume.split(":")[0], "volume": volume, "size_gb": gb})
    return disks


def move_disk_problems(config, storages):
    """Why a VM's disks can't be snapshotted for a move, or []. storages:
    Proxmox's GET /nodes/<node>/storage list ({storage, type, avail}).
    Every disk must be on storage that can snapshot, and each such storage
    must have room for a full copy of the VM's disks on it: a snapshot
    grows as the VM rewrites its disks, and a release move rewrites much
    of /nix, so the pool can never fill because of it."""
    by_name = {s.get("storage"): s for s in storages or []}
    problems, need = [], {}
    for disk in vm_disks(config):
        storage = by_name.get(disk["storage"])
        if storage is None:
            problems.append(f"{disk['key']} is on storage {disk['storage']}, which Proxmox doesn't list on this node.")
            continue
        if storage.get("type") not in SNAPSHOT_STORAGE_TYPES:
            problems.append(f"{disk['key']} ({disk['volume']}) is on {storage.get('type')} storage "
                            f"{disk['storage']}, which can't snapshot it. A move needs LVM-thin, ZFS or Ceph; "
                            "back the VM up (vzdump) and move it by hand instead.")
            continue
        need[disk["storage"]] = need.get(disk["storage"], 0) + disk["size_gb"]
    for name, gb in sorted(need.items()):
        avail = (by_name[name].get("avail") or 0) / 2 ** 30
        if avail < gb:
            problems.append(f"Storage {name} has {avail:.1f} GiB free; the snapshot needs room for the VM's "
                            f"{gb:.0f} GiB of disks there. Free some space first.")
    if not vm_disks(config):
        problems.append("The VM has no disks Proxmox can snapshot.")
    return problems


def nixpkgs_record(template):
    """/etc/nixos/nixpkgs.json for a VM pinned to template: {template,
    release, rev, narHash, date} (docs/plans/completed/NIXOS-TEMPLATES.md, 3.4).
    common.nix pins only when the file exists. Raises TemplateError for a
    template without a complete pin."""
    pin = template.get("nixpkgs") or {}
    missing = [k for k in ("rev", "narHash", "date") if not pin.get(k)]
    if missing or not template.get("release"):
        raise TemplateError(f"Template {template.get('name')} has no complete nixpkgs pin "
                            f"(missing {', '.join(missing) or 'release'}).")
    return {"template": template["name"], "release": str(template["release"]), "rev": pin["rev"],
            "narHash": pin["narHash"], "date": str(pin["date"])}


def nixpkgs_fetch_expr(record):
    """The Nix expression that fetches a pin's source and checks its hash:
    builtins.fetchTarball of the GitHub archive with the narHash. Evaluated
    on the VM before building, it prints the store path only if the hash
    matches. The same expression as common.nix's, so both find one path."""
    rev, nar_hash = str(record["rev"]), str(record["narHash"])
    if not re.fullmatch(r"[0-9a-f]{40}", rev) or not re.fullmatch(r"sha256-[A-Za-z0-9+/]{43}=", nar_hash):
        raise TemplateError(f"'{rev}' / '{nar_hash}' isn't a pin.")
    return (f'builtins.fetchTarball {{ url = "https://github.com/NixOS/nixpkgs/archive/{rev}.tar.gz"; '
            f'sha256 = "{nar_hash}"; }}')


# What a build and a check record on a template's VM, so its state can be
# read from Proxmox (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11).
TEMPLATE_VM_TAG = "nixlab-template"
BUILT_RE = re.compile(r"^nixlab-template: (\S+) release=(\S+) rev=(\S+) built=(\S+) run=(\S+) iso=(\S+)$", re.M)
CHECKED_RE = re.compile(r"^nixlab-template-checked: (\S+) run=(\S+)$", re.M)


def template_vm_tags(name):
    """The tags a template's VM carries: nixlab-template and tpl-<name>."""
    return [TEMPLATE_VM_TAG, f"tpl-{name}"]


def _set_note(description, pattern, line):
    """description with the line matching pattern replaced by line (or
    removed when line is empty), or line added at the end."""
    description = description or ""
    if pattern.search(description):
        out = pattern.sub(line, description, count=1)
        return re.sub(r"\n{2,}", "\n", out).strip("\n") if not line else out
    if not line:
        return description
    return (description.rstrip("\n") + "\n" + line) if description.strip() else line


def record_template_build(description, template, built, run, iso):
    """A template VM's notes after a build: its nixlab-template line set,
    and any check of a previous build removed."""
    pin = template.get("nixpkgs") or {}
    line = (f"nixlab-template: {template['name']} release={template['release']} rev={pin.get('rev')} "
            f"built={built} run={run or 'terminal'} iso={iso or 'unknown'}")
    return _set_note(_set_note(description, CHECKED_RE, ""), BUILT_RE, line)


def record_template_check(description, checked, run):
    """A template VM's notes after a passed check."""
    return _set_note(description, CHECKED_RE, f"nixlab-template-checked: {checked} run={run or 'terminal'}")


def recorded_template(description):
    """What a template VM's notes say: {name, release, rev, built, run, iso,
    checked, checked_run}, with "" for what they don't say."""
    out = dict.fromkeys(("name", "release", "rev", "built", "run", "iso", "checked", "checked_run"), "")
    built = BUILT_RE.search(description or "")
    if built:
        out.update(zip(("name", "release", "rev", "built", "run", "iso"), built.groups()))
    checked = CHECKED_RE.search(description or "")
    if checked:
        out["checked"], out["checked_run"] = checked.groups()
    return out


def _vm_tags(vm):
    config = vm.get("config") or {}
    return [t for t in re.split(r"[;, ]+", str(config.get("tags") or vm.get("tags") or "")) if t]


def _vm_is_template(vm):
    config = vm.get("config") or {}
    return str(vm.get("template", config.get("template", ""))) in ("1", "True", "true")


# A template's states (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11). Only checked and
# stale templates can be used: cloned, moved to, or made the default.
TEMPLATE_STATES = ("declared", "failed", "foreign", "unrecorded", "built", "checked", "stale")
USABLE_STATES = ("checked", "stale")


def template_state(template, vms, in_use=False):
    """A declared template's state: {state, usable, in_use, vm, record,
    message}. template: resolve()'s result. vms: proxmox_vm_info's VMs,
    with config. in_use: whether any host resolves to it or runs it.

      declared    no VM at its ID yet
      failed      a VM at its ID, tagged nixlab-template, that isn't a
                  template: a build stopped partway; building again replaces it
      foreign     a VM at its ID that is neither a template nor tagged
                  nixlab-template: someone else's, never touched
      unrecorded  a Proxmox template without a build record, such as one
                  built before records existed; unchecked until adopted
      built       built from a recorded pin, not checked yet
      checked     built and checked, from the pin the file has now
      stale       built (and checked) from an older pin than the file has
    """
    vm_id = template.get("vm_id")
    vm = next((v for v in vms or [] if str(v.get("vmid")) == str(vm_id)), None)
    record = recorded_template((vm or {}).get("config", {}).get("description") if vm else "")
    pin = (template.get("nixpkgs") or {}).get("rev")
    name = template.get("name")
    if vm is None:
        state, message = "declared", f"VM {vm_id} doesn't exist yet: build it with ./bootstrap.sh --template {name}."
    elif not _vm_is_template(vm):
        if TEMPLATE_VM_TAG in _vm_tags(vm):
            state, message = "failed", (f"VM {vm_id} is a build that stopped partway. Building again replaces it.")
        else:
            state, message = "foreign", (f"VM {vm_id} ({vm.get('name')}) isn't a template or a template build. It "
                                         "might be someone else's VM, so it is never touched: choose another vm_id.")
    elif not record["name"]:
        state, message = "unrecorded", (f"VM {vm_id} is a template with no build record. Check and adopt it with "
                                        f"check-template.yaml -e template={name} -e adopt=true, or rebuild it.")
    elif record["rev"] != pin:
        state, message = "stale", (f"Built from {record['rev'][:7]}; the pin is now {str(pin)[:7]}. New hosts take "
                                   "the newer pin on their first deploy; rebuild it to update the template.")
        if not record["checked"]:
            state, message = "built", f"Built from an older pin ({record['rev'][:7]}) and not checked."
    elif not record["checked"]:
        state, message = "built", f"Built {record['built']}, not checked: run check-template.yaml -e template={name}."
    else:
        state, message = "checked", f"Built {record['built']} and checked {record['checked']}."
    return {"state": state, "usable": state in USABLE_STATES, "in_use": bool(in_use),
            "vm": vm_id if vm else None, "record": record, "message": message}


def _disk_size_gb(value):
    m = SIZE_RE.search(str(value or ""))
    if not m:
        return None
    number, unit = float(m.group(1)), m.group(2) or "G"
    gb = number * {"K": 1 / 1024 ** 2, "M": 1 / 1024, "G": 1, "T": 1024}[unit]
    return int(gb) if gb == int(gb) else round(gb, 2)


def template_build_settings(config):
    """A template VM's build settings, read from its Proxmox config: {cores,
    memory_mb, cpu_type, disk_size_gb, disk_storage, cloudinit_storage},
    with None for what it doesn't say."""
    config = config or {}
    disk = str(config.get("scsi0") or "")
    cloudinit = next((str(v) for k, v in sorted(config.items())
                      if re.match(r"^(ide|sata|scsi)\d+$", k) and "cloudinit" in str(v)), "")

    def number(key):
        try:
            return int(config[key])
        except (KeyError, TypeError, ValueError):
            return None

    return {"cores": number("cores"), "memory_mb": number("memory"), "cpu_type": config.get("cpu") or None,
            "disk_size_gb": _disk_size_gb(disk), "disk_storage": disk.split(":", 1)[0] if ":" in disk else None,
            "cloudinit_storage": cloudinit.split(":", 1)[0] if ":" in cloudinit else None}


def template_build_drift(template, config):
    """The build settings the template's entry (resolve()'s result) has now
    that its VM wasn't built with: [{key, file, vm}]. A change applies only
    to the next build (docs/plans/completed/NIXOS-TEMPLATES.md, 3.8), so the card
    says to rebuild. A setting the VM's config doesn't show isn't listed."""
    built = template_build_settings(config)
    out = []
    for key in BUILD_KEYS:
        want, have = template.get(key), built.get(key)
        if want is None or have is None:
            continue
        if str(want) != str(have):
            out.append({"key": key, "file": want, "vm": have})
    return out


def template_release_errors(templates, vms):
    """A template's release can't change (3.8): a new release is a new
    template, since hosts and stateVersion refer to it. An error for each
    declared template whose VM's build record names it with another
    release. templates: site/templates.yaml's data; vms with config."""
    errors = []
    by_id = {str(v.get("vmid")): v for v in vms or []}
    for name, entry in sorted(((templates or {}).get("templates") or {}).items()):
        if not isinstance(entry, dict):
            continue
        vm = by_id.get(str(entry.get("vm_id")))
        record = recorded_template(((vm or {}).get("config") or {}).get("description"))
        if record["name"] == name and record["release"] and str(record["release"]) != str(entry.get("release")):
            errors.append(f"site/templates.yaml: template {name}'s release is {entry.get('release')}, but VM "
                          f"{entry.get('vm_id')} was built with {record['release']}. A template's release can't "
                          f"change: declare a new template for {entry.get('release')} (New template… on the "
                          f"Templates page), and put {name}'s back to {record['release']}.")
    return errors


ISO_NAME_RE = re.compile(r"^nixos-installer-[A-Za-z0-9._-]+\.iso$")


def iso_clean_plan(local_isos, proxmox_isos, templates, vms):
    """What a clean-up keeps and removes (docs/plans/completed/NIXOS-TEMPLATES.md,
    3.11, decision 18). For each template it keeps its newest current ISO
    (built from the pin the template has now) and the ISO its VM was built
    from (iso= in the VM's notes). Every other nixos-installer-*.iso goes,
    from build/ and from Proxmox's ISO storage; nothing else is touched.
    ISOs a run is using are safe because the clean-up holds the iso lock
    alone.

    local_isos: [{name, record (build/<iso>.json, or None), mtime}].
    proxmox_isos: the ISO file names in Proxmox's ISO storage.
    templates: resolved templates. vms: proxmox_vm_info's VMs, with config.
    Returns {keep: {name: why}, remove_local: [...], remove_proxmox: [...]}.
    """
    keep = {}
    local = [i for i in local_isos or [] if ISO_NAME_RE.match(str(i.get("name", "")))]
    for template in templates or []:
        pin = template.get("nixpkgs") or {}
        current = [i for i in local if (i.get("record") or {}).get("rev") == pin.get("rev")
                   and (i.get("record") or {}).get("narHash") == pin.get("narHash")]
        if current:
            newest = max(current, key=lambda i: (str((i.get("record") or {}).get("built", "")), i.get("mtime", 0)))
            keep.setdefault(newest["name"], f"the newest ISO for {template.get('name')}'s pin")
        vm = next((v for v in vms or [] if str(v.get("vmid")) == str(template.get("vm_id"))), None)
        built_from = recorded_template(((vm or {}).get("config") or {}).get("description"))["iso"]
        if built_from and built_from != "unknown":
            keep.setdefault(built_from, f"template {template.get('name')} was built from it")
    remove_local = sorted(i["name"] for i in local if i["name"] not in keep)
    remove_proxmox = sorted(n for n in proxmox_isos or [] if ISO_NAME_RE.match(str(n)) and n not in keep)
    return {"keep": keep, "remove_local": remove_local, "remove_proxmox": remove_proxmox}


def _iso_built_from(templates, vms):
    """{iso name: [template names whose VM's notes say it was built from it]}."""
    out = {}
    for template in templates or []:
        vm = next((v for v in vms or [] if str(v.get("vmid")) == str(template.get("vm_id"))), None)
        iso = recorded_template(((vm or {}).get("config") or {}).get("description"))["iso"]
        if iso and iso != "unknown":
            out.setdefault(iso, []).append(template.get("name"))
    return out


def iso_states(local_isos, proxmox_isos, templates, vms):
    """Every installer ISO in build/ or Proxmox's ISO storage, with its state
    (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11, "ISO states"), for the Templates
    page. Arguments as iso_clean_plan's; proxmox_isos None when Proxmox
    couldn't be read. Each: {name, template, local, uploaded (None: not
    known), state: current (its record holds its template's pin), stale (an
    older pin, or a template no longer declared) or unknown (no record),
    rev, built, size, built_from: [templates], kept: why a clean-up keeps
    it, or None}. In build/ first, newest first; then Proxmox's alone."""
    pins = {t.get("name"): ((t.get("nixpkgs") or {}).get("rev"), (t.get("nixpkgs") or {}).get("narHash"))
            for t in templates or []}
    longest_first = sorted((n for n in pins if n), key=len, reverse=True)
    local = {str(i.get("name")): i for i in local_isos or [] if ISO_NAME_RE.match(str(i.get("name", "")))}
    uploaded = None if proxmox_isos is None else {n for n in proxmox_isos if ISO_NAME_RE.match(str(n))}
    keep = iso_clean_plan(local_isos, proxmox_isos or [], templates, vms)["keep"]
    built_from = _iso_built_from(templates, vms)
    out = []
    for name in set(local) | (uploaded or set()):
        found = local.get(name)
        record = (found or {}).get("record") or {}
        template = record.get("template") or next((n for n in longest_first if name.startswith(f"nixos-installer-{n}-")), "")
        pin = (record.get("rev"), record.get("narHash"))
        if not record:
            state = "unknown"
        elif template in pins:
            state = "current" if pins[template] == pin else "stale"
        else:
            matching = [n for n, p in pins.items() if p == pin]
            template = template or (matching[0] if matching else "")
            state = "current" if matching and template in matching else "stale"
        out.append({"name": name, "template": template, "local": found is not None,
                    "uploaded": None if uploaded is None else name in uploaded, "state": state,
                    "rev": record.get("rev") or None, "built": record.get("built") or None,
                    "size": record.get("size") or (found or {}).get("size"), "mtime": (found or {}).get("mtime"),
                    "built_from": built_from.get(name, []), "kept": keep.get(name)})
    out.sort(key=lambda i: (not i["local"], -(i["mtime"] or 0) if i["local"] else 0, i["name"]))
    return out


def iso_delete_plan(local_isos, proxmox_isos, templates, vms, name):
    """Removing one ISO by hand, from build/ and Proxmox's ISO storage (the
    Templates page's Delete): {remove_local, remove_proxmox, refused}. It
    refuses a name that isn't an installer ISO's, one that is nowhere, and
    the ISO a template VM was built from, which its notes name. Any other
    may go, even the newest current one: building it again gives it back."""
    plan = {"remove_local": [], "remove_proxmox": [], "refused": ""}
    if not ISO_NAME_RE.match(str(name or "")) or "/" in str(name):
        plan["refused"] = f"'{name or ''}' isn't an installer ISO's name (nixos-installer-....iso)."
        return plan
    used = _iso_built_from(templates, vms).get(name)
    if used:
        plan["refused"] = (f"{name} is the ISO template {', '.join(used)} was built from, as its VM's notes say, so "
                           "it's kept. Clean up keeps it too; it can go once the template is rebuilt from another.")
        return plan
    plan["remove_local"] = [name] if any(str(i.get("name")) == name for i in local_isos or []) else []
    plan["remove_proxmox"] = [name] if name in (proxmox_isos or []) else []
    if not plan["remove_local"] and not plan["remove_proxmox"]:
        plan["refused"] = f"There is no {name} in build/ or in Proxmox's ISO storage."
    return plan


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
        return {
            "move_snapshots": move_snapshots, "move_snapshot_listings": move_snapshot_listings,
            "move_snapshot_hosts": move_snapshot_hosts,
            "template_build_drift": template_build_drift, "template_freshness": template_freshness, "template_release_errors": template_release_errors,
            "nixlab_template": nixlab_template, "template_errors": template_errors,
                "scratch_errors": scratch_errors,
                "state_version_nix": state_version_nix, "state_version_action": state_version_action,
                "template_deploy_action": template_deploy_action,
                "state_version_problem": state_version_problem,
                "nixpkgs_record": nixpkgs_record, "nixpkgs_fetch_expr": nixpkgs_fetch_expr,
                "template_vm_tags": template_vm_tags, "record_template_build": record_template_build,
                "record_template_check": record_template_check, "recorded_template": recorded_template,
                "template_state": template_state,
                "iso_clean_plan": iso_clean_plan,
                "iso_delete_plan": iso_delete_plan,
                "nixlab_template_of": nixlab_template_of,
                "release_steps": release_steps, "release_eol": release_eol,
                "move_plan": move_plan, "move_disk_problems": move_disk_problems, "vm_disks": vm_disks,
                "move_snapshot_name": move_snapshot_name}


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
