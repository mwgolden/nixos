"""The proxy's sites check (docs/plans/SCHEDULED-CHECKS.md, E2): each proxy
route's https://<name>.<domain>/, asked for from the UI machine every ten
minutes. It says whether the site answers, whether its certificate is
trusted and for its name, and how many days the certificate has left:
hosts renew theirs only when deployed, within nixos_base_tls_renew_days
(30) of the end, so a host nobody deploys ends up serving an expired one.

proxy_sites() is pure: the inventory in, what to ask for each route out.
From the UI machine, on the home LAN:
- a home network's proxy is asked at its own address;
- an isolated network's external routes through its router's WAN address,
  port 443, as home machines reach them;
- an isolated network's internal routes answer only its LAN and VPN, so
  they're listed as not checkable from here.
The certificate is checked against the root the network's hosts trust:
its pki.instance's root with pki.provider openbao, else the proxy's own CA
(secrets/<network>/<proxy>-ca.crt).
"""

import _ssl
import concurrent.futures
import pathlib
import socket
import ssl
import time

from cryptography import x509

from . import tls
from .checks import Check


def pki_root_file(instance):
    """As plugins/filter/pki.py's pki_root_file: secrets/<network>/<host>-pki-root.crt."""
    network, _, name = instance.partition(".")
    return f"secrets/{network}/{name}-pki-root.crt"


def proxy_sites(inventory):
    """[{network, route, fqdn, url, proxy (its host ID), host (the route's),
    port, external, address (to connect to; None when not checkable), root
    (the file to check against), why (when not checkable)}], by network and
    route name."""
    out = []
    for name, net in sorted(inventory["networks"].items()):
        routes = net.get("proxy_routes") or []
        proxy_id = net.get("proxy_id")
        if not routes or not proxy_id or net.get("type") == "transit":
            continue
        proxy = inventory["hosts"].get(proxy_id) or {}
        pki = (net.get("security") or {}).get("pki") or {}
        root = (pki_root_file(pki["instance"]) if pki.get("provider") == "openbao" and pki.get("instance")
                else f"secrets/{name}/{proxy.get('name') or net.get('proxy')}-ca.crt")
        for r in sorted(routes, key=lambda r: r["name"]):
            site = {"network": name, "route": r["name"], "fqdn": r["fqdn"], "url": f"https://{r['fqdn']}/",
                    "proxy": proxy_id, "host": f"{name}.{r['host']}", "port": r["port"],
                    "external": bool(r.get("external")), "root": root, "address": None, "why": None}
            if net.get("type") == "home":
                site["address"] = proxy.get("ip")
            elif site["external"] and net.get("router_wan_ip"):
                site["address"] = net["router_wan_ip"]
            else:
                site["why"] = (f"An internal route: it answers only {name}'s LAN and VPN, not the UI machine."
                               if not site["external"] else f"{name}'s router has no WAN address in the file.")
            out.append(site)
    return out


# ---- Asking one site (C2.2) ----

TIMEOUT = 5
WARN_DAYS = 25  # hosts renew at 30 (nixos_base_tls_renew_days)
BAD_DAYS = 7


def probe(fqdn, address, root_pem, port=443, timeout=TIMEOUT, now=None):
    """Asks https://<fqdn>/ at address, with fqdn as SNI and Host, and reads
    the certificate the proxy sends against root_pem (None: not known, so
    trust isn't checked). Follows no redirect. Returns {state, status,
    days_left, detail}: state is one of answers, refused, timeout, error,
    untrusted, wrong-name, expired."""
    out = {"state": "error", "status": None, "days_left": None, "detail": None}
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # checked below, so each failure says why
    try:
        with socket.create_connection((address, port), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=fqdn) as conn:
                # DER bytes, or _ssl.Certificate objects, as Python 3.13 builds differ.
                der = [c if isinstance(c, bytes) else c.public_bytes(_ssl.ENCODING_DER)
                       for c in (conn.get_unverified_chain() or [])]
                conn.sendall(f"GET / HTTP/1.1\r\nHost: {fqdn}\r\nUser-Agent: nixlab-checks\r\nConnection: close\r\n\r\n"
                             .encode())
                head = conn.recv(256).decode("latin-1", "replace")
    except (ConnectionRefusedError, ConnectionResetError) as err:
        return {**out, "state": "refused", "detail": str(err)}
    except (socket.timeout, TimeoutError):
        return {**out, "state": "timeout", "detail": f"no answer in {timeout} seconds"}
    except (OSError, ssl.SSLError) as err:
        return {**out, "detail": str(err) or type(err).__name__}
    parts = head.split(" ", 2)
    out["status"] = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    try:
        chain = [x509.load_der_x509_certificate(d) for d in der]
    except ValueError:
        chain = []
    if not chain:
        return {**out, "state": "untrusted", "detail": "it sent no certificate that can be read"}
    leaf = chain[0]
    out["days_left"] = round(tls.days_left(leaf, now), 1)
    if root_pem:
        root = tls.load_one(root_pem)
        sent = [c for c in chain if c != root]
        if not tls.chains_to(sent, root):
            return {**out, "state": "untrusted",
                    "detail": f"its certificate ({tls.subject(leaf)}, from {leaf.issuer.rfc4514_string()}) "
                              "doesn't chain to the root the network's hosts trust"}
    if not tls.covers(leaf, fqdn):
        return {**out, "state": "wrong-name",
                "detail": f"its certificate is for {', '.join(sorted(tls.names(leaf))) or tls.subject(leaf)}"}
    if out["days_left"] < 0:
        return {**out, "state": "expired", "detail": f"its certificate ended {int(-out['days_left'])} days ago"}
    return {**out, "state": "answers"}


# ---- The check (C2.3) ----

INTERVAL = 600
PROBLEM = {"refused": "refuses the connection", "timeout": "doesn't answer", "error": "can't be reached",
           "untrusted": "serves a certificate that isn't trusted", "wrong-name": "serves a certificate for another name",
           "expired": "serves an expired certificate"}


def site_items(site, result):
    """The items for one site's result."""
    base = {"subject": site["proxy"], "link": f"#/networks/{site['network']}/host/{site['proxy'].partition('.')[2]}"}
    url, state = site["url"], result["state"]
    if state in PROBLEM:
        detail = f": {result['detail']}" if result.get("detail") else ""
        return [{**base, "id": f"site:{site['fqdn']}", "severity": "bad",
                 "text": f"{url} {PROBLEM[state]}{detail}. Its proxy is {site['proxy']}, its host {site['host']}."}]
    items = []
    days = result.get("days_left")
    if days is not None and days < WARN_DAYS:
        items.append({**base, "id": f"site-cert:{site['fqdn']}", "severity": "bad" if days < BAD_DAYS else "warn",
                      "text": f"{url}'s certificate ends in {int(days)} day{'' if int(days) == 1 else 's'}. Hosts renew "
                              f"theirs when deployed: deploy {site['proxy']}."})
    if result.get("status") is not None and result["status"] >= 500:
        items.append({**base, "id": f"site-status:{site['fqdn']}", "severity": "warn",
                      "text": f"{url} answers {result['status']}: the proxy is up, and {site['host']} (port "
                              f"{site['port']}) isn't answering it."})
    return items


def check(root, files, probe_fn=probe, workers=8):
    """The Check, every ten minutes: every checkable site of the selected
    release's files. Its state keeps each site's last result, for the Sites
    list: {"sites": {fqdn: {...site, ...result, "checked": epoch}}}."""
    root = pathlib.Path(root)

    def run(state):
        sites = proxy_sites(files().inventory())
        roots, items, results = {}, [], {}
        for site in sites:
            if site["root"] not in roots:
                path = root / site["root"]
                roots[site["root"]] = path.read_text() if path.is_file() else None
        asked = [s for s in sites if s["address"]]
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            answers = list(pool.map(lambda s: probe_fn(s["fqdn"], s["address"], roots[s["root"]]), asked))
        now = time.time()
        for site, result in zip(asked, answers):
            items += site_items(site, result)
            results[site["fqdn"]] = {**site, **result, "checked": now}
        for site in sites:
            if not site["address"]:
                results[site["fqdn"]] = {**site, "state": "not-checked", "checked": now}
        missing = sorted({s["root"] for s in asked if roots[s["root"]] is None})
        for file in missing:
            items.append({"id": f"site-root:{file}", "severity": "info", "subject": "ui",
                          "text": f"{file} isn't on this machine, so the sites that should chain to it are asked "
                                  "without checking whose certificate they serve."})
        return items, {"sites": results}

    return Check("sites", "The proxy's sites", INTERVAL, run,
                 description="Each proxy route's https address, from this machine: whether it answers, and its "
                             "certificate's trust, name and days left.")
