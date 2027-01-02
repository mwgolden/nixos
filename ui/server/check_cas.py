"""The CA lifetimes check (docs/plans/SCHEDULED-CHECKS.md, E7): the TLS roots
and intermediates kept in secrets/, and the UI's own certificate, daily.

Each openbao host with settings.pki keeps its root at
secrets/<network>/<host>-pki-root.crt and each network's intermediate at
secrets/<network>/<host>-pki-<network>.crt (plugins/filter/pki.py). An
intermediate is re-signed by its OpenBao's deploy when it has
openbao_pki_resign_days (400) left, so one with less than WARN_DAYS left
means that OpenBao hasn't been deployed for a long time. A root ends
only when its root_ttl (10 years) is up; replacing it means every machine
trusting the new one (roles/openbao/README.md). Thresholds: decision 5.
"""

import datetime
import pathlib

from . import tls

WARN_DAYS = 180
BAD_DAYS = 30


def ca_files(root, inventory):
    """[{path (relative to root), host (the openbao host's ID), kind: root or
    intermediate, network (the intermediate's)}] for the files that exist."""
    root = pathlib.Path(root)
    out = []
    for host in sorted(inventory["hosts"].values(), key=lambda h: h["id"]):
        if host.get("type") != "openbao":
            continue
        folder = root / "secrets" / host["network"]["name"]
        prefix = f"{host['name']}-pki-"
        for path in sorted(folder.glob(f"{prefix}*.crt")):
            rest = path.stem[len(prefix):]
            out.append({"path": str(path.relative_to(root)), "host": host["id"],
                        "kind": "root" if rest == "root" else "intermediate",
                        "network": None if rest == "root" else rest})
    return out


def _days(n):
    n = int(n)
    return f"{n} day{'' if n == 1 else 's'}"


def ca_findings(root, files, now=None):
    """Items for the CA files (ca_files) that end within WARN_DAYS, or can't be read."""
    root = pathlib.Path(root)
    items = []
    for f in files:
        try:
            cert = tls.load_one((root / f["path"]).read_text())
        except (OSError, ValueError) as err:
            items.append({"id": f"ca-read:{f['path']}", "severity": "warn", "subject": f"openbao:{f['host']}",
                          "link": "#/admin/secrets", "text": f"{f['path']} can't be read: {err or 'not a certificate'}."})
            continue
        left = tls.days_left(cert, now)
        if left >= WARN_DAYS:
            continue
        severity = "bad" if left < BAD_DAYS else "warn"
        ends = f"ended {_days(-left)} ago" if left < 0 else f"ends in {_days(left)}"
        if f["kind"] == "intermediate":
            text = (f"{f['network']}'s TLS intermediate from {f['host']} ({f['path']}) {ends}. Deploy {f['host']}: "
                    "its deploy re-signs intermediates with 400 days left, then redeploy the network's hosts.")
        else:
            text = (f"{f['host']}'s TLS root ({f['path']}) {ends}. A new root has to be trusted again on every "
                    "machine, and every network that uses it redeployed: see roles/openbao/README.md, TLS certificates.")
        items.append({"id": f"ca:{f['path']}", "severity": severity, "subject": f"openbao:{f['host']}",
                      "link": f"#/networks/{f['host'].partition('.')[0]}/host/{f['host'].partition('.')[2]}", "text": text})
    return items

