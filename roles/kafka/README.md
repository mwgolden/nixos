# Kafka

A NixOS VM running [Apache Kafka](https://kafka.apache.org/) 4 in KRaft mode (no ZooKeeper): a broker and a controller in one node, with its logs on a data disk. Clients log in with SASL/SCRAM-SHA-512, over TLS where the network has an OpenBao PKI. Kafka is for logs that are kept and replayed: event streams, change data capture, and feeds for Spark.

It runs alone or as a cluster ([Clusters](#clusters)). Declared users, ACLs and topics come with the plan's later phases ([docs/plans/completed/KAFKA.md](../../docs/plans/completed/KAFKA.md)).

```yaml
hosts:
  - name: kafka-1
    type: kafka
    vm_id: 160
    ip: 10.1.0.60
    data_disk: {size_gb: 100, storage: local-lvm}   # /var/lib/kafka: the logs and the metadata
    settings:
      # All optional; these are the defaults.
      roles: [broker, controller]   # a node alone is both
      node_id: 1                    # unique in its cluster, and never changed
      port: 9092                    # CLIENT
      external_port: 9095           # EXTERNAL, only when an expose: forwards it
      heap: 1g
    expose:
      - {port: 9095, wan_port: 19095, from: [192.168.1.114]}
```

## What runs

`services.apache-kafka` from the template's nixpkgs (Kafka 4.2 on 26.05, 4.3 on 26.11), as `apache-kafka.service`:

- **KRaft.** The node is its own controller quorum (`controller.quorum.voters`, its address and `controller_port`). The cluster's ID is worked out from its network and first node (`kafka_cluster_id`), so it is the same on every node without being stored.
- **Logins.** SCRAM-SHA-512 on every listener, never unauthenticated `PLAINTEXT`. `admin` is the super user, and what the broker logs in to itself and its controller as; the application user (`KAFKA_USER`, `app` by default) may use every topic, consumer group and transactional ID. Both are made as a new disk is formatted, on the first start.
- **ACLs.** `StandardAuthorizer`, with `allow.everyone.if.no.acl.found` off.
- **Topics on purpose.** `auto.create.topics.enable` is off, so a producer with a typo fails instead of making a topic. Replication defaults follow the cluster's brokers (1 for a single node). All of these are application settings.
- **The data disk** at `/var/lib/kafka` (`logs/`), which the unit waits for.
- **The tools** (`kafka-topics.sh`, `kafka-console-producer.sh` and so on) on the VM, with root-only client configurations at `/etc/nixlab/kafka/admin.properties` and `app.properties`.

Each deploy checks that the quorum has a leader, produces a message to `nixlab-verify` as the app user and reads it back, and that a client without a login is refused.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `roles` | `[broker, controller]` | What the node is. A node alone must be both. |
| `node_id` | 1 | Its ID in the cluster. Kafka keeps it in the node's logs, so it never changes, even when the host [moves](../../docs/MOVING-HOSTS.md) to another VM ID. |
| `port` | 9092 | `CLIENT`. |
| `external_port` | 9095 | `EXTERNAL`, run only when an `expose:` forwards this port. |
| `internal_port` | 9091 | `INTERNAL`, between a cluster's brokers. |
| `controller_port` | 9093 | `CONTROLLER`, for the metadata quorum. |
| `heap` | `1g` | The JVM's heap (`-Xms` and `-Xmx`). The VM needs room beside it: 4 GB for the default. |
| `prometheus` | on, 9404 | Metrics for a monitoring host's scrape job ([Monitoring](#monitoring)). |
| `join` | | The cluster's first node, for a node that joins it ([Clusters](#clusters)). |
| `users`, `acls`, `topics` | | The cluster's users, ACLs and topics, on the first node only ([Users and ACLs](#users-and-acls), [Topics](#topics)). |

Validation refuses a node alone that isn't both a broker and a controller, a `node_id` that isn't a whole number, a heap that isn't a size, and two of its ports that are the same. It warns about `external_port` forwarded without `from:`, and about a node reached from outside its network when the network has no PKI.

## Clusters

More nodes join the first one with `join:`, each with its own `node_id`:

```yaml
  - name: kafka-1
    type: kafka
    data_disk: {size_gb: 100, storage: local-lvm}
  - name: kafka-2
    type: kafka
    data_disk: {size_gb: 100, storage: local-lvm}
    settings: {join: kafka-1, node_id: 2}
  - name: kafka-3
    type: kafka
    data_disk: {size_gb: 100, storage: local-lvm}
    settings: {join: kafka-1, node_id: 3}
```

- **Roles.** Every node is a broker and a controller unless `roles` says otherwise: `[controller]` for a node that only keeps the metadata, `[broker]` for one that only holds partitions. A cluster needs at least one of each. The controllers vote in the metadata quorum, which needs most of them: three tolerate one down, two none (validation warns about two, and about an even number).
- **The voters** are the file's controllers (`controller.quorum.voters`), fixed for the cluster's life ([below](#changing-the-controllers)).
- **Secrets.** The joining nodes use the first node's users.
- **Ports.** `INTERNAL` and `CONTROLLER` are open only to the cluster's own nodes.
- **Replication.** The defaults follow the cluster's brokers: up to 3 replicas, `min.insync.replicas` 2 from three brokers.
- **The first deploy.** A new cluster's first nodes start before the quorum can form, so their deploys say the checks wait, and the node whose deploy completes a majority of controllers runs them. A broker that can't reach its quorum for a minute stops, and systemd starts it again 10 seconds later. Each deploy then checks that the quorum's voters are the file's controllers, and the registered brokers are among the file's. Once every broker has registered, it also checks a message out and back.

### Deploys one node at a time

A cluster's nodes deploy one after another. Before each one restarts, the deploy waits (5 minutes at most) until the controller quorum is whole and caught up and, on a broker, no partition is under-replicated, and it refuses to restart a broker that is a partition's only in-sync replica. `-e force=true` skips the waits.

To move a cluster to a new release, change every node's `template:` and move them one at a time (`move-template.yaml`), each waiting as above. The cluster keeps its old feature level (`metadata.version`) until every node runs the new release; each deploy says when it can be raised, which `-e kafka_finalize_upgrade=true` does. It can't be lowered, so the cluster can't go back after that.

### Removing a broker

`destroy-host` on a broker-only node takes it out first: every partition with a replica on it gets one on a remaining broker instead, the one with the fewest replicas that isn't already among the partition's (only those partitions move), and the deploy waits until each new replica is in sync. Then it stops the broker and unregisters it (`kafka-cluster.sh unregister`). It refuses when a topic has more replicas than the brokers left, and refuses a controller outright ([below](#changing-the-controllers)), unless `-e force=true`. Take the host out of the network file afterwards, and redeploy the router if it had an `expose:`.

### Changing the controllers

With static voters, the controllers' quorum state names its members, and the cluster's metadata (its topics, users and ACLs) lives in that quorum. So the set of controllers can't change on a running cluster, and the deploy refuses a file whose controllers differ from those a node runs with. Adding or removing a broker-only node is fine. Add one with `deploy-network`, not `deploy-host`: the other nodes' firewalls let in only the cluster's nodes as they were at their own last deploy.

To change the controllers anyway:

- **A lab cluster whose data can go:** stop Kafka on every node (`systemctl stop apache-kafka`), delete each node's `/var/lib/kafka/logs`, change the file, and run `deploy-network -e force=true`. Every node formats again on its first start, and the cluster starts empty, with the same ID.
- **To keep the data:** make a new cluster under another first node's name (so another cluster ID), move the data across with MirrorMaker 2 or the applications themselves, and destroy the old one.

## Users and ACLs

Besides `admin` and the app user, the first node can declare the cluster's users, and what each may do:

```yaml
    settings:
      users: [shop, report]
      acls:
        - {user: shop, resource: topic, name: orders, operations: [write, describe]}
        - {user: shop, resource: cluster, operations: [idempotent_write]}
        - {user: report, resource: topic, name: orders, operations: [read, describe]}
        - {user: report, resource: group, name: report-, pattern: prefixed, operations: [read]}
```

- **Passwords.** Each user gets a password, `KAFKA_USER_<NAME>_PASSWORD` at `<first node>-users` in the network's secrets, made on the first node's deploy; the deploy sets its SCRAM credentials, and sets them again when the password changes.
- **The role owns them.** A user Kafka has that the file doesn't list (one made by hand with `kafka-configs`) is removed, and the deploy names it; so is an ACL the file doesn't give.
- **ACLs** take a `resource` (`topic`, `group`, `transactional_id` or `cluster`), a `name` (not for `cluster`; `*` for every one), a `pattern` (`literal`, the default, or `prefixed`) and `operations` (`read`, `write`, `describe`, `create`, `delete`, `alter`, `describe_configs`, `alter_configs`, `idempotent_write`, `cluster_action` or `all`, as the resource allows). They only allow.
- **The app user.** Until `acls` is set, the app user may use every topic, group and transactional ID. Once it is, the app user keeps only what the deploy's own check needs (the `nixlab-verify` topic, the `nixlab-verify-` groups); give it more with `acls`, as `user: app` (which means the app user, whatever `KAFKA_USER` names; `users` can't declare an `app` of its own).

## Topics

The first node can declare the cluster's topics:

```yaml
    settings:
      topics:
        - {name: orders, partitions: 6, config: {retention.ms: 604800000}}
        - {name: customers, replication_factor: 3, config: {cleanup.policy: compact}}
```

- **Defaults.** `partitions` is 1, and `replication_factor` the smaller of 3 and the cluster's brokers; validation refuses more replicas than brokers.
- **Each deploy** creates the topics that are missing, raises a topic's partitions to the file's, and sets its `config` where it differs. A config taken out of the file stays as it was: set it to its default instead.
- **What it doesn't do.** It never deletes a topic, lowers partitions (Kafka can't) or changes a replication factor (that's a reassignment). A topic in the cluster but not in the file, one with more partitions than the file says, or another replication factor, is listed in the deploy's warnings and left alone.
- **Partitions and keys.** Raising partitions changes which partition a key goes to, so a keyed topic's ordering only holds within the new layout.

## Listeners and the addresses Kafka hands out

A Kafka client connects to any broker, gets back the address every broker **advertises**, and then talks to each one there. An address that works inside the network doesn't work from home through a port forward, so each listener advertises what works for those who use it:

| Listener | Port | Binds | Advertised as | Open to |
|---|---|---|---|---|
| `CLIENT` | `port` | every address | `<name>.<domain>:<port>` (`<name>.home.arpa` on home) | the network, and `reach:` entries |
| `EXTERNAL` | `external_port`, only with an `expose:` of it | its address | `<router wan_ip>:<wan_port>` | the router's port forward |
| `INTERNAL` | `internal_port` | its address | `<address>:<internal_port>` | the cluster's other brokers |
| `CONTROLLER` | `controller_port` | its address | (the quorum's voters) | the cluster's other nodes |

So from another network through `reach:`, use `CLIENT` and the node's name; from home or the workstation through the router, `expose:` the `external_port` and use `<router wan_ip>:<wan_port>`. In a cluster every broker needs its own `expose:`, on its own `wan_port`, or none does: a client is sent to every broker, and validation refuses some without the others. A client then bootstraps from any one of them. An `expose:` of any other port is refused: it would hand clients addresses that don't work from where they are.

## TLS

Where the network has an OpenBao PKI, every listener is `SASL_SSL` with the host's certificate (PEM, no keystores), and the certificate has the router's WAN address too when the node is exposed. Clients check it against the network's root CA (the `*-pki-root.crt` from the network's OpenBao). Without a PKI every listener is `SASL_PLAINTEXT`: SCRAM keeps passwords off the wire, but messages cross it in clear, which validation warns about once the node is reached from outside the network.

## Secrets

Made by the first deploy ([env.example](env.example)), in the host's secrets (its network's OpenBao, or `secrets/<network>/<host>.env`):

| Key | What it is |
|---|---|
| `KAFKA_ADMIN_PASSWORD` | The `admin` super user's |
| `KAFKA_USER`, `KAFKA_PASSWORD` | The application user's |

Passwords are letters, digits and `. _ ~ ! @ # % ^ * + / : -`, at least 12. On the VM they're in a root-only file the server gets as a systemd credential; `server.properties` names them through Kafka's file config provider, so none is in the Nix store. Kafka keeps SCRAM credentials in its metadata: a new `KAFKA_PASSWORD` is set on the next deploy, but a new `KAFKA_ADMIN_PASSWORD` isn't, and the deploy stops saying so.

## Connecting

With the application login, from inside the network to `CLIENT`, or from outside to `EXTERNAL`'s advertised address. A `client.properties` for the Java tools (`kafka-console-producer.sh --producer.config`, `kafka-topics.sh --command-config` and so on):

```properties
security.protocol=SASL_SSL
sasl.mechanism=SCRAM-SHA-512
sasl.jaas.config=org.apache.kafka.common.security.scram.ScramLoginModule required username="app" password="<KAFKA_PASSWORD>";
ssl.truststore.type=PEM
ssl.truststore.location=/path/to/network-root.crt
```

```sh
kafka-topics.sh --bootstrap-server kafka-1.lab.home.arpa:9092 --command-config client.properties \
  --create --topic events --partitions 3 --replication-factor 1
echo hello | kafka-console-producer.sh --bootstrap-server kafka-1.lab.home.arpa:9092 --producer.config client.properties --topic events
kafka-console-consumer.sh --bootstrap-server kafka-1.lab.home.arpa:9092 --consumer.config client.properties --topic events --from-beginning
```

Topics aren't made on first use, so make them first (the app user may), or set `auto.create.topics.enable: true` in the application settings.

[kcat](https://github.com/edenhill/kcat), built on a librdkafka of 2.0 or later (1.x's fails SCRAM against Kafka 4), from the workstation through the router:

```sh
kcat -b 192.168.1.90:19095 -X security.protocol=SASL_SSL -X sasl.mechanisms=SCRAM-SHA-512 \
  -X sasl.username=app -X sasl.password="$KAFKA_PASSWORD" -X ssl.ca.location=network-root.crt -L
```

Python, with [confluent-kafka](https://pypi.org/project/confluent-kafka/):

```python
from confluent_kafka import Consumer, Producer
conf = {"bootstrap.servers": "192.168.1.90:19095", "security.protocol": "SASL_SSL",
        "sasl.mechanisms": "SCRAM-SHA-512", "sasl.username": "app", "sasl.password": password,
        "ssl.ca.location": "network-root.crt"}
producer = Producer(conf)
producer.produce("events", b"hello")
producer.flush()
consumer = Consumer(dict(conf, **{"group.id": "notebook", "auto.offset.reset": "earliest"}))
consumer.subscribe(["events"])
```

Without a PKI, use `SASL_PLAINTEXT` and leave out the CA.

### From other hosts

Other roles reach Kafka through its contract, [offers.yml](offers.yml): `kafka`. A consumer names any broker of the cluster as its bootstrap server. On the network, or from one that reaches it, it gets `CLIENT`. From the network's upstream (home, for an isolated network) it gets the router's address and the broker's `wan_port`, when the brokers have an `expose:` of `external_port`. It logs in as the app user, or as one of the first node's `users` named with `user`.

A [Jupyter](../jupyter/README.md) kernel does this with a connection, and `nixlab.kafka()` gives `confluent-kafka` its configuration:

```yaml
          packages: [confluent-kafka]
          connections:
            - {host: kafka-1}                  # the app user
            - {host: kafka-1, user: report}    # a declared user
```

```python
import nixlab
from confluent_kafka import Consumer, Producer
producer = Producer(nixlab.kafka("kafka_1"))
producer.produce("events", b"hello from jupyter")
producer.flush()
consumer = Consumer(nixlab.kafka("kafka_1", **{"group.id": "notebook", "auto.offset.reset": "earliest"}))
consumer.subscribe(["events"])
print(consumer.poll(10).value())
```

## Monitoring

Each node runs the [Prometheus JMX exporter](https://github.com/prometheus/jmx_exporter) as a Java agent, on `prometheus.port` (9404) of its address, without a login, with rules after the exporter's own for Kafka: `kafka_server_*`, `kafka_controller_*`, `kafka_network_*` and so on, rates as `_total` counters. `prometheus: {enabled: false}` turns it off. A monitoring host scrapes every node:

```yaml
    settings:
      scrape:
        - {job: kafka, targets: ["kafka-1:9404", "kafka-2:9404", "kafka-3:9404"]}
```

Grafana's community Kafka dashboards for the JMX exporter read these names. Each deploy checks the endpoint answers with Kafka's metrics.

## Application settings

Keys of `server.properties`, flat, in `app-settings/<network>/<host>.yaml` beside the network file ([networks/README.md](../../networks/README.md#application-settings)):

```yaml
log.retention.hours: 72
num.partitions: 3
auto.create.topics.enable: true
```

They go to `services.apache-kafka.settings`. Validation checks them against the catalogue of Kafka's broker configs for the template's release (`app-settings-keys.<release>.json`, made by `scripts/app-settings-keys kafka`), and refuses what the role works out: `process.roles`, `node.id`, `log.dirs`, the listeners and everything under `listener.`, `inter.broker.*`, `controller.*`, `sasl.*`, `ssl.*`, `security.*`, the authorizer, `super.users`, `allow.everyone.if.no.acl.found`, `config.providers*` and `broker.rack`. A value written `${provider:...}` is refused too: Kafka's config providers would read a file, the secrets' included, into it. The replication defaults (`offsets.topic.replication.factor`, `transaction.state.log.*`, `default.replication.factor`, `min.insync.replicas`) and `auto.create.topics.enable` are the role's defaults, which a setting here replaces.

Kafka checks its configuration before it opens a listener, so the deploy's health check (a controller's `CONTROLLER` port, a broker-only node's `CLIENT` port) catches a value it refuses, and rolls back.

## Data disk

Its data disk is mounted at `/var/lib/kafka`, where it keeps its data. It can grow (raise `size_gb` and redeploy) but can't be removed: it goes only with the host. To mount it elsewhere, give it a `mount`; it is then bound onto `/var/lib/kafka` too, so the service doesn't change. A host can have more disks under `data_disks:`, each mounted where it says. See [Data disks](../../networks/README.md#data-disks).

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults, and the files on the VM |
| `files/configuration.nix` | The VM's NixOS configuration, with the data disk |
| `templates/kafka.nix.j2` | Kafka's configuration, from `kafka_node` (`plugins/filter/kafka.py`) |
| `secrets.yaml`, `env.example` | Its secrets |
| `app-settings.yml`, `app-settings-keys.*.json` | Its application settings, and their catalogues |
| `tasks/prepare.yml` | Reads and checks the secrets |
| `tasks/configure.yml` | The secrets and client files, the switch, the app user's password and ACLs, the deploy's checks |
| `tasks/verify.yml`, `tasks/ports.yml` | The listeners from outside, and the ports it may listen on |
