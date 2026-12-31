"""Diagrams of deployed networks, written to docs/network-diagrams/.

Used from roles/network_config/tasks/diagram.yml. Each network gets a
Markdown file with a Mermaid flowchart and tables of the same data, made
from network_config_inventory. The output depends only on the inventory
and on which hosts exist, so a redeploy with no changes writes the same
text.

    {{ nixlab | network_diagram('lab', deployed) }}
    {{ nixlab | network_diagram_index(['home', 'lab'], deployed) }}

deployed is a list of host IDs (<network>.<host>) whose VMs exist, from
network_diagram_deployed. Hosts not in it are drawn as not deployed.
"""

import ipaddress
import re

HEADER = ("Generated from [networks/{name}.yaml](../../networks/{name}.yaml) when the network "
          "is deployed or changed. Don't edit it: redeploy, or run "
          "`playbooks/diagram-network.yaml`, to update it.")


def _label(*lines):
    """A quoted Mermaid label. Lines are joined with <br/>; characters that
    would end the label or start markup are replaced by entities."""
    def esc(text):
        return (str(text).replace("&", "#amp;").replace('"', "#quot;")
                .replace("<", "#lt;").replace(">", "#gt;"))
    return '"' + "<br/>".join(esc(line) for line in lines if line != "") + '"'


def _node(name):
    """A Mermaid node ID for a host name. Host names are lowercase letters,
    digits and '-', so this can't clash; the prefix keeps words like 'end'
    from being read as keywords."""
    return "h_" + name.replace("-", "_")


def _cell(value):
    return str(value).replace("|", "\\|") if value not in (None, "") else "—"


def _table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    return lines


def _dhcp(dhcp):
    if not dhcp:
        return "no DHCP"
    start, end = str(dhcp["start"]), str(dhcp["end"])
    return f"DHCP .{start.rsplit('.', 1)[-1]} to .{end.rsplit('.', 1)[-1]}"


def _service_ports(host, net):
    """Ports a host is reached on, as the network file declares them: its
    proxy route backends and expose: entries, and 443/80 on the proxy when
    it has routes."""
    ports = []
    if host["name"] == net["proxy"] and net["proxy_routes"]:
        ports += ["tcp 443", "tcp 80"]
    for r in net["proxy_routes"]:
        if r["host"] == host["name"]:
            ports.append(f"tcp {r['port']}")
    for e in host.get("expose") or []:
        ports.append(f"{e['proto']} {e['port']}")
    return list(dict.fromkeys(ports))


def _packages(host):
    """settings.packages, as the network file lists them."""
    return ", ".join(str(p) for p in (host.get("settings") or {}).get("packages") or [])


def _tool(tool):
    """A settings.tools entry: '<name>[@<version>] (<kind>)', with
    '<kind>, <repo>[@<ref>]' for an npm or uv tool from a repo (and its
    gitea server, '<server>:<repo>'), 'github source' or 'gitea <server>
    [source]' for those kinds. A curl tool has no name, so it shows the
    path its script creates."""
    if "curl" in tool:
        return f"{tool.get('creates') or tool['curl']} (curl)"
    kind = next((k for k in ("npm", "uv", "github", "gitea") if k in tool), None)
    if kind is None:
        return "? (unknown kind)"
    at_ref = f"@{tool['ref']}" if tool.get("ref") else ""
    if kind in ("github", "gitea"):
        label = "github" if kind == "github" else f"gitea {tool.get('server') or 'default'}"
        if tool.get("source") is True:
            return f"{tool[kind]}{at_ref} ({label} source)"
        version = tool.get("version")
        return f"{tool[kind]}{'@' + str(version) if version else ''} ({label})"
    version = tool.get("version")
    repo = tool.get("repo")
    server = f"{tool['server']}:" if tool.get("server") else ""
    source = f", {server}{repo}{at_ref}" if repo else ""
    return f"{tool[kind]}{'@' + str(version) if version else ''} ({kind}{source})"


def _tools(host):
    return ", ".join(_tool(t) for t in (host.get("settings") or {}).get("tools") or [])


def _is_pki_root(host):
    """Whether an openbao host is a TLS root (settings.pki: true or a
    mapping; docs/plans/completed/INTERNAL-CA.md)."""
    pki = (host.get("settings") or {}).get("pki")
    return host["type"] == "openbao" and (pki is True or isinstance(pki, dict))


def _pki(inventory, network):
    """Where a network's TLS certificates come from when it uses an
    OpenBao root (security.pki.provider openbao), or {}: the authority's
    host ID, its host (None if not declared), whether it is on this
    network, the intermediate's mount and the root file to trust."""
    net = inventory["networks"][network]
    pki = (net.get("security") or {}).get("pki") or {}
    if pki.get("provider") != "openbao" or not pki.get("instance"):
        return {}
    instance = pki["instance"]
    auth_net, _, auth_name = instance.partition(".")
    return {"instance": instance, "host": inventory["hosts"].get(instance),
            "local": auth_net == network, "mount": f"pki-{network}",
            "root_file": f"secrets/{auth_net}/{auth_name}-pki-root.crt"}


def _pki_networks(inventory, instance):
    """Networks whose certificates an openbao host signs, sorted."""
    return sorted(name for name, n in inventory["networks"].items()
                  if ((n.get("security") or {}).get("pki") or {}).get("provider") == "openbao"
                  and n["security"]["pki"].get("instance") == instance)


def _tls_source(inventory, network):
    """A few words on who issues a network's TLS certificates."""
    pki = _pki(inventory, network)
    if pki:
        return f"{pki['instance']} root"
    proxy = inventory["networks"][network]["proxy"]
    return f"proxy's own CA ({proxy})" if proxy else ""


def _hosts(inventory, network):
    """The network's hosts, in file order (the inventory keeps it)."""
    return [h for h in inventory["hosts"].values() if h["network"]["name"] == network]


def network_diagram_deployed(inventory, vms=None):
    """IDs of the hosts whose VMs exist: a VM with the host's ID and name.
    vms: proxmox_vm_info's proxmox_vms. None (Proxmox not read) counts every
    declared host as deployed."""
    if vms is None:
        return sorted(inventory["hosts"])
    existing = {(int(v["vmid"]), v.get("name")) for v in vms}
    return sorted(hid for hid, h in inventory["hosts"].items() if (h["vm_id"], h["name"]) in existing)


def vm_tagged_networks(vms, vm_id):
    """The networks a VM is tagged for (its net-<network> tags), or [] if
    there is no such VM. Used to find the network a moved host left."""
    for vm in vms or []:
        if int(vm["vmid"]) == int(vm_id):
            config = vm.get("config") or {}
            tags = [t for t in re.split(r"[;, ]+", config.get("tags") or vm.get("tags") or "") if t]
            return [t[len("net-"):] for t in tags if t.startswith("net-")]
    return []


def _host_lines(h, net, deployed):
    lines = [f"{h['name']}, VM {h['vm_id']}", f"{h['type']}, {h['ip']}"]
    ports = _service_ports(h, net)
    if ports:
        lines.append(", ".join(ports))
    if _is_pki_root(h):
        pki = (net.get("security") or {}).get("pki") or {}
        lines.append("TLS root, signs this network's certificates"
                     if pki.get("provider") == "openbao" and pki.get("instance") == h["id"] else "TLS root")
    if h["id"] not in deployed:
        lines.append("not deployed")
    return lines


# The router's interfaces by role, as roles/router/files/configuration.nix names them.
ROUTER_NICS = {"wan": "ens18", "lan": "ens19", "dmz": "ens20", "transit": "ens21"}


def _dhcp_range(dhcp):
    """A network's DHCP range as {"start", "end"}, or None when its router serves none."""
    return {"start": str(dhcp["start"]), "end": str(dhcp["end"])} if dhcp else None


def _group(id_, lines, zone, cidr, bridge, gateway, dhcp):
    """A group with its lines and the fields they're written from."""
    return {"id": id_, "lines": lines, "zone": zone, "cidr": cidr, "bridge": bridge, "gateway": gateway, "dhcp": dhcp}


def _fqdn(h):
    """A host's full DNS name: its name in its router's DNS on an isolated
    network, its first <name>.home.arpa on a home network; "" if none."""
    return h.get("dns_name") or next(iter(h.get("names") or []), "")


def _port_fields(ports):
    """_service_ports' "tcp 443" strings as {"proto", "port"}."""
    out = []
    for p in ports:
        proto, _, port = p.partition(" ")
        out.append({"proto": proto, "port": int(port) if port.isdigit() else port})
    return out


def _services(h, net):
    """What reaches a host, as its network file declares it: proxy routes to
    it, port forwards to it and DMZ access to it (a DMZ rule that only
    carries a proxy route is left out, as the edges do)."""
    name = h["name"]
    routes = [r for r in net.get("proxy_routes") or [] if r["host"] == name]
    out = [{"kind": "route", "name": r["name"], "proto": "tcp", "port": r["port"], "fqdn": r["fqdn"],
            "external": bool(r["external"])} for r in routes]
    # from: the sources as the file names them; [] for anyone.
    out += [{"kind": "forward", "name": f["name"], "proto": f["proto"], "port": f["lan_port"], "wan_port": f["wan_port"],
             "from": list(f.get("from_names") or [])}
            for f in net.get("port_forwards") or [] if f["host"] == name]
    routed = {(net.get("proxy"), r["host"], "tcp", r["port"]) for r in net.get("proxy_routes") or []}
    out += [{"kind": "reach", "name": f"from {d['src_host']}", "proto": d["proto"], "port": d["port"], "from": d["src_host"]}
            for d in net.get("dmz_rules") or []
            if d["dst_host"] == name and (d["src_host"], d["dst_host"], d["proto"], d["port"]) not in routed]
    return out


def _hardware(h):
    """The VM's size as its network file sets it. None where it isn't set,
    which keeps the VM's own (its template's): the files don't know it."""
    return {"cpu": h.get("cpu") or None, "cores": int(h.get("cores") or 0) or None,
            "memory_mb": int(h.get("memory_mb") or 0) or None,
            # Each data disk, in slot order, with where it is mounted and
            # whether it is marked for removal (docs/plans/completed/DATA-DISK.md).
            "data_disks": [{"size_gb": d["size_gb"], "mount": d["mount"], "default": d["mount"] == (
                d["service_path"] or ("/data" if d["slot"] == "scsi1" else None)), "remove": d["remove"]}
                for d in h.get("data_disks") or []],
            # {kind, size_mb, swappiness, path}, or None (docs/plans/completed/SWAP.md).
            "swap": h.get("swap") or None,
            "template": h.get("template")}


def swap_label(swap):
    """How the docs and cards show a host's swap: "2 GB file", "512 MB zram",
    with ", swappiness 10" when set; "" without swap."""
    if not swap:
        return ""
    mb = swap["size_mb"]
    size = f"{mb // 1024} GB" if mb % 1024 == 0 else f"{mb} MB"
    return f"{size} {swap['kind']}" + (f", swappiness {swap['swappiness']}" if swap.get("swappiness") is not None
                                       else "")


def _host_fields(h, net):
    """The structured fields of a host's node (docs/plans/completed/NETWORK-MAP-LOOK.md
    2.6), beside its lines: the UI draws cards from these."""
    return {"vm_id": h["vm_id"], "ip": h["ip"], "fqdn": _fqdn(h), "type": h["type"],
            "zone": h.get("zone") or "lan", "ports": _port_fields(_service_ports(h, net)),
            "services": _services(h, net), "hardware": _hardware(h)}


def _upstream_node(host_id):
    """The node id of a host on the upstream network, by host ID."""
    return "up_" + _node(host_id.partition(".")[2])


def _transit_node(host_id):
    """The node id of a host on another network attached to the same
    transit gateway, by host ID."""
    network, _, name = host_id.partition(".")
    return "tr_" + network.replace("-", "_") + "_" + name.replace("-", "_")


def _attachment_node(network):
    """The node id of an attached network on its transit network's diagram."""
    return "att_" + network.replace("-", "_")


def _network_of(inventory, ip):
    """The attached network one of whose subnets holds ip, for a blackhole's
    edge; None when none does."""
    address = ipaddress.IPv4Network(ip).network_address
    for n in inventory["networks"].values():
        for cidr in [n["cidr"]] + ([n["dmz"]["cidr"]] if n.get("dmz") else []):
            if n["type"] == "isolated" and address in ipaddress.IPv4Network(cidr):
                return n["name"]
    return None


def _lines(*lines):
    return [str(line) for line in lines if line != ""]


def network_diagram_model(inventory, network, deployed):
    """What a network's diagram shows, as data: the flowchart in its
    Markdown file is drawn from this, and so is the web UI's topology view.

    Returns {"network", "type", "groups", "nodes", "edges", "pending"}:
      groups  [{"id", "lines", "zone", "cidr", "bridge", "gateway",
              "dhcp"}]: the boxes hosts sit in (net for a home network;
              lan and dmz for an isolated one). zone is home, lan or
              dmz; dhcp is {"start", "end"}, or None when no router here
              serves DHCP (a home network's comes from the home router)
      nodes   [{"id", "kind", "group", "shape", "lines", "pending", ...}] in
              drawing order. kind is upstream, gateway, router, host,
              router_ref (another network's router on a home network,
              or a transit gateway's management card there),
              upstream_host (a host on the upstream network that upstream
              rules let hosts here reach), transit (the transit gateway an
              isolated network is attached to: network, vlan, link,
              address, peer, route_table), transit_host (a host on another
              attached network that transit rules here reach or come
              from: network, host, name, type, deployed and its fields),
              attachment (on a transit network, an attached network:
              network, vlan, link, address, peer, route_table, subnets,
              router), vpn, ca or empty (the placeholder in an empty
              group). group
              is a group id or None; shape is box, circle or stadium;
              pending marks what isn't deployed. Hosts also have host (the
              host ID), name, type and deployed, reached_from (the
              isolated networks whose upstream rules name it) when any,
              and deploy_blocked (why deploying it stops) when any;
              router_ref has network;
              upstream_host has network, host, name, type and deployed.
              Hosts, the router, router_ref and upstream_host also have
              the fields the lines are written from: vm_id, ip, fqdn,
              type, zone (lan or dmz, as in the file) and ports
              ([{"proto", "port"}], what _service_ports finds); a
              router_ref's ip is its WAN address. services lists what
              reaches it ({"kind": route, forward or reach, "name",
              "proto", "port", ...}) and hardware its size as the file
              sets it ({"cpu", "cores", "memory_mb", "data_disks", "swap",
              "template"}, None where the VM keeps its own; data_disks is
              [{"size_gb", "mount", "default", "remove"}]; swap is
              {"kind", "size_mb", "swappiness", "path"} or None). The router
              also has interfaces: [{"name", "role" (wan, lan, dmz or
              transit), "ip", "bridge"}]; a transit role also has vlan.
              A transit network's diagram also has route_tables
              (the inventory's: name, kernel_table, associations,
              propagations, routes) on the model itself.
      edges   [{"from", "to", "kind", "lines"}]: kind is link (a network
              connection), flow (traffic the configuration allows),
              blocked, or uses (a host's uses: entry, to a host drawn
              here; "not opened" when no rule lets it through). from and
              to are node or group ids.
      pending the ids of the nodes not deployed, in file order (hosts,
              then other networks' routers)
    lines are a label's lines, unescaped."""
    net = inventory["networks"][network]
    hosts = _hosts(inventory, network)
    deployed = set(deployed)
    groups, nodes, edges = [], [], []

    def node(id_, kind, lines, group=None, shape="box", pending=False, **extra):
        nodes.append({"id": id_, "kind": kind, "group": group, "shape": shape,
                      "lines": _lines(*lines), "pending": pending, **extra})

    def host(h, group, kind="host"):
        # Isolated networks whose routers hold its address, when any.
        extra = {"reached_from": [r["network"] for r in h["reached_from"]]} if h.get("reached_from") else {}
        if h.get("deploy_blocked"):
            extra["deploy_blocked"] = list(h["deploy_blocked"])
        node(_node(h["name"]), kind, _host_lines(h, net, deployed), group=group,
             pending=h["id"] not in deployed, host=h["id"], name=h["name"],
             deployed=h["id"] in deployed, **_host_fields(h, net), **extra)

    def edge(from_, to, kind, *lines):
        edges.append({"from": from_, "to": to, "kind": kind, "lines": _lines(*lines)})

    if net["type"] == "home":
        groups.append(_group("net", _lines(f"{network} {net['cidr']} on {net['bridge']}", _dhcp_home(net)),
                             "home", net["cidr"], net["bridge"], net["gateway"], None))
        node("gw", "gateway", ["home gateway and DNS", net["gateway"]], group="net")
        for h in hosts:
            host(h, "net")
        routers = [n for n in inventory["networks"].values()
                   if n["type"] == "isolated" and n["upstream"] == network and n["router"]]
        for other in routers:
            router = inventory["hosts"][other["router_id"]]
            node(f"r_{other['name'].replace('-', '_')}", "router_ref",
                 [f"router of {other['name']}, VM {router['vm_id']}", f"WAN {other['router_wan_ip']}",
                  "" if router["id"] in deployed else "not deployed"],
                 group="net", pending=router["id"] not in deployed, network=other["name"],
                 host=router["id"], deployed=router["id"] in deployed,
                 **{**_host_fields(router, other), "ip": other["router_wan_ip"]})
        # Transit gateways' management cards: on this network, but they
        # forward nothing to or from it.
        gateways = [n for n in inventory["networks"].values()
                    if n["type"] == "transit" and n["upstream"] == network and n["transit_gateway_id"]]
        for other in gateways:
            tgw = inventory["hosts"][other["transit_gateway_id"]]
            routers.append(other)
            node(f"r_{other['name'].replace('-', '_')}", "router_ref",
                 [f"transit gateway of {other['name']}, VM {tgw['vm_id']}", f"management {tgw['ip']}",
                  "" if tgw["id"] in deployed else "not deployed"],
                 group="net", pending=tgw["id"] not in deployed, network=other["name"],
                 host=tgw["id"], deployed=tgw["id"] in deployed, **_host_fields(tgw, other))
        for h in hosts:
            edge("gw", _node(h["name"]), "link")
        for other in routers:
            edge("gw", f"r_{other['name'].replace('-', '_')}", "link")
        # What isolated networks' upstream rules let in, as their routers'
        # connections: the router masquerades them.
        for h in hosts:
            for r in h.get("reached_from") or []:
                if any(o["name"] == r["network"] for o in routers):
                    edge(f"r_{r['network'].replace('-', '_')}", _node(h["name"]), "flow",
                         f"reach {', '.join(p.replace('/', ' ') for p in r['ports'])}")
    elif net["type"] == "transit":
        _transit_model(inventory, network, net, hosts, deployed, groups, node, host, edge)
    else:
        up = inventory["networks"].get(net["upstream"]) or {}
        node("up", "upstream", [f"{up.get('name', net['upstream'])} {up.get('cidr', '')} on {up.get('bridge', '')}",
                                f"gateway {up.get('gateway', '')}"], network=net["upstream"])
        router = inventory["hosts"].get(net["router_id"]) if net["router_id"] else None
        if router:
            lines = [f"{router['name']}, VM {router['vm_id']}", f"WAN {net['router_wan_ip']}", f"LAN {net['gateway']}"]
            if net["dmz"]:
                lines.append(f"DMZ {net['dmz']['gateway']}")
            lines.append("NAT, firewall, DHCP, DNS")
            if router["id"] not in deployed:
                lines.append("not deployed")
            interfaces = [{"name": ROUTER_NICS["wan"], "role": "wan", "ip": net["router_wan_ip"], "bridge": up.get("bridge", "")},
                          {"name": ROUTER_NICS["lan"], "role": "lan", "ip": net["gateway"], "bridge": net["bridge"]}]
            if net["dmz"]:
                interfaces.append({"name": ROUTER_NICS["dmz"], "role": "dmz", "ip": net["dmz"]["gateway"],
                                   "bridge": net["dmz"]["bridge"]})
            if net["transit"]:
                lines.insert(lines.index("NAT, firewall, DHCP, DNS"), f"TRANSIT {net['transit']['address']}")
                interfaces.append({"name": ROUTER_NICS["transit"], "role": "transit",
                                   "ip": net["transit"]["address"], "bridge": net["transit"]["bridge"],
                                   "vlan": net["transit"]["vlan"]})
            # What its DMZ and VPN panels summarise (docs/plans/NETWORK-FEATURES-UI.md).
            dmz_of = {"cidr": net["dmz"]["cidr"], "bridge": net["dmz"]["bridge"]} if net["dmz"] else None
            vpn_of = {"cidr": net["vpn"]["cidr"], "peers": len(net["vpn"]["peers"])} if net["vpn"] else None
            node(_node(router["name"]), "router", lines, pending=router["id"] not in deployed,
                 host=router["id"], name=router["name"], deployed=router["id"] in deployed,
                 interfaces=interfaces, dmz=dmz_of, vpn=vpn_of, **_host_fields(router, net))
        lan = [h for h in hosts if h["type"] != "router" and h["zone"] == "lan"]
        dmz = [h for h in hosts if h["zone"] == "dmz"]
        groups.append(_group("lan", _lines(f"LAN {net['cidr']} on {net['bridge']}", _dhcp(net["dhcp"])),
                             "lan", net["cidr"], net["bridge"], net["gateway"], _dhcp_range(net["dhcp"])))
        for h in lan:
            host(h, "lan")
        if not lan:
            node("lan_empty", "empty", ["no hosts"], group="lan")
        if net["dmz"]:
            group = _group("dmz", _lines(f"DMZ {net['dmz']['cidr']} on {net['dmz']['bridge']}", _dhcp(net["dmz"]["dhcp"])),
                           "dmz", net["dmz"]["cidr"], net["dmz"]["bridge"], net["dmz"]["gateway"],
                           _dhcp_range(net["dmz"]["dhcp"]))
            # Its hosts and what they may reach on the LAN, for the DMZ's panel.
            group["hosts"] = [h["name"] for h in dmz]
            group["rules"] = [{"name": r["name"], "src": r["src_host"], "dst": r["dst_host"], "proto": r["proto"],
                               "port": r["port"]} for r in net["dmz_rules"]]
            groups.append(group)
            for h in dmz:
                host(h, "dmz")
            if not dmz:
                node("dmz_empty", "empty", ["no hosts"], group="dmz")
        # Upstream hosts that upstream rules name, beside the upstream.
        for dst in dict.fromkeys(r["dst_host"] for r in net["upstream_rules"]):
            other = inventory["hosts"].get(dst)
            if other is None:
                continue
            node(_upstream_node(dst), "upstream_host",
                 [dst, f"{other['type']}, {other['ip']}", "" if dst in deployed else "not deployed"],
                 pending=dst not in deployed, network=other["network"]["name"], host=dst,
                 name=other["name"], deployed=dst in deployed,
                 **_host_fields(other, inventory["networks"][other["network"]["name"]]))
        # The transit gateway, and the hosts across it that transit rules
        # name, beside the upstream.
        if net["transit"]:
            t = net["transit"]
            node("transit", "transit", [f"transit gateway {t['gateway']}", f"vlan {t['vlan']}, link {t['link']}",
                                        f"route table {t['route_table']}"],
                 network=t["gateway"], vlan=t["vlan"], link=t["link"], address=t["address"], peer=t["peer"],
                 route_table=t["route_table"])
            across = ([r["dst_host"] for r in net["transit_rules_out"]]
                      + [r["src_host"] for r in net["transit_rules_in"]])
            for other_id in dict.fromkeys(across):
                other = inventory["hosts"].get(other_id)
                if other is None:
                    continue
                node(_transit_node(other_id), "transit_host",
                     [other_id, f"{other['type']}, {other['ip']}", "" if other_id in deployed else "not deployed"],
                     pending=other_id not in deployed, network=other["network"]["name"], host=other_id,
                     name=other["name"], deployed=other_id in deployed,
                     **_host_fields(other, inventory["networks"][other["network"]["name"]]))
        if net["vpn"]:
            vpn = net["vpn"]
            # Its settings and peers for the VPN's panel: whether a peer
            # brought its own key, never a key.
            node("vpn", "vpn", ["VPN clients", vpn["cidr"], ", ".join(p["name"] for p in vpn["peers"])], shape="circle",
                 cidr=vpn["cidr"], address=vpn["address"], port=vpn["port"], endpoint=vpn["endpoint"],
                 peers=[{"name": p["name"], "ip": p["ip"], "own_key": bool(p["public_key"])} for p in vpn["peers"]])
        # A TLS root on another network: no connection, the deploys carry
        # the requests (docs/plans/completed/INTERNAL-CA.md).
        pki = _pki(inventory, network)
        if pki and not pki["local"]:
            lines = [f"TLS root {pki['instance']}", f"intermediate {pki['mount']}, {net['domain']}"]
            if pki["host"] is None or pki["instance"] not in deployed:
                lines.append("not deployed")
            node("ca", "ca", lines, shape="stadium", host=pki["instance"])

        if router:
            r = _node(router["name"])
            edge("up", r, "link", f"{ROUTER_NICS['wan']} WAN " + net["router_wan_ip"])
            edge(r, "lan", "link", f"{ROUTER_NICS['lan']} LAN " + net["gateway"])
            if net["dmz"]:
                edge(r, "dmz", "link", f"{ROUTER_NICS['dmz']} DMZ " + net["dmz"]["gateway"])
            if net["transit"]:
                edge(r, "transit", "link", f"{ROUTER_NICS['transit']} vlan {net['transit']['vlan']} "
                     + net["transit"]["address"])
        wan = net["router_wan_ip"]
        external = [r for r in net["proxy_routes"] if r["external"]]
        if external and net["proxy"]:
            edge("up", _node(net["proxy"]), "flow", f"external routes {wan}:443",
                 ", ".join(r["fqdn"] for r in external))
        proxy_forwards = {f"{net['proxy']}-https", f"{net['proxy']}-http"} if net["proxy"] else set()
        for f in net["port_forwards"]:
            if f["name"] in proxy_forwards:
                continue
            sources = f.get("from_names") or []
            edge("up", _node(f["host"]), "flow", f"port forward {f['proto']} {wan}:{f['wan_port']}"
                 + (f" from {', '.join(sources)}" if sources else ""))
        if net["proxy"]:
            for r in net["proxy_routes"]:
                kind = "external" if r["external"] else "internal"
                edge(_node(net["proxy"]), _node(r["host"]), "flow", f"route {r['name']} ({kind}), tcp {r['port']}")
        routed = {(net["proxy"], r["host"], "tcp", r["port"]) for r in net["proxy_routes"]}
        for rule in net["dmz_rules"]:
            if (rule["src_host"], rule["dst_host"], rule["proto"], rule["port"]) in routed:
                continue
            edge(_node(rule["src_host"]), _node(rule["dst_host"]), "flow", f"reach {rule['proto']} {rule['port']}")
        reached = {}
        for rule in net["upstream_rules"]:
            reached.setdefault((rule["src_host"], rule["dst_host"]), []).append(f"{rule['proto']} {rule['port']}")
        for (src, dst), ports in reached.items():
            if dst in inventory["hosts"]:
                edge(_node(src), _upstream_node(dst), "flow", f"reach {', '.join(ports)}")
        across = {}
        for rule in net["transit_rules_out"]:
            across.setdefault((_node(rule["src_host"]), _transit_node(rule["dst_host"])), []).append(
                f"{rule['proto']} {rule['port']}")
        for rule in net["transit_rules_in"]:
            across.setdefault((_transit_node(rule["src_host"]), _node(rule["dst_host"])), []).append(
                f"{rule['proto']} {rule['port']}")
        for (src, dst), ports in across.items():
            edge(src, dst, "flow", f"reach {', '.join(ports)} through {net['transit']['gateway']}")
        if net["vpn"]:
            edge("vpn", _node(net["router"]) if router else "lan", "flow", f"udp {net['vpn']['endpoint']}")
        if pki and not pki["local"]:
            edge("ca", "lan", "flow", "certificates, issued at deploy")
            if net["dmz"]:
                edge("ca", "dmz", "flow", "certificates, issued at deploy")
        edge("lan", "up", "flow", "outbound, NAT through " + wan)
        blocked = (router or {}).get("settings", {}).get("blocked_networks") or []
        if blocked:
            edge("lan", "up", "blocked", "blocked: " + ", ".join(str(b) for b in blocked))

    # What hosts here use, to the hosts drawn here (this network's, and
    # the upstream hosts its rules reach).
    drawn = {n["id"] for n in nodes}
    for h in hosts:
        for u in h.get("uses") or []:
            dst = u["host"]
            to = (_node(dst.partition(".")[2]) if dst.partition(".")[0] == network
                  else _upstream_node(dst) if dst.partition(".")[0] == net["upstream"] else _transit_node(dst))
            if to in drawn:
                edge(_node(h["name"]), to, "uses", _use_label(u), u["why"],
                     "" if u.get("opened") else "not opened")

    by_host = {n.get("host"): n for n in nodes if n["kind"] in ("host", "router", "router_ref")}
    order = [h["id"] for h in hosts] + [n["host"] for n in nodes if n["kind"] == "router_ref"]
    pending = [by_host[i]["id"] for i in order if i in by_host and by_host[i]["pending"]]
    model = {"network": network, "type": net["type"], "groups": groups, "nodes": nodes, "edges": edges,
             "pending": pending}
    if net["type"] == "transit":
        model["route_tables"] = net["route_tables"]
    return model


def _transit_model(inventory, network, net, hosts, deployed, groups, node, host, edge):
    """network_diagram_model's nodes and edges for a transit network: its
    upstream (where the gateway's management card is), the gateway, and
    each attached network around it, with the route tables' routes
    between them as flows and their blackholes as blocked edges."""
    up = inventory["networks"].get(net["upstream"]) or {}
    node("up", "upstream", [f"{up.get('name', net['upstream'])} {up.get('cidr', '')} on {up.get('bridge', '')}",
                            f"gateway {up.get('gateway', '')}"], network=net["upstream"])
    groups.append(_group("transit", _lines(f"transit {net['cidr']} on {net['bridge']}", "one VLAN per attachment"),
                         "transit", net["cidr"], net["bridge"], "", None))
    tgw = inventory["hosts"].get(net["transit_gateway_id"]) if net["transit_gateway_id"] else None
    if tgw:
        host(tgw, "transit")
    for a in net["attachments"]:
        other = inventory["networks"][a["network"]]
        router = inventory["hosts"].get(a["router_id"])
        pending = router is None or router["id"] not in deployed
        node(_attachment_node(a["network"]), "attachment",
             [f"{a['network']} {', '.join(a['subnets'])}", f"vlan {a['vlan']}, router {a['peer']}",
              f"route table {a['route_table']}", "not deployed" if pending else ""],
             pending=pending, network=a["network"], vlan=a["vlan"], link=a["link"], address=a["address"],
             peer=a["peer"], route_table=a["route_table"], subnets=a["subnets"], router=a["router_id"],
             deployed=not pending, ip=a["peer"], type=other["type"])
    if not net["attachments"]:
        node("transit_empty", "empty", ["no attachments"], group="transit")
    if tgw:
        g = _node(tgw["name"])
        edge("up", g, "link", f"ens18 management {tgw['ip']}")
        for a in net["attachments"]:
            edge(g, _attachment_node(a["network"]), "link", f"{a['interface']} vlan {a['vlan']} {a['address']}")
    tables = {t["name"]: t for t in net["route_tables"]}
    for a in net["attachments"]:
        targets, holes = {}, {}
        for r in tables[a["route_table"]]["routes"]:
            if r["target"] == "blackhole":
                to = _network_of(inventory, r["cidr"])
                if to and to != a["network"]:
                    holes.setdefault(to, []).append(r["cidr"])
            elif r["target"] != a["network"]:
                targets.setdefault(r["target"], []).append(r["cidr"])
        for to, cidrs in targets.items():
            edge(_attachment_node(a["network"]), _attachment_node(to), "flow",
                 f"table {a['route_table']}: {', '.join(cidrs)}")
        for to, cidrs in holes.items():
            edge(_attachment_node(a["network"]), _attachment_node(to), "blocked",
                 f"table {a['route_table']} blackholes {', '.join(cidrs)}")


SHAPES = {"box": "[{}]", "circle": "(({}))", "stadium": "([{}])"}
ARROWS = {"link": "<-->", "flow": "-.->", "blocked": "-.-x", "uses": "==>"}


def _use_label(use):
    """A uses: entry's port, as an edge or table shows it."""
    return f"uses {use['proto']} {use['port']}" if use["port"] is not None else "uses"


OPENED = {"none needed": "nothing needed", "reach": "reach:", "expose": "expose: on the target",
          "transit": "reach: through the transit gateway", "": "nothing: deploys stop"}


def _flowchart(inventory, network, deployed):
    """The Mermaid flowchart of network_diagram_model."""
    model = network_diagram_model(inventory, network, deployed)
    labels = {g["id"]: g["lines"] for g in model["groups"]}
    out = ["```mermaid", "flowchart TB"]
    current = None
    for n in model["nodes"]:
        if n["group"] != current:
            if current is not None:
                out.append("    end")
            if n["group"] is not None:
                out.append(f"    subgraph {n['group']}[{_label(*labels[n['group']])}]")
            current = n["group"]
        indent = "        " if n["group"] else "    "
        out.append(f"{indent}{n['id']}{SHAPES[n['shape']].format(_label(*n['lines']))}")
    if current is not None:
        out.append("    end")
    for e in model["edges"]:
        label = f"|{_label(*e['lines'])}|" if e["lines"] else ""
        out.append(f"    {e['from']} {ARROWS[e['kind']]}{label} {e['to']}")
    if model["pending"]:
        out.append("    classDef pending stroke-dasharray: 5 5")
        out.append("    class " + ",".join(model["pending"]) + " pending")
    out.append("```")
    return out


def _dhcp_home(net):
    return f"gateway {net['gateway']}, DHCP by the home router"


def network_diagram(inventory, network, deployed):
    """The Markdown for docs/network-diagrams/<network>.md."""
    net = inventory["networks"][network]
    hosts = _hosts(inventory, network)
    deployed = set(deployed)
    out = [f"# Network {network}", "", HEADER.format(name=network), ""]
    summary = f"{net['type'].capitalize()} network {net['cidr']} on {net['bridge']}"
    if net["type"] == "isolated":
        summary += f", behind {net['router'] or 'no router'} on {net['upstream']} at {net['router_wan_ip']}"
        summary += f". DNS domain {net['domain']}"
        if net["transit"]:
            summary += (f". Attached to transit gateway {net['transit']['gateway']} (vlan {net['transit']['vlan']}, "
                        f"route table {net['transit']['route_table']})")
    elif net["type"] == "transit":
        tgw = inventory["hosts"].get(net["transit_gateway_id"])
        summary += (f", routed by {tgw['name'] if tgw else 'no gateway'}"
                    + (f", managed on {net['upstream']} at {tgw['ip']}" if tgw else "")
                    + f". {len(net['attachments'])} attachment{'' if len(net['attachments']) == 1 else 's'}, "
                    f"{len(net['route_tables'])} route table{'' if len(net['route_tables']) == 1 else 's'}")
    count = sum(1 for h in hosts if h["id"] in deployed)
    summary += f". {count} of {len(hosts)} host{'' if len(hosts) == 1 else 's'} deployed."
    tls = _tls_source(inventory, network)
    if tls:
        summary += f" TLS certificates from the {tls}."
    out += [summary, ""]
    out += _flowchart(inventory, network, deployed)

    out += ["", "## Hosts", ""]
    # A Swap column only when a host has swap, so other networks' docs
    # don't change (docs/plans/completed/SWAP.md).
    with_swap = any(h.get("swap") for h in hosts)
    out += _table(["Host", "Type", "VM ID", "Zone", "Address", "Ports", "Data disk"]
                  + (["Swap"] if with_swap else []) + ["Deployed"],
                  [[h["name"], h["type"], h["vm_id"],
                    "router" if h["type"] == "router" else "management" if h["type"] == "transit_gateway" else h["zone"],
                    h["attach"]["ip"] + (f" (LAN {h['ip']})" if h["type"] == "router" else ""),
                    ", ".join(_service_ports(h, net)),
                    ", ".join(f"{d['size_gb']} GB on {d['storage']} at {d['mount']}"
                              for d in h.get("data_disks") or [] if not d["remove"])]
                   + ([swap_label(h.get("swap"))] if with_swap else [])
                   + ["yes" if h["id"] in deployed else "no"] for h in hosts])

    software = [[h["name"], _packages(h), _tools(h)] for h in hosts if _packages(h) or _tools(h)]
    if software:
        out += ["", "## Software", "",
                "Packages and tools declared in the network file. "
                "Each role's README lists what the role installs itself.", ""]
        out += _table(["Host", "Packages", "Tools"], software)

    pki = _pki(inventory, network)
    roots = [h for h in hosts if _is_pki_root(h)]
    if pki or roots:
        out += ["", "## TLS certificates", ""]
        if pki:
            where = "on this network" if pki["local"] else f"on network {pki['instance'].partition('.')[0]}"
            out += [f"Every host here gets a certificate from {pki['instance']} ({where}) when it is deployed. "
                    f"Machines that trust {pki['root_file']} trust them all.", ""]
            out += _table(["Issued by", "Intermediate", "Names", "Root to trust"],
                          [[pki["instance"], pki["mount"], f"*.{net['domain']}", pki["root_file"]]])
        for h in roots:
            signs = _pki_networks(inventory, h["id"])
            if pki:
                out.append("")
            out += [f"{h['name']} is a TLS root. It signs certificates for "
                    f"{', '.join(signs) if signs else 'no network yet'}."]
    if net["port_forwards"]:
        out += ["", "## Port forwards", "", f"From the router's WAN address, {net['router_wan_ip']}.", ""]
        out += _table(["Name", "Protocol", "WAN port", "To", "From"],
                      [[f["name"], f["proto"], f["wan_port"], f"{f['host']} {f['lan_ip']}:{f['lan_port']}",
                        ", ".join(f.get("from_names") or []) or "anyone"]
                       for f in net["port_forwards"]])
    if net["proxy_routes"]:
        out += ["", "## Proxy routes", "", f"Served by {net['proxy']}.", ""]
        out += _table(["Route", "Name", "Backend", "External"],
                      [[r["name"], r["fqdn"], f"{r['host']} {r['backend_ip']}:{r['port']}",
                        "yes" if r["external"] else "no"] for r in net["proxy_routes"]])
    if net["dmz_rules"]:
        out += ["", "## DMZ to LAN rules", ""]
        out += _table(["From", "To", "Port"],
                      [[f"{r['src_host']} {r['src_ip']}", f"{r['dst_host']} {r['dst_ip']}",
                        f"{r['proto']} {r['port']}"] for r in net["dmz_rules"]])
    if net.get("upstream_rules"):
        out += ["", "## Upstream rules", "",
                f"Connections to hosts on {net['upstream']}, masqueraded as {net['router_wan_ip']}.", ""]
        out += _table(["From", "To", "Port"],
                      [[f"{r['src_host']} {r['src_ip']}", f"{r['dst_host']} {r['dst_ip']}",
                        f"{r['proto']} {r['port']}"] for r in net["upstream_rules"]])
    reached = [(h, r) for h in hosts for r in h.get("reached_from") or []]
    if reached:
        out += ["", "## Reached from isolated networks", "",
                "Their routers' upstream rules. Redeploy those routers when a host's address changes.", ""]
        out += _table(["Host", "From", "Seen as", "Ports"],
                      [[h["name"], f"{r['network']} (router {r['router_id']})", r["wan_ip"],
                        ", ".join(p.replace("/", " ") for p in r["ports"])] for h, r in reached])
    uses = [(h, u) for h in hosts for u in h.get("uses") or []]
    if uses:
        out += ["", "## Dependencies", "",
                "The hosts each host here uses, from its uses: entries, and what lets the connection through.", ""]
        out += _table(["From", "To", "Port", "Why", "Opened by"],
                      [[h["name"], u["host"].partition(".")[2] if u["host"].partition(".")[0] == network else u["host"],
                        f"{u['proto']} {u['port']}" if u["port"] is not None else "any",
                        u["why"], OPENED[u.get("opened", "")]] for h, u in uses])
    if net["type"] == "transit":
        out += _transit_tables(inventory, net)
    if net.get("transit"):
        t = net["transit"]
        out += ["", "## Transit gateway", "",
                f"Attached to {t['gateway']} on {t['bridge']}, vlan {t['vlan']}: the router is {t['address']} on "
                f"ens21, the gateway {t['peer']}. Route table {t['route_table']} decides where traffic from here "
                f"goes; the router sends it {', '.join(t['routes']) or 'nothing'}.", ""]
        if net["transit_rules_out"] or net["transit_rules_in"]:
            out += _table(["From", "To", "Port", "Direction"],
                          [[f"{r['src_host']} {r['src_ip']}", f"{r['dst_host']} {r['dst_ip']}", f"{r['proto']} {r['port']}",
                            "out"] for r in net["transit_rules_out"]]
                          + [[f"{r['src_host']} {r['src_ip']}", f"{r['dst_host']} {r['dst_ip']}",
                              f"{r['proto']} {r['port']}", "in"] for r in net["transit_rules_in"]])
        else:
            out.append("No reach: entries cross it yet.")
    if net["vpn"]:
        vpn = net["vpn"]
        out += ["", "## VPN", "",
                f"WireGuard on the router at {vpn['endpoint']}, subnet {vpn['cidr']}. "
                f"Clients route {', '.join(vpn['allowed_ips'])}.", ""]
        out += _table(["Peer", "Address"], [[p["name"], p["ip"]] for p in vpn["peers"]])
    return "\n".join(out) + "\n"


def _transit_tables(inventory, net):
    """A transit network's attachments, route tables and the rules that
    cross it, as Markdown."""
    out = ["", "## Attachments", ""]
    out += _table(["Network", "VLAN", "Link", "Gateway", "Router", "Route table", "Subnets"],
                  [[a["network"], a["vlan"], a["link"], f"{a['interface']} {a['address']}", f"{a['router_id']} {a['peer']}",
                    a["route_table"], ", ".join(a["subnets"])] for a in net["attachments"]])
    for t in net["route_tables"]:
        out += ["", f"## Route table {t['name']}", "",
                f"Used by {', '.join(t['associations']) or 'no attachment'}; "
                f"propagated from {', '.join(t['propagations']) or 'none'}. Kernel table {t['kernel_table']}; "
                "anything not listed is unreachable.", ""]
        out += _table(["Destination", "Goes to", "From"],
                      [[r["cidr"], r["target"], r["origin"]] for r in t["routes"]])
    rules = [(a["network"], r) for a in net["attachments"]
             for r in inventory["networks"][a["network"]]["transit_rules_out"]]
    if rules:
        out += ["", "## Rules across the gateway", "",
                "From reach: entries; each opens one port on both routers.", ""]
        out += _table(["From", "To", "Port"],
                      [[f"{n}.{r['src_host']} {r['src_ip']}", f"{r['dst_host']} {r['dst_ip']}",
                        f"{r['proto']} {r['port']}"] for n, r in rules])
    return out


def networks_with_deployed_hosts(inventory, networks, deployed):
    """The networks, in order, that have at least one deployed host."""
    deployed = set(deployed)
    return [n for n in networks if any(h["id"] in deployed for h in _hosts(inventory, n))]


def network_diagram_targets(inventory, networks):
    """networks plus the upstream network of each isolated or transit one
    (a home network's diagram shows the routers and gateways on it), the
    transit network an isolated one is attached to, and a transit
    network's attached networks: their diagrams show each other."""
    result = []
    for name in networks:
        net = inventory["networks"].get(name)
        if net is None:
            continue
        related = [name, net["upstream"] if net["type"] in ("isolated", "transit") else "",
                   (net.get("transit") or {}).get("gateway", "")]
        related += [a["network"] for a in net.get("attachments") or []]
        for n in related:
            if n and n in inventory["networks"] and n not in result:
                result.append(n)
    return result


def network_diagram_index(inventory, networks, deployed):
    """The Markdown for docs/network-diagrams/README.md: a table of the
    networks that have diagrams, and how they connect."""
    deployed = set(deployed)
    nets = [inventory["networks"][n] for n in sorted(networks) if n in inventory["networks"]]
    out = ["# Network diagrams", "",
           "One file per network, written when the network is deployed or changed. "
           "Don't edit them: redeploy, or run `playbooks/diagram-network.yaml`, to update them.", ""]
    rows = []
    for n in nets:
        hosts = _hosts(inventory, n["name"])
        tgw = inventory["hosts"].get(n.get("transit_gateway_id") or "")
        rows.append([f"[{n['name']}]({n['name']}.md)", n["type"], n["cidr"], n["bridge"],
                     n["router_wan_ip"] if n["type"] == "isolated" else tgw["ip"] if tgw else "",
                     _tls_source(inventory, n["name"]),
                     f"{sum(1 for h in hosts if h['id'] in deployed)} of {len(hosts)}"])
    out += _table(["Network", "Type", "Subnet", "Bridge", "Router WAN", "TLS certificates", "Hosts deployed"], rows)
    out += ["", "```mermaid", "flowchart TB"]
    for n in nets:
        node = "n_" + n["name"].replace("-", "_")
        lines = [n["name"], f"{n['cidr']} on {n['bridge']}"]
        if n.get("dmz"):
            lines.append(f"DMZ {n['dmz']['cidr']} on {n['dmz']['bridge']}")
        count = len(_hosts(inventory, n["name"]))
        lines.append(f"{count} host" + ("" if count == 1 else "s"))
        out.append(f"    {node}[{_label(*lines)}]")
    for n in nets:
        if n["type"] == "isolated" and n["upstream"] in networks:
            out.append(f"    n_{n['upstream'].replace('-', '_')} <-->|"
                       f"{_label(f'{n['router']} WAN {n['router_wan_ip']}')}| n_{n['name'].replace('-', '_')}")
        if n["type"] == "transit":
            tgw = inventory["hosts"].get(n["transit_gateway_id"])
            if tgw and n["upstream"] in networks:
                out.append(f"    n_{n['upstream'].replace('-', '_')} -.-|"
                           f"{_label(f'{tgw['name']} management {tgw['ip']}')}| n_{n['name'].replace('-', '_')}")
            for a in n["attachments"]:
                if a["network"] in networks:
                    out.append(f"    n_{n['name'].replace('-', '_')} <-->|"
                               f"{_label(f'vlan {a['vlan']}, table {a['route_table']}')}| "
                               f"n_{a['network'].replace('-', '_')}")
    out.append("```")
    return "\n".join(out) + "\n"


class FilterModule:
    def filters(self):
        return {
            "network_diagram": network_diagram,
            "network_diagram_index": network_diagram_index,
            "network_diagram_model": network_diagram_model,
            "network_diagram_deployed": network_diagram_deployed,
            "network_diagram_targets": network_diagram_targets,
            "networks_with_deployed_hosts": networks_with_deployed_hosts,
            "vm_tagged_networks": vm_tagged_networks,
        }
