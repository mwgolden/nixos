"""Ports open only to some sources (docs/plans/NEW-ROLES-DEVELOPMENT.md, F2).

A role that wants a port reachable from its cluster's nodes, and from
nothing else, lists rules in nixos_base_source_firewall and includes
nixos_base's source-firewall.yml, which writes /etc/nixos/source-firewall.nix
for the role's configuration.nix to import. Each rule is a mapping:

    name     a few lowercase words joined by '-', shown in iptables -L
    proto    tcp (the default) or udp
    port     one port, or
    ports    a list of ports and "first-last" ranges
    sources  addresses or subnets allowed in; an empty list allows nobody

The rules go into the NixOS iptables firewall (the VMs' default), as
accepts in its nixos-fw chain, which drops what nothing accepts. Ports in
networking.firewall.allowedTCPPorts stay open to everyone: list a port in
one place or the other, not both.
"""

import ipaddress
import re

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
RANGE_RE = re.compile(r"^([0-9]+)-([0-9]+)$")


def _port(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError(f"source firewall rule {name}: port {value!r} must be a number from 1 to 65535.")
    return value


def _ports(rule, name):
    """iptables --dport values: "6443", "2379:2380"."""
    if "port" in rule and "ports" in rule:
        raise ValueError(f"source firewall rule {name}: give port or ports, not both.")
    if "port" in rule:
        return [str(_port(rule["port"], name))]
    values = rule.get("ports")
    if not isinstance(values, list) or not values:
        raise ValueError(f"source firewall rule {name}: needs port, or ports as a non-empty list.")
    out = []
    for value in values:
        match = RANGE_RE.match(value) if isinstance(value, str) else None
        if match:
            first, last = _port(int(match.group(1)), name), _port(int(match.group(2)), name)
            if first >= last:
                raise ValueError(f"source firewall rule {name}: range {value} must go from a lower port to a higher one.")
            out.append(f"{first}:{last}")
        else:
            out.append(str(_port(value, name)))
    return out


def _sources(rule, name):
    values = rule.get("sources")
    if not isinstance(values, list):
        raise ValueError(f"source firewall rule {name}: sources must be a list of addresses or subnets.")
    out = set()
    for value in values:
        try:
            out.add(ipaddress.IPv4Network(str(value), strict=True))
        except ValueError:
            raise ValueError(f"source firewall rule {name}: source {value!r} must be an IPv4 address or a subnet "
                             "with its host bits zero.") from None
    return [str(n.network_address) if n.prefixlen == 32 else str(n) for n in sorted(out)]


def source_firewall_lines(rules):
    """The iptables commands for a list of rules, in order: one accept per
    source and port. Raises ValueError, naming the rule, for anything that
    isn't a valid rule."""
    if not isinstance(rules, list):
        raise ValueError("nixos_base_source_firewall must be a list of rules.")
    lines, names = [], set()
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError(f"source firewall rule {rule!r} must be a mapping.")
        name = rule.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise ValueError(f"source firewall rule name {name!r} must be lowercase letters and digits joined by '-'.")
        if name in names:
            raise ValueError(f"source firewall rule {name} is listed twice.")
        names.add(name)
        unknown = sorted(set(rule) - {"name", "proto", "port", "ports", "sources"})
        if unknown:
            raise ValueError(f"source firewall rule {name}: unknown key {', '.join(unknown)}.")
        proto = rule.get("proto", "tcp")
        if proto not in ("tcp", "udp"):
            raise ValueError(f"source firewall rule {name}: proto must be tcp or udp, not {proto!r}.")
        ports = _ports(rule, name)
        for source in _sources(rule, name):
            for port in ports:
                lines.append(f"iptables -A nixos-fw -p {proto} -s {source} --dport {port} "
                             f"-m comment --comment nixlab-{name} -j nixos-fw-accept")
    return lines


class FilterModule:
    def filters(self):
        return {"source_firewall_lines": source_firewall_lines}
