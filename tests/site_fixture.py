"""The site files for tests' scratch network folders: the fixtures'
site/proxmox.yaml and site/templates.yaml, the same as this site's
(docs/plans/completed/NIXOS-TEMPLATES.md, 3.1). Playbooks and the loader refuse a
network folder without them.
"""

import pathlib
import shutil

import yaml

SITE = pathlib.Path(__file__).resolve().parent / "fixtures" / "networks" / "site"
# The values the site files give, under the names tests compare with.
PROXMOX = yaml.safe_load((SITE / "proxmox.yaml").read_text())
TEMPLATES = yaml.safe_load((SITE / "templates.yaml").read_text())
DEFAULT = TEMPLATES["templates"][TEMPLATES["default"]]
TEMPLATE_VM_ID = DEFAULT["vm_id"]
TEMPLATE_VM_NAME = DEFAULT.get("vm_name", TEMPLATES["default"])
BUILD_ADDRESS = PROXMOX["template_build"]["address"]


def write_site(folder):
    """Copies the site files into folder/site/."""
    target = pathlib.Path(folder) / "site"
    target.mkdir(parents=True, exist_ok=True)
    for path in SITE.glob("*.yaml"):
        shutil.copy(path, target / path.name)
    return target
