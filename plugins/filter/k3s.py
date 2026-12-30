"""What a k3s node needs, from the network files (docs/plans/completed/K3S.md).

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
# Spark on the cluster (docs/plans/SPARK.md, phase 5): the namespace its
# drivers' executors run in, and the image's name, built on the nodes
# (decision 12). Each driver's service account is
# network_config's SPARK_KUBERNETES_ACCOUNT_PREFIX and its name.
SPARK_NAMESPACE = "spark"
SPARK_IMAGE = "nixlab/spark"
# What's labelled as the project's, so the first server's deploy can find
# the accounts of drivers no longer in the file.
SPARK_DRIVER_LABEL = "nixlab.io/spark-driver"
# What Spark does in its namespace: executor pods (a driver on a VM), and a
# driver pod's own pods, services and configmaps (cluster mode).
SPARK_ROLE_RULES = [{"apiGroups": [""],
                     "resources": ["pods", "pods/log", "services", "configmaps", "persistentvolumeclaims"],
                     "verbs": ["get", "list", "watch", "create", "update", "patch", "delete", "deletecollection"]}]


def spark_manifests(drivers):
    """The first server's manifests for Spark (docs/plans/SPARK.md, phase
    5, decision 13): the namespace, a Role, the spark service account
    for driver pods (cluster mode), and for each driver its own service
    account, bound to the Role, with a token Secret Kubernetes fills."""
    managed = {"app.kubernetes.io/managed-by": "nixlab"}
    meta = lambda name, labels=None: {"name": name, "namespace": SPARK_NAMESPACE, "labels": dict(managed, **(labels or {}))}

    def binding(name, account, labels=None):
        return {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding", "metadata": meta(name, labels),
                "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "spark"},
                "subjects": [{"kind": "ServiceAccount", "name": account, "namespace": SPARK_NAMESPACE}]}

    out = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": SPARK_NAMESPACE, "labels": managed}},
           {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": meta("spark"),
            "rules": SPARK_ROLE_RULES},
           {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta("spark")},
           binding("spark", "spark")]
    for d in drivers:
        labels = {SPARK_DRIVER_LABEL: d["name"]}
        out += [{"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta(d["account"], labels)},
                {"apiVersion": "v1", "kind": "Secret", "type": "kubernetes.io/service-account-token",
                 "metadata": dict(meta(d["token"], labels),
                                  annotations={"kubernetes.io/service-account.name": d["account"]})},
                binding(d["account"], d["account"], labels)]
    return out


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
      etcd          whether the cluster's datastore is etcd: with more than
                    one server, or the first server's cluster_init. k3s
                    moves a first server from SQLite to etcd when it's
                    turned on (docs/plans/completed/K3S.md, decision 2)
      servers       the names of the cluster's servers, first server first
      ingress       {enabled, http_node_port, https_node_port}: Traefik on
                    fixed NodePorts, the first server's setting
      node_ports    the NodePorts this node takes connections on, on a node
                    that runs pods: the ingress's and the cluster's node_ports
      registry      {} or the registry the cluster pulls from, from the
                    first server's registry: and the host's contract
                    (oci-registry): {url, host (the name images use),
                    private, proxy_ca (the network's proxy CA must be
                    trusted: a route on a network without an OpenBao PKI),
                    network}
      node_name     its node's name: its host name in the network file
      node_ip       its own address
      tls_san       the names and addresses its API certificate covers
                    (servers; [] for agents)
      firewall      nixos_base_source_firewall rules: the ports only the
                    cluster's nodes may use
      spark         Spark drivers whose executors run on the cluster
                    (docs/plans/SPARK.md, phase 5): {namespace, image (the
                    image's name), drivers ([{name, ip, account, token
                    (its token Secret's name), version, package}], by name),
                    images ([{version, package}]: the images this node
                    builds, on a node that runs pods), executor_ports
                    ([[first, last]]: where executors listen here, on a node
                    that runs pods), listen_ports (those ports, one by
                    one), manifests (the first server's, for
                    services.k3s.manifests: [] without drivers)}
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

    etcd = len(servers) > 1 or first_settings.get("cluster_init") is True
    ingress = dict({"enabled": False, "http_node_port": 30080, "https_node_port": 30443},
                   **(first_settings.get("ingress") or {}))
    workloads = role == "agent" or settings.get("workloads", True) is not False
    node_ports = (([int(ingress["http_node_port"]), int(ingress["https_node_port"])] if ingress["enabled"] else [])
                  + [int(p) for p in first_settings.get("node_ports") or []]) if workloads else []
    # Spark drivers that name this cluster (docs/plans/SPARK.md, phase 5).
    # Their executors run on every node that runs pods, on the node's
    # network (decision 11): those nodes build the image and take the
    # executors' ports, from the drivers and the cluster's other nodes.
    drivers = sorted((h for h in hosts.values() if h["network"]["name"] == vm["network"]["name"]
                      and nc.spark_on_kubernetes(h) and (h.get("settings") or {}).get("cluster") == first["name"]),
                     key=lambda h: h["name"])
    spark_drivers = []
    for h in drivers:
        version = str((h.get("settings") or {}).get("version") or nc.SPARK_DEFAULTS["spark_master"]["version"])
        account = nc.SPARK_KUBERNETES_ACCOUNT_PREFIX + h["name"]
        spark_drivers.append({"name": h["name"], "ip": h["ip"], "account": account, "token": account + "-token",
                              "version": version, "package": "spark_" + version.replace(".", "_")})
    executor_ports = []
    if workloads:
        for first_port, last_port in sorted({nc.spark_kubernetes_ports(h) for h in drivers}):
            if executor_ports and first_port <= executor_ports[-1][1] + 1:
                executor_ports[-1][1] = max(executor_ports[-1][1], last_port)
            else:
                executor_ports.append([first_port, last_port])
    spark = {
        "namespace": SPARK_NAMESPACE,
        "image": SPARK_IMAGE,
        "drivers": spark_drivers,
        "images": sorted(({"version": d["version"], "package": d["package"]} for d in spark_drivers),
                         key=lambda i: i["version"]) if workloads else [],
        "executor_ports": executor_ports,
        "listen_ports": [port for a, b in executor_ports for port in range(a, b + 1)],
        "manifests": spark_manifests(spark_drivers) if is_first and spark_drivers else [],
    }
    spark["images"] = [i for n, i in enumerate(spark["images"]) if i not in spark["images"][:n]]
    if executor_ports:
        firewall.append({"name": "spark-executors",
                         "ports": [f"{a}-{b}" if a != b else a for a, b in executor_ports],
                         "sources": sorted({h["ip"] for h in drivers} | set(addresses(others)))})

    registry = {}
    wanted = first_settings.get("registry") or {}
    if wanted.get("host"):
        target = nc.service_target(inventory, first["id"], wanted["host"])
        e = nc.service_endpoint(inventory, target, "oci-registry", first["id"])
        if e["routes"]:
            url, via_route = f"https://{e['routes'][0]['fqdn']}", True
        elif e["tls"] == "pki":
            url, via_route = f"https://{e['name']}", False
        else:
            url, via_route = f"http://{e['address']}:{e['port']}", False
        registry = {"url": url, "host": url.split("://", 1)[1], "private": wanted.get("private") is True,
                    "proxy_ca": via_route and e["pki"] != "openbao", "network": hosts[target]["network"]["name"],
                    "proxy": hosts[target]["network"].get("proxy") or ""}
    return {
        "spark": spark,
        "registry": registry,
        "ingress": ingress,
        "node_ports": node_ports,
        "etcd": etcd,
        "servers": [hosts[n]["name"] for n in servers],
        "role": role,
        "first": is_first,
        "first_name": first["name"],
        "server_url": "" if is_first else f"https://{first['ip']}:{api_port}",
        "api_port": api_port,
        "cluster_cidr": str(first_settings["cluster_cidr"]),
        "service_cidr": str(first_settings["service_cidr"]),
        "workloads": workloads,
        # The network file's name, not the kernel's: a switch sets the
        # static host name, but the running one stays the template's until
        # a reboot, and k3s would register the node under that.
        "node_name": vm["name"],
        "node_ip": vm["ip"],
        "tls_san": tls_san,
        "firewall": firewall,
    }


def k3s_api_address(inventory, hid, override=""):
    """Where this machine reaches a k3s cluster's API, for a kubeconfig:
    {url, how, covered}. hid is any node of the cluster. override, an
    address or address:port, wins (a VPN, a transit reach). Otherwise a
    home network's first server is reached directly, and an isolated
    network's through its router's port forward of the API port. url is ""
    when there is no way: an isolated network without that forward.
    covered says whether the API's certificate names that address."""
    node = k3s_node(inventory, hid)
    hosts = inventory["hosts"]
    first = hosts[_first_id(inventory, hid)]
    port = node["api_port"]
    san = k3s_node(inventory, first["id"])["tls_san"]
    if override:
        address, _, given = str(override).partition(":")
        url, how = f"https://{address}:{given or port}", "as given"
    elif first["network"]["type"] != "isolated":
        address, url, how = first["ip"], f"https://{first['ip']}:{port}", "directly"
    else:
        forward = next((e for e in first.get("expose") or [] if e.get("port") == port), None)
        if forward is None:
            return {"url": "", "how": "", "covered": False}
        address = first["network"]["router_wan_ip"]
        url, how = f"https://{address}:{forward['wan_port']}", "through the router's port forward"
    return {"url": url, "how": how, "covered": address in san}


def _first_id(inventory, hid):
    cluster = _nc().host_cluster(inventory, hid)
    if cluster is None:
        raise ValueError(f"{hid} isn't in a k3s cluster.")
    return cluster["first"]


def k3s_kubeconfig(text, url, name):
    """k3s's admin kubeconfig (/etc/rancher/k3s/k3s.yaml) for use from
    another machine: its server is url, and its cluster, user and context,
    all "default" in k3s's file, are called name, so several clusters'
    files can be used together (KUBECONFIG=a:b)."""
    import yaml

    config = yaml.safe_load(text)
    if not isinstance(config, dict) or not config.get("clusters") or not config.get("users"):
        raise ValueError("that isn't a kubeconfig with a cluster and a user.")
    for entry in config["clusters"]:
        entry["name"] = name
        entry["cluster"]["server"] = url
    for entry in config["users"]:
        entry["name"] = name
    config["contexts"] = [{"name": name, "context": {"cluster": name, "user": name}}]
    config["current-context"] = name
    return yaml.safe_dump(config, default_flow_style=False, sort_keys=False)


class FilterModule:
    def filters(self):
        return {"k3s_node": k3s_node, "k3s_api_address": k3s_api_address, "k3s_kubeconfig": k3s_kubeconfig}
