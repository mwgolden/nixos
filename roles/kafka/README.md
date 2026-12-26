# Kafka

A NixOS VM running [Apache Kafka](https://kafka.apache.org/) 4 in KRaft mode (no ZooKeeper): a broker and a controller in one node, with its logs on a data disk. Clients log in with SASL/SCRAM-SHA-512, over TLS where the network has an OpenBao PKI. Kafka is for logs that are kept and replayed: event streams, change data capture, and feeds for Spark.

Clusters of several nodes, declared users, ACLs and topics come with the plan's later phases ([docs/plans/KAFKA.md](../../docs/plans/KAFKA.md)).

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

Validation refuses a node alone that isn't both a broker and a controller, a `node_id` that isn't a whole number, a heap that isn't a size, and two of its ports that are the same. It warns about `external_port` forwarded without `from:`, and about a node reached from outside its network when the network has no PKI.

## Listeners and the addresses Kafka hands out

A Kafka client connects to any broker, gets back the address every broker **advertises**, and then talks to each one there. An address that works inside the network doesn't work from home through a port forward, so each listener advertises what works for those who use it:

| Listener | Port | Binds | Advertised as | Open to |
|---|---|---|---|---|
| `CLIENT` | `port` | every address | `<name>.<domain>:<port>` (`<name>.home.arpa` on home) | the network, and `reach:` entries |
| `EXTERNAL` | `external_port`, only with an `expose:` of it | its address | `<router wan_ip>:<wan_port>` | the router's port forward |
| `INTERNAL` | `internal_port` | its address | `<address>:<internal_port>` | the cluster's other brokers |
| `CONTROLLER` | `controller_port` | its address | (the quorum's voters) | the cluster's other nodes |

So from another network through `reach:`, use `CLIENT` and the node's name; from home or the workstation through the router, `expose:` the `external_port` and use `<router wan_ip>:<wan_port>`. An `expose:` of any other port is refused: it would hand clients addresses that don't work from where they are.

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

## Application settings

Keys of `server.properties`, flat, in `app-settings/<network>/<host>.yaml` beside the network file ([networks/README.md](../../networks/README.md#application-settings)):

```yaml
log.retention.hours: 72
num.partitions: 3
auto.create.topics.enable: true
```

They go to `services.apache-kafka.settings`. Validation checks them against the catalogue of Kafka's broker configs for the template's release (`app-settings-keys.<release>.json`, made by `scripts/app-settings-keys kafka`), and refuses what the role works out: `process.roles`, `node.id`, `log.dirs`, the listeners and everything under `listener.`, `inter.broker.*`, `controller.*`, `sasl.*`, `ssl.*`, `security.*`, the authorizer, `super.users`, `allow.everyone.if.no.acl.found`, `config.providers*` and `broker.rack`. A value written `${provider:...}` is refused too: Kafka's config providers would read a file, the secrets' included, into it. The replication defaults (`offsets.topic.replication.factor`, `transaction.state.log.*`, `default.replication.factor`, `min.insync.replicas`) and `auto.create.topics.enable` are the role's defaults, which a setting here replaces.

Kafka checks its configuration before it opens a listener, so the deploy's health check (a controller's `CONTROLLER` port, a broker-only node's `CLIENT` port) catches a value it refuses, and rolls back.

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
