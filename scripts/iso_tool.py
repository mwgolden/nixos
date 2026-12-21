"""Installer ISOs in build/ (docs/plans/NIXOS-TEMPLATES.md, 3.11, "Building
the ISO"), for bootstrap.sh:

    iso_tool.py from-iso <iso> [--allow-unknown]
        Whether a template build may use this ISO: its build/<iso>.json
        must record the template's pin (NIXLAB_TEMPLATE_REV and
        NIXLAB_TEMPLATE_NARHASH, from nixos_templates.py template-env).
        An ISO without one (built before records) is refused unless
        --allow-unknown. Exit 0 to go ahead, 1 with the reason.
"""

import json
import os
import sys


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


def main(argv, environ=os.environ):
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
