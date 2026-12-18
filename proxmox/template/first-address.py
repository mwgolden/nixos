"""Gives a VM that was never deployed the address Proxmox has for it.

Runs at boot on the NixOS template and on its clones until their first
deploy replaces the system (proxmox/template/first-address.nix). Proxmox
writes the VM's cloud-init settings (ipconfig0, nameserver, searchdomain)
to a "cidata" drive, regenerated at each start. This reads network-config
from it, finds the entry for ens18 by its MAC address, and sets that address,
the default route and the nameservers. Nothing else on the drive is used.

If the drive or the entry is missing, it says so in the journal and changes
nothing: the VM then has no address, and the deploy that waits for it says
where to look (docs/plans/TEMPLATE-IP.md).
"""

import ipaddress
import os
import subprocess
import sys
import tempfile
import time

DRIVE = "/dev/disk/by-label/cidata"
INTERFACE = "ens18"


def parse(text, mac):
    """The static IPv4 settings for the card with this MAC address in a
    nocloud network-config (version 1), or None when there are none.

    Returns {ip, prefix_length, gateway, nameservers, search}. gateway is ""
    when the subnet has none.
    """
    import yaml

    doc = yaml.safe_load(text) or {}
    if doc.get("version") != 1:
        return None
    entries = doc.get("config") or []
    mac = mac.strip().lower()
    card = next((e for e in entries if e.get("type") == "physical"
                 and str(e.get("mac_address", "")).lower() == mac), None)
    if card is None:
        return None
    subnet = next((s for s in card.get("subnets") or [] if s.get("type") == "static"
                   and ":" not in str(s.get("address", ""))), None)
    if subnet is None:
        return None

    address = str(subnet["address"])
    if "/" in address:
        iface = ipaddress.IPv4Interface(address)
    else:
        iface = ipaddress.IPv4Interface(f"{address}/{subnet.get('netmask', '255.255.255.255')}")

    nameservers = [str(a) for a in subnet.get("dns_nameservers") or []]
    search = [str(s) for s in subnet.get("dns_search") or []]
    for e in entries:
        if e.get("type") == "nameserver":
            nameservers += [str(a) for a in e.get("address") or []]
            search += [str(s) for s in e.get("search") or []]

    return {
        "ip": str(iface.ip),
        "prefix_length": iface.network.prefixlen,
        "gateway": str(subnet.get("gateway") or ""),
        "nameservers": list(dict.fromkeys(nameservers)),
        "search": list(dict.fromkeys(search)),
    }


def commands(cfg, interface=INTERFACE):
    """The ip commands that apply cfg to interface."""
    cmds = [
        ["ip", "link", "set", interface, "up"],
        ["ip", "-4", "addr", "replace", f"{cfg['ip']}/{cfg['prefix_length']}", "dev", interface],
    ]
    if cfg["gateway"]:
        cmds.append(["ip", "-4", "route", "replace", "default", "via", cfg["gateway"], "dev", interface])
    return cmds


def resolv_conf(cfg):
    """resolv.conf lines for cfg's nameservers and search domains, or ""."""
    lines = [f"nameserver {n}" for n in cfg["nameservers"]]
    if cfg["search"]:
        lines.append("search " + " ".join(cfg["search"]))
    return "\n".join(lines) + "\n" if lines else ""


def _wait_for(path, seconds):
    deadline = time.monotonic() + seconds
    while not os.path.exists(path):
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


def _say(message):
    print(f"nixlab-first-address: {message}", flush=True)


def main():
    if not _wait_for(f"/sys/class/net/{INTERFACE}", 30):
        _say(f"no {INTERFACE} network card; nothing set")
        return 0
    if not _wait_for(DRIVE, 30):
        _say(f"no cloud-init drive ({DRIVE}); {INTERFACE} has no address. "
             "Add one in Proxmox (a CloudInit drive, with ipconfig0 set).")
        return 0
    with open(f"/sys/class/net/{INTERFACE}/address") as f:
        mac = f.read().strip()

    with tempfile.TemporaryDirectory() as mnt:
        subprocess.run(["mount", "-o", "ro", DRIVE, mnt], check=True)
        try:
            with open(os.path.join(mnt, "network-config")) as f:
                text = f.read()
        except FileNotFoundError:
            text = ""
        finally:
            subprocess.run(["umount", mnt], check=True)

    cfg = parse(text, mac) if text else None
    if cfg is None:
        _say(f"the cloud-init drive has no static IPv4 address for {INTERFACE} ({mac}); "
             "nothing set. Check ipconfig0 in Proxmox.")
        return 0

    for cmd in commands(cfg):
        subprocess.run(cmd, check=True)
    conf = resolv_conf(cfg)
    if conf:
        subprocess.run(["resolvconf", "-a", INTERFACE], input=conf, text=True, check=True)
    _say(f"{INTERFACE} is {cfg['ip']}/{cfg['prefix_length']}"
         + (f" via {cfg['gateway']}" if cfg["gateway"] else "")
         + (f", nameservers {', '.join(cfg['nameservers'])}" if cfg["nameservers"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
