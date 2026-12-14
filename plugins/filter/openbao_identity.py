"""An OpenBao's identity, pinned so deploys notice when the OpenBao at an
address is a different one (docs/plans/HOME-CORE.md, 6.5): a reinstall, a
wiped data disk, or another server on the address.

The identity is its cluster_id (from /v1/sys/health while unsealed, which
stays the same for as long as its storage does) and the SHA-256
fingerprints of its TLS root and SSH CA public keys, all of which it
serves without a token. roles/openbao/tasks/identity.yml reads them and
compares them with secrets/<network>/<host>-identity.json.
"""

import hashlib

FIELDS = {
    "cluster_id": "cluster ID",
    "pki_root": "TLS root certificate",
    "ssh_user_ca": "SSH user CA key",
    "ssh_host_ca": "SSH host CA key",
}


def _fingerprint(text):
    text = (text or "").strip()
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest() if text else ""


def openbao_identity(health, pki_root="", ssh_user_ca="", ssh_host_ca=""):
    """The identity from /v1/sys/health's answer and the public CA texts;
    a CA it doesn't have is ""."""
    health = health if isinstance(health, dict) else {}
    return {
        "cluster_id": str(health.get("cluster_id") or ""),
        "pki_root": _fingerprint(pki_root),
        "ssh_user_ca": _fingerprint(ssh_user_ca),
        "ssh_host_ca": _fingerprint(ssh_host_ca),
    }


def openbao_identity_problems(recorded, current):
    """What differs between a recorded identity and the current one, as
    sentences. A field either side lacks isn't compared: a CA made after
    the record (ssh_host_ca turned on later, say) isn't a different
    OpenBao."""
    recorded = recorded if isinstance(recorded, dict) else {}
    current = current if isinstance(current, dict) else {}
    problems = []
    for key, label in FIELDS.items():
        old, new = recorded.get(key) or "", current.get(key) or ""
        if old and new and old != new:
            problems.append(f"its {label} is {new[:23]}…, not {old[:23]}… as recorded")
    return problems


def openbao_identity_added(recorded, current):
    """The recorded identity with fields it lacked filled in from current
    (a CA turned on since); None when nothing was added."""
    recorded = dict(recorded) if isinstance(recorded, dict) else {}
    added = False
    for key in FIELDS:
        if not recorded.get(key) and (current or {}).get(key):
            recorded[key] = current[key]
            added = True
    return recorded if added else None


def openbao_check_lines(results):
    """openbao-check.yaml's report lines, one per CA: [{what, file,
    served, saved}], served being what OpenBao gives and saved the file in
    secrets/ ("" for none)."""
    lines = []
    for r in results or []:
        served, saved = r.get("served") or "", r.get("saved") or ""
        if served and saved:
            state = "matches" if served == saved else f"DIFFERS from {r['file']}"
        elif saved:
            state = f"not served, but {r['file']} exists"
        elif served:
            state = f"served, with no {r['file']} here"
        else:
            state = "none (not turned on)"
        lines.append(f"{r['what']}: {state}")
    return lines


def openbao_check_mismatches(results):
    """The CAs whose served copy differs from the file, or whose file
    exists while nothing is served."""
    return [r["what"] for r in results or [] if (r.get("saved") and r.get("served") != r.get("saved"))]


def openbao_restore_refusal(status, host, confirm="", snapshot_exists=True):
    """Why openbao-restore.yaml won't restore, or "" when it will.
    status: its /v1/sys/health status (-1 for no answer). An active
    OpenBao is taken to hold data: restoring over it needs the host named
    again (-e confirm_restore=<host>)."""
    if not snapshot_exists:
        return "That snapshot file doesn't exist."
    if status == -1:
        return f"{host} doesn't answer, so what would be restored over can't be checked."
    if status == 501:
        return (f"{host} isn't initialized: a wiped OpenBao is restored by hand (roles/openbao/README.md, "
                "Backups), not by this playbook.")
    if status == 503:
        return f"{host} is sealed: unseal it first (the Unseal button, or bao operator unseal)."
    if status != 200:
        return f"{host} answered HTTP {status}; it must be active to restore over."
    if confirm != host:
        return (f"{host} is active, and restoring replaces everything in it with the snapshot. "
                f"A snapshot of it is taken first. To go ahead, pass -e confirm_restore={host}.")
    return ""


class FilterModule:
    def filters(self):
        return {
            "openbao_identity": openbao_identity,
            "openbao_identity_problems": openbao_identity_problems,
            "openbao_identity_added": openbao_identity_added,
            "openbao_check_lines": openbao_check_lines,
            "openbao_check_mismatches": openbao_check_mismatches,
            "openbao_restore_refusal": openbao_restore_refusal,
        }
