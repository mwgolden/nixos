"""SSH certificates from an OpenBao SSH user CA, for the Certificates page:
what scripts/ssh-cert does, through OpenBao's HTTP API, so the machine
running the app needs no bao CLI.

Nothing here writes a file. The certificate goes back to the browser,
which downloads it: the app may run on another machine than the one you
SSH from (its own VM, say), and the key it signs is a public key you give
it. A certificate isn't secret, so it is safe to send back.

The password and TOTP code are only passed on to OpenBao, over HTTPS
checked against the CA's certificate in secrets/. They are never stored
or logged, and never put in an error message. The token they get is used
for these requests only and revoked before the answer is sent.
"""

import base64
import binascii
import ipaddress
import pathlib
import re
import struct

# Public key types OpenBao's SSH engine signs, and how many length-prefixed
# fields their certificates have between the nonce and the serial number.
KEY_TYPES = {
    "ssh-ed25519": 1,
    "ssh-rsa": 2,
    "ecdsa-sha2-nistp256": 2,
    "ecdsa-sha2-nistp384": 2,
    "ecdsa-sha2-nistp521": 2,
    "sk-ssh-ed25519@openssh.com": 2,
    "sk-ecdsa-sha2-nistp256@openssh.com": 3,
}
TTL_RE = re.compile(r"^[1-9][0-9]{0,4}[smh]$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]*$")
CERT_DIR = "~/.ssh/nixlab"


class CertError(Exception):
    """A problem to show as it is, with an HTTP status."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def public_key(text):
    """The one-line OpenSSH public key in text, checked, without its
    comment. Raises CertError, saying what's wrong, for anything else."""
    text = (text or "").strip()
    if "PRIVATE KEY" in text:
        raise CertError("That's a private key. Never paste it anywhere: give the public key, the .pub file "
                        "next to it (such as ~/.ssh/id_ed25519.pub).")
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise CertError("Give one public key, the single line in a .pub file such as ~/.ssh/id_ed25519.pub.")
    words = lines[0].split()
    if len(words) < 2:
        raise CertError("That isn't an OpenSSH public key: it should look like 'ssh-ed25519 AAAA… you@host'.")
    kind, blob = words[0], words[1]
    if kind.endswith("-cert-v01@openssh.com"):
        raise CertError("That's a certificate. Give the public key it was made for instead.")
    if kind not in KEY_TYPES:
        raise CertError(f"OpenBao doesn't sign {kind} keys. Use an ed25519 key: ssh-keygen -t ed25519")
    try:
        data = base64.b64decode(blob, validate=True)
        inner = _strings(data, 1)[0][0].decode()
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise CertError("That public key is damaged: its base64 part doesn't decode.")
    if inner != kind:
        raise CertError(f"That public key says it's {kind}, but holds a {inner} key.")
    return f"{kind} {blob}"


def _strings(data, count, pos=0):
    """count length-prefixed fields from data at pos, and where they end."""
    out = []
    for _ in range(count):
        if pos + 4 > len(data):
            raise ValueError("truncated")
        (size,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if pos + size > len(data):
            raise ValueError("truncated")
        out.append(data[pos:pos + size])
        pos += size
    return out, pos


def certificate_facts(line):
    """{"key_id", "principals", "valid_after", "valid_before"} of an OpenSSH
    certificate line (times as Unix seconds), or None if it can't be read."""
    try:
        kind, blob = line.split()[:2]
        fields = KEY_TYPES[kind.replace("-cert-v01@openssh.com", "")]
        data = base64.b64decode(blob, validate=True)
        _, pos = _strings(data, 2 + fields)  # type, nonce, the key's own fields
        _serial, _type = struct.unpack_from(">QI", data, pos)
        (key_id, principals), pos = _strings(data, 2, pos + 12)
        valid_after, valid_before = struct.unpack_from(">QQ", data, pos)
        names, at = [], 0
        while at < len(principals):
            (name,), at = _strings(principals, 1, at)
            names.append(name.decode())
        return {"key_id": key_id.decode(), "principals": names,
                "valid_after": valid_after, "valid_before": valid_before}
    except (KeyError, ValueError, struct.error, binascii.Error, UnicodeDecodeError):
        return None


def _patterns(net):
    """Which hosts a network's SSH blocks match: a home network's DNS isn't
    this project's, so its hosts are matched by address only."""
    prefix = ".".join(str(ipaddress.IPv4Network(net["cidr"]).network_address).split(".")[:3]) + ".*"
    return [prefix] if net["type"] == "home" else [f"*.{net['domain']}", prefix]


class Certificates:
    """The SSH user CAs in the network files, and signing with them.

    networks: ui.server.networks.Networks. session: something with a
    requests-style post(), for tests; a requests.Session by default."""

    def __init__(self, root, networks, session=None, timeout=10):
        self.root = pathlib.Path(root)
        self.networks = networks
        self.session = session
        self.timeout = timeout

    def authorities(self):
        """Every openbao host with ssh_user_ca: what it signs, who may ask,
        and the ~/.ssh/config and known_hosts lines for the networks that
        trust it. Raises InvalidNetworks if the files have problems."""
        inventory = self.networks.inventory()
        nc = self.networks.nc
        out = []
        for host in inventory["hosts"].values():
            settings = host.get("settings") or {}
            if host["type"] != "openbao" or settings.get("ssh_user_ca") is not True:
                continue
            endpoint = nc.openbao_endpoint(inventory, host["id"])
            admin_roles = set(nc.openbao_ssh_admin_roles(inventory, host["id"]))
            default_mfa = settings.get("admin_mfa") is True
            out.append({
                "id": host["id"],
                "url": endpoint["url"],
                "tls": bool(endpoint["ca_file"]),
                "max_ttl": settings.get("ssh_cert_max_ttl", "24h"),
                "roles": [{"name": r, "admin": r in admin_roles}
                          for r in nc.openbao_ssh_roles(inventory, host["id"])],
                "admins": [{"name": a.get("name"), "roles": list(a.get("roles") or []),
                            "mfa": a.get("mfa", default_mfa) is True}
                           for a in settings.get("admins") or [] if isinstance(a, dict)],
                "networks": [self._network(inventory, name, net, host)
                             for name, net in sorted(inventory["networks"].items())
                             if net["security"]["administrative_identity"]["provider"] == "openbao"
                             and net["security"]["administrative_identity"]["instance"] == host["id"]],
            })
        return sorted(out, key=lambda a: a["id"])

    def _network(self, inventory, name, net, ca):
        ai = net["security"]["administrative_identity"]
        principals = list(dict.fromkeys(list(ai["principals"].get("admin", [])) +
                                        list(ai["principals"].get("operator", [])) + ["homelab-admin"]))
        patterns = _patterns(net)
        known_hosts, problem = None, None
        if ai["ssh_host_ca"]:
            pub = self.root / "secrets" / ca["network"]["name"] / f"{ca['name']}-ssh-host-ca.pub"
            try:
                known_hosts = (f"@cert-authority {','.join(patterns)} {pub.read_text().strip()} "
                               f"nixlab {name} hosts")
            except OSError:
                problem = f"secrets/{ca['network']['name']}/{pub.name} doesn't exist yet: deploy {ca['id']} first."
        return {"name": name, "type": net["type"], "patterns": patterns,
                "certificates": [f"{p}-cert.pub" for p in principals],
                "known_hosts": known_hosts, "known_hosts_problem": problem}

    # Signing

    def sign(self, instance, user, password, totp, roles, key_text, ttl=""):
        """Logs in as user, signs key_text once per role, revokes the token.
        {"certificates": [{role, file, certificate, key_id, principals,
        valid_after, valid_before}], "errors": [{role, message}]}."""
        key = public_key(key_text)
        if not USER_RE.match(user or ""):
            raise CertError("Give your OpenBao login name, such as admin.")
        if not password:
            raise CertError("Give your OpenBao password.")
        if ttl and not TTL_RE.match(ttl):
            raise CertError("A lifetime is a number and s, m or h, such as 2h or 30m.")
        authority = next((a for a in self.authorities() if a["id"] == instance), None)
        if authority is None:
            raise CertError(f"{instance} isn't an OpenBao host with ssh_user_ca in the network files.", 404)
        known = {r["name"] for r in authority["roles"]}
        roles = list(dict.fromkeys(roles))
        if not roles:
            raise CertError("Pick at least one role.")
        unknown = [r for r in roles if r not in known]
        if unknown:
            raise CertError(f"{instance} doesn't sign {', '.join(unknown)}.")
        if not authority["tls"]:
            raise CertError(f"{authority['url']} is plain HTTP: the CA needs settings.tls so your password "
                            "doesn't cross the network in clear.", 409)
        net, name = instance.split(".", 1)
        verify = self.root / "secrets" / net / f"{name}-tls.crt"
        if not verify.is_file():
            raise CertError(f"secrets/{net}/{verify.name} is missing, so OpenBao's certificate can't be "
                            f"checked. Deploy {instance} first.", 409)

        bao = _Bao(self.session, authority["url"], str(verify), self.timeout)
        token = bao.login(user, password, (totp or "").strip())
        certificates, errors = [], []
        try:
            for role in roles:
                body = {"public_key": key, "valid_principals": role}
                if ttl:
                    body["ttl"] = ttl
                status, data = bao.post(f"ssh-client-signer/sign/{role}", body, token)
                signed = (data.get("data") or {}).get("signed_key") if status == 200 else None
                if not signed:
                    errors.append({"role": role, "message": _refusal(status, data, role)})
                    continue
                signed = signed.strip()
                certificates.append({"role": role, "file": f"{role}-cert.pub", "certificate": signed + "\n",
                                     **(certificate_facts(signed) or {})})
        finally:
            bao.post("auth/token/revoke-self", {}, token, quiet=True)
        return {"certificates": certificates, "errors": errors, "directory": CERT_DIR}


def _messages(data):
    return "; ".join(str(m) for m in (data.get("errors") or []) if m) if isinstance(data, dict) else ""


def _refusal(status, data, role):
    text = _messages(data)
    if status == 403:
        return f"You may not sign {role}: it isn't one of your roles (OpenBao: permission denied)."
    return f"OpenBao refused: {text or f'HTTP {status}'}"


class _Bao:
    def __init__(self, session, url, verify, timeout):
        if session is None:
            import requests
            session = requests.Session()
        self.session, self.url, self.verify, self.timeout = session, url.rstrip("/"), verify, timeout

    def post(self, path, body, token=None, quiet=False):
        """(status, JSON body). Raises CertError if OpenBao can't be
        reached, unless quiet."""
        headers = {"X-Vault-Token": token} if token else {}
        try:
            response = self.session.post(f"{self.url}/v1/{path}", json=body, headers=headers,
                                         verify=self.verify, timeout=self.timeout)
        except Exception as err:  # the request's own text never includes the body
            if quiet:
                return 0, {}
            raise CertError(f"Couldn't reach OpenBao at {self.url}: {type(err).__name__}. "
                            "Is it running, and reachable from the machine the app runs on?", 502)
        try:
            data = response.json()
        except ValueError:
            data = {}
        return response.status_code, data if isinstance(data, dict) else {}

    def login(self, user, password, totp):
        status, data = self.post(f"auth/userpass/login/{user}", {"password": password})
        if status != 200:
            text = _messages(data)
            if "invalid username or password" in text or status in (400, 403):
                raise CertError("OpenBao refused the login: wrong user name or password.", 403)
            raise CertError(f"OpenBao refused the login: {text or f'HTTP {status}'}", 502)
        auth = data.get("auth") or {}
        if auth.get("client_token"):
            return auth["client_token"]
        need = auth.get("mfa_requirement") or {}
        methods = [m for c in (need.get("mfa_constraints") or {}).values() for m in c.get("any") or []]
        totp_ids = [m["id"] for m in methods if m.get("type") == "totp" and m.get("id")]
        if not need.get("mfa_request_id") or not totp_ids:
            raise CertError("OpenBao's login answer had no token and no TOTP step this page knows.", 502)
        if not totp:
            raise CertError("This login needs a TOTP code from your authenticator app as well.", 403)
        status, data = self.post("sys/mfa/validate", {"mfa_request_id": need["mfa_request_id"],
                                                      "mfa_payload": {totp_ids[0]: [totp]}})
        token = (data.get("auth") or {}).get("client_token") if status == 200 else None
        if not token:
            raise CertError("OpenBao refused the TOTP code. Codes change every 30 seconds; try the next one.", 403)
        return token
