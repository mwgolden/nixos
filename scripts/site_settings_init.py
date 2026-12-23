"""Writes a site's settings files from a proxmox/vars.yaml from before they
existed (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1 and stories F4.3, F5.6). The
code no longer has one; take it from an old checkout, or from git:

    git show 9b51485:proxmox/vars.yaml > /tmp/vars.yaml
    scripts/site-settings-init --from /tmp/vars.yaml [<network folder>]

It writes:

    <network folder>/site/proxmox.yaml   only the values that differ from
                                         proxmox/defaults.yaml
    <network folder>/site/templates.yaml nixos-2605: VM template_vm_id,
                                         pinned to flake.lock's nixpkgs

It never commits, and never overwrites a file that differs: it says what
it would have written instead. Run by scripts/site-settings-init.
"""

import json
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugins", "filter"))
import nixlab_settings  # noqa: E402

PROXMOX_HEADER = """\
# This site's Proxmox: the values that differ from proxmox/defaults.yaml in
# the code, which this file overrides key by key. Checked against
# proxmox/schema/site-proxmox.json (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1).
# Written by scripts/site-settings-init from proxmox/vars.yaml.
"""
TEMPLATES_HEADER = """\
# This site's NixOS templates (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1). A host
# uses its own template:, else its network's, else default. Checked against
# proxmox/schema/site-templates.json. scripts/template-pin prints a pin.
# Written by scripts/site-settings-init from proxmox/vars.yaml and flake.lock.
"""


def site_proxmox(old, defaults):
    """site/proxmox.yaml's data: old (vars.yaml's) values under the new
    names, leaving out what equals the default. The template build's
    nameserver is left out when it is the gateway."""
    site, _ = nixlab_settings._from_vars(old)
    out = {k: v for k, v in site.items() if k != "template_build" and defaults.get(k) != v}
    build = dict(site.get("template_build") or {})
    if build.get("nameserver") == build.get("gateway"):
        build.pop("nameserver", None)
    for key, value in (defaults.get("template_build") or {}).items():
        if build.get(key) == value:
            build.pop(key)
    if build:
        out["template_build"] = build
    return out


# Shared with the loader, which gives the same block while vars.yaml is
# still the site layer.
pin_from_lock = nixlab_settings.pin_from_lock
site_templates = nixlab_settings.templates_from_vars


def _shown(path):
    """path relative to the working folder when inside it, else as it is."""
    rel = os.path.relpath(path)
    return path if rel.startswith("..") else rel


def render(header, data):
    return header + "\n" + yaml.safe_dump(data, sort_keys=False, default_flow_style=False)


def plan(root, folder, vars_path=None):
    """[(path, text)] to write into folder/site/, from vars_path (default:
    the checkout's proxmox/vars.yaml)."""
    with open(vars_path or os.path.join(root, "proxmox", "vars.yaml")) as f:
        old = yaml.safe_load(f)
    with open(os.path.join(root, "proxmox", "defaults.yaml")) as f:
        defaults = yaml.safe_load(f)
    with open(os.path.join(root, "flake.lock")) as f:
        lock = json.load(f)
    site = os.path.join(folder, "site")
    return [(os.path.join(site, "proxmox.yaml"), render(PROXMOX_HEADER, site_proxmox(old, defaults))),
            (os.path.join(site, "templates.yaml"), render(TEMPLATES_HEADER, site_templates(old, lock)))]


def write(root, folder, out=print, vars_path=None):
    """Writes the files that are missing; returns the exit status: 0 when
    every file is written or already the same, 1 when one differs (left
    alone) or the result has problems."""
    status = 0
    for path, text in plan(root, folder, vars_path):
        shown = _shown(path)
        if os.path.exists(path):
            with open(path) as f:
                if f.read() == text:
                    out(f"{shown}: already written, unchanged.")
                    continue
            out(f"{shown} exists and differs; it was left alone. This run would have written:\n{text}")
            status = 1
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        out(f"{shown}: written.")
    loaded = nixlab_settings.load(root, folder)
    if loaded["errors"]:
        out("The site files have problems:\n  " + "\n  ".join(loaded["errors"]))
        return 1
    if status == 0:
        out(f"Review them, then commit them in the network repository, for example:\n"
            f"  git -C {_shown(folder)} add site && git -C {_shown(folder)} commit "
            f"-m 'Site settings and templates'\nthen make and select a release. Nothing was committed.")
    return status


def main(argv):
    args = argv[1:]
    vars_path = None
    if len(args) >= 2 and args[0] == "--from":
        vars_path, args = os.path.abspath(args[1]), args[2:]
    if len(args) > 1 or (args and args[0] in ("-h", "--help")):
        print("usage: scripts/site-settings-init [--from <old proxmox/vars.yaml>] [<network folder>]\n"
              "Default folder: $NIXLAB_NETWORKS_DIR, else networks/ (never a release's checkout).",
              file=sys.stderr)
        return 2
    folder = args[0] if args else (os.environ.get("NIXLAB_NETWORKS_DIR") or "networks")
    folder = os.path.abspath(os.path.join(ROOT, folder) if not os.path.isabs(folder) else folder)
    if not os.path.isdir(folder):
        print(f"{folder} isn't a folder.", file=sys.stderr)
        return 2
    vars_path = vars_path or os.path.join(ROOT, "proxmox", "vars.yaml")
    if not os.path.isfile(vars_path):
        print(f"{vars_path} doesn't exist: pass --from with an old proxmox/vars.yaml, for example from\n"
              "  git show 9b51485:proxmox/vars.yaml > /tmp/vars.yaml", file=sys.stderr)
        return 2
    return write(ROOT, folder, vars_path=vars_path)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
