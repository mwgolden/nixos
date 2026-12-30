"""What a Spark host needs, from the network files (docs/plans/SPARK.md).

Used by roles/spark_master, roles/spark_worker and roles/spark_driver,
which render the same roles/spark_common/templates/spark.nix.j2 from it,
and by their tests. Everything comes from the inventory and the cluster
model (host_cluster in network_config.py, docs/plans/NEW-ROLES-DEVELOPMENT.md
F1): a host never reads another role's files.
"""

import importlib.util
import pathlib

_NC = []


def _nc():
    """network_config.py, loaded once. Filter plugins aren't importable by
    name, so it is loaded from its path, as k3s.py does."""
    if not _NC:
        path = pathlib.Path(__file__).resolve().parent / "network_config.py"
        spec = importlib.util.spec_from_file_location("nixlab_network_config_for_spark", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NC.append(module)
    return _NC[0]


# Where a worker keeps executors' files, shuffle and spill: the data disk.
SPARK_WORK_DIR = "/var/lib/spark"
# The cluster's secret on each host, root-only, outside the Nix store. The
# services read it with systemd's EnvironmentFile; Spark takes it from
# _SPARK_AUTH_SECRET (a secret file is only honoured on Kubernetes).
SPARK_AUTH_ENV_FILE = "/etc/nixlab/spark/auth.env"
# Where applications find spark-defaults.conf with the secret in it: a
# driver needs spark.authenticate.secret in its own configuration. Made at
# boot, readable by the spark group only.
SPARK_CLIENT_CONF_DIR = "/run/spark-client"
# A Connect server with a token reads that copy with the token added too,
# readable by the spark user only.
SPARK_CONNECT_CONF_DIR = "/run/spark-connect"
# A driver on Kubernetes (docs/plans/SPARK.md, phase 5): the cluster's CA,
# which isn't a secret, for spark-submit to check the API against.
SPARK_KUBERNETES_CA_FILE = "/etc/spark-kubernetes/ca.crt"
# Its service account's token, made at boot from auth.env, readable by the
# spark group: Spark reads it by path, as a token in the configuration
# would be copied into a cluster-mode driver pod's config map (SPARK.md,
# 5.9). Outside the client configuration's folder, whose files Spark also
# ships to pods.
SPARK_KUBERNETES_TOKEN_FILE = "/run/spark-kubernetes/token"


def _range(first, last):
    return str(first) if first == last else f"{first}-{last}"


def spark_node(inventory, hid):
    """A Spark host's configuration: a dict with
      kind          master, worker or driver
      first_name    the master's host name, whose secrets hold the cluster's
      master_url    spark://<master address>:<port>
      master_address, master_port, master_ui_port
      version       the cluster's Spark version ("4.0"), from the master
      package       its nixpkgs attribute (spark_4_0)
      node_ip       the host's own address
      ui_port       its own web UI's port (a driver's first application's)
      reverse_proxy_url   https://<route> when the master's UI has a proxy
                    route, else "": every host of the cluster sets
                    spark.ui.reverseProxy then, as Spark requires
      connect       {} or a driver host's Spark Connect server: {port, auth
                    (token or none), tls (Caddy in front, for a token),
                    bind_address (Spark's: loopback behind Caddy), health
                    (the switch's check), conf_dir (what the server reads),
                    url (what clients connect to)}
      s3            {} or the cluster's S3 storage, from the master's s3:
                    (a Kubernetes driver's own s3:, phase 5)
                    {endpoint (URL), bucket, region, path_style, host (the
                    host offering s3, or ""), network (its network, or "")}
      driver        {} or the ports of the applications run here: a driver
                    host's, or the master's driver: block's
                    {driver_port, block_manager_port, ui_port, max_apps}
      settings      spark-defaults.conf's keys the role sets, a dict
      environment   the daemon's environment (ports, address, cores, memory)
      open_ports    ports open to the whole network (the web UIs)
      open_port_ranges  [{from, to}]: ranges open to it (applications' UIs)
      listen_ports  every port it may listen on, for network_verify
      workers       the names of the cluster's workers
      client_conf_dir   where applications read spark-defaults.conf with
                    the secret in it (hosts that run applications)
      firewall      nixos_base_source_firewall rules: the ports only the
                    cluster's hosts may use (F2)
      manager       standalone, or kubernetes for a driver whose
                    executors run on a k3s cluster (phase 5)
      kubernetes    {} or, with kubernetes: {first_name and first_id (the
                    k3s cluster's first server), api_url, namespace,
                    account and token_secret (the driver's service account
                    and its token's Secret there), ca_file, token_file
                    and token_dir (where it reads its token), image (the
                    image's name; the tag is the package's version, in the
                    template), cluster_cidr (its pods' addresses) and
                    route_via (the first server's address: this host's
                    route to them), nodes (the cluster's nodes' addresses)}
    It raises ValueError for a host that isn't in a Spark cluster."""
    nc = _nc()
    hosts = inventory["hosts"]
    vm = hosts.get(hid)
    if vm is None or vm["type"] not in nc.SPARK_DEFAULTS:
        raise ValueError(f"{hid} isn't a spark_master, spark_worker or spark_driver host.")
    if nc.spark_on_kubernetes(vm):
        return _kubernetes_driver(inventory, hid)
    cluster = nc.host_cluster(inventory, hid)
    if cluster is None:
        raise ValueError(f"{hid} isn't in a Spark cluster: its settings.cluster names no spark_master.")
    master = hosts[cluster["first"]]
    master_settings = dict(nc.SPARK_DEFAULTS["spark_master"], **(master.get("settings") or {}))
    kind = vm["type"].split("_", 1)[1]
    defaults = nc.SPARK_DEFAULTS[vm["type"]]
    settings = dict(defaults, **(vm.get("settings") or {}))
    version = str(master_settings["version"])
    master_port = int(master_settings["port"])
    ranges = {what: (first, last) for what, first, last in nc.spark_port_ranges(vm, master)}
    shuffle = dict(nc.SPARK_DEFAULTS["spark_master"]["shuffle_service"], **(master_settings.get("shuffle_service") or {}))
    # Executors take their ports from their driver's configuration: the
    # cluster's executor_port, retried up to the most executors any worker
    # runs at once.
    max_executors = max([int((hosts[n].get("settings") or {}).get("max_executors",
                                                                   nc.SPARK_DEFAULTS["spark_worker"]["max_executors"]))
                         for n in cluster["members"] if hosts[n]["type"] == "spark_worker"] or [1])

    # A driver host's applications, or the master's driver: block's.
    driver = {}
    if kind == "driver":
        driver = {k: int(settings[k]) for k in nc.SPARK_DRIVER_DEFAULTS}
    elif kind == "master" and isinstance(settings.get("driver"), dict):
        driver = {k: int(settings["driver"].get(k, d)) for k, d in nc.SPARK_DRIVER_DEFAULTS.items()}

    # The master's UI through the network's proxy, by its route's name.
    reverse_proxy_url = ""
    for route in master["network"].get("proxy_routes") or []:
        if route["host"] == master["name"] and int(route["port"]) == int(master_settings["ui_port"]):
            reverse_proxy_url = f"https://{route['fqdn']}"
            break

    conf = {
        "spark.master": f"spark://{master['ip']}:{master_port}",
        # Every JVM of the cluster proves it has the cluster's secret, and
        # their RPC is encrypted (docs/plans/SPARK.md, decision 3).
        "spark.authenticate": True,
        "spark.network.crypto.enabled": True,
        "spark.master.rest.enabled": False,
    }
    if reverse_proxy_url:
        conf["spark.ui.reverseProxy"] = True
        conf["spark.ui.reverseProxyUrl"] = reverse_proxy_url
    if driver:
        # Spark tries the next port when one is taken: one per application
        # here, and one per executor at once on a worker.
        conf.update({
            "spark.driver.host": vm["ip"],
            "spark.driver.bindAddress": vm["ip"],
            "spark.driver.port": driver["driver_port"],
            "spark.driver.blockManager.port": driver["block_manager_port"],
            "spark.ui.port": driver["ui_port"],
            "spark.blockManager.port": int(master_settings["executor_port"]),
            "spark.port.maxRetries": max(driver["max_apps"], max_executors),
        })
    if kind == "worker":
        conf["spark.local.dir"] = SPARK_WORK_DIR
    if shuffle["enabled"] and (driver or kind == "worker"):
        # A worker runs it; applications use it.
        conf["spark.shuffle.service.enabled"] = True
        conf["spark.shuffle.service.port"] = int(shuffle["port"])

    # A Spark Connect server (phase 2): with a token, Spark listens on
    # loopback and Caddy takes the port with TLS in front of it.
    connect = _connect(nc, vm, settings, conf) if kind == "driver" else {}

    # S3 (phase 3), the master's for the whole cluster.
    s3 = _s3(nc, inventory, master_settings.get("s3"), master["id"], hid, conf)

    environment = {}
    if kind == "master":
        environment = {"SPARK_MASTER_PORT": str(master_port), "SPARK_MASTER_WEBUI_PORT": str(settings["ui_port"])}
    elif kind == "worker":
        # Not SPARK_LOCAL_IP, which would keep the web UI off 127.0.0.1 for
        # the health check: the template's SPARK_LOCAL_HOSTNAME gives the
        # worker its address.
        environment = {"SPARK_WORKER_PORT": str(settings["port"]), "SPARK_WORKER_WEBUI_PORT": str(settings["ui_port"])}
        if settings.get("cores") is not None:
            environment["SPARK_WORKER_CORES"] = str(settings["cores"])
        if settings.get("memory") is not None:
            environment["SPARK_WORKER_MEMORY"] = str(settings["memory"])

    def others(kinds=None):
        return sorted({hosts[n]["ip"] for n in cluster["nodes"]
                       if n != hid and (kinds is None or hosts[n]["type"] in kinds)})

    workers = others(("spark_worker",))
    firewall = []
    if kind == "master":
        firewall.append({"name": "spark-master", "port": master_port, "sources": others()})
    if kind == "worker":
        # The master starts executors here, and drivers and other workers
        # fetch the blocks they keep.
        firewall.append({"name": "spark-worker", "port": int(settings["port"]), "sources": others()})
        first, last = ranges["max_executors"]
        firewall.append({"name": "spark-executors", "ports": [_range(first, last)] if first != last else [first],
                         "sources": others()})
        if "shuffle_service.port" in ranges:
            firewall.append({"name": "spark-shuffle", "port": ranges["shuffle_service.port"][0], "sources": others()})
    if driver:
        # Executors connect back to their driver.
        prefix = "driver." if kind == "master" else ""
        ports = []
        for key in ("driver_port", "block_manager_port"):
            first, last = ranges[prefix + key]
            ports.append(_range(first, last) if first != last else first)
        firewall.append({"name": "spark-driver", "ports": ports, "sources": workers})

    open_ports = [int(settings["ui_port"])] if kind != "driver" else []
    if connect:
        open_ports.append(connect["port"])
    open_port_ranges = []
    if driver:
        first, last = ranges[("driver." if kind == "master" else "") + "ui_port"]
        open_port_ranges.append({"from": first, "to": last})

    return {
        "kind": kind,
        "first_name": master["name"],
        "master_url": conf["spark.master"],
        "master_address": master["ip"],
        "master_port": master_port,
        "master_ui_port": int(master_settings["ui_port"]),
        "version": version,
        "package": "spark_" + version.replace(".", "_"),
        "node_ip": vm["ip"],
        "ui_port": driver["ui_port"] if kind == "driver" else int(settings["ui_port"]),
        "reverse_proxy_url": reverse_proxy_url,
        "driver": driver,
        "connect": connect,
        "s3": s3,
        "settings": conf,
        "environment": environment,
        "open_ports": open_ports,
        "open_port_ranges": open_port_ranges,
        "listen_ports": sorted({port for first, last in ranges.values() for port in range(first, last + 1)}),
        "firewall": firewall,
        "auth_env_file": SPARK_AUTH_ENV_FILE,
        "client_conf_dir": SPARK_CLIENT_CONF_DIR,
        "workers": [hosts[n]["name"] for n in cluster["members"] if hosts[n]["type"] == "spark_worker"],
        "work_dir": SPARK_WORK_DIR,
        "manager": "standalone",
        "kubernetes": {},
    }


def _connect(nc, vm, settings, conf):
    """A driver host's Spark Connect server (phase 2), or {}: with a
    token, Spark listens on loopback and Caddy takes the port with TLS in
    front of it. Adds Spark's own keys for it to conf."""
    if not isinstance(settings.get("connect"), dict):
        return {}
    auth = nc.spark_connect_auth(vm, vm["network"]["security"]["pki"]["provider"])
    port = int(settings["connect"].get("port", nc.SPARK_CONNECT_DEFAULT_PORT))
    tls = auth == "token"
    bind = "127.0.0.1" if tls else vm["ip"]
    name = vm.get("dns_name") or (vm.get("names") or [vm["ip"]])[0]
    conf["spark.connect.grpc.binding.address"] = bind
    conf["spark.connect.grpc.binding.port"] = port
    return {"port": port, "auth": auth, "tls": tls, "bind_address": bind,
            "health": f"tcp://{bind}:{port}",
            "conf_dir": SPARK_CONNECT_CONF_DIR if tls else SPARK_CLIENT_CONF_DIR,
            "url": f"sc://{name}:{port}/" + (";use_ssl=true" if tls else "")}


def _s3(nc, inventory, wanted, owner_id, hid, conf):
    """The S3 storage of an s3: setting on host owner_id (a master's, or a
    Kubernetes driver's own), as host hid uses it: {} or {endpoint (URL),
    bucket, region, path_style, host, network}, from the host's contract
    (s3) or an endpoint as written. Adds Hadoop's S3A keys to conf."""
    if not isinstance(wanted, dict) or not wanted:
        return {}
    region = wanted.get("region") or ""
    if wanted.get("host"):
        target = nc.service_target(inventory, owner_id, wanted["host"])
        e = nc.service_endpoint(inventory, target, "s3", hid)
        # By name with TLS, which the certificate covers; by address
        # without, which needs no DNS across networks.
        url = f"https://{e['name']}:{e['port']}" if e["tls"] == "pki" else f"http://{e['address']}:{e['port']}"
        region = region or e["extras"].get("region") or ""
        network = inventory["hosts"][target]["network"]["name"]
    else:
        url, network = str(wanted["endpoint"]).rstrip("/"), ""
    s3 = {"endpoint": url, "bucket": str(wanted["bucket"]), "region": region or "us-east-1",
          "path_style": wanted.get("path_style", True) is not False, "host": wanted.get("host") or "",
          "network": network}
    # Hadoop's S3A connector, for s3a:// paths. The access key isn't
    # here: it's added to the client configuration at boot, outside the
    # store, as the cluster's secret is.
    conf.update({
        "spark.hadoop.fs.s3a.endpoint": url,
        "spark.hadoop.fs.s3a.endpoint.region": s3["region"],
        "spark.hadoop.fs.s3a.path.style.access": s3["path_style"],
        "spark.hadoop.fs.s3a.connection.ssl.enabled": url.startswith("https://"),
        "spark.hadoop.fs.s3a.aws.credentials.provider": "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider",
    })
    return s3


def _kubernetes_driver(inventory, hid):
    """spark_node for a driver whose executors run on a k3s cluster
    (docs/plans/SPARK.md, phase 5): the same keys, from the driver's own
    settings and the cluster's kubernetes-api, with no master. Executors
    are pods (decision 11): they connect back to this host's ports from
    their node's address, as flannel masquerades them, and this host
    reaches them through a route to the pods' addresses by way of the
    first server."""
    nc = _nc()
    hosts = inventory["hosts"]
    vm = hosts[hid]
    settings = dict(nc.SPARK_DEFAULTS["spark_driver"], **(vm.get("settings") or {}))
    network = vm["network"]["name"]
    target = nc.service_target(inventory, hid, settings.get("cluster"))
    if target is None or hosts[target]["type"] != "k3s_server":
        raise ValueError(f"{hid}'s settings.cluster names no k3s_server on network {network}.")
    api = nc.service_endpoint(inventory, target, "kubernetes-api", hid)
    k3s_cluster = nc.host_cluster(inventory, target)
    version = str(settings.get("version") or nc.SPARK_DEFAULTS["spark_master"]["version"])
    driver = {k: int(settings[k]) for k in nc.SPARK_DRIVER_DEFAULTS}
    ranges = {what: (first, last) for what, first, last in nc.spark_port_ranges(vm)}
    api_url = f"https://{api['address']}:{api['port']}"
    account = nc.SPARK_KUBERNETES_ACCOUNT_PREFIX + vm["name"]
    conf = {
        "spark.master": f"k8s://{api_url}",
        # Spark makes a secret for each application on Kubernetes, and
        # hands it to its executors: no shared secret is needed.
        "spark.authenticate": True,
        "spark.network.crypto.enabled": True,
        "spark.kubernetes.namespace": nc.SPARK_KUBERNETES_NAMESPACE,
        # Built on every node that runs pods, never pulled (decision 12).
        "spark.kubernetes.container.image.pullPolicy": "Never",
        # A driver pod's own account (cluster mode); this host submits
        # with its own token, which the client configuration adds.
        "spark.kubernetes.authenticate.driver.serviceAccountName": "spark",
        "spark.kubernetes.authenticate.caCertFile": SPARK_KUBERNETES_CA_FILE,
        "spark.kubernetes.authenticate.submission.caCertFile": SPARK_KUBERNETES_CA_FILE,
        # Its token, as the driver (client mode) and to submit a driver pod
        # (cluster mode).
        "spark.kubernetes.authenticate.oauthTokenFile": SPARK_KUBERNETES_TOKEN_FILE,
        "spark.kubernetes.authenticate.submission.oauthTokenFile": SPARK_KUBERNETES_TOKEN_FILE,
        # Not spark.driver.host or bindAddress, which Spark refuses with
        # --deploy-mode cluster (decision 16): the template's clients give
        # the host's address in SPARK_LOCAL_HOSTNAME, which both default to.
        "spark.driver.port": driver["driver_port"],
        "spark.driver.blockManager.port": driver["block_manager_port"],
        "spark.ui.port": driver["ui_port"],
        # The next port for each application at once. Executors have their
        # pods' own addresses, so theirs needn't be fixed.
        "spark.port.maxRetries": driver["max_apps"],
    }
    connect = _connect(nc, vm, settings, conf)
    # Its own s3: (decision 18), as it has no master. --deploy-mode cluster
    # uploads a local application there, for the driver pod to fetch.
    s3 = _s3(nc, inventory, settings.get("s3"), hid, hid, conf)
    if s3:
        conf["spark.kubernetes.file.upload.path"] = f"s3a://{s3['bucket']}/nixlab-uploads/{vm['name']}"
    nodes = sorted({hosts[n]["ip"] for n in (k3s_cluster or {"nodes": [target]})["nodes"]})
    first = []
    for key in ("driver_port", "block_manager_port"):
        a, b = ranges[key]
        first.append(f"{a}-{b}" if a != b else a)
    # Executors connect back from the address of the node they run on.
    firewall = [{"name": "spark-driver", "ports": first, "sources": nodes}]
    ui_first, ui_last = ranges["ui_port"]
    first_server = hosts[k3s_cluster["first"]] if k3s_cluster else hosts[target]
    return {
        "kind": "driver",
        "manager": "kubernetes",
        "first_name": first_server["name"],
        "master_url": conf["spark.master"],
        "master_address": api["address"],
        "master_port": api["port"],
        "master_ui_port": 0,
        "version": version,
        "package": "spark_" + version.replace(".", "_"),
        "node_ip": vm["ip"],
        "ui_port": driver["ui_port"],
        "reverse_proxy_url": "",
        "driver": driver,
        "connect": connect,
        "s3": s3,
        "settings": conf,
        "environment": {},
        "open_ports": [connect["port"]] if connect else [],
        "open_port_ranges": [{"from": ui_first, "to": ui_last}],
        "listen_ports": sorted({port for a, b in ranges.values() for port in range(a, b + 1)}),
        "firewall": firewall,
        "auth_env_file": SPARK_AUTH_ENV_FILE,
        "client_conf_dir": SPARK_CLIENT_CONF_DIR,
        "workers": [],
        "work_dir": SPARK_WORK_DIR,
        "kubernetes": {
            "first_name": first_server["name"],
            "first_id": first_server["id"],
            "api_url": api_url,
            "namespace": nc.SPARK_KUBERNETES_NAMESPACE,
            "account": account,
            "token_secret": account + "-token",
            "ca_file": SPARK_KUBERNETES_CA_FILE,
            "token_file": SPARK_KUBERNETES_TOKEN_FILE,
            "token_dir": SPARK_KUBERNETES_TOKEN_FILE.rsplit("/", 1)[0],
            "image": nc.SPARK_KUBERNETES_IMAGE,
            "cluster_cidr": str(dict(nc.K3S_DEFAULTS, **(first_server.get("settings") or {}))["cluster_cidr"]),
            "route_via": first_server["ip"],
            "nodes": nodes,
        },
    }


class FilterModule:
    def filters(self):
        return {"spark_node": spark_node}
