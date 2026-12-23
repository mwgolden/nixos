"""Installer ISOs in build/ (docs/plans/completed/NIXOS-TEMPLATES.md, 3.11, "Building
the ISO"), for bootstrap.sh:

    iso_tool.py from-iso <iso> [--allow-unknown]
        Whether a template build may use this ISO: its build/<iso>.json
        must record the template's pin (NIXLAB_TEMPLATE_REV and
        NIXLAB_TEMPLATE_NARHASH, from nixos_templates.py template-env).
        An ISO without one (built before records) is refused unless
        --allow-unknown. Exit 0 to go ahead, 1 with the reason.

    iso_tool.py space <build dir> <nix store dir>
        Whether there is room to build an ISO: at least
        iso_build_min_free_gb free for build/ and nix_build_min_free_gb
        for the Nix store (the site's settings). Exit 0, or 1 with the
        reason, naming bootstrap.sh --clean.
"""

import json
import os
import shutil
import sys

GB = 1024 ** 3


def record(iso_path):
    """build/<iso>.json, or None when there is none or it can't be read."""
    try:
        with open(f"{iso_path}.json") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def from_iso_problem(iso_path, template, allow_unknown=False):
    """Why a build of template ({name, rev, narHash}) can't use the ISO,
    or "" when it can."""
    if not os.path.isfile(iso_path):
        return f"There is no ISO at {iso_path}."
    found = record(iso_path)
    if found is None:
        if allow_unknown:
            return ""
        return (f"{os.path.basename(iso_path)} has no record ({os.path.basename(iso_path)}.json), so its pin is "
                "unknown. Build a new one, or pass --allow-unknown if you know it was built from "
                f"{template['name']}'s pin.")
    if (found.get("rev"), found.get("narHash")) != (template.get("rev"), template.get("narHash")):
        return (f"{os.path.basename(iso_path)} was built from {str(found.get('rev'))[:7]} "
                f"({found.get('template')}), but template {template['name']} is pinned to "
                f"{str(template.get('rev'))[:7]}. Build its ISO again.")
    return ""


def space_problems(build_free, nix_free, min_build_gb, min_nix_gb):
    """Messages for too little space: build_free and nix_free in bytes."""
    problems = []
    for label, free, need, key in (("build/", build_free, min_build_gb, "iso_build_min_free_gb"),
                                   ("the Nix store", nix_free, min_nix_gb, "nix_build_min_free_gb")):
        if free < need * GB:
            problems.append(f"{label} has {free / GB:.1f} GB free, and an ISO build needs {need} GB ({key}).")
    if problems:
        problems.append("Free some with ./bootstrap.sh --clean, which removes ISOs no longer needed and "
                        "collects the Nix store's garbage.")
    return problems


def _settings(environ):
    here = os.path.dirname(os.path.realpath(__file__))
    sys.path.insert(0, os.path.join(os.path.dirname(here), "plugins", "filter"))
    import nixlab_settings
    root = nixlab_settings.OWN_ROOT
    code_root = os.path.dirname(here)
    return nixlab_settings.load(root, os.path.realpath(nixlab_settings.site_dir(code_root, environ)))


def main(argv, environ=os.environ):
    if len(argv) == 4 and argv[1] == "space":
        loaded = _settings(environ)
        if loaded["errors"]:
            print("The settings have problems:\n  " + "\n  ".join(loaded["errors"]), file=sys.stderr)
            return 1
        values = loaded["values"]
        os.makedirs(argv[2], exist_ok=True)
        problems = space_problems(shutil.disk_usage(argv[2]).free, shutil.disk_usage(argv[3]).free,
                                  values.get("iso_build_min_free_gb", 10), values.get("nix_build_min_free_gb", 8))
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    if len(argv) >= 3 and argv[1] == "from-iso":
        template = {"name": environ.get("NIXLAB_TEMPLATE_NAME", "?"), "rev": environ.get("NIXLAB_TEMPLATE_REV"),
                    "narHash": environ.get("NIXLAB_TEMPLATE_NARHASH")}
        problem = from_iso_problem(argv[2], template, "--allow-unknown" in argv[3:])
        if problem:
            print(problem, file=sys.stderr)
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
