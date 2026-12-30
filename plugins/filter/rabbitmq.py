"""What a RabbitMQ host needs, from the network files and its secrets
(docs/plans/completed/RABBITMQ.md). Used by roles/rabbitmq and its tests.

rabbitmq_node gives the node's name, ports and TLS from the inventory;
rabbitmq_definitions the definitions file the role writes root-only and
RabbitMQ loads (decision 4): users with password hashes, vhosts and
permissions, never a password in clear.
"""

import base64
import hashlib
import hmac
import importlib.util
import json
import pathlib

_NC = []


def _nc():
    """network_config.py, loaded once, as k3s.py does."""
    if not _NC:
        path = pathlib.Path(__file__).resolve().parent / "network_config.py"
        spec = importlib.util.spec_from_file_location("nixlab_network_config_for_rabbitmq", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NC.append(module)
    return _NC[0]


def rabbitmq_password_hash(password, salt_key):
    """A password as RabbitMQ stores it with rabbit_password_hashing_sha256:
    base64(salt + sha256(salt + password)), with a 4-byte salt. The salt
    comes from salt_key and the password, so the same password gives the
    same hash, and the definitions file only changes when a password does."""
    salt = hmac.new(str(salt_key).encode(), str(password).encode(), hashlib.sha256).digest()[:4]
    return base64.b64encode(salt + hashlib.sha256(salt + str(password).encode()).digest()).decode()


def rabbitmq_definitions(users, vhosts=()):
    """The definitions file's JSON for users [{name, password, tags, and
    either vhosts (full permissions on each) or permissions [{vhost,
    configure, write, read}]}] and the vhosts to make: each user's hash,
    / and every vhost named, and each user's permissions. A user with
    neither gets full permissions on /."""
    names = ["/"] + [v for v in vhosts or [] if v != "/"]
    out_users, permissions = [], []
    for user in users:
        out_users.append({"name": user["name"],
                          "password_hash": rabbitmq_password_hash(user["password"], user["name"]),
                          "hashing_algorithm": "rabbit_password_hashing_sha256",
                          "tags": list(user.get("tags") or [])})
        perms = user.get("permissions")
        if perms is None:
            perms = [{"vhost": v, "configure": ".*", "write": ".*", "read": ".*"}
                     for v in user.get("vhosts") or ["/"]]
        for perm in perms:
            if perm["vhost"] not in names:
                names.append(perm["vhost"])
            permissions.append({"user": user["name"], "vhost": perm["vhost"], "configure": perm["configure"],
                                "write": perm["write"], "read": perm["read"]})
    return json.dumps({"users": out_users, "vhosts": [{"name": v} for v in names],
                       "permissions": permissions}, indent=2, sort_keys=True) + "\n"


def rabbitmq_declared(users, passwords):
    """settings.users (rabbitmq_node's users) as rabbitmq_definitions takes
    them: each with its password from passwords ({name: password}) and its
    one vhost's permissions."""
    return [{"name": u["name"], "password": passwords[u["name"]], "tags": list(u.get("tags") or []),
             "permissions": [{"vhost": u["vhost"], "configure": u["configure"], "write": u["write"],
                              "read": u["read"]}]} for u in users or []]


def rabbitmq_node(inventory, hid):
    """A RabbitMQ host's configuration: a dict with
      node_name     rabbit@<address>, with long names: stable, and no DNS
      address       its own address, which every listener binds
      port, tls_port   AMQP's and AMQPS's (0 when off; TLS needs the
                    network's OpenBao PKI)
      tls           whether TLS is on (AMQPS, and the management UI on HTTPS)
      management, prometheus   {enabled, port}
      open_ports    ports open to the network: the listeners that are on
      listen_ports  every port it listens on, Erlang's included, for
                    network_verify
      epmd_port, dist_port   Erlang's, open to nobody on a single node
      health        the switch's health check
      first         whether it is its cluster's first node (or alone)
      first_name    the first node's host name, whose secrets the cluster's
                    nodes share (its cookie, its users)
      cluster_nodes every node's name, first node first: peer discovery's
                    list, and what cluster_status must show
      firewall      nixos_base_source_firewall rules: epmd and
                    distribution, open to the cluster's other nodes only
      vhosts        the cluster's vhosts besides /, from its first node
      plugins       the cluster's plugins (its first node's settings.plugins),
                    each {name, plugin, port, tls_port} with this node's
                    listeners, 0 when off
      rabbit_plugins   the RabbitMQ plugins those need, with their
                    management UI pages when the UI is on
      advertised_host  the name stream clients are told to connect to
      ldap          None, or with auth: ldap the cluster's LDAP logins: {host,
                    address, port, user_dn_pattern, group_dn (its members
                    use vhost), vhost, management_dn ("" for none)}
      users         the cluster's declared users, from its first node,
                    with their defaults ({name, vhost, configure, write,
                    read, tags}); their passwords are at
                    <first_name>-users
    It raises ValueError for a host that isn't a rabbitmq host."""
    nc = _nc()
    vm = inventory["hosts"].get(hid)
    if vm is None or vm["type"] != "rabbitmq":
        raise ValueError(f"{hid} isn't a rabbitmq host.")
    pki = vm["network"]["security"]["pki"]["provider"]
    hosts = inventory["hosts"]
    find = lambda name: hosts.get(nc.host_id(vm["network"]["name"], name))
    plugin_names = nc.rabbitmq_plugins(vm, find)
    ports = dict(nc.rabbitmq_ports(vm, pki, plugin_names))
    settings = vm.get("settings") or {}

    def block(key):
        return dict(nc.RABBITMQ_DEFAULTS[key], **(settings.get(key) or {}))

    management, prometheus = block("management"), block("prometheus")
    open_ports = [port for what, port in ports.items() if what not in ("epmd", "distribution")]
    management_on = management.get("enabled") is not False
    # Each plugin's listeners on this node (0 when off), and the RabbitMQ
    # plugins to run: its own, and its page in the management UI.
    plugins = []
    for name in plugin_names:
        spec = nc.RABBITMQ_PLUGINS[name]
        plugins.append({"name": name, "plugin": spec["plugin"],
                        "port": ports.get(f"{name}.port", 0), "tls_port": ports.get(f"{name}.tls_port", 0)})
    rabbit_plugins = [nc.RABBITMQ_PLUGINS[n]["plugin"] for n in plugin_names] + \
        [nc.RABBITMQ_PLUGINS[n]["management"] for n in plugin_names
         if management_on and "management" in nc.RABBITMQ_PLUGINS[n]]
    health = (f"http://{vm['ip']}:{prometheus['port']}/metrics" if prometheus.get("enabled") is not False
              else f"tcp://{vm['ip']}:{ports.get('port') or ports.get('tls_port')}")
    # Its cluster (phase 2): the first node and those that join it. A node
    # alone is a cluster of one.
    cluster = nc.host_cluster(inventory, hid)
    nodes = cluster["nodes"] if cluster else [hid]
    first = hosts[cluster["first"]] if cluster else vm
    # LDAP logins (3.3), the cluster's, from its first node's settings and
    # the ldap host's contract: never from its role.
    first_settings = first.get("settings") or {}
    ldap = None
    if first_settings.get("auth") == "ldap" and isinstance(first_settings.get("ldap"), dict):
        given = dict(nc.RABBITMQ_LDAP_DEFAULTS, **first_settings["ldap"])
        target = nc.service_target(inventory, first["id"], given["host"])
        endpoint = nc.service_endpoint(inventory, target, "ldap", first["id"]) if target else None
        if endpoint:
            base = endpoint["extras"]["base_dn"]
            ldap = {"host": endpoint["name"], "address": endpoint["address"], "port": endpoint["port"],
                    "user_dn_pattern": f"uid=${{username}},ou=people,{base}",
                    "group_dn": f"cn={given['group']},ou=groups,{base}", "vhost": given["vhost"],
                    "management_dn": (f"cn={given['management_group']},ou=groups,{base}"
                                      if given["management_group"] else "")}
    others = sorted({hosts[n]["ip"] for n in nodes if n != hid})
    firewall = [{"name": "rabbitmq-epmd", "port": nc.RABBITMQ_EPMD_PORT, "sources": others},
                {"name": "rabbitmq-dist", "port": nc.RABBITMQ_DIST_PORT, "sources": others}] if others else []
    return {
        "node_name": f"rabbit@{vm['ip']}",
        "address": vm["ip"],
        "port": ports.get("port", 0),
        "tls_port": ports.get("tls_port", 0),
        "tls": "tls_port" in ports,
        "management": {"enabled": management.get("enabled") is not False, "port": int(management["port"])},
        "prometheus": {"enabled": prometheus.get("enabled") is not False, "port": int(prometheus["port"])},
        "open_ports": open_ports,
        "listen_ports": sorted(set(ports.values())),
        "epmd_port": nc.RABBITMQ_EPMD_PORT,
        "dist_port": nc.RABBITMQ_DIST_PORT,
        "health": health,
        "first": hid == first["id"],
        "first_name": first["name"],
        "cluster_nodes": [f"rabbit@{hosts[n]['ip']}" for n in nodes],
        "firewall": firewall,
        "vhosts": [v for v in (first.get("settings") or {}).get("vhosts") or [] if isinstance(v, str)],
        "users": nc.rabbitmq_users(first.get("settings")),
        "plugins": plugins,
        "rabbit_plugins": rabbit_plugins + (["rabbitmq_auth_backend_ldap"] if ldap else []),
        "ldap": ldap,
        # Where stream clients are sent for a stream's members: the name
        # its certificate has, else its address (the host's own name is
        # loopback on the VM).
        "advertised_host": vm.get("dns_name") or (vm.get("names") or [vm["ip"]])[0],
    }


def rabbitmq_with_queues(results):
    """The items of looped `rabbitmqctl list_queues --formatter json`
    results that have queues. The CLI prints an empty list on two lines
    ("[" and "]"), so the output is parsed, not compared as text."""
    full = []
    for result in results or []:
        text = (result.get("stdout") or "").strip()
        if text and json.loads(text):
            full.append(result.get("item"))
    return full


class FilterModule:
    def filters(self):
        return {"rabbitmq_node": rabbitmq_node, "rabbitmq_definitions": rabbitmq_definitions,
                "rabbitmq_password_hash": rabbitmq_password_hash, "rabbitmq_declared": rabbitmq_declared,
                "rabbitmq_with_queues": rabbitmq_with_queues}
