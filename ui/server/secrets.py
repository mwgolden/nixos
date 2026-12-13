"""Hosts' secrets, for admins (roadmap S12.4; secrets/README.md).

Each host's secrets are where its deploy reads them (roles/host_secrets):
the network's OpenBao once it has been deployed (its init file exists),
at <network>/<host> in the KV mount named after the network, and
secrets/<network>/<host>.env otherwise. Deploys make what's missing from
the type's roles/<type>/secrets.yaml (S12.3); here an admin can see them
and set values of their own.

- listing() says, for every host whose type has secrets or that has some,
  where they are and which keys are set, never a value.
- read() returns the values. write() changes some and keeps the rest:
  in OpenBao as a new version, and in the file too when there is one, so
  the two still agree and the next deploy doesn't stop on a difference.
  app.py asks for a fresh code before either.

Every read and write is logged, with the account and the key names only,
to ui-state/secrets.log. OpenBao is reached with the network's deploy
token, or the root token until there is one, as deploys do.
"""

import datetime
import json
import pathlib
import re

import yaml

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LINE_RE = re.compile(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_@%+=:,./~-]*$")


class SecretsError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def parse_env(text):
    """KEY=value lines into a dict, as roles/dotenv reads them."""
    values = {}
    for line in (text or "").splitlines():
        match = LINE_RE.match(line)
        if match:
            value = match.group(3).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[match.group(2)] = value
    return values


def env_value(value):
    """A value as written in a .env file that roles/dotenv reads back the same."""
    if SAFE_VALUE.match(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    raise SecretsError("A value can't hold both kinds of quote.")


def env_updated(text, values):
    """The file's text with each key in values set: its line changed where
    there is one, comments and other lines kept, new keys added at the end."""
    lines = (text or "").splitlines()
    done = set()
    for i, line in enumerate(lines):
        match = LINE_RE.match(line)
        if match and match.group(2) in values and match.group(2) not in done:
            lines[i] = f"{match.group(1)}{match.group(2)}={env_value(values[match.group(2)])}"
            done.add(match.group(2))
    lines += [f"{k}={env_value(v)}" for k, v in values.items() if k not in done]
    return "\n".join(lines) + "\n"


class HostSecrets:
    def __init__(self, root, networks, session=None, timeout=10, clock=None):
        self.root = pathlib.Path(root)
        self.networks = networks
        self.session = session
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.log_file = self.root / "ui-state" / "secrets.log"

    def _session(self):
        if self.session is None:
            import requests
            self.session = requests.Session()
        return self.session

    # Where a host's secrets are

    def _spec(self, kind):
        path = self.root / "roles" / kind / "secrets.yaml"
        try:
            return yaml.safe_load(path.read_text()) or {}
        except (OSError, yaml.YAMLError):
            return {}

    def _place(self, inventory, host):
        network = host["network"]["name"]
        place = {"file": f"secrets/{network}/{host['name']}.env", "store": None}
        store = self.networks.nc.network_secrets_store(inventory, network)
        if store and (self.root / store["init_file"]).is_file():
            place["store"] = store
        return place

    def _host(self, host_id):
        inventory = self.networks.inventory()
        host = inventory["hosts"].get(host_id)
        if not host or host["type"] == "router":
            raise SecretsError(f"{host_id} isn't a host with secrets in the network files.", 404)
        return inventory, host

    # OpenBao

    def _bao(self, store, method, body=None, path=None):
        if store.get("via_router"):
            raise SecretsError(f"OpenBao on {store['name']} is behind {store['via_router']}, which this machine "
                               "doesn't reach directly; change its secrets with bao on the router.", 409)
        token_file = self.root / store["deploy_token_file"]
        try:
            token = token_file.read_text().strip()
        except OSError:
            token = ""
        if not token:
            try:
                token = json.loads((self.root / store["init_file"]).read_text()).get("root_token", "")
            except (OSError, ValueError):
                token = ""
        verify = str(self.root / store["ca_file"]) if store.get("ca_file") else True
        url = f"{store['url']}/v1/{path or (store['mount'] + '/data/' + store['_name'])}"
        try:
            response = self._session().request(method, url, json=body, verify=verify, timeout=self.timeout,
                                               headers={"X-Vault-Token": token})
        except Exception as err:
            raise SecretsError(f"No answer from OpenBao on {store['name']} ({store['url']}): "
                               f"{type(err).__name__}. Is it up and unsealed?", 502)
        if method in ("GET", "LIST") and response.status_code == 404:
            return None
        if response.status_code not in (200, 204):
            try:
                errors = "; ".join(response.json().get("errors") or [])
            except ValueError:
                errors = ""
            raise SecretsError(f"OpenBao on {store['name']} answered HTTP {response.status_code}"
                               f"{': ' + errors if errors else ''}.", 502)
        return response.json() if response.text else {}

    def list_store(self, store):
        """The names a network's KV mount holds secrets under."""
        answer = self._bao(store, "LIST", path=f"{store['mount']}/metadata/")
        return sorted(k for k in ((answer or {}).get("data") or {}).get("keys", []) if not k.endswith("/"))

    def _store_values(self, store, name):
        store = {**store, "_name": name}
        answer = self._bao(store, "GET")
        data = ((answer or {}).get("data") or {}).get("data")
        return data if isinstance(data, dict) else None

    def _file_values(self, place):
        path = self.root / place["file"]
        return parse_env(path.read_text()) if path.is_file() else None

    def _values(self, place, name):
        """The values the deploy would use, or None when there are none."""
        if place["store"]:
            stored = self._store_values(place["store"], name)
            if stored is not None:
                return stored
        return self._file_values(place)

    def _where(self, place, name):
        if place["store"]:
            store = place["store"]
            return f"{store['mount']}/{name} in OpenBao on {store['name']}"
        return place["file"]

    # What app.py calls

    def listing(self):
        """{"hosts": [{id, network, name, type, where, keys: [{key, set,
        made}], error}]}: every host whose type has secrets.yaml or that has
        secrets. made: whether its deploy makes it when missing. No values."""
        inventory = self.networks.inventory()
        out = []
        for host in sorted(inventory["hosts"].values(), key=lambda h: h["id"]):
            if host["type"] == "router":
                continue
            spec = self._spec(host["type"])
            place = self._place(inventory, host)
            entry = {"id": host["id"], "network": host["network"]["name"], "name": host["name"],
                     "type": host["type"], "where": self._where(place, host["name"]), "keys": [], "error": None}
            try:
                values = self._values(place, host["name"])
            except SecretsError as err:
                values, entry["error"] = None, str(err)
            if not spec and values is None:
                continue
            keys = list(spec) + [k for k in (values or {}) if k not in spec]
            entry["keys"] = [{"key": k, "set": k in (values or {}), "made": k in spec} for k in keys]
            out.append(entry)
        return {"hosts": out}

    def read(self, host_id, user):
        """{"id", "where", "values"}, logged by key name."""
        inventory, host = self._host(host_id)
        place = self._place(inventory, host)
        values = self._values(place, host["name"]) or {}
        self._log(user, host_id, "read", sorted(values))
        return {"id": host_id, "where": self._where(place, host["name"]), "values": values}

    def write(self, host_id, changes, user):
        """Sets the keys in changes, keeping the others. Returns what read()
        does, plus "changed" (key names) and a reminder to deploy."""
        if not isinstance(changes, dict) or not changes:
            raise SecretsError("Nothing to change.")
        for key, value in changes.items():
            if not KEY_RE.match(str(key)):
                raise SecretsError(f"{key} isn't a key name: letters, digits and _, not starting with a digit.")
            if not isinstance(value, str) or not value or "\n" in value or "\r" in value:
                raise SecretsError(f"{key} needs a value on one line.")
        inventory, host = self._host(host_id)
        place = self._place(inventory, host)
        name = host["name"]
        current = self._values(place, name) or {}
        changed = sorted(k for k, v in changes.items() if current.get(k) != v)
        if not changed:
            return {**self.read(host_id, user), "changed": []}
        updated = {**current, **changes}
        if place["store"]:
            self._bao({**place["store"], "_name": name}, "POST", {"data": updated})
        path = self.root / place["file"]
        if path.is_file() or not place["store"]:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            text = env_updated(path.read_text() if path.is_file() else "", changes)
            new = path.with_name(path.name + ".new")
            new.write_text(text)
            new.chmod(0o600)
            new.replace(path)
        self._log(user, host_id, "write", changed)
        return {"id": host_id, "where": self._where(place, name), "values": updated, "changed": changed}

    def _log(self, user, host_id, action, keys):
        self.log_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.log_file.open("a") as log:
            log.write(json.dumps({"at": self.clock().isoformat(timespec="seconds"), "user": user,
                                  "host": host_id, "action": action, "keys": keys}) + "\n")
