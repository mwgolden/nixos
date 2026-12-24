"""The route model of a transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md).

A transit network's file has attachments (one per isolated network) and
route tables. Each attachment is associated with one table, which decides
where traffic coming in from that network goes. A table's routes come from
propagations (every subnet an attachment offers) and static routes (a
subnet to an attachment, or a blackhole). As in AWS, the longest prefix
wins and a static route replaces a propagated one with the same prefix.

These functions work on network files that validation has checked, as
{name: parsed YAML}. They are shared by validation, the inventory, the
diagrams and the web UI, so all of them agree on what a table holds:

    transit_attachment_subnets(configs, network, which)
    transit_effective_routes(transit, configs)
    transit_lookup(transit, configs, src_network, dst_ip)
    transit_path(transit, configs, src_network, src_ip, dst_network, dst_ip)
"""

import ipaddress

# What an attachment can offer its tables: its network's LAN, its DMZ.
PROPAGATE_CHOICES = ("lan", "dmz")
DEFAULT_PROPAGATE = ("lan",)
# The first kernel routing table the gateway uses; each route table gets
# the next one, in the order of the file.
KERNEL_TABLE_BASE = 100


def _net(value):
    return ipaddress.IPv4Network(str(value))


def transit_attachment_subnets(configs, network, which=PROPAGATE_CHOICES):
    """A network's subnets by kind: [(kind, subnet)], its LAN and, when it
    has one, its DMZ, limited to the kinds in which."""
    net = (configs.get(network) or {}).get("network") or {}
    subnets = []
    if "lan" in which and net.get("cidr"):
        subnets.append(("lan", str(_net(net["cidr"]))))
    dmz = net.get("dmz") or {}
    if "dmz" in which and dmz.get("cidr"):
        subnets.append(("dmz", str(_net(dmz["cidr"]))))
    return subnets


def attachment_propagate(attachment):
    """The kinds of subnet an attachment offers: its propagate:, or lan."""
    return list(attachment.get("propagate") or DEFAULT_PROPAGATE)


def _attachments(transit):
    return {a["network"]: a for a in (transit.get("network") or {}).get("attachments") or []}


def _tables(transit):
    return (transit.get("network") or {}).get("route_tables") or []


def _sort_key(route):
    cidr = _net(route["cidr"])
    return (-cidr.prefixlen, int(cidr.network_address))


def transit_effective_routes(transit, configs):
    """Each table's routes, {table name: [route]}, most specific first.
    A route is {cidr, target, source, origin}:
      target  the attached network it goes to, or "blackhole"
      source  "propagated" or "static"
      origin  for a propagated route the network it came from and the
              kind of subnet ("lab lan"); for a static one "static"
    A static route replaces a propagated one with the same prefix."""
    attachments = _attachments(transit)
    result = {}
    for table in _tables(transit):
        routes = {}
        for network in table.get("propagations") or []:
            attachment = attachments.get(network)
            if attachment is None:
                continue
            for kind, cidr in transit_attachment_subnets(configs, network, attachment_propagate(attachment)):
                routes[cidr] = {"cidr": cidr, "target": network, "source": "propagated",
                                "origin": f"{network} {kind}"}
        for route in table.get("routes") or []:
            cidr = str(_net(route["cidr"]))
            target = "blackhole" if route.get("blackhole") else route["attachment"]
            routes[cidr] = {"cidr": cidr, "target": target, "source": "static", "origin": "static"}
        result[table["name"]] = sorted(routes.values(), key=_sort_key)
    return result


def transit_kernel_tables(transit):
    """{table name: kernel routing table number} on the gateway."""
    return {t["name"]: KERNEL_TABLE_BASE + i for i, t in enumerate(_tables(transit))}


def _match(routes, ip):
    address = ipaddress.IPv4Address(str(ip))
    for route in routes:  # most specific first
        if address in _net(route["cidr"]):
            return route
    return None


def transit_lookup(transit, configs, src_network, dst_ip, effective=None):
    """Where the gateway sends a packet from src_network to dst_ip:
    {table, route, result}. table is the table src_network is associated
    with ("" when it isn't attached), route the route that matched (None
    when none did), and result the network it goes to, "blackhole", or
    "no route"."""
    attachment = _attachments(transit).get(src_network)
    if attachment is None:
        return {"table": "", "route": None, "result": "no route"}
    effective = effective if effective is not None else transit_effective_routes(transit, configs)
    table = attachment["route_table"]
    route = _match(effective.get(table, []), dst_ip)
    return {"table": table, "route": route,
            "result": route["target"] if route else "no route"}


def transit_path(transit, configs, src_network, src_ip, dst_network, dst_ip, effective=None):
    """Whether a connection from src_ip on src_network to dst_ip on
    dst_network gets through the gateway, and its replies back:
    {ok, forward, back, problem}. forward and back are transit_lookup's
    results; problem says what is missing when ok is false, else ""."""
    gateway = (transit.get("network") or {}).get("name", "the transit gateway")
    effective = effective if effective is not None else transit_effective_routes(transit, configs)
    forward = transit_lookup(transit, configs, src_network, dst_ip, effective)
    back = transit_lookup(transit, configs, dst_network, src_ip, effective)
    problem = ""
    for lookup, frm, to, ip, what in ((forward, src_network, dst_network, dst_ip, "there"),
                                      (back, dst_network, src_network, src_ip, "back")):
        if lookup["result"] == to:
            continue
        if not lookup["table"]:
            problem = f"{frm} isn't attached to {gateway}."
        elif lookup["result"] == "blackhole":
            problem = (f"{gateway}'s route table {lookup['table']} (used by {frm}) blackholes "
                       f"{ip} with its route to {lookup['route']['cidr']}, so the connection can't get {what}.")
        elif lookup["result"] == "no route":
            problem = (f"{gateway}'s route table {lookup['table']} (used by {frm}) has no route to {ip}, "
                       f"so the connection can't get {what}. Add {to} to the table's propagations, or a "
                       f"static route to it.")
        else:
            problem = (f"{gateway}'s route table {lookup['table']} (used by {frm}) sends {ip} to "
                       f"{lookup['result']}, not {to}, with its route to {lookup['route']['cidr']}.")
        break
    return {"ok": not problem, "forward": forward, "back": back, "problem": problem}


class FilterModule:
    def filters(self):
        return {
            "transit_effective_routes": transit_effective_routes,
            "transit_kernel_tables": transit_kernel_tables,
            "transit_lookup": transit_lookup,
            "transit_path": transit_path,
        }
