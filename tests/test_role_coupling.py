"""Loose coupling between roles (docs/plans/NEW-ROLES-DEVELOPMENT.md,
section 7): a host type's role never names another host type's role. It
may use the shared roles (nixos_base, host_secrets, ...) and its family's
<family>_common role; everything about other hosts comes from the network
files, service_endpoint and host_cluster. Which secrets roles read is
checked in test_host_secrets_sharing.py.

    .venv/bin/python -m unittest discover -s tests -p test_role_coupling.py
"""

import pathlib
import re
import unittest

from test_network_config import ROOT, network_config as nc

ROLES = pathlib.Path(ROOT) / "roles"
NAMED = re.compile(r"roles/([a-z][a-z0-9_]*)/(?:tasks|templates|defaults|files|vars)/|role_path\s*~?\s*'?/\.\./([a-z][a-z0-9_]*)|"
                   r"\{\{ role_path \}\}/\.\./([a-z][a-z0-9_]*)|name:\s*\"?([a-z][a-z0-9_]*)\"?\s*$", re.M)

# Known exceptions, by role and the role it names, with why. (gitea_runner
# reads its gitea's secrets by name, which test_host_secrets_sharing.py
# lists; it names no file of gitea's role.)
EXCEPTIONS = {}


class Coupling(unittest.TestCase):
    def test_types_name_no_other_type(self):
        types = set(nc.HOST_TYPES)
        found = []
        for kind in sorted(types):
            family = kind.split("_")[0] + "_common"
            for path in sorted((ROLES / kind).rglob("*")):
                if not path.is_file() or path.suffix not in (".yml", ".yaml", ".j2", ".nix"):
                    continue
                for match in NAMED.finditer(path.read_text()):
                    other = next(g for g in match.groups() if g)
                    if other in types and other != kind and (kind, other) not in EXCEPTIONS:
                        found.append(f"roles/{kind}/{path.relative_to(ROLES / kind)} names roles/{other}")
                    if other.endswith("_common") and other != family:
                        found.append(f"roles/{kind}/{path.relative_to(ROLES / kind)} uses another family's {other}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
