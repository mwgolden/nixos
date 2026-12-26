"""What a Kafka host needs, from the network files (docs/plans/KAFKA.md).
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
      brokers_by_id      {node ID: CLIENT's name:port} for each broker, for
                         admin commands that must reach one that stays
      heap               the JVM's heap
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
        "open_ports": [l["port"] for l in listeners if l["name"] in ("CLIENT", "EXTERNAL")],
        "firewall": firewall,
        "listen_ports": sorted({l["port"] for l in listeners}),
        "health": f"tcp://{vm['ip']}:{int(settings['controller_port'])}" if "controller" in roles
                  else f"tcp://127.0.0.1:{int(settings['port'])}",
        "first": hid == first["id"],
        "first_name": first["name"],
        "controller_ids": [int(node_settings(hosts[n])["node_id"]) for n in controllers],
        "broker_ids": sorted(int(node_settings(hosts[n])["node_id"]) for n in nodes
                             if "broker" in node_settings(hosts[n])["roles"]),
        "voter_addresses": [f"{hosts[n]['ip']}:{int(node_settings(hosts[n])['controller_port'])}" for n in controllers],
        "brokers_by_id": {int(node_settings(hosts[n])["node_id"]):
                          f"{hosts[n].get('dns_name') or (hosts[n].get('names') or [hosts[n]['ip']])[0]}:{int(node_settings(hosts[n])['port'])}"
                          for n in nodes if "broker" in node_settings(hosts[n])["roles"]},
        "heap": str(settings["heap"]),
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
    that isn't one of the partition's already (docs/plans/KAFKA.md, 2.5).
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


class FilterModule:
    def filters(self):
        return {"kafka_node": kafka_node, "kafka_topics": kafka_topics, "kafka_reassignment": kafka_reassignment}
