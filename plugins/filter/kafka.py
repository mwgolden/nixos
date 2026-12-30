"""What a Kafka host needs, from the network files (docs/plans/completed/KAFKA.md).
Used by roles/kafka and its tests.

kafka_node gives the node's roles, listeners, the addresses it advertises,
its controller quorum, the cluster's ID and its firewall, from the
inventory only.
"""

import importlib.util
import pathlib
import re

_NC = []


def _nc():
    """network_config.py, loaded once, as rabbitmq.py does."""
    if not _NC:
        path = pathlib.Path(__file__).resolve().parent / "network_config.py"
        spec = importlib.util.spec_from_file_location("nixlab_network_config_for_kafka", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NC.append(module)
    return _NC[0]


def kafka_node(inventory, hid):
    """A Kafka host's configuration: a dict with
      node_id, roles     its settings (roles as process.roles wants them)
      address, name      its own address, and its DNS name (<name>.<domain>,
                         or <name>.home.arpa), which CLIENT advertises
      tls, protocol      whether the network has an OpenBao PKI, and so
                         SASL_SSL or SASL_PLAINTEXT on every listener
      listeners          [{name, bind, port, advertised}]: CLIENT on every
                         address (the health check and the VM's own tools
                         use loopback), EXTERNAL only with an expose: of
                         external_port, advertised as the router's address
                         and the forward's wan_port; INTERNAL and CONTROLLER
                         on its address. advertised is "" for CONTROLLER,
                         which brokers find through the quorum's voters
      voters             controller.quorum.voters: <node_id>@<address>:<port>
                         for each controller of its cluster
      cluster_id         the cluster's ID, from its network and first node
      brokers            how many brokers the cluster has, for the
                         replication defaults
      open_ports         CLIENT's and EXTERNAL's, open to the network
      firewall           nixos_base_source_firewall rules: INTERNAL and
                         CONTROLLER, open to the cluster's other nodes only
      listen_ports       every port it listens on, for network_verify
      health             the switch's health check: CONTROLLER's port on a
                         controller, which opens before there's a quorum
                         (a new cluster's first node has none until the
                         next joins), else CLIENT's. Kafka checks its
                         configuration before it opens either
      first, first_name  whether it is its cluster's first node (or alone),
                         and the first node's host name, whose secrets the
                         cluster's nodes share
      controller_ids, broker_ids   the node IDs of the cluster's controllers
                         and brokers, as the file has them
      voter_addresses    each controller's address:port, for the deploy's
                         check that a majority answers
      users, acls, acls_set   the cluster's declared users and ACLs, from
                         its first node (3.1), and whether it sets acls
      topics             the cluster's declared topics, with their defaults (3.2)
      brokers_by_id      {node ID: CLIENT's name:port} for each broker, for
                         admin commands that must reach one that stays
      heap               the JVM's heap
      prometheus         {enabled, port}: the JMX exporter's metrics (3.3)
    It raises ValueError for a host that isn't a kafka host."""
    nc = _nc()
    hosts = inventory["hosts"]
    vm = hosts.get(hid)
    if vm is None or vm["type"] != "kafka":
        raise ValueError(f"{hid} isn't a kafka host.")
    settings = dict(nc.KAFKA_DEFAULTS, **(vm.get("settings") or {}))
    tls = vm["network"]["security"]["pki"]["provider"] == "openbao"
    name = vm.get("dns_name") or (vm.get("names") or [vm["ip"]])[0]
    roles = [r for r in nc.KAFKA_ROLES if r in settings["roles"]]
    exposed = nc.kafka_exposed(vm)
    listeners = []
    if "broker" in roles:
        listeners.append({"name": "CLIENT", "bind": "0.0.0.0", "port": int(settings["port"]),
                          "advertised": f"{name}:{int(settings['port'])}"})
        if exposed:
            entry = next(e for e in vm.get("expose") or [] if int(e["port"]) == int(settings["external_port"]))
            listeners.append({"name": "EXTERNAL", "bind": vm["ip"], "port": int(settings["external_port"]),
                              "advertised": f"{vm['network']['router_wan_ip']}:{int(entry['wan_port'])}"})
        # Between brokers by address: on its own VM the host's name is
        # loopback, and the certificate has the address too.
        listeners.append({"name": "INTERNAL", "bind": vm["ip"], "port": int(settings["internal_port"]),
                          "advertised": f"{vm['ip']}:{int(settings['internal_port'])}"})
    if "controller" in roles:
        listeners.append({"name": "CONTROLLER", "bind": vm["ip"], "port": int(settings["controller_port"]),
                          "advertised": ""})
    # Its cluster: phase 2's join: adds nodes; a node alone is a cluster of one.
    cluster = nc.host_cluster(inventory, hid)
    nodes = cluster["nodes"] if cluster else [hid]
    first = hosts[cluster["first"]] if cluster else vm

    def node_settings(h):
        return dict(nc.KAFKA_DEFAULTS, **(h.get("settings") or {}))

    voters = [f"{int(node_settings(hosts[n])['node_id'])}@{hosts[n]['ip']}:{int(node_settings(hosts[n])['controller_port'])}"
              for n in nodes if "controller" in node_settings(hosts[n])["roles"]]
    brokers = sum(1 for n in nodes if "broker" in node_settings(hosts[n])["roles"])
    controllers = [n for n in nodes if "controller" in node_settings(hosts[n])["roles"]]
    others = sorted({hosts[n]["ip"] for n in nodes if n != hid})
    cluster_ports = [l for l in listeners if l["name"] in ("INTERNAL", "CONTROLLER")]
    firewall = [{"name": f"kafka-{l['name'].lower()}", "port": l["port"], "sources": others}
                for l in cluster_ports] if others else []
    return {
        "node_id": int(settings["node_id"]),
        "roles": roles,
        "address": vm["ip"],
        "name": name,
        "tls": tls,
        "protocol": "SASL_SSL" if tls else "SASL_PLAINTEXT",
        "listeners": listeners,
        "voters": voters,
        "cluster_id": nc.kafka_cluster_id(first["network"]["name"], first["name"]),
        "brokers": brokers,
        "open_ports": [l["port"] for l in listeners if l["name"] in ("CLIENT", "EXTERNAL")]
                      + ([nc.kafka_prometheus(vm)["port"]] if nc.kafka_prometheus(vm)["enabled"] else []),
        "firewall": firewall,
        "listen_ports": sorted({l["port"] for l in listeners}
                               | ({nc.kafka_prometheus(vm)["port"]} if nc.kafka_prometheus(vm)["enabled"] else set())),
        "health": f"tcp://{vm['ip']}:{int(settings['controller_port'])}" if "controller" in roles
                  else f"tcp://127.0.0.1:{int(settings['port'])}",
        "first": hid == first["id"],
        "first_name": first["name"],
        "controller_ids": [int(node_settings(hosts[n])["node_id"]) for n in controllers],
        "broker_ids": sorted(int(node_settings(hosts[n])["node_id"]) for n in nodes
                             if "broker" in node_settings(hosts[n])["roles"]),
        "voter_addresses": [f"{hosts[n]['ip']}:{int(node_settings(hosts[n])['controller_port'])}" for n in controllers],
        "users": nc.kafka_users(first.get("settings")),
        "acls": nc.kafka_acls(first.get("settings")),
        "acls_set": "acls" in (first.get("settings") or {}),
        "topics": nc.kafka_topics_declared(first.get("settings"), brokers),
        "brokers_by_id": {int(node_settings(hosts[n])["node_id"]):
                          f"{hosts[n].get('dns_name') or (hosts[n].get('names') or [hosts[n]['ip']])[0]}:{int(node_settings(hosts[n])['port'])}"
                          for n in nodes if "broker" in node_settings(hosts[n])["roles"]},
        "heap": str(settings["heap"]),
        "prometheus": nc.kafka_prometheus(vm),
    }


_PARTITION_RE = re.compile(r"Topic:\s*(\S+)\s+Partition:\s*(\d+)\s+Leader:\s*\S+\s+Replicas:\s*([\d,]+)")
_TOPIC_RE = re.compile(r"^Topic:\s*(\S+)\s+TopicId:.*ReplicationFactor:\s*(\d+)")


def kafka_topics(describe):
    """{topic: replication factor} from `kafka-topics.sh --describe`."""
    return {m.group(1): int(m.group(2)) for m in map(_TOPIC_RE.match, str(describe).splitlines()) if m}


def kafka_reassignment(describe, leaving, remaining):
    """The reassignment that takes broker `leaving` out of every partition
    it has a replica of, from `kafka-topics.sh --describe`: each such
    replica moves to the remaining broker with the fewest replicas so far
    that isn't one of the partition's already (docs/plans/completed/KAFKA.md, 2.5).
    Only those partitions move, unlike --generate, which reshuffles every
    partition of the topics it's given. Returns kafka-reassign-partitions'
    JSON as a dict, with no partitions when there's nothing to move.
    Raises ValueError when a partition has no broker left to move to."""
    leaving = int(leaving)
    remaining = [int(b) for b in remaining if int(b) != leaving]
    partitions = []
    for line in str(describe).splitlines():
        m = _PARTITION_RE.search(line)
        if m:
            partitions.append((m.group(1), int(m.group(2)), [int(r) for r in m.group(3).split(",") if r]))
    load = {b: 0 for b in remaining}
    for _, _, replicas in partitions:
        for r in replicas:
            if r in load:
                load[r] += 1
    moves = []
    for topic, partition, replicas in partitions:
        if leaving not in replicas:
            continue
        free = [b for b in remaining if b not in replicas]
        if not free:
            raise ValueError(f"{topic} partition {partition} has {len(replicas)} replicas, and only "
                             f"{len(remaining)} brokers would be left.")
        target = min(free, key=lambda b: (load[b], b))
        load[target] += 1
        moves.append({"topic": topic, "partition": partition,
                      "replicas": [target if r == leaving else r for r in replicas]})
    return {"version": 1, "partitions": moves}


_TOPIC_STATE_RE = re.compile(r"^Topic:\s*(\S+)\s+TopicId:.*PartitionCount:\s*(\d+)\s+ReplicationFactor:\s*(\d+)"
                             r"\s+Configs:\s*(.*)$")


def kafka_topic_state(describe):
    """{topic: {partitions, replication_factor, config}} from
    `kafka-topics.sh --describe`, config being the overrides it lists."""
    state = {}
    for line in str(describe).splitlines():
        m = _TOPIC_STATE_RE.match(line.rstrip())
        if m:
            config = {}
            for pair in re.split(r",(?=[a-z][a-z0-9.]*=)", m.group(4).strip()):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    config[k.strip()] = v.strip()
            state[m.group(1)] = {"partitions": int(m.group(2)), "replication_factor": int(m.group(3)), "config": config}
    return state


def _config_text(value):
    return str(value).lower() if isinstance(value, bool) else str(value)


def kafka_topic_plan(state, declared):
    """What the deploy does to the cluster's topics (docs/plans/completed/KAFKA.md,
    3.2), from kafka_topic_state and the file's topics: {create: [topic],
    grow: [{name, partitions}], configure: [{name, config}] (the configs
    that differ), shrink: [{name, have, want}] and replicas: [{name, have,
    want}] (left alone, and warned about), extra: [names Kafka has that the
    file doesn't, besides its own and the deploy's]}."""
    plan = {"create": [], "grow": [], "configure": [], "shrink": [], "replicas": [], "extra": []}
    names = set()
    for t in declared or []:
        names.add(t["name"])
        have = state.get(t["name"])
        if have is None:
            plan["create"].append(t)
            continue
        if t["partitions"] > have["partitions"]:
            plan["grow"].append({"name": t["name"], "partitions": t["partitions"]})
        elif t["partitions"] < have["partitions"]:
            plan["shrink"].append({"name": t["name"], "have": have["partitions"], "want": t["partitions"]})
        if t["replication_factor"] != have["replication_factor"]:
            plan["replicas"].append({"name": t["name"], "have": have["replication_factor"], "want": t["replication_factor"]})
        differs = {k: v for k, v in t["config"].items() if have["config"].get(k) != _config_text(v)}
        if differs:
            plan["configure"].append({"name": t["name"], "config": differs})
    plan["extra"] = sorted(n for n in state if n not in names and not n.startswith("__") and n != "nixlab-verify")
    return plan


def kafka_topic_create_argv(topic):
    """kafka-topics.sh's arguments, after the bootstrap and command config,
    to create a declared topic."""
    argv = ["--create", "--topic", topic["name"], "--partitions", str(topic["partitions"]),
            "--replication-factor", str(topic["replication_factor"])]
    for k, v in topic["config"].items():
        argv += ["--config", f"{k}={_config_text(v)}"]
    return argv


def kafka_topic_config_argv(change):
    """kafka-configs.sh's arguments to set a topic's configs: a value with a
    comma (cleanup.policy=compact,delete) goes in brackets, as the tool
    reads commas between configs."""
    pairs = [f"{k}=[{_config_text(v)}]" if "," in _config_text(v) else f"{k}={_config_text(v)}"
             for k, v in change["config"].items()]
    return ["--alter", "--entity-type", "topics", "--entity-name", change["name"], "--add-config", ",".join(pairs)]


_ACL_RESOURCE_RE = re.compile(r"resourceType=(\w+), name=(.*), patternType=(\w+)\)`:")
_ACL_ENTRY_RE = re.compile(r"\(principal=([^,]+), host=([^,]+), operation=(\w+), permissionType=(\w+)\)")


def kafka_acls_listed(listing):
    """The ACLs `kafka-acls.sh --list` prints, each {resource (TOPIC, GROUP,
    TRANSACTIONAL_ID, CLUSTER), name, pattern (LITERAL, PREFIXED),
    principal, host, operation (READ, IDEMPOTENT_WRITE, ...), permission}."""
    out, resource = [], None
    for line in str(listing).splitlines():
        m = _ACL_RESOURCE_RE.search(line)
        if m:
            resource = {"resource": m.group(1), "name": m.group(2), "pattern": m.group(3)}
            continue
        m = _ACL_ENTRY_RE.search(line)
        if m and resource:
            out.append(dict(resource, principal=m.group(1), host=m.group(2), operation=m.group(3),
                            permission=m.group(4)))
    return out


def _acl(resource, name, pattern, user, operation):
    return {"resource": resource.upper(), "name": name, "pattern": pattern.upper(), "principal": f"User:{user}",
            "host": "*", "operation": operation.upper(), "permission": "ALLOW"}


def kafka_acls_wanted(acls, app_user, acls_set):
    """The ACLs the cluster should have (docs/plans/completed/KAFKA.md, 3.1): the
    first node's acls (kafka_acls), and the app user's: every topic, group
    and transactional ID until acls is set, then only what the deploy's own
    check uses (the nixlab-verify topic and nixlab-verify- groups)."""
    wanted = []
    for acl in acls or []:
        user = app_user if acl["user"] == "app" else acl["user"]
        for op in acl["operations"]:
            wanted.append(_acl(acl["resource"], acl["name"], acl["pattern"], user, op))
    if acls_set:
        wanted += [_acl("topic", "nixlab-verify", "literal", app_user, "all"),
                   _acl("group", "nixlab-verify-", "prefixed", app_user, "all")]
    else:
        wanted += [_acl(r, "*", "literal", app_user, "all") for r in ("topic", "group", "transactional_id")]
    return wanted


def kafka_acl_changes(listed, wanted):
    """{add, remove}: the wanted ACLs that aren't there, and those there
    that aren't wanted (a super user needs none, so admin's go too)."""
    key = lambda a: (a["resource"], a["name"], a["pattern"], a["principal"], a["host"], a["operation"], a["permission"])
    have, want = {key(a): a for a in listed}, {key(a): a for a in wanted}
    return {"add": [want[k] for k in want if k not in have], "remove": [have[k] for k in have if k not in want]}


_ACL_RESOURCE_FLAG = {"TOPIC": "--topic", "GROUP": "--group", "TRANSACTIONAL_ID": "--transactional-id"}


def kafka_acl_argv(acl, action):
    """kafka-acls.sh's arguments to add or remove one ACL, after the
    bootstrap and command config: its operation in CamelCase, which is how
    the tool takes it (IdempotentWrite, not IDEMPOTENT_WRITE)."""
    op = "".join(part.capitalize() for part in acl["operation"].split("_"))
    argv = [f"--{action}", f"--{'allow' if acl['permission'] == 'ALLOW' else 'deny'}-principal", acl["principal"],
            "--operation", op]
    if acl["resource"] == "CLUSTER":
        argv.append("--cluster")
    else:
        argv += [_ACL_RESOURCE_FLAG[acl["resource"]], acl["name"]]
    if acl["pattern"] != "LITERAL":
        argv += ["--resource-pattern-type", acl["pattern"]]
    if acl["host"] != "*":
        argv += [f"--{'allow' if acl['permission'] == 'ALLOW' else 'deny'}-host", acl["host"]]
    return argv + (["--force"] if action == "remove" else [])


class FilterModule:
    def filters(self):
        return {"kafka_node": kafka_node, "kafka_topics": kafka_topics, "kafka_reassignment": kafka_reassignment,
                "kafka_acls_listed": kafka_acls_listed, "kafka_acls_wanted": kafka_acls_wanted,
                "kafka_acl_changes": kafka_acl_changes, "kafka_acl_argv": kafka_acl_argv,
                "kafka_topic_state": kafka_topic_state, "kafka_topic_plan": kafka_topic_plan,
                "kafka_topic_create_argv": kafka_topic_create_argv, "kafka_topic_config_argv": kafka_topic_config_argv}
