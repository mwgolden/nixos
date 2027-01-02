"""The Proxmox storage check (docs/plans/SCHEDULED-CHECKS.md, E5): how full
each storage the project uses is, and the move snapshots left behind.

storage_findings() is pure: the node's storages (proxmox.py's storage) and
the names the project uses (the site's disk, cloud-init and ISO storages,
and the hosts' data disks) in, items out. A storage is warn from WARN and
bad from BAD full (decision 5), since an LVM-thin pool that fills stops
every VM on it; one the project names that Proxmox doesn't have, or that
isn't active, is bad.
"""

from .checks import Check

INTERVAL = 3600
WARN = 0.80
BAD = 0.90


def used_names(settings, inventory):
    """The storages the project puts things on: the site's disk_storage,
    cloudinit_storage and iso_storage, and every host's data disks'."""
    names = {settings.get(k) for k in ("disk_storage", "cloudinit_storage", "iso_storage")}
    for host in (inventory or {}).get("hosts", {}).values():
        for disk in host.get("data_disks") or []:
            names.add(disk.get("storage"))
    return sorted(n for n in names if isinstance(n, str) and n)


def _size(n):
    gb = n / 1024 ** 3
    return f"{gb / 1024:.1f} TB" if gb >= 1024 else f"{gb:.0f} GB"


def storage_findings(rows, names, warn=WARN, bad=BAD):
    """Items for the storages in names, from the node's rows."""
    by_name = {r["storage"]: r for r in rows}
    items = []
    for name in names:
        row = by_name.get(name)
        if row is None:
            items.append({"id": f"storage-missing:{name}", "severity": "bad", "subject": "proxmox", "link": "#/admin/site",
                          "text": f"Storage {name} is named in the settings or a network file, and Proxmox's node "
                                  "doesn't have it."})
            continue
        if not row["active"] or not row["enabled"]:
            items.append({"id": f"storage-inactive:{name}", "severity": "bad", "subject": "proxmox",
                          "text": f"Storage {name} isn't {'enabled' if not row['enabled'] else 'active'} on Proxmox, "
                                  "so nothing can be put on it."})
            continue
        if not row["total"]:
            continue
        share = row["used"] / row["total"]
        if share >= warn:
            thin = " An LVM-thin pool that fills stops every VM on it." if row.get("type") == "lvmthin" else ""
            items.append({"id": f"storage-full:{name}", "severity": "bad" if share >= bad else "warn",
                          "subject": "proxmox", "link": "#/templates/snapshots",
                          "text": f"Storage {name} is {share:.0%} full ({_size(row['used'])} of {_size(row['total'])})."
                                  f"{thin} Remove old snapshots, or free or add space."})
    return items


def snapshot_findings(view):
    """Items for the move snapshots older than the Snapshots tab's old_days,
    from Template.snapshots(): the same list the tab shows. Raises when
    Proxmox couldn't be read."""
    if not view["proxmox"]["available"]:
        raise RuntimeError(view["proxmox"]["error"] or "Couldn't read Proxmox.")
    items = []
    for snap in view["snapshots"]:
        if not snap.get("old"):
            continue
        host_id = f"{snap['network']}.{snap['host']}" if snap.get("network") else None
        items.append({"id": f"snapshot:{snap['vmid']}:{snap['name']}", "severity": "warn",
                      "subject": host_id or "proxmox", "link": "#/templates/snapshots",
                      "text": f"{host_id or snap['host']} (VM {snap['vmid']}) has kept its move snapshot {snap['name']} "
                              f"for {int(snap['age_days'])} days. On LVM-thin it takes more of the pool as the VM "
                              "writes: remove it, or roll back to it, on the Snapshots tab."})
    for error in view.get("errors") or []:
        items.append({"id": f"snapshot-read:{error}", "severity": "info", "subject": "proxmox", "text": error})
    return items


def check(proxmox, settings, files, template):
    """The Check, hourly: the storages' fullness and the old move snapshots.
    settings: the live settings (LiveSettings); files(): the selected
    release's Networks; template: the Templates page's Template."""
    def run(state):
        try:
            inventory = files().inventory()
        except Exception:  # noqa: BLE001 - files with problems: still check the site's storages
            inventory = None
        items = storage_findings(proxmox.storage(), used_names(settings.loaded.get("values") or {}, inventory))
        return items + snapshot_findings(template.snapshots()), None

    return Check("storage", "Proxmox storage", INTERVAL, run,
                 description="How full the storages the project uses are, and move snapshots kept more than 14 days.")
