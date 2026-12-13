"""OpenBao's state, for the header (docs/plans/HOME-CORE.md, section 5).

Each openbao host's /v1/sys/health, which needs no token: active,
standby, sealed or not initialized, or unreachable. Read-only. An OpenBao
on an isolated network is behind its router, which this machine doesn't
reach directly, so it isn't checked: it says so instead.
"""

import threading
import time

# /v1/sys/health answers with a status per state; these make them distinct.
HEALTH = "/v1/sys/health?standbyok=false&sealedcode=503&uninitcode=501&standbycode=429"
STATES = {200: "active", 429: "standby", 503: "sealed", 501: "not initialized"}


class OpenBaoHealth:
    def __init__(self, root, networks, session=None, max_age=10, timeout=4, clock=time.monotonic):
        self.root = root
        self.networks = networks
        self.session = session
        self.max_age, self.timeout, self.clock = max_age, timeout, clock
        self.lock = threading.Lock()
        self.cached, self.cached_at = None, None

    def _session(self):
        if self.session is None:
            import requests
            self.session = requests.Session()
        return self.session

    def state(self, refresh=False):
        """{"hosts": [{id, url, state, version, error}]}, kept for max_age
        seconds. Raises InvalidNetworks when the files have problems."""
        with self.lock:
            if not refresh and self.cached is not None and self.clock() - self.cached_at < self.max_age:
                return self.cached
        inventory = self.networks.inventory()
        hosts = []
        for host in inventory["hosts"].values():
            if host["type"] != "openbao":
                continue
            endpoint = self.networks.nc.openbao_endpoint(inventory, host["id"])
            hosts.append(self._check(host["id"], endpoint))
        result = {"hosts": sorted(hosts, key=lambda h: h["id"])}
        with self.lock:
            self.cached, self.cached_at = result, self.clock()
        return result

    def _check(self, host_id, endpoint):
        out = {"id": host_id, "url": endpoint["url"], "state": "unknown", "version": None, "error": None}
        if endpoint["via_router"]:
            out["error"] = f"Behind {endpoint['via_router']}, which this machine doesn't reach directly: not checked."
            return out
        verify = str(self.root / endpoint["ca_file"]) if endpoint["ca_file"] else True
        if endpoint["ca_file"] and not (self.root / endpoint["ca_file"]).is_file():
            out["error"] = f"{endpoint['ca_file']} is missing, so its certificate can't be checked."
            return out
        try:
            response = self._session().get(endpoint["url"] + HEALTH, verify=verify, timeout=self.timeout)
        except Exception as err:
            out.update(state="unreachable", error=f"No answer: {type(err).__name__}.")
            return out
        out["state"] = STATES.get(response.status_code, f"HTTP {response.status_code}")
        try:
            out["version"] = response.json().get("version")
        except ValueError:
            pass
        return out
