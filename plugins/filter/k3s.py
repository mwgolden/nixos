"""What a k3s node needs, from the network files (docs/plans/K3S.md).

Used by roles/k3s_server and roles/k3s_agent, which render the same
roles/k3s_common/templates/k3s.nix.j2 from it, and by their tests.
Everything comes from the inventory and the cluster model (host_cluster in
network_config.py, docs/plans/NEW-ROLES-DEVELOPMENT.md F1): a node never
reads another role's files.
"""

import importlib.util
import pathlib

_NC = []


def _nc():
    """network_config.py, loaded once. Filter plugins aren't importable by
    name, so it is loaded from its path, as nixlab_settings.py does."""
    if not _NC:
        path = pathlib.Path(__file__).resolve().parent / "network_config.py"
        spec = importlib.util.spec_from_file_location("nixlab_network_config_for_k3s", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NC.append(module)
    return _NC[0]


# Ports k3s nodes use between each other. The API's is a setting.
KUBELET_PORT = 10250
FLANNEL_VXLAN_PORT = 8472
ETCD_PORTS = "2379-2380"


def k3s_node(inventory, hid):
    """A k3s node's configuration: a dict with
      role          server or agent
      first         whether it is its cluster's first server
      first_name    the first server's host name, whose secrets hold the
                    join tokens
      server_url    https://<first server>:<api port>, "" for the first server
      api_port      the cluster's API port
      cluster_cidr, service_cidr   the cluster's pod and service ranges
      workloads     whether it runs pods (agents always do)
      node_ip       its own address
      tls_san       the names and addresses its API certificate covers
                    (servers; [] for agents)
      firewall      nixos_base_source_firewall rules: the ports only the
                    cluster's nodes may use
    It raises ValueError for a host that isn't a k3s node."""
    nc = _nc()
    hosts = inventory["hosts"]
    vm = hosts.get(hid)
    if vm is None or vm["type"] not in ("k3s_server", "k3s_agent"):
        raise ValueError(f"{hid} isn't a k3s_server or k3s_agent host.")
    cluster = nc.host_cluster(inventory, hid)
    if cluster is None:
        raise ValueError(f"{hid} isn't in a k3s cluster: its settings.cluster names no k3s_server.")
    first = hosts[cluster["first"]]
    first_settings = dict(nc.K3S_DEFAULTS, **(first.get("settings") or {}))
    api_port = int(first_settings["api_port"])
    role = "server" if vm["type"] == "k3s_server" else "agent"
    is_first = hid == cluster["first"]
    settings = vm.get("settings") or {}

    servers = [n for n in cluster["nodes"] if hosts[n]["type"] == "k3s_server"]
    others = [n for n in cluster["nodes"] if n != hid]

    def addresses(ids):
        return sorted({hosts[n]["ip"] for n in ids if n != hid})

    firewall = [
        # The API server reaches each node's kubelet (logs, exec, metrics).
        {"name": "k3s-kubelet", "port": KUBELET_PORT, "sources": addresses(servers)},
        # Pod traffic between nodes, in VXLAN.
        {"name": "k3s-flannel", "proto": "udp", "port": FLANNEL_VXLAN_PORT, "sources": addresses(others)},
    ]
    if role == "server":
        firewall.append({"name": "k3s-etcd", "ports": [ETCD_PORTS], "sources": addresses(servers)})

    tls_san = []
    if role == "server":
        tls_san = [vm["ip"], vm["name"]] + list(vm.get("names") or [])
        if vm.get("dns_name"):
            tls_san.append(vm["dns_name"])
        # Reached through the router's port forward: kubectl from home
        # checks the certificate against the router's address.
        router_wan = (vm["network"].get("router_wan_ip") or "") if vm.get("expose") else ""
        if router_wan and any(e.get("port") == api_port for e in vm["expose"]):
            tls_san.append(router_wan)
        tls_san = list(dict.fromkeys(tls_san))

    return {
        "role": role,
        "first": is_first,
        "first_name": first["name"],
        "server_url": "" if is_first else f"https://{first['ip']}:{api_port}",
        "api_port": api_port,
        "cluster_cidr": str(first_settings["cluster_cidr"]),
        "service_cidr": str(first_settings["service_cidr"]),
        "workloads": role == "agent" or settings.get("workloads", True) is not False,
        "node_ip": vm["ip"],
        "tls_san": tls_san,
        "firewall": firewall,
    }


class FilterModule:
    def filters(self):
        return {"k3s_node": k3s_node}
