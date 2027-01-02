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
