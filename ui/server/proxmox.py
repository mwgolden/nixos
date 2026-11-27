"""Reading Proxmox, for which hosts are deployed. Read-only: the only call
is the node's VM list (GET /nodes/<node>/qemu). Nothing here changes
anything in Proxmox.

The settings are the playbooks': proxmox/vars.yaml for the host, user,
token ID and node, and PROXMOX_TOKEN_SECRET from the environment or, if
it isn't set there, from proxmox/.env.
"""

import os
import pathlib
import shlex
import threading
import time
import warnings

ENV_FILE = pathlib.Path("proxmox") / ".env"


def read_env_file(path):
    """The NAME=value assignments in a shell file such as proxmox/.env
    (with or without 'export'). Values are unquoted but not expanded.
    Lines that aren't simple assignments are skipped."""
    values = {}
    try:
        text = pathlib.Path(path).read_text()
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            continue
        if words and words[0] == "export":
            words = words[1:]
        if len(words) != 1 or "=" not in words[0]:
            continue
        name, _, value = words[0].partition("=")
        if name.isidentifier():
            values[name] = value
    return values


def token_secret(root, environ=os.environ):
    return environ.get("PROXMOX_TOKEN_SECRET") or \
        read_env_file(pathlib.Path(root) / ENV_FILE).get("PROXMOX_TOKEN_SECRET", "")


def _client(settings, secret):
    from proxmoxer import ProxmoxAPI  # only needed when Proxmox is read

    return ProxmoxAPI(settings["proxmox_api_host"], user=settings["proxmox_api_user"],
                      token_name=settings["proxmox_api_token_id"], token_value=secret,
                      verify_ssl=bool(settings.get("proxmox_validate_certs", True)), timeout=10)


class Proxmox:
    """The node's VM list, kept for max_age seconds so that opening a few
    pages doesn't ask Proxmox each time."""

    def __init__(self, root, settings, max_age=15, client=_client, clock=time.monotonic):
        self.root = pathlib.Path(root)
        self.settings = settings
        self.max_age = max_age
        self.client = client
        self.clock = clock
        self.lock = threading.Lock()
        self.cached = None
        self.cached_at = None

    def vms(self, refresh=False):
        """{"available": bool, "error": str or None, "age": seconds,
        "vms": [{"vmid", "name", "status", "template", "tags"}]}."""
        with self.lock:
            now = self.clock()
            if refresh or self.cached is None or now - self.cached_at > self.max_age:
                self.cached = self._read()
                self.cached_at = now
            return {**self.cached, "age": round(now - self.cached_at, 1)}

    def _read(self):
        secret = token_secret(self.root)
        if not secret:
            return {"available": False, "vms": [],
                    "error": "PROXMOX_TOKEN_SECRET is not set, in the environment or proxmox/.env."}
        missing = [k for k in ("proxmox_api_host", "proxmox_api_user", "proxmox_api_token_id", "proxmox_node")
                   if not self.settings.get(k)]
        if missing:
            return {"available": False, "vms": [], "error": f"proxmox/vars.yaml doesn't set {', '.join(missing)}."}
        try:
            with warnings.catch_warnings():
                # proxmox_validate_certs: false is the project's setting;
                # don't log a warning for every request.
                warnings.simplefilter("ignore")
                api = self.client(self.settings, secret)
                rows = api.nodes(self.settings["proxmox_node"]).qemu.get()
        except Exception as err:  # noqa: BLE001 - any failure means "not available"
            message = str(err).replace(secret, "…") or type(err).__name__
            return {"available": False, "vms": [], "error": f"Couldn't read Proxmox: {message}"}
        vms = [{"vmid": int(r["vmid"]), "name": r.get("name"), "status": r.get("status"),
                "template": bool(r.get("template")), "tags": r.get("tags") or ""} for r in rows]
        return {"available": True, "vms": sorted(vms, key=lambda v: v["vmid"]), "error": None}
