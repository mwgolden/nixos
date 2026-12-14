"""The UI machine's own TLS certificate, from home's OpenBao (roadmap S9.2;
docs/plans/HOME-CORE.md, 2.2). Run by a daily timer on the UI machine, as
the service's user:

    python -m ui.server.tlscert

Each run renews the UI's token (it is periodic: it lasts 768h from its
last renewal), then keeps the certificate while it is for these names,
chains to the trusted root, matches its key and has more than RENEW_DAYS
left. Otherwise it asks pki-nixlab/issue/ui for a new one, which OpenBao
makes the key for; the token may do nothing else. The server (ui.server)
picks up new files without a restart.

Settings, from the environment (ui-host/configuration.nix.j2 sets them):

    NIXLAB_UI_PKI_URL     OpenBao, such as https://192.168.1.20:8200
    NIXLAB_UI_PKI_CA      the root to trust, for OpenBao and the chain
    NIXLAB_UI_PKI_ISSUE   pki-nixlab/issue/ui
    NIXLAB_UI_PKI_TOKEN   the token's file (from the bootstrap set)
    NIXLAB_UI_NAMES       the names, comma-separated: nixlab.home.arpa,192.168.1.2
    NIXLAB_UI_TLS_CERT    where the certificate goes, with its chain
    NIXLAB_UI_TLS_KEY     where its key goes

Exits 0 with a message when there is no token yet (no bootstrap set), and
1 when OpenBao can't be reached or refuses, keeping the certificate it has.
"""

import datetime
import ipaddress
import os
import pathlib
import sys

import requests
from cryptography import x509
from cryptography.hazmat.primitives import serialization

RENEW_DAYS = 30
TIMEOUT = 15


def split_names(names):
    """(dns, ips) from a list of names and addresses."""
    dns, ips = [], []
    for name in names:
        try:
            ips.append(str(ipaddress.ip_address(name)))
        except ValueError:
            dns.append(name)
    return dns, ips


def state(cert_pem, key_pem, ca_pem, names, now=None, renew_days=RENEW_DAYS):
    """"keep", or why a new certificate is needed. cert_pem: the
    certificate, then its chain up to (not including) the root, ca_pem."""
    if not cert_pem or not key_pem:
        return "there is none"
    try:
        chain = x509.load_pem_x509_certificates(cert_pem.encode())
        key = serialization.load_pem_private_key(key_pem.encode(), password=None)
        root = x509.load_pem_x509_certificate(ca_pem.encode())
    except ValueError:
        return "the files can't be read"
    leaf = chain[0]
    if leaf.public_key().public_numbers() != key.public_key().public_numbers():
        return "the key isn't the certificate's"
    try:
        for child, parent in zip(chain, chain[1:] + [root]):
            child.verify_directly_issued_by(parent)
    except Exception:  # InvalidSignature, or a ValueError/TypeError for a mismatched key type
        return "it isn't signed by the trusted root"
    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        san = x509.SubjectAlternativeName([])
    have = set(san.get_values_for_type(x509.DNSName)) | {str(a) for a in san.get_values_for_type(x509.IPAddress)}
    missing = [n for n in names if n not in have]
    if missing:
        return f"it isn't for {', '.join(missing)}"
    now = now or datetime.datetime.now(datetime.timezone.utc)
    left = leaf.not_valid_after_utc - now
    if left < datetime.timedelta(days=renew_days):
        return f"{max(left.days, 0)} days are left" if left.total_seconds() > 0 else "it has expired"
    return "keep"


class Refused(Exception):
    pass


class OpenBao:
    def __init__(self, url, ca, token, session=None):
        self.url, self.ca, self.token = url.rstrip("/"), ca, token
        self.http = session or requests.Session()

    def post(self, path, body=None):
        try:
            response = self.http.post(f"{self.url}/v1/{path}", json=body or {}, verify=self.ca, timeout=TIMEOUT,
                                      headers={"X-Vault-Token": self.token})
        except requests.RequestException as err:
            raise Refused(f"{self.url} can't be reached: {err.__class__.__name__}") from None
        if response.status_code != 200:
            try:
                errors = "; ".join(response.json().get("errors") or [])
            except ValueError:
                errors = ""
            raise Refused(f"{path}: HTTP {response.status_code}{': ' + errors if errors else ''}")
        return response.json()

    def renew_token(self):
        return self.post("auth/token/renew-self")["auth"]["lease_duration"]

    def issue(self, path, names):
        dns, ips = split_names(names)
        data = self.post(path, {"common_name": dns[0], "alt_names": ",".join(dns[1:]),
                                "ip_sans": ",".join(ips), "format": "pem"})["data"]
        chain = data.get("ca_chain") or [data["issuing_ca"]]
        certs = [data["certificate"]] + chain
        return "\n".join(c.strip() for c in certs) + "\n", data["private_key"].strip() + "\n"


def without_root(fullchain, ca_pem):
    """The chain with the root itself left out, if OpenBao included it."""
    root = x509.load_pem_x509_certificate(ca_pem.encode())
    certs = x509.load_pem_x509_certificates(fullchain.encode())
    kept = [c for c in certs if c != root]
    return "".join(c.public_bytes(serialization.Encoding.PEM).decode() for c in kept)


def write(path, text, mode):
    """Writes next to path, then renames it into place."""
    path = pathlib.Path(path)
    new = path.with_name(path.name + ".new")
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(new, mode)
    os.replace(new, path)


def read(path):
    try:
        return pathlib.Path(path).read_text()
    except FileNotFoundError:
        return ""


def run(environ=os.environ, session=None, now=None, out=sys.stdout):
    """One renewal. Returns the exit code."""
    def say(message):
        print(message, file=out, flush=True)

    try:
        url, ca, issue = environ["NIXLAB_UI_PKI_URL"], environ["NIXLAB_UI_PKI_CA"], environ["NIXLAB_UI_PKI_ISSUE"]
        token_file = environ["NIXLAB_UI_PKI_TOKEN"]
        cert_file, key_file = environ["NIXLAB_UI_TLS_CERT"], environ["NIXLAB_UI_TLS_KEY"]
    except KeyError as err:
        say(f"{err.args[0]} isn't set.")
        return 2
    names = [n.strip() for n in environ.get("NIXLAB_UI_NAMES", "").split(",") if n.strip()]
    if not split_names(names)[0]:
        say("NIXLAB_UI_NAMES has no DNS name for the certificate.")
        return 2

    token = read(token_file).strip()
    if not token:
        say(f"There's no token in {token_file} yet; it comes with the bootstrap set. No certificate for now.")
        return 0
    ca_pem = read(ca)
    bao = OpenBao(url, ca, token, session)
    try:
        hours = bao.renew_token() // 3600
        say(f"Renewed the token: it lasts {hours}h from now.")
        why = state(read(cert_file), read(key_file), ca_pem, names, now=now)
        if why == "keep":
            say(f"Kept the certificate for {', '.join(names)}.")
            return 0
        fullchain, key = bao.issue(issue, names)
    except Refused as err:
        say(f"OpenBao refused or couldn't be reached ({err}). The certificate stays as it is.")
        return 1
    # The certificate and the intermediate; not the root, which clients have.
    fullchain = without_root(fullchain, ca_pem)
    problem = state(fullchain, key, ca_pem, names, now=now, renew_days=0)
    if problem != "keep":
        say(f"OpenBao's new certificate doesn't check out ({problem}); it wasn't installed.")
        return 1
    write(key_file, key, 0o600)
    write(cert_file, fullchain, 0o644)
    say(f"New certificate for {', '.join(names)} ({why}).")
    return 0


if __name__ == "__main__":
    sys.exit(run())
