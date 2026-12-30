# Plan: Kafka

A new host type, `kafka`, runs [Apache Kafka](https://kafka.apache.org/) (`pkgs.apacheKafka`) in KRaft mode, as one node or a cluster. Each node is a broker, a controller, or both. Clients log in with SASL/SCRAM, over TLS where the network has a PKI.

It sits beside `nats` and `rabbitmq` ([RABBITMQ.md](RABBITMQ.md)). Kafka is for logs that are kept and replayed: event streams, change data capture, and feeds for Spark's structured streaming ([SPARK.md](../SPARK.md)).

## Progress

Done (2026-12-26): every phase is built and was checked live, in [NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#progress)'s M9. Each story was committed and pushed on its own.

Settled while building:
  - **The cluster ID** (1.1): `kafka_cluster_id` is a UUID 5 (the DNS namespace) of `<network>.<first node>`, in Kafka's URL-safe base64 without padding. Kafka's own IDs never start with `-`, which its tools would read as a flag, so such a name is hashed again with a counter.
  - **The role** (1.2): checked first against Kafka 4.2's image: SCRAM-SHA-512 on every listener, the controller's included, with credentials from `kafka-storage format --add-scram`; the admin's password in the listeners' JAAS through the file config provider; an unencrypted EC key (nixos_base's) in a PEM keystore. The secrets file, the certificate, its key and the network's root are systemd credentials; a root step before the start joins key and chain into one keystore file, and on a new disk formats with the SCRAM users. That is the one place passwords are arguments, once, as root on the VM: Kafka has no other way to make the first users. `kafka-configs --add-config-file` reads `SCRAM-SHA-512` as `SCRAM_SHA_512` and refuses it, so a changed app password is set with `--add-config`. INTERNAL and the quorum's voters are addresses (on its VM the host's own name is loopback); CLIENT binds every address and advertises the DNS name. The deploy's own checks (quorum leader, a message out and back as the app user, a client without a login refused) run in `configure.yml` on the VM; `verify.yml` checks the listeners from outside, as RabbitMQ's does.
  - **Application settings** (1.3): Kafka 4.2 still prints its broker configs' documentation (`kafka-run-class.sh kafka.server.KafkaConfig`, HTML with each key's type), so the type has a catalogue: 320 keys on 26.05 (Kafka 4.2.1), 343 on 26.11 (4.3.1). Values written `${provider:...}` are refused, as Kafka's config providers would read the secrets file into them. The health check is CLIENT's port on loopback: Kafka checks its configuration before it opens a listener, so a value it refuses never opens the port. Live: `log.retention.hours: 72` reached `server.properties`; `num.network.threads: 0` kept the port closed for the check's minute, and the deploy rolled back to a running broker.
  - **Joining** (2.1), found live with three combined nodes:
    - **CONTROLLER logs in with PLAIN, not SCRAM.** SCRAM's credentials are in the cluster's metadata, which a new cluster's controllers have none of until they elect a leader, over CONTROLLER itself: every vote failed with "invalid credentials", where a single node only votes for itself. CONTROLLER now takes PLAIN with one user, admin, in its JAAS through the file config provider; CLIENT, INTERNAL and EXTERNAL keep SCRAM. Without a PKI that password crosses the network in clear between the cluster's nodes, which only they reach, and validation warns.
    - **A new cluster's first nodes come up before the quorum can.** A broker that can't register within a minute shuts down, and the module's unit didn't restart it: the unit restarts always now, 10 s apart. The deploy's checks that need a quorum wait until most of the controllers answer, and the message check until every broker the file lists has registered; until then a node says so, and its `verify.yml` checks no client port. The health check is CONTROLLER's port, which a controller opens before there's a quorum.
    - **Nodes deploy at once**, as the joining nodes do, so each one's message check consumes in its own group (`nixlab-verify-<node_id>`).
    - The checks of the voters (`describe --status`'s `CurrentVoters`, against the file's controllers) and the registered brokers (`kafka-broker-api-versions`, a subset of the file's, this node among them) are in `configure.yml`, with the others.
  - **Separate roles** (2.2): a controller-only node runs CONTROLLER alone and opens nothing to the network; a broker-only one runs CLIENT and INTERNAL, and maps CONTROLLER in `listener.security.protocol.map` too, as it connects to the controllers (found live: without it the format step refused the configuration, and the unit restarted in a loop). Decision 2's reformat amounts to a new cluster: the controllers' quorum holds the cluster's metadata, its topics, users and ACLs. So the README gives two ways, a lab cluster wiped and redeployed with `-e force=true`, or a new cluster and MirrorMaker. The refusal compares the voters in the `server.properties` a node runs with (once it has formatted) against the file's, before anything changes. Live: test-kafka-3 made broker-only in the file was refused, naming both sets, with nothing changed. A broker-only test-kafka-4 joined the running cluster and passed its checks, once the others' firewalls let it in: a node is added with `deploy-network`, which the deploy's message now says.
  - **Rolling deploys** (2.3): `rolling: peers`, and `safe-to-restart.yml` waits (5 minutes at most, then refuses unless `-e force=true`) for every voter to be a Leader or Follower with no lag (`describe --replication`), and on a broker for no under-replicated partitions; it refuses outright when this broker is a partition's only in-sync replica. A new cluster's first nodes, with no quorum to lose, aren't waited for; the question whether the quorum answers is asked for half a minute, as live it was once asked just after the node before restarted, mid-election, and the waits were skipped. **Finalizing** raises only `metadata.version` (`kafka-features upgrade --metadata`, deprecated but specific): `--release-version` would raise `kraft.version` too, moving the quorum to dynamic voters. Each deploy says when the cluster's level is below what the node supports. Live: a setting changed on all four nodes restarted them one at a time, each after its waits; `-e kafka_finalize_upgrade=true` found nothing to raise (all on 4.2). A move to 26.11's Kafka 4.3 hasn't been run.
  - **External access for a cluster** (2.4): if any broker has an `expose:` of `external_port`, every broker must (an error naming those without); each forward needs its own `wan_port`, which the router's own rules already require. Live: all four brokers forwarded on 19091 to 19094, from the workstation only; `confluent-kafka` bootstrapping from one forward (19093, then 19094) got every broker at the router's address and its own port, made a topic of four partitions and three replicas, whose leaders were on all four brokers, and wrote ten messages to each partition with `acks=all` and read them all back.
  - **Removing a broker** (2.5): the plan isn't `kafka-reassign-partitions --generate`'s, which reshuffles every partition of the topics it's given, but `kafka_reassignment`'s: only the partitions with a replica on the leaving broker move, each replica to the remaining broker with the fewest so far that isn't already one of the partition's. `--verify` is waited for (20 minutes at most), then the broker is stopped and unregistered. Live: `destroy-host` on test-kafka-3, a controller, refused before anything was deleted; on test-kafka-4, a broker-only node, it moved its 3 partitions to brokers 1 to 3, stopped and unregistered it, and deleted the VM, leaving no replica on 4, nothing under-replicated, and brokers 1, 2 and 3 registered.
  - **The contract** (3.4): `offers.yml`'s `kafka` is CLIENT, TLS with the PKI, and the RabbitMQ contract's login shape (the app user, or a declared user at `<first node>-users`, both the first node's). F8 gained `outside:`: a consumer on the target network's upstream gets the router's address and the forward's `wan_port` when the host has an `expose:` of that port, which for Kafka is `external_port`, the listener that advertises them. `nixlab.kafka(name, **extra)` gives `confluent-kafka` a configuration bootstrapping at the contract's address. Checked live in 3.5.
  - **Metrics** (3.3): nixpkgs has `prometheus-jmx-javaagent` (1.0.1, on both pins), so nothing is packaged. The agent's rules are a Nix value in `kafka.nix.j2`, written to YAML by `pkgs.formats.yaml`, so the configuration needs no second file in `/etc/nixos` (check-eval copies only `configuration.nix`). Bound to the node's address, open to the network, in `ports.yml`; each deploy checks it answers with `kafka_server` series. Checked live in 3.5.
  - **Declared topics** (3.2): `topic_state` and `topic_plan` read `kafka-topics --describe`, so the deploy only touches what differs: it creates, raises partitions (`--alter --partitions`) and sets configs (`kafka-configs --add-config`, a value with a comma in brackets, as the tool reads commas between configs; checked against Kafka 4.2's image). A config taken out of the file stays: `--describe` lists broker-wide overrides beside the topic's own, so the deploy can't tell which were the file's. Shrinking, another replication factor, and topics not in the file (besides Kafka's `__` topics and `nixlab-verify`) are warnings. Checked live in 3.5.
  - **Declared users and ACLs** (3.1): `users` and `acls` are cluster-wide, on the first node. The role owns both: a user's SCRAM credentials are set where its login fails (new, or a new password), users Kafka has beyond the file's, admin and the app user are removed and named, and ACLs are diffed against `kafka-acls --list` (`kafka_acls_listed`) and added or removed one by one; `kafka-acls` takes operations in CamelCase, not as `--list` prints them. The app user keeps ACLs on the `nixlab-verify` topic and `nixlab-verify-` groups once `acls` replaces its allow-everything, so the deploy's own check still runs as it; an ACL for `user: app` means the app user, whatever `KAFKA_USER` names, so `users` can't declare an `app`. Checked live in 3.5.
  - **Single-node rules** (1.1): a node alone must be both a broker and a controller (phase 2's `join:` lets a node be one). The `EXTERNAL` listener's port counts among the node's ports only when an `expose:` forwards it.

- [x] Phase 1: one node
- [x] Phase 2: clusters
- [x] Phase 3: users, ACLs, topics and metrics

Phase 3, live on the test network (2026-12-26): test-router, test-vault, test-kafka (users `shop` and `report`, their ACLs, `app` on `notebook`, and the topics `orders`, `ledger` and `notebook`; `external_port` forwarded to the workstation), test-jupyter (the `data` kernel with `confluent-kafka` and connections as the app user and as `report`) and test-mon (Prometheus scraping `test-kafka:9404`, Grafana forwarded to the workstation):
  - **Users and ACLs** (3.1), from the workstation through EXTERNAL: `shop` wrote `orders` and was refused `ledger` (TOPIC_AUTHORIZATION_FAILED); `report` read `orders` in a `report-` group and was refused `ledger`, another group (GROUP_AUTHORIZATION_FAILED) and writing.
  - **Topics** (3.2): the deploy made the three; `orders` raised from 3 to 5 partitions in the file was given them on the next deploy, its `retention.ms` kept. A topic `handmade` made by hand was left alone and named in a warning.
  - **The role owns them**: a SCRAM user `ghost` and its ACL, made by hand, were removed by the next deploy, which named both.
  - **The cell** (3.4), in the kernel's Python with the connections' logins: `nixlab.kafka()` bootstrapped at `10.9.0.21:9092` over SASL_SSL with the network's CA; the app user produced to `notebook` and got the message back, and `report` read `orders`.
  - **Metrics** (3.3): through Grafana's Prometheus data source, `up{job="kafka"}` was 1, with 6,133 `kafka_*` series, `kafka_server_brokertopicmetrics_messagesin_total` counting the messages in.
  - `verify-network` passed. The network was destroyed, bridge included, and its files, secrets and the destroy's OpenBao backup deleted.

  Found:
  - The topic warning's `regex_replace` back-reference wasn't applied under Ansible (it printed `\1`), though plain Jinja applied it; each kind of warning is its own looped task now.
  - The monitoring host's first deploy failed its Grafana health check: Grafana's first start, with its database migrations retrying on SQLite locks, took longer than the role's wait, and answered a minute later. A redeploy went through. That is the monitoring role's, not Kafka's, and is left as it was.

Phase 2, live on the test network (2026-12-26): test-router, test-vault, test-kafka-1 to test-kafka-3 combined, test-kafka-4 broker-only, every broker's `external_port` forwarded to the workstation on its own port. A producer on the workstation sent numbered messages to `q26` (4 partitions, 3 replicas, `min.insync.replicas` 2) with `acks=all` and idempotence through the forwards, the whole time:
  - **Rolling deploys.** A setting changed on all four nodes, then `deploy-network`: they restarted one at a time, each after its waits. No producer error; the longest time without a confirmed write was 1.49 s.
  - **A node powered off.** test-kafka-2 stopped hard from Proxmox: partition 1's leadership moved to broker 3, the partitions with a replica on 2 went on with two in sync, and writes didn't pause. Started again, it caught up 58 under-replicated partitions in about a minute.
  - **Removing a broker.** `destroy-host` on test-kafka-4 moved its 3 partitions of `q26` to brokers 1 to 3 while the producer wrote, then stopped and unregistered it; all four partitions ended with three replicas in sync.
  - **Nothing lost.** 158,942 messages sent and confirmed, 0 errors; a drain found all 158,942 in the topic, none missing, no duplicates, nothing unconfirmed.
  - The network was destroyed, bridge included, and its files, secrets and the destroy's OpenBao backup deleted.

Phase 1, live on the test network (2026-12-25 and 26): test-router, test-vault (the network's PKI and secrets) and test-kafka, its `external_port` forwarded to the workstation only (`wan_port` 19095).
  - The first deploy formatted the disk with the SCRAM users and passed its own checks: the quorum's leader, a message out and back as the app user, a client without a login refused. Later deploys changed only what every deploy changes (OpenBao's certificate, the build link, the switch); `verify-network` passed.
  - **From the workstation**, through `EXTERNAL`, checking the certificate against the network's root: `confluent-kafka` (librdkafka 2.16) and kcat on librdkafka 2.8 got metadata advertising `192.168.1.90:19095`, produced and consumed. A wrong password was refused, and a CA bundle without the network's root failed the certificate check. kcat on librdkafka 1.7 (the edenhill and Confluent images) fails SCRAM against Kafka 4.2 with "invalid credentials" where 2.x succeeds with the same login; the README says to use 2.0 or later.
  - **From another host on the network**, test-vault, through `CLIENT` by name: kcat (nixpkgs, librdkafka 2.13) with the system's CA bundle got `test-kafka.test.home.arpa:9092` advertised, produced and consumed. So the advertised name resolves and the certificate has it.
  - **Application settings** (1.3): `log.retention.hours: 72` reached `server.properties`; `num.network.threads: 0` was rolled back.
  - Found and fixed: the quorum check's `regex_search` with a group argument failed in `until`; it is a `search` test now.
  - The network was destroyed, bridge included, and its files, secrets and the destroy's OpenBao backup deleted.

## 1. Target

```yaml
hosts:
  - name: kafka-1
    type: kafka
    data_disk: {size_gb: 100, storage: local-lvm}   # log.dirs
    settings:
      # All optional; these are the defaults.
      roles: [broker, controller]   # combined; phase 2 allows either alone
      node_id: 1                    # unique in the cluster
      port: 9092                    # clients: SASL_SSL with a PKI, SASL_PLAINTEXT without
      external_port: 9095           # used only when this port has an expose:
      heap: 1g
    expose:
      - {port: 9095, wan_port: 19095, from: [home.ws]}   # advertised as <router wan_ip>:19095

  - name: kafka-2                   # phase 2: joins kafka-1's cluster
    type: kafka
    data_disk: {size_gb: 100, storage: local-lvm}
    settings:
      join: kafka-1
      node_id: 2
```

A cluster is named by its first node, the one without `join:`. Cluster-wide settings (users, ACLs and topics in phase 3) sit on the first node, and the others follow it.

## 2. What exists and what has to change

### What nixpkgs gives (nixos-26.05, `cf9d2fb`)

| Piece | What's there | Consequence |
|---|---|---|
| `pkgs.apacheKafka` | `apacheKafka_4_2` (the default); `_4_1`, `_4_0`, `_3_9` | **KRaft only.** Kafka 4 removed ZooKeeper, and 3.9 isn't used. |
| `services.apache-kafka` | `settings` (free-form `server.properties`, with typed `node.id`, `log.dirs`, `listeners`), `clusterId`, `formatLogDirs`, `formatLogDirsIgnoreFormatted`, `configFiles.serverProperties`, `jvmOptions`, `jre`, `package` | `settings` is the application-settings option. `formatLogDirs` with `clusterId` formats an empty data disk on first start and leaves a formatted one alone. `settings` ends up in the Nix store, so no password goes in it. Passwords go through Kafka's file config provider instead (decision 4). |

### The project

| Area | Change |
|---|---|
| `plugins/filter/network_config.py` | `HOST_TYPES`, `DATA_DISK_TYPES` and `SECRET_TYPES` get `kafka`. Plus `check_kafka` ([Validation](#validation)) and a `host_relations` edge from each joining node to the first node. A filter works out the cluster's ID from its network and first node (decision 3). |
| `networks/schema/kafka.json` | `roles`, `node_id`, the ports, `heap`, `join`. In phase 3 also `users`, `acls`, `topics` and `prometheus`. |
| `roles/kafka/` | README, defaults, `files/configuration.nix`, `templates/kafka.nix.j2`, the four task files, `secrets.yaml` and `env.example`, `app-settings.yml`. It's one role for every node (decision 1). |
| TLS | Where the network has a PKI, `nixos_base`'s certificate tasks issue the node a certificate for its names, and the router's WAN address too if it has an `expose:`. Kafka reads PEM directly (`ssl.keystore.type=PEM`), so no JKS keystores are needed. The client and external listeners use `SASL_SSL`; the internal and controller listeners use TLS inside the cluster. Without a PKI, everything is `SASL_PLAINTEXT` (decision 6). |
| Application settings | `option: services.apache-kafka.settings`, `depth: 1` (flat `server.properties`). [Reserved keys](#reserved-application-settings). For the catalogue, Kafka can print its broker configs' documentation (`kafka.server.KafkaConfig` / `ConfigDef`). Story 1.3 checks whether 4.2 still exposes that from the command line. If it doesn't, the type gets `no_catalogue:`. |
| Health check | `tcp://127.0.0.1:<port>`. The client listener binds every address, and the firewall limits who reaches it. |
| Deploy order | Cluster members restart one at a time (decision 7). This is the same mechanism as the RabbitMQ plan's decision 5, built once for both. |
| UI | Nothing type-specific to build: the palette and forms come from the schema. Check it in the headless harness. |

### Listeners and the addresses Kafka hands out

A Kafka client connects to any broker, gets back every broker's **advertised** address, and then talks to each one directly. An address that works inside the network doesn't work from home through a router port forward. So each broker has up to four listeners:

| Listener | Port | Advertised as | Open to |
|---|---|---|---|
| `CLIENT` | `port`, 9092 | `<name>.<domain>:9092` (`.home.arpa` on home) | the network; DMZ, transit and upstream `reach:`, which reach the broker's own address |
| `EXTERNAL` | `external_port`, 9095, only when it has an `expose:` | `<router wan_ip>:<wan_port>` | the router's port forward |
| `INTERNAL` (between brokers) | `internal_port`, 9091 | `<name>.<domain>:9091` | the cluster's brokers only |
| `CONTROLLER` | `controller_port`, 9093 | `<name>.<domain>:9093` | the cluster's nodes only |

Transit `reach:` isn't NATed, and the other network's router answers DNS for `<host>.<network>.home.arpa`, so `CLIENT` works across a transit gateway as is. Story 1.2 checks the advertised name resolves from the reaching network. If it doesn't, the advertised address on `CLIENT` becomes the broker's IP.

### Validation

`check_kafka` refuses:

- a `join:` that isn't a `kafka` host without `join:` on the same network;
- a node in another zone than its first node;
- a cluster's nodes on different template releases (decision 8);
- a `node_id` used twice in a cluster;
- a cluster with no controller, or no broker;
- in a cluster where **any** broker has an `expose:` of its `external_port`, a broker without one. Clients are sent to every broker, so one that can't be reached breaks them;
- an `expose:` of `port`, `internal_port` or `controller_port`. Only `external_port` advertises the router's address, so a forward of the others would hand out addresses that don't work from outside;
- two ports of one node that are the same;
- a cluster-wide setting on a joining node;
- in phase 3: an ACL naming a user that isn't declared, or a topic whose replication factor is more than the cluster's brokers.

It warns:

- when a cluster has an even number of controllers. A majority of 2 of 2 or 3 of 4 tolerates no more failures than one fewer;
- when `default.replication.factor`, `offsets.topic.replication.factor` or `transaction.state.log.replication.factor` in the application settings is more than the cluster's brokers. Topic creation, or consumer groups, then fail;
- when an `EXTERNAL` listener is exposed without `from:`;
- when the network has no PKI and a broker is reachable from outside the network: SCRAM doesn't send the password, but the messages travel in clear.

### Reserved application settings

What the role or the module works out:

- `process.roles`, `node.id`, `log.dirs`;
- `listeners`, `advertised.listeners`, `listener.security.protocol.map`, `inter.broker.listener.name`, `listener.name.*`;
- `controller.listener.names`, `controller.quorum.*`;
- `sasl.*`, `ssl.*`, `security.*`, `authorizer.class.name`, `super.users`, `allow.everyone.if.no.acl.found`;
- `config.providers*`, `broker.rack` (a later setting), `metadata.log.dir`.

The role also sets, with `mkDefault` so application settings can change them: `offsets.topic.replication.factor`, `transaction.state.log.replication.factor`, `transaction.state.log.min.isr` and `default.replication.factor`, to the smaller of 3 and the cluster's brokers; `min.insync.replicas` to 2 when there are three or more brokers, else 1; and `auto.create.topics.enable` to false (decision 9).

Left open: `num.partitions`, `log.retention.*`, `log.segment.bytes`, `log.cleanup.policy`, `message.max.bytes`, `replica.fetch.max.bytes`, `num.*.threads`, `group.*`, `compression.type`, `unclean.leader.election.enable`.

## 3. Decisions

1. **One type, with `roles`, not broker and controller types.** Brokers and controllers are the same binary and the same data disk, and differ by one property and their ports. Recommended: **one `kafka` type with `roles: [broker, controller]` by default (combined mode)**, and `join:`, as RabbitMQ has. Combined mode is fine for a lab cluster. Separate controllers come in phase 2 for those who want them.

2. **The controller quorum.** Kafka 4 supports static voters (`controller.quorum.voters`) and dynamic quorums (KIP-853). Recommended: **static voters, listed from the file's controllers**. That's what a network file describes, and it needs no extra steps on first start. Adding or removing a controller later then means reformatting the controllers' metadata, so the deploy refuses a change to the controller set of a running cluster unless `-e force=true`, and the README explains the steps. Dynamic quorum is out of scope (section 5).

3. **The cluster ID.** It must be the same on every node, set once, and in Kafka's base64 UUID form. It isn't secret. Recommended: **worked out by a filter, as a name-based UUID of `<network>.<first node>`, encoded as Kafka wants**. It's then stable without a store, and the same on every node. Recreating a cluster with the same name gives the same ID, which is harmless because its disks are new. `secrets.yaml`'s generators only make passwords and hex, so keeping it there would need a new generator for no gain.

4. **Secrets, and keeping them out of the store.** In `secrets.yaml`, made on the first deploy: `KAFKA_ADMIN_PASSWORD` (the `admin` super user, also used between brokers), `KAFKA_USER` (`default: app`) and `KAFKA_PASSWORD`. Joining nodes read the first node's with `host_secrets_name`, as `gitea_runner` does ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 1). A cluster is on one network, so nothing crosses one. Clients on other networks get their login into their own store by hand.
   - **How they reach Kafka:** `prepare.yml` writes them to `/etc/kafka/secrets.properties`, root-only, readable by the kafka user. `config.providers=file` then lets `settings` say `${file:/etc/kafka/secrets.properties:admin_password}` in the listeners' JAAS config, so the store only holds the reference.
   - **SCRAM users:** credentials are added at format time on a new cluster (`kafka-storage format --add-scram`), and with `kafka-configs --alter` on a running one. The deploy checks both ways leave the same users.

5. **Node IDs.** Recommended: **an explicit `node_id`**, 1 by default, required on joining nodes, and unique in the cluster. Taking it from `vm_id` would be automatic, but [moving a host](../../MOVING-HOSTS.md) can change its VM ID, and a broker's ID must never change.

6. **TLS and plain listeners.** Recommended: **`SASL_SSL` everywhere on a network with a PKI, `SASL_PLAINTEXT` without one**, never unauthenticated `PLAINTEXT`. SCRAM doesn't send passwords in clear even without TLS, which is why it's preferred over `PLAIN`.

7. **Rolling deploys.** Restarting brokers in parallel takes partitions offline, and restarting most controllers loses the quorum. Recommended: **one node at a time, as RabbitMQ does, waiting before each restart** until:
   - the controller quorum has a leader and every voter is caught up (`kafka-metadata-quorum describe --status`/`--replication`);
   - no partition is under-replicated (`kafka-topics --describe --under-replicated-partitions` is empty).

   A deploy that would take the last in-sync replica of a partition down stops, unless `-e force=true`.

8. **Same release across a cluster.** Recommended: **refuse mixed template releases**, and move a cluster one node at a time (decision 7). After every node runs the new version, the deploy raises the cluster's feature level (`kafka-features upgrade --release-version <version>`) and says so. That step can't be undone, so it is its own run: `-e kafka_finalize_upgrade=true`.

9. **Topics.** Recommended: **`auto.create.topics.enable=false` by default, with topics declared in phase 3**. A typo in a producer then fails loudly instead of making a topic with the wrong partitions. It's an application setting, so it can be turned back on.

## 4. Phases

Each story is committed and pushed when done. `scripts/run-tests.sh` passes after every one. The live stories use a copy of `networks/examples/test.yaml` and destroy it afterwards. Never use agent-developer or VMs 301–310.

### Phase 1: one node

- **1.1 Registration, schema, validation.** `HOST_TYPES`, `DATA_DISK_TYPES`, `SECRET_TYPES`, and `networks/schema/kafka.json`. The single-node rules of `check_kafka`, the `expose:` rules included, and the cluster ID filter. A stub in `scripts/check-eval/eval.yaml` (with a data disk) and `facts.yml`, and the types-with-secrets lists in `playbooks/destroy-host.yaml` and `ui/web/src/Secrets.tsx`. Tests in a new `tests/test_kafka.py`, plus `tests/test_host_secrets_made.py`'s `SPEC_TYPES`.
- **1.2 The role, combined single node.**
  - `services.apache-kafka` with `process.roles=broker,controller`, `log.dirs` on the data disk (`RequiresMountsFor`), `formatLogDirs`, `clusterId`, and `jvmOptions` from `heap`.
  - The listeners and advertised addresses from the table above, the `EXTERNAL` listener only with an `expose:`, and the router's WAN address in the certificate.
  - The secrets file and the file config provider (decision 4), and SCRAM users at format time.
  - `StandardAuthorizer` with `admin` as super user, and the app user allowed on every topic and group until phase 3 narrows it.
  - The firewall, `ports.yml`.
  - `verify.yml`: the quorum has a leader. As the app user, it creates `nixlab-verify` and produces and consumes a message with a `client.properties` written root-only on the VM. An anonymous client is refused.
- **1.3 Application settings.** `app-settings.yml` with the reserved list, and the `mkDefault` replication settings. The catalogue, or `no_catalogue:` (see [The project](#the-project)). The health check. `tests/test_app_settings.py`'s `MoreTypes` and its lists of types.
- **1.4 Docs.** The role's README: what it runs, settings, roles, listeners and advertised addresses (the table above), secrets and logins, TLS, connecting with `kafka-console-*`, `kcat` and Python `confluent-kafka` (`client.properties` examples), application settings, and a Files table. Also the root `README.md` (host types, Services), `networks/README.md` (`type` and `data_disk` rows), `secrets/README.md`, `roles/README.md` and `docs/ARCHITECTURE.md`.
- **1.5 Live.**
  - One node on the test network. Deploy twice; the second run changes nothing important. `verify-network`.
  - From the workstation through `expose:` of `external_port` with `from:`: produce and consume with `kcat` over `SASL_SSL`, checking the certificate against the network's CA. The metadata it gets back advertises the router's address.
  - From a host on the same network, the `CLIENT` listener.
  - Change `log.retention.hours` and redeploy. Then a bad value: the rollback happens.

### Phase 2: clusters

- **2.1 Joining.**
  - `join:`, `node_id`, and the controller-count warning.
  - The joining nodes' secrets from the first node (decision 4).
  - `controller.quorum.voters` from the file's controllers (decision 2), and `INTERNAL`/`CONTROLLER` opened only between the cluster's nodes.
  - The replication defaults follow the broker count.
  - `verify.yml` checks the quorum's voters and the registered brokers match the file.
- **2.2 Separate roles.** `roles: [controller]` and `roles: [broker]`: what each opens, what each verifies, and validation's cluster rules (at least one of each). Changing the controller set of a running cluster refuses without `-e force=true`, and the README walks through the reformat.
- **2.3 Rolling deploys and upgrades.** The one-at-a-time order and its waits (decision 7), shared with RabbitMQ's. `-e kafka_finalize_upgrade=true` (decision 8).
- **2.4 External access for a cluster.** Every broker has its own `expose:` of `external_port` with its own `wan_port`. Validation's all-or-none rule. A client from home bootstraps from any one and reaches the leader of every partition.
- **2.5 Removing a broker.** `destroy-host` on a broker first moves its partitions to the remaining brokers (`kafka-reassign-partitions` with a generated plan, waiting for completion), then unregisters it (`kafka-cluster unregister`). It refuses when the remaining brokers are fewer than a topic's replication factor, and refuses controllers outright (decision 2), unless `-e force=true`.
- **2.6 Docs and live.**
  - Three combined nodes, all exposed.
  - A producer running with `acks=all` while: `deploy-network` restarts the nodes one at a time (no errors in the producer); a node is powered off (a new leader, writes continue); a broker-only fourth node is added and then removed with `destroy-host` (its partitions move first).

### Phase 3: users, ACLs, topics and metrics

- **3.1 Declared users and ACLs.**
  - On the first node: `users: [name, …]`, and `acls: [{user, resource: topic|group|transactional_id|cluster, name, pattern: literal|prefixed, operations: [read, write, describe, …]}]`.
  - Passwords are at `<network>/<first node>-users`, one generated key per user ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md), story 2, built here if no other plan has yet).
  - The deploy applies SCRAM credentials and ACLs with `kafka-configs` and `kafka-acls`, and removes those it doesn't list. The role owns them, as with RabbitMQ.
  - The phase 1 app user's allow-everything ACL goes once `acls` is set.
- **3.2 Declared topics.** `topics: [{name, partitions, replication_factor, config: {retention.ms: …}}]`. The deploy creates what's missing, raises partitions (never lowers), and updates topic configs. It never deletes a topic: a topic in Kafka but not in the file is listed as a warning.
- **3.3 Metrics.** `prometheus: {enabled, port}` runs the Prometheus JMX exporter as a Java agent (check nixpkgs has it; else package the jar), with Kafka's standard rules. It gets a port in `ports.yml`, and the README shows the monitoring host's scrape job.
- **3.4 The `kafka` contract.** `offers.yml`: `kafka`, with bootstrap servers on `CLIENT` (or `EXTERNAL` for a consumer outside the network), SCRAM, the network's CA, and the app login and declared users as logins ([NEW-ROLES-DEVELOPMENT.md](../NEW-ROLES-DEVELOPMENT.md#7-coupling-between-roles)). If [Jupyter's](JUPYTER.md) `nixlab` module has no `kafka()` helper yet, add one, giving a `confluent-kafka` config. The app login comes from the first node on the same network, or a `hand:` key from another ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md)). Tests, and a cell that produces and consumes.
- **3.5 Docs and live.** A second user that can write one topic and can't read another. A declared topic gains partitions on redeploy. A topic made by hand is listed in the deploy's warnings and left alone. The metrics show in Grafana.

## 5. Out of scope

- ZooKeeper mode and Kafka 3.x.
- Dynamic controller quorums (KIP-853): adding and removing controllers without a reformat.
- Kafka Connect, Schema Registry, MirrorMaker and a web UI (kafka-ui, AKHQ). Each could be its own type later, naming a cluster as `spark_driver` names its master.
- Tiered storage to S3 (Garage), mTLS client authentication, OAuth (`SASL/OAUTHBEARER`), and rack awareness (`broker.rack`).
- Spark reading from Kafka: the [Spark plan](../SPARK.md) would add the `spark-sql-kafka` connector, and the Kafka cluster as something a driver `uses:`.
- A Kafka operator (Strimzi) on the k3s cluster ([K3S.md](K3S.md)). This type runs on VMs.
