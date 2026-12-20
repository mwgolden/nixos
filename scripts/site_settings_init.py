"""Writes a site's settings files from today's proxmox/vars.yaml
(docs/plans/NIXOS-TEMPLATES.md, 3.1 and story F4.3):

    <network folder>/site/proxmox.yaml   only the values that differ from
                                         proxmox/defaults.yaml
    <network folder>/site/templates.yaml nixos-2605: VM template_vm_id,
                                         pinned to flake.lock's nixpkgs

It never commits, and never overwrites a file that differs: it says what
it would have written instead. Run by scripts/site-settings-init.
"""

import datetime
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
# proxmox/schema/site-proxmox.json (docs/plans/NIXOS-TEMPLATES.md, 3.1).
# Written by scripts/site-settings-init from proxmox/vars.yaml.
"""
TEMPLATES_HEADER = """\
# This site's NixOS templates (docs/plans/NIXOS-TEMPLATES.md, 3.1). A host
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


def pin_from_lock(lock):
    """The nixpkgs block of a template, from flake.lock's nixpkgs input:
    branch, rev, narHash and the commit's UTC date."""
    node = lock["nodes"]["nixpkgs"]
    locked, original = node["locked"], node["original"]
    date = datetime.datetime.fromtimestamp(locked["lastModified"], datetime.timezone.utc).date().isoformat()
    return {"branch": original["ref"], "rev": locked["rev"], "narHash": locked["narHash"], "date": date}


def site_templates(old, lock):
    """site/templates.yaml's data: one template for what VM template_vm_id
    runs today, named after its release (nixos-2605)."""
    pin = pin_from_lock(lock)
    release = pin["branch"].removeprefix("nixos-")
    name = "nixos-" + release.replace(".", "")
    template = {"release": release, "nixpkgs": pin, "vm_id": int(old["template_vm_id"])}
    if old.get("template_vm_name") and old["template_vm_name"] != name:
        template["vm_name"] = old["template_vm_name"]
    return {"default": name, "templates": {name: template}}


def _shown(path):
    """path relative to the working folder when inside it, else as it is."""
    rel = os.path.relpath(path)
    return path if rel.startswith("..") else rel


def render(header, data):
    return header + "\n" + yaml.safe_dump(data, sort_keys=False, default_flow_style=False)


def plan(root, folder):
    """[(path, text)] to write into folder/site/."""
    with open(os.path.join(root, "proxmox", "vars.yaml")) as f:
        old = yaml.safe_load(f)
    with open(os.path.join(root, "proxmox", "defaults.yaml")) as f:
        defaults = yaml.safe_load(f)
    with open(os.path.join(root, "flake.lock")) as f:
        lock = json.load(f)
    site = os.path.join(folder, "site")
    return [(os.path.join(site, "proxmox.yaml"), render(PROXMOX_HEADER, site_proxmox(old, defaults))),
            (os.path.join(site, "templates.yaml"), render(TEMPLATES_HEADER, site_templates(old, lock)))]


def write(root, folder, out=print):
    """Writes the files that are missing; returns the exit status: 0 when
    every file is written or already the same, 1 when one differs (left
    alone) or the result has problems."""
    status = 0
    for path, text in plan(root, folder):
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
    if len(argv) > 2 or (len(argv) == 2 and argv[1] in ("-h", "--help")):
        print("usage: scripts/site-settings-init [<network folder>]\n"
              "Default folder: $NIXLAB_NETWORKS_DIR, else networks/ (never a release's checkout).",
              file=sys.stderr)
        return 2
    folder = argv[1] if len(argv) == 2 else (os.environ.get("NIXLAB_NETWORKS_DIR") or "networks")
    folder = os.path.abspath(os.path.join(ROOT, folder) if not os.path.isabs(folder) else folder)
    if not os.path.isdir(folder):
        print(f"{folder} isn't a folder.", file=sys.stderr)
        return 2
    if not os.path.isfile(os.path.join(ROOT, "proxmox", "vars.yaml")):
        print("proxmox/vars.yaml is gone, so there is nothing to write the site files from.", file=sys.stderr)
        return 2
    return write(ROOT, folder)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
