# Kafka

A NixOS VM running [Apache Kafka](https://kafka.apache.org/) 4 in KRaft mode: a broker, a controller or both, with its logs on a data disk. Clients log in with SASL/SCRAM, over TLS where the network has an OpenBao PKI.

**Being built** ([docs/plans/KAFKA.md](../../docs/plans/KAFKA.md), [docs/plans/NEW-ROLES-DEVELOPMENT.md](../../docs/plans/NEW-ROLES-DEVELOPMENT.md)): one node, combined, deploys; clusters, application settings and the full docs come with the plan's later stories.

```yaml
hosts:
  - name: kafka-1
    type: kafka
    vm_id: 160
    ip: 10.1.0.60
    data_disk: {size_gb: 100, storage: local-lvm}   # /var/lib/kafka
    settings:
      # All optional; these are the defaults.
      roles: [broker, controller]   # a node alone is both
      node_id: 1                    # unique in its cluster, and never changed
      port: 9092                    # CLIENT: SASL_SSL with the network's PKI, SASL_PLAINTEXT without
      external_port: 9095           # EXTERNAL, only when an expose: forwards it
      heap: 1g
    expose:
      - {port: 9095, wan_port: 19095, from: [192.168.1.114]}
```

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `roles` | `[broker, controller]` | What the node is. A node alone must be both. |
| `node_id` | 1 | Its ID in the cluster. Kafka keeps it in the node's logs, so it never changes, even when the host [moves](../../docs/MOVING-HOSTS.md) to another VM ID. |
| `port` | 9092 | The `CLIENT` listener, for the network and `reach:` entries, advertised as the node's DNS name. |
| `external_port` | 9095 | The `EXTERNAL` listener, run only when an `expose:` forwards this port, advertised as the router's address and the forward's `wan_port`. |
| `internal_port` | 9091 | `INTERNAL`, between a cluster's brokers. |
| `controller_port` | 9093 | `CONTROLLER`, for the metadata quorum. |
| `heap` | `1g` | The JVM's heap. |

Validation refuses a node alone that isn't both a broker and a controller, a `node_id` that isn't a whole number, a heap that isn't a size, and two of its ports that are the same. A Kafka client is handed the addresses the brokers advertise and then connects to those, so an `expose:` of any port but `external_port` is refused: it would hand out addresses that don't work from outside. It warns about `external_port` forwarded without `from:`, and about a node reached from outside its network when the network has no PKI (SCRAM keeps passwords off the wire, but not the messages).

The cluster's ID is worked out from its network and first node (`kafka_cluster_id`), so it is the same on every node without being stored.

## Secrets

Made by the first deploy ([env.example](env.example)): `KAFKA_ADMIN_PASSWORD`, the `admin` super user's (also what brokers log in to each other with), and an application user, `KAFKA_USER` and `KAFKA_PASSWORD`.

## Files

| File | What it is |
|---|---|
| `defaults/main.yml` | The settings' defaults |
| `files/configuration.nix` | The VM's NixOS configuration, with the data disk |
| `secrets.yaml`, `env.example` | Its secrets |
| `tasks/` | prepare, configure, verify, ports |
