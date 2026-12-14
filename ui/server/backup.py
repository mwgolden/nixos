"""A backup to download: everything the UI machine holds that can't be made
again (docs/plans/HOME-CORE.md, 4.2 and 4.4; roadmap S12.6), as one
.tar.gz for an admin to keep somewhere else.

    secrets/                 every network's files, OpenBao's init files
                             (unseal keys, root token) and snapshots among them
    proxmox/.env             the Proxmox token and where the keys are
    keys/<file>              the key files proxmox/.env names
    ui/users.json            the UI's accounts
    openbao/<network>/<host>.json
                             each host's secrets as OpenBao holds them, for
                             networks whose OpenBao this machine reaches
    README.txt               what is here, what isn't, and when

It isn't encrypted: keep it as you would secrets/ itself. Making one is
logged in ui-state/secrets.log with the account, like reading secrets.
"""

import datetime
import io
import json
import pathlib
import re
import tarfile

from .secrets import SecretsError

KEY_VARIABLES = ("NIXOS_INSTALLER_KEY", "NIXOS_INSTALLER_PUBLIC_KEY",
                 "NIXOS_DEPLOYMENT_PUBLIC_KEY", "NIXOS_DEPLOYMENT_PRIVATE_KEY")


def _env_paths(text):
    """The key files proxmox/.env names, by variable."""
    out = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\s*(?:export\s+)?([A-Z_]+)=(.*)$", line)
        if match and match.group(1) in KEY_VARIABLES:
            value = match.group(2).strip().strip("\"'")
            if value:
                out[match.group(1)] = value
    return out


class Backup:
    def __init__(self, root, networks, host_secrets, users_file=None, clock=None):
        self.root = pathlib.Path(root)
        self.networks = networks
        self.host_secrets = host_secrets
        self.users_file = pathlib.Path(users_file) if users_file else None
        self.clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))

    def _openbao_export(self):
        """{network: {host: values}} for each network whose secrets are in an
        OpenBao this machine reaches, and notes on the ones left out."""
        inventory = self.networks.inventory()
        out, notes = {}, []
        for network in sorted(inventory["networks"]):
            store = self.networks.nc.network_secrets_store(inventory, network)
            if not store or not (self.root / store["init_file"]).is_file():
                continue
            if store.get("via_router"):
                notes.append(f"{network}: its OpenBao ({store['host_id']}) is behind {store['via_router']}, "
                             f"which the UI machine doesn't reach; its files in secrets/{network}/ are here, "
                             "its secrets in OpenBao aren't.")
                continue
            try:
                names = self.host_secrets.list_store(store)
                out[network] = {name: self.host_secrets._store_values(store, name) or {} for name in names}
            except SecretsError as err:
                notes.append(f"{network}: couldn't read OpenBao on {store['name']}: {err}")
        return out, notes

    def make(self, user):
        """(file name, bytes of the .tar.gz)."""
        now = self.clock()
        stamp = now.strftime("%Y%m%d-%H%M%S")
        top = f"nixlab-backup-{stamp}"
        buffer = io.BytesIO()
        included, notes = [], []
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            def add_file(path, arcname):
                info = tar.gettarinfo(str(path), arcname=f"{top}/{arcname}")
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o600
                with path.open("rb") as f:
                    tar.addfile(info, f)
                included.append(arcname)

            def add_text(arcname, text):
                data = text.encode()
                info = tarfile.TarInfo(f"{top}/{arcname}")
                info.size, info.mode, info.mtime = len(data), 0o600, int(now.timestamp())
                tar.addfile(info, io.BytesIO(data))
                included.append(arcname)

            secrets = self.root / "secrets"
            for path in sorted(p for p in secrets.rglob("*") if p.is_file()):
                add_file(path, str(path.relative_to(self.root)))
            env = self.root / "proxmox" / ".env"
            if env.is_file():
                add_file(env, "proxmox/.env")
                for variable, value in _env_paths(env.read_text()).items():
                    key = pathlib.Path(value).expanduser()
                    key = key if key.is_absolute() else self.root / key
                    if key.is_file():
                        add_file(key, f"keys/{key.name}")
                    else:
                        notes.append(f"{variable} names {value}, which isn't there.")
            else:
                notes.append("proxmox/.env isn't there.")
            if self.users_file and self.users_file.is_file():
                add_file(self.users_file, "ui/users.json")
            exported, export_notes = self._openbao_export()
            notes += export_notes
            for network, hosts in exported.items():
                for name, values in sorted(hosts.items()):
                    add_text(f"openbao/{network}/{name}.json", json.dumps(values, indent=2) + "\n")
            add_text("README.txt", self._readme(now, user, included, notes))
        self.host_secrets._log(user, "*", "backup", [])
        return f"{top}.tar.gz", buffer.getvalue()

    def _readme(self, now, user, included, notes):
        lines = [
            f"nixlab backup, made {now.isoformat(timespec='seconds')} by {user} from the UI machine.",
            "",
            "It holds everything the UI machine has that can't be made again: every network's",
            "secrets/ (OpenBao's unseal keys and root token are in secrets/<network>/<host>-init.json),",
            "proxmox/.env and its key files (keys/), the UI's accounts (ui/users.json), and each",
            "host's secrets as OpenBao holds them (openbao/<network>/<host>.json).",
            "",
            "It isn't encrypted. Keep it as carefully as those files themselves, and off the UI",
            "machine and OpenBao. To set up a lost UI machine again, unpack it on a workstation",
            "and run playbooks/ui-host.yaml with -e ui_host_bootstrap_from=<this folder> and",
            "-e ui_host_networks_from=<the network repository's URL or a clone>: it installs",
            "secrets/, proxmox/.env with these keys, and the accounts (README.md, When something",
            "breaks).",
            "",
        ]
        if notes:
            lines += ["Not included:"] + [f"- {n}" for n in notes] + [""]
        lines += ["Files:"] + [f"  {f}" for f in included] + [""]
        return "\n".join(lines)
