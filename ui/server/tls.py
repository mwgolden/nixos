"""Reading TLS certificates (docs/plans/SCHEDULED-CHECKS.md, C0.6): their
names, when they end and whether they chain to a root. Shared by the UI's
own certificate (tlscert.py), the proxy's sites (E2) and the CA lifetimes
(E7). Nothing here makes a connection or writes a file."""

import datetime

from cryptography import x509


def load_chain(pem):
    """The certificates in a PEM text, leaf first. Raises ValueError."""
    if isinstance(pem, str):
        pem = pem.encode()
    return x509.load_pem_x509_certificates(pem)


def load_one(pem):
    """The first certificate in a PEM text. Raises ValueError."""
    return load_chain(pem)[0]


def names(cert):
    """The DNS names and addresses a certificate is for (its SANs)."""
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return set()
    return set(san.get_values_for_type(x509.DNSName)) | {str(a) for a in san.get_values_for_type(x509.IPAddress)}


def covers(cert, name):
    """Whether cert is for name, a wildcard (*.lab.home.arpa) covering one label."""
    have = names(cert)
    if name in have:
        return True
    head, _, rest = name.partition(".")
    return bool(rest) and f"*.{rest}" in have


def not_after(cert):
    return cert.not_valid_after_utc


def days_left(cert, now=None):
    """Days until cert ends, negative once it has (fractional)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return (cert.not_valid_after_utc - now).total_seconds() / 86400


def chains_to(chain, root):
    """Whether each certificate in chain (leaf first) is signed by the next,
    and the last by root."""
    try:
        for child, parent in zip(chain, list(chain[1:]) + [root]):
            child.verify_directly_issued_by(parent)
    except Exception:  # InvalidSignature, or a ValueError/TypeError for a mismatched key type
        return False
    return True


def subject(cert):
    """The certificate's common name, else its whole subject."""
    cn = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    return str(cn[0].value) if cn else cert.subject.rfc4514_string()
