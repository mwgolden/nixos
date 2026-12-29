"""OpenBao's state, for the header (docs/plans/HOME-CORE.md, section 5).

Each openbao host's /v1/sys/health, which needs no token: active,
standby, sealed or not initialized, or unreachable. An OpenBao on an
isolated network is behind its router, which this machine doesn't reach
directly, so it isn't checked: it says so instead.

unseal() is the one change: an admin's Unseal button gives a sealed
OpenBao the keys from its init file in secrets/.

The state also carries the tokens' warnings, from the daily renewal's
record (playbooks/openbao-renew-tokens.yaml, ui-state/openbao-tokens.json):
a token refused (expired or revoked), one not renewed that expires within
WARN_DAYS or whose expiry isn't known, and a record older than STALE_DAYS
(the timer isn't running). No record, no warnings: the renewal hasn't run
on this machine yet.
"""

import datetime
import json
import threading
import time

# /v1/sys/health answers with a status per state; these make them distinct.
HEALTH = "/v1/sys/health?standbyok=false&sealedcode=503&uninitcode=501&standbycode=429"
STATES = {200: "active", 429: "standby", 503: "sealed", 501: "not initialized"}

TOKENS_RECORD = "ui-state/openbao-tokens.json"
WARN_DAYS = 7
STALE_DAYS = 2


def _when(value):
    try:
        moment = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def token_warnings(record, now=None):
    """[{openbao, name, file, message}] for the header, from the renewal's
    record (or None). Never holds a token: the record has none."""
    if not isinstance(record, dict):
        return []
    now = now or datetime.datetime.now(datetime.timezone.utc)
    warnings = []
    checked = _when(record.get("checked"))
    if checked and now - checked > datetime.timedelta(days=STALE_DAYS):
        warnings.append({"openbao": "", "name": "", "file": "",
                         "message": f"The OpenBao tokens were last renewed {checked:%Y-%m-%d}: is the "
                                    "nixlab-openbao-tokens timer running? (journalctl -u nixlab-openbao-tokens)"})
    for t in record.get("tokens") or []:
        if not isinstance(t, dict):
            continue
        what = {key: str(t.get(key) or "") for key in ("openbao", "name", "file")}
        state, expires = t.get("state"), _when(t.get("expires")) if t.get("expires") else None
        if state == "refused":
            message = (f"{what['name']} ({what['file']}) was refused by {what['openbao']}: expired or revoked. "
                       f"Deploy {what['openbao']} to make it again.")
        elif expires and expires <= now:
            message = (f"{what['name']} ({what['file']}) expired {expires:%Y-%m-%d %H:%M} UTC. "
                       f"Deploy {what['openbao']} to make it again.")
        elif expires and expires - now <= datetime.timedelta(days=WARN_DAYS):
            why = f" ({t.get('error')})" if state != "renewed" and t.get("error") else ""
            message = (f"{what['name']} ({what['file']}) expires {expires:%Y-%m-%d %H:%M} UTC{why}. "
                       f"It renews itself daily once {what['openbao']} can be reached; a deploy of it renews it too.")
        elif state != "renewed" and not expires:
            message = (f"{what['name']} ({what['file']}) couldn't be renewed ({t.get('error') or state}) "
                       f"and when it expires isn't known. Deploy {what['openbao']} if it doesn't recover.")
        else:
            continue
        warnings.append({**what, "message": message})
    return warnings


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
        """{"hosts": [{id, url, state, version, error}], "tokens":
        [{openbao, name, file, message}]}, kept for max_age seconds. Raises InvalidNetworks when the files have problems."""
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
        result = {"hosts": sorted(hosts, key=lambda h: h["id"]), "tokens": token_warnings(self._record())}
        with self.lock:
            self.cached, self.cached_at = result, self.clock()
        return result

    def _record(self):
        try:
            return json.loads((self.root / TOKENS_RECORD).read_text())
        except (OSError, ValueError):
            return None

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

    def unseal(self, host_id):
        """Unseals an openbao host with the keys in its init file, one at a
        time until it says it's unsealed. The keys are never returned or
        logged. Returns its new state; raises UnsealError, saying why."""
        inventory = self.networks.inventory()
        host = inventory["hosts"].get(host_id)
        if not host or host["type"] != "openbao":
            raise UnsealError(f"{host_id} isn't an openbao host in the network files.", 404)
        endpoint = self.networks.nc.openbao_endpoint(inventory, host_id)
        if endpoint["via_router"]:
            raise UnsealError(f"{host_id} is behind {endpoint['via_router']}; unseal it from a deploy or by hand.", 409)
        try:
            init = json.loads((self.root / endpoint["init_file"]).read_text())
        except (OSError, ValueError):
            raise UnsealError(f"{endpoint['init_file']} is missing or unreadable, so there are no keys to unseal with.", 409)
        keys = init.get("unseal_keys_b64") or []
        if not keys:
            raise UnsealError(f"{endpoint['init_file']} has no unseal keys (handed out?): unseal by hand.", 409)
        verify = str(self.root / endpoint["ca_file"]) if endpoint["ca_file"] else True
        sealed = True
        for key in keys:
            try:
                response = self._session().post(endpoint["url"] + "/v1/sys/unseal", json={"key": key}, verify=verify,
                                                timeout=self.timeout)
            except Exception as err:
                raise UnsealError(f"No answer from {endpoint['url']}: {type(err).__name__}.", 502)
            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.status_code != 200:
                raise UnsealError(f"OpenBao refused: {'; '.join(body.get('errors') or []) or response.status_code}", 502)
            sealed = body.get("sealed", True)
            if not sealed:
                break
        with self.lock:
            self.cached = None
        if sealed:
            raise UnsealError(f"Still sealed after the {len(keys)} key(s) in {endpoint['init_file']}: it needs more.", 409)
        return {"id": host_id, "state": "unsealed"}


class UnsealError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status

